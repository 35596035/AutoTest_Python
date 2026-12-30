import argparse
import json
import os
import re
import sys
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from random import choice
from typing import Callable
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error, Locator, Page, Playwright, Response, expect, sync_playwright


USERNAME_SELECTOR = 'input[name="username"]'
LOGIN_DOMAIN_ERROR = "登入網域選擇失敗"
RECIPIENT_ACCOUNT_ENV = "DAM_RECIPIENT_ACCOUNT"
APPLICATION_SYSTEM_ENV = "DAM_APPLICATION_SYSTEM"
recipient_account_for_run: ContextVar[str] = ContextVar("recipient_account_for_run", default="")
application_system_for_run: ContextVar[str] = ContextVar("application_system_for_run", default="")
report_range_for_run: ContextVar[tuple[datetime, datetime] | None] = ContextVar("report_range_for_run", default=None)
STATUS_MESSAGES = {
    "create": re.compile(r"(?:創建|建立|新增|儲存|複製)[^\n。]{0,20}成功|成功(?:創建|建立|新增|儲存|複製)"),
    "update": re.compile(r"(?:更新|編輯|儲存)[^\n。]{0,20}成功|成功(?:更新|編輯|儲存)"),
    "delete": re.compile(r"刪除[^\n。]{0,20}成功|成功刪除"),
}
operation_screenshot_recorder: ContextVar[Callable[[str, bool, Page | None], None] | None] = ContextVar(
    "operation_screenshot_recorder", default=None,
)


@dataclass(frozen=True)
class Case:
    id: str
    name: str
    action: Callable[[Page], dict[str, object] | None]
    required_option: str | None = None


class CaseSkipped(Exception):
    def __init__(self, detail: str, data: dict[str, object] | None = None):
        super().__init__(detail)
        self.data = data


class CaseFailed(AssertionError):
    def __init__(self, detail: str, data: dict[str, object]):
        super().__init__(detail)
        self.data = data


class SaveChangeFailed(AssertionError):
    def __init__(self, method: str, endpoint: str, status: int):
        super().__init__(f"{method} {endpoint} 回應 HTTP {status}")
        self.status = status


def button(scope: Page | Locator, name: str | re.Pattern) -> Locator:
    return scope.get_by_role("button", name=name, exact=isinstance(name, str))


def sidebar(page: Page) -> Locator:
    return page.get_by_role("region", name="scrollable content", exact=True).filter(
        has=button(page, "首頁")
    )


def content(page: Page) -> Locator:
    return page.locator("main:not(main main)")


def open_menu(page: Page, *labels: str) -> None:
    expand = button(page, "展開菜單")
    if expand.is_visible():
        expand.click()
    menu = sidebar(page)
    button(menu, labels[0]).click()
    for label in labels[1:]:
        # 子選單完成展開後才點擊，避免動畫期間點到下方項目。
        button(menu.locator(".MuiCollapse-entered"), label).click()


def expect_route(page: Page, route: str) -> None:
    expect(page).to_have_url(re.compile(rf"^https?://[^/]+{re.escape(route)}(?:[?#].*)?$"))


def check_page(page: Page, menu: tuple[str, ...], route: str, title: str) -> None:
    open_menu(page, *menu)
    expect_route(page, route)
    expect(content(page).get_by_text(title, exact=True)).to_be_visible()


def navigation_case(case_id: str, route: str, *menu: str, title: str | None = None) -> Case:
    action = partial(check_page, menu=menu, route=route, title=title or menu[-1])
    return Case(case_id, " → ".join(menu), action)


def check_home_menu(page: Page) -> None:
    collapse = button(page, "縮小菜單")
    expand = button(page, "展開菜單")
    if expand.is_visible():
        expand.click()
    collapse.click()
    expect(expand).to_be_visible()
    expand.click()
    expect(collapse).to_be_visible()
    open_menu(page, "首頁")
    expect(content(page).get_by_text("首頁", exact=True)).to_be_visible()


def open_detail(page: Page, link: Locator, title: str) -> None:
    href = link.get_attribute("href")
    if not href:
        raise AssertionError(f"找不到「{title}」的明細連結")
    link.click()
    expect_route(page, urlsplit(href).path)
    expect(content(page).get_by_text(title, exact=True)).to_be_visible()


def check_dashboard(page: Page, title: str, chart_title: str, optional: bool = False) -> None:
    open_menu(page, "儀表板")
    dashboard_list = content(page)
    grid = dashboard_list.get_by_role("grid")
    expect(grid.get_by_role("columnheader", name="名稱", exact=True)).to_be_visible()
    link = grid.get_by_role("link", name=title, exact=True)
    if optional:
        dashboard_list.get_by_role("searchbox", name="搜尋").fill(title)
        empty = grid.get_by_text(re.compile(r"^(?:No rows|No results found)\.?$"))
        expect(link.or_(empty)).to_be_visible(timeout=10_000)
        if empty.is_visible():
            raise CaseSkipped(f"目前站台的儀表板列表未提供「{title}」")

    open_detail(page, link, title)
    expect(content(page).get_by_text(chart_title, exact=True)).to_be_visible(timeout=20_000)


def wait_for_database_status_charts(page: Page) -> None:
    cards = content(page).locator(".react-grid-layout > .react-grid-item")
    expect(cards.first).to_be_visible()
    rendered = page.locator("canvas[data-zr-dom-id]:visible")
    no_data = page.get_by_text("此時間區段內沒有資料", exact=True)
    ready = cards.filter(
        has=rendered.or_(no_data),
        has_not=page.get_by_role("progressbar"),
    )
    expect(ready, "資料庫狀態儀表板的所有圖表應完成載入").to_have_count(
        cards.count(), timeout=30_000,
    )


def check_database_status_dashboard(page: Page) -> None:
    check_dashboard(
        page, title="資料庫狀態儀表板 (預設)", chart_title="SQL執行次數趨勢圖",
    )
    wait_for_database_status_charts(page)


REPORT_NAME = "SQL執行報表(預設)"
RELATIVE_TIME = re.compile(r"^過去\s*\d+\s*(?:小?時|天|分(?:鐘)?)$")
DATE_FORMAT = "%Y/%m/%d %H:%M"
REPORT_SPEC_CASE_ID = "reports/dam-report-filters"
REPORT_FIELD_GROUPS = ("人", "事", "時", "地", "物")
REPORT_PAGE_SIZE = "1000"
THIRTY_MINUTE_PERIOD = "過去 30分"
CHART_X_FIELD = "資料庫使用者"
CHART_Y_FIELD = "次數"


def open_report_list(page: Page) -> None:
    open_menu(page, "報表查詢", "報表")


def report_grid(page: Page) -> Locator:
    return content(page).get_by_role("region", name="Data Table").get_by_role("grid")


def select_report_page_size(page: Page) -> None:
    pagination = content(page).locator(".MuiTablePagination-root")
    size = pagination.get_by_role("combobox")
    expect(size, "報表查詢應顯示「每頁顯示數量」").to_be_visible(timeout=20_000)
    if size.inner_text().strip() == REPORT_PAGE_SIZE:
        return

    size.click()
    option = page.get_by_role("listbox").get_by_role("option", name=REPORT_PAGE_SIZE, exact=True)
    expect(option, f"報表每頁顯示數量應提供 {REPORT_PAGE_SIZE} 筆選項").to_be_visible()
    option.click()
    expect(size).to_have_text(REPORT_PAGE_SIZE)
    expect(report_grid(page).get_by_role("progressbar")).to_have_count(0, timeout=20_000)


def icon_button(page: Page, icon: str) -> Locator:
    return content(page).get_by_role("button").filter(has=page.get_by_test_id(icon))


def open_sql_report(page: Page) -> Locator:
    open_report_list(page)
    grid = content(page).get_by_role("grid")
    expect(grid.get_by_role("columnheader", name="名稱", exact=True)).to_be_visible(timeout=20_000)
    row = crud_row(page, grid, REPORT_NAME)
    link = row.get_by_role("link", name=REPORT_NAME, exact=True)
    expect(link, "搜尋後應找到唯一的 SQL 執行預設報表").to_have_count(1, timeout=20_000)
    open_detail(page, link, REPORT_NAME)
    time_column = report_grid(page).get_by_role("columnheader", name="SQL 執行時間", exact=True)
    expect(time_column).to_be_visible(timeout=20_000)
    expect(button(content(page), RELATIVE_TIME)).to_be_enabled(timeout=20_000)
    select_report_page_size(page)
    return time_column


def api_failure(body: object) -> str | None:
    if not isinstance(body, dict):
        return None
    for key in ("error", "errors"):
        value = body.get(key)
        if value:
            if isinstance(value, dict):
                return str(value.get("reason") or value.get("message") or value.get("type") or key)
            return str(value)
    shards = body.get("_shards")
    if isinstance(shards, dict) and shards.get("failed"):
        return f"部分分片查詢失敗（{shards['failed']}）"
    if body.get("timed_out") is True:
        return "後端查詢逾時"
    status = body.get("status")
    message = body.get("message") or body.get("detail")
    if (
        body.get("success") is False
        or isinstance(status, int) and status >= 400
        or status in ("error", "failed", "failure")
        or isinstance(message, str) and "all shards failed" in message.lower()
    ):
        return str(message or status or "success=false")
    for key in ("data", "result", "response"):
        failure = api_failure(body.get(key))
        if failure:
            return failure
    responses = body.get("responses")
    if isinstance(responses, list):
        for item in responses:
            failure = api_failure(item)
            if failure:
                return failure
    return None


def checked_response(response: Response, label: str, *, require_json: bool = False) -> object:
    content_type = response.headers.get("content-type", "").lower()
    is_json = re.search(r"(?:/|\+)json(?:\s*;|$)", content_type)
    if not response.ok and not is_json:
        raise AssertionError(f"{label}回應 HTTP {response.status}")
    if require_json and not is_json:
        raise AssertionError(f"{label}預期為 JSON，收到 {content_type or '未知內容類型'}")
    if not is_json or response.status == 204:
        return None
    try:
        body = response.json()
    except ValueError as error:
        raise AssertionError(f"{label}回應無法解析為 JSON") from error
    failure = api_failure(body)
    if failure or not response.ok:
        detail = f"（{failure[:500]}）" if failure else ""
        raise AssertionError(f"{label}回應 HTTP {response.status}{detail}")
    return body


def refresh_query(page: Page, endpoint: str, label: str) -> object:
    refresh = icon_button(page, "RestartAltOutlinedIcon")

    def matches(response: Response) -> bool:
        return response.request.method == "POST" and urlsplit(response.url).path == endpoint

    with page.expect_response(matches, timeout=20_000) as query:
        refresh.click()
    body = checked_response(query.value, f"{label}查詢", require_json=endpoint in ("/api/search", "/api/report/exec"))
    expect(refresh).to_be_enabled(timeout=20_000)
    return body


def refresh_report(page: Page, result: Locator) -> object:
    select_report_page_size(page)
    body = refresh_query(page, "/api/search", "報表")
    expect(result).to_be_visible(timeout=20_000)
    return body


def select_thirty_minutes(page: Page) -> None:
    area = content(page)
    button(area, RELATIVE_TIME).click()
    button(page, "過去30分鐘").click()
    expect(button(area, THIRTY_MINUTE_PERIOD)).to_be_visible()


def check_report_preset(page: Page) -> None:
    time_column = open_sql_report(page)
    button(content(page), RELATIVE_TIME).click()
    button(page, "過去7天").click()
    expect(button(content(page), "過去 7天")).to_be_visible()
    refresh_report(page, time_column)


def check_report_range(page: Page) -> None:
    time_column = open_sql_report(page)
    select_report_range(page, timedelta(days=1))
    refresh_report(page, time_column)


def parse_report_range(start: str, end: str) -> tuple[datetime, datetime] | None:
    if not start and not end:
        return None
    if not start or not end:
        raise ValueError("請同時填寫報表的開始時間與結束時間。")
    try:
        start_time, end_time = (
            datetime.strptime(value.replace("T", " "), "%Y-%m-%d %H:%M") for value in (start, end)
        )
    except ValueError as error:
        raise ValueError("報表時間格式須為 YYYY-MM-DD HH:MM，精確到分鐘。") from error
    if start_time >= end_time:
        raise ValueError("報表結束時間必須晚於開始時間。")
    return start_time, end_time


def select_report_range(
    page: Page, duration: timedelta, *, end: str | None = None, absolute_end: bool = False,
) -> tuple[str, str]:
    time_button = re.compile(rf"(?:{RELATIVE_TIME.pattern})|^\d{{4}}\/\d{{2}}\/\d{{2}} .* - .*")
    button(content(page), time_button).click()
    page.get_by_role("tab", name="指定時間段", exact=True).click()
    button(page, "絕對時間").click()
    field = page.get_by_role("textbox", name="YYYY/MM/DD hh:mm", exact=True)
    current_end = field.input_value()
    end = end or current_end
    try:
        end_time = datetime.strptime(end, DATE_FORMAT)
    except ValueError as error:
        raise AssertionError(f"日期欄位格式不符，預期 YYYY/MM/DD hh:mm，實際為 {end!r}") from error
    start = (end_time - duration).strftime(DATE_FORMAT)
    field.fill(start)
    field.press("Tab")
    expect(button(page, start)).to_be_visible()
    if absolute_end:
        end_control = page.locator('button[value="to"]:visible')
        expect(end_control).to_be_visible()
        if end_control.inner_text().strip() != end:
            end_control.click()
            absolute = button(page, "絕對時間")
            expect(field.or_(absolute).first).to_be_visible()
            if absolute.is_visible():
                absolute.click()
            field.fill(end)
            field.press("Tab")
        expect(end_control).to_have_text(end)
    button(page, "套用").click()
    expect(button(content(page), f"{start} - {end}")).to_be_visible()
    return start, end


def report_field_list(area: Locator, heading: str) -> Locator:
    return area.get_by_text(heading, exact=True).locator("xpath=following-sibling::*[1]")


def select_report_field_group(area: Locator, group: str) -> None:
    for category in REPORT_FIELD_GROUPS:
        toggle = button(area, category)
        target = "true" if category == group else "false"
        if toggle.get_attribute("aria-pressed") != target:
            toggle.click()
            expect(toggle).to_have_attribute("aria-pressed", target)


def add_report_field(page: Page, available: Locator, selected: Locator, field: str) -> None:
    row = available.get_by_text(field, exact=True).locator("xpath=..")
    row.hover()
    row.get_by_role("button").filter(has=page.get_by_test_id("AddIcon")).click()
    expect(selected.get_by_text(field, exact=True)).to_be_visible()


def select_random_report_fields(page: Page) -> dict[str, str]:
    area = content(page)
    available = report_field_list(area, "可選欄位")
    selected = report_field_list(area, "選擇欄位")
    labels = available.locator("span.MuiTypography-root")
    fields = {}
    for group in REPORT_FIELD_GROUPS:
        select_report_field_group(area, group)
        candidates = [label.strip() for label in labels.all_text_contents() if label.strip()]
        if not candidates:
            raise AssertionError(f"「{group}」分類沒有可選欄位")
        field = choice(candidates)
        add_report_field(page, available, selected, field)
        fields[group] = field
    return fields


def verify_saved_report(page: Page, title: str, fields: dict[str, str]) -> None:
    expect_route(page, "/report-list")
    area = content(page)
    area.get_by_role("searchbox", name="搜尋", exact=True).fill(title)
    open_detail(page, area.get_by_role("link", name=title, exact=True), title)
    select_report_page_size(page)
    expect(button(area, THIRTY_MINUTE_PERIOD)).to_be_visible()
    selected = report_field_list(area, "選擇欄位")
    if not selected.is_visible():
        icon_button(page, "MenuOpenOutlinedIcon").click()
    for field in fields.values():
        expect(selected.get_by_text(field, exact=True)).to_be_visible()


def check_report_creation(page: Page) -> dict[str, object]:
    open_report_list(page)
    area = content(page)
    button(area, "新增").click()
    expect_route(page, "/search")
    expect(area.get_by_text("報表 —未命名", exact=True)).to_be_visible()
    fields = select_random_report_fields(page)

    select_report_page_size(page)
    select_thirty_minutes(page)
    refresh_report(page, report_grid(page))

    title = f"自動化測試報表-{datetime.now():%Y%m%d-%H%M%S-%f}"
    icon_button(page, "EditSharpIcon").click()
    dialog = page.get_by_role("dialog", name="編輯報表", exact=True)
    dialog.locator('input[type="text"]').fill(title)
    button(dialog, "儲存").click()
    expect(dialog).to_be_hidden()
    expect(area.get_by_text(title, exact=True)).to_be_visible()
    print(f"    儲存報表 {title}", flush=True)
    save_change(page, button(area, "儲存"), "/api/qrys", ("POST",))

    try:
        verify_saved_report(page, title, fields)
    except (Error, AssertionError) as error:
        raise AssertionError(f"報表「{title}」已收到儲存成功回應，重新開啟時驗證失敗。\n{error}") from error
    return {"report_name": title, "fields": fields, "time_range": THIRTY_MINUTE_PERIOD}


def check_chart(page: Page) -> None:
    title = "資料庫SQL執行次數趨勢圖 (預設)"
    open_menu(page, "統計圖表")
    area = content(page)
    grid = area.get_by_role("grid")
    expect(grid.get_by_role("columnheader", name="名稱", exact=True)).to_be_visible()
    area.get_by_role("searchbox", name="搜尋").fill("SQL執行次數趨勢圖")
    expect(grid.get_by_role("link")).to_have_count(1)
    open_detail(page, grid.get_by_role("link", name=title, exact=True), title)
    chart = area.locator('canvas[data-zr-dom-id]').or_(area.locator("svg").filter(has_text="次數"))
    no_data = area.get_by_text("此時間區段內沒有資料", exact=True)
    expect(chart.or_(no_data).first).to_be_visible(timeout=20_000)


def chart_axis(area: Locator, name: str) -> Locator:
    return area.get_by_text(name, exact=True).locator("xpath=../../..")


def chart_field_list(page: Page) -> Locator:
    area = content(page)
    people = button(area.get_by_role("group"), "人")
    if people.get_attribute("aria-pressed") != "true":
        people.click()
    expect(people).to_have_attribute("aria-pressed", "true")

    fields = area.get_by_role("region", name="scrollable content", exact=True).filter(
        has=button(page, "欄位與資料集")
    )
    for section in ("欄位與資料集", "人"):
        toggle = button(fields, section)
        expect(toggle).to_be_visible()
        if toggle.get_by_test_id("KeyboardArrowDownIcon").is_visible():
            toggle.click()
    return fields


def drag_chart_field(page: Page, fields: Locator, field: str, axis: str) -> None:
    target = chart_axis(content(page), axis)
    source = fields.locator('[draggable="true"]').filter(has=page.get_by_text(field, exact=True))
    drop_area = target.get_by_text("拖入", exact=True)
    source.hover()
    page.mouse.down()
    try:
        drop_area.hover()
        drop_area.hover()
    finally:
        page.mouse.up()
    expect(target.get_by_text(field, exact=True)).to_be_visible()


def verify_saved_chart(page: Page, title: str) -> str:
    open_menu(page, "統計圖表")
    expect_route(page, "/chart")
    area = content(page)
    area.get_by_role("searchbox", name="搜尋", exact=True).fill(title)
    open_detail(page, area.get_by_role("link", name=title, exact=True), title)
    reopened_period = button(area, RELATIVE_TIME).inner_text()
    button(area, "編輯").click()
    expect(area.get_by_text(title, exact=True)).to_be_visible()
    expect(button(area, "直條圖")).to_be_visible()
    expect(chart_axis(area, "X 軸").get_by_text(CHART_X_FIELD, exact=True)).to_be_visible()
    expect(chart_axis(area, "Y 軸").get_by_text(CHART_Y_FIELD, exact=True)).to_be_visible()
    return reopened_period


def prepare_database_user_chart(page: Page) -> Locator:
    open_menu(page, "統計圖表")
    area = content(page)
    button(area, "新增").click()
    expect_route(page, "/chart/editor")
    expect(area.get_by_text("未命名", exact=True)).to_be_visible()
    expect(button(area, "直條圖")).to_be_visible()
    fields = chart_field_list(page)
    drag_chart_field(page, fields, CHART_X_FIELD, "X 軸")
    drag_chart_field(page, fields, CHART_Y_FIELD, "Y 軸")

    select_thirty_minutes(page)
    return area


def chart_count(value: object) -> int:
    if type(value) is int or type(value) is float and value.is_integer():
        count = int(value)
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", value.strip()):
        count = int(value.replace(",", ""))
    else:
        raise AssertionError(f"圖表次數應為整數，實際為 {value!r}")
    assert count >= 0, f"圖表次數不可為負數，實際為 {count}"
    return count


def chart_count_groups(body: object) -> tuple[str, str, dict[str, int]]:
    result = body.get("result") if isinstance(body, dict) else None
    assert isinstance(result, dict), "圖表查詢回應缺少 result"
    chart = result.get("chart")
    table = result.get("table")
    if table is None and isinstance(chart, dict) and chart.get("category") == [] and chart.get("series") == []:
        raise CaseSkipped("測資不足，過去 30 分鐘沒有可核對的資料庫使用者次數")
    assert isinstance(table, dict) and isinstance(table.get("rows"), list), "圖表查詢回應缺少資料表格列"
    rows = table["rows"]
    if not rows and not (isinstance(chart, dict) and chart.get("category")):
        raise CaseSkipped("測資不足，過去 30 分鐘沒有可核對的資料庫使用者次數")

    assert isinstance(chart, dict), "圖表查詢回應缺少繪圖資料"
    categories, series = chart.get("category"), chart.get("series")
    assert isinstance(categories, list) and categories, "圖表回應缺少 X 軸分組"
    assert isinstance(series, list) and len(series) == 1 and isinstance(series[0], dict), "直條圖應只有一組次數數列"
    counts = series[0].get("data")
    assert isinstance(counts, list) and len(counts) == len(categories), "圖表分組數與數列長度不符"
    grouped = {str(name): chart_count(count) for name, count in zip(categories, counts, strict=True)}
    assert len(grouped) == len(categories), "圖表回應包含重複分組"

    columns = table.get("columns")
    assert isinstance(columns, list) and len(columns) == 2, "圖表資料表格應包含資料庫使用者與次數兩欄"
    assert all(isinstance(column, dict) and isinstance(column.get("field"), str) for column in columns), (
        "圖表資料表格缺少欄位識別碼"
    )
    fields = [column["field"] for column in columns]
    if fields[1] in ("db_user", CHART_X_FIELD):
        fields.reverse()
    category_field, count_field = fields
    assert category_field != count_field, "圖表資料表格的兩個欄位不可相同"
    assert all(isinstance(row, dict) and category_field in row and count_field in row for row in rows), (
        "圖表資料表格列缺少資料庫使用者或次數"
    )
    table_groups = {str(row[category_field]): chart_count(row[count_field]) for row in rows}
    assert len(table_groups) == len(rows) and table_groups == grouped, "圖表數列與 API 資料表格的分組筆數不符"
    if not sum(grouped.values()):
        raise CaseSkipped("測資不足，過去 30 分鐘的圖表次數合計為零")
    return category_field, count_field, grouped


def check_database_user_chart_counts(page: Page) -> dict[str, object]:
    from dam_spec import scroll_grid

    area = prepare_database_user_chart(page)
    body = refresh_query(page, "/api/report/exec", "圖表")
    category_field, count_field, expected = chart_count_groups(body)
    expect(area.locator("svg").filter(has_text=CHART_X_FIELD)).to_be_visible(timeout=20_000)
    icon_button(page, "MoreHorizIcon").click()
    button(page, "檢視圖表資料").click()
    dialog = page.get_by_role("dialog").filter(has=page.get_by_role("grid"))
    grid = dialog.get_by_role("grid")
    expect(grid).to_be_visible(timeout=20_000)
    try:
        rows = grid.locator("[role=row][data-rowindex]")
        expect(rows.first).to_be_visible(timeout=20_000)
        scroller = grid.locator(".MuiDataGrid-virtualScroller")
        displayed = {}
        while True:
            batch = rows.evaluate_all("""(rows, [categoryField, countField]) => rows.map(row => {
                const cells = [...row.querySelectorAll('[data-field]')];
                const value = field => cells.find(cell => cell.dataset.field === field)?.textContent.trim();
                return [row.dataset.rowindex, value(categoryField), value(countField)];
            })""", [category_field, count_field])
            for index, category, count in batch:
                assert category is not None and count is not None, "畫面資料表格缺少使用者或次數欄位"
                displayed[index] = (category, chart_count(count))
            if not scroll_grid(scroller, "top"):
                break
        assert len(displayed) == len(expected) and dict(displayed.values()) == expected, (
            f"畫面圖表資料表格與 API 分組筆數不符。"
            f"預期 {len(expected)} 組、合計 {sum(expected.values())} 筆，"
            f"畫面 {len(displayed)} 組、合計 {sum(count for _, count in displayed.values())} 筆"
        )
        capture_operation_screenshot("圖表資料筆數", has_toast=False)
    finally:
        button(dialog, "關閉").click()
        expect(dialog).to_be_hidden()
    return {"time_range": THIRTY_MINUTE_PERIOD, "verified_groups": len(expected), "verified_count": sum(expected.values())}


def check_chart_creation(page: Page) -> dict[str, object]:
    area = prepare_database_user_chart(page)
    refresh_query(page, "/api/report/exec", "圖表")
    preview = area.locator("svg").filter(has_text=CHART_X_FIELD)
    no_data = area.get_by_text("此時間區段內沒有資料", exact=True)
    expect(preview.or_(no_data).first).to_be_visible(timeout=20_000)

    title = f"自動化測試圖表-{datetime.now():%Y%m%d-%H%M%S-%f}"
    icon_button(page, "EditIcon").click()
    dialog = page.get_by_role("dialog").filter(has=page.get_by_text("編輯圖表", exact=True))
    dialog.locator('input[name="title"]').fill(title)
    button(dialog, "儲存").click()
    expect(dialog).to_be_hidden()
    expect(area.get_by_text(title, exact=True)).to_be_visible()
    print(f"    儲存圖表 {title}", flush=True)
    save_change(page, button(area, "儲存"), "/api/qrys", ("POST",))

    try:
        reopened_period = verify_saved_chart(page, title)
    except (Error, AssertionError) as error:
        raise AssertionError(f"圖表「{title}」已收到儲存成功回應，重新開啟時驗證失敗。\n{error}") from error
    return {
        "chart_name": title,
        "chart_type": "直條圖",
        "x_axis": CHART_X_FIELD,
        "y_axis": CHART_Y_FIELD,
        "time_range": THIRTY_MINUTE_PERIOD,
        "reopened_time_range": reopened_period,
    }


CLASSIFICATION_FIELD = "資料庫使用者"
DATASET_CUSTOM_VALUE = "test"
DATASET_FIELD_SELECTOR = "#mui-component-select-field"


def open_new_classification(page: Page, label: str, route: str) -> Locator:
    open_menu(page, "資料分類", label)
    area = content(page)
    button(area, "新增").click()
    expect_route(page, route)
    return area


def search_classification(page: Page, title: str, list_route: str) -> Locator:
    expect_route(page, list_route)
    area = content(page)
    search = area.get_by_role("searchbox", name="搜尋", exact=True)
    search.fill(title)
    expect(search).to_have_value(title)
    grid = area.get_by_role("grid")
    match = grid.get_by_role("link", name=title, exact=True)
    expect(match).to_be_visible()
    expect(grid.get_by_role("link")).to_have_count(1)
    return match


def save_and_reopen_classification(page: Page, title: str, endpoint: str, list_route: str) -> None:
    area = content(page)
    print(f"    儲存 {title}", flush=True)
    save_change(page, button(area, "儲存"), endpoint, ("POST",))

    try:
        link = search_classification(page, title, list_route)
        href = link.get_attribute("href")
        if not href:
            raise AssertionError(f"找不到「{title}」的編輯連結")
        link.click()
        expect_route(page, urlsplit(href).path)
    except (Error, AssertionError) as error:
        raise AssertionError(f"「{title}」已收到儲存成功回應，重新開啟時驗證失敗。\n{error}") from error


def show_classification_result(page: Page, title: str, list_route: str) -> None:
    page.go_back(wait_until="domcontentloaded")
    search_classification(page, title, list_route)


def choose_dataset_field(page: Page, area: Locator, name: str) -> None:
    field = area.locator(DATASET_FIELD_SELECTOR)
    expect(field).to_be_visible()
    if field.inner_text().strip() != name:
        field.click()
        option = page.get_by_role("option", name=name, exact=True)
        options = page.get_by_role("listbox").filter(has=option)
        options.get_by_role("option", name=name, exact=True).click()
        expect(options).to_be_hidden()
    confirmation = page.get_by_role("dialog", name="切換欄位", exact=True)
    confirm = button(confirmation, "確認")
    selected = field.filter(has_text=re.compile(rf"^{re.escape(name)}$"))
    expect(confirm.or_(selected).first).to_be_visible()
    if confirm.is_visible():
        confirm.click()
        expect(confirmation).to_be_hidden()
    expect(field).to_have_text(name)


def select_available_dataset_value(page: Page, area: Locator, value: str, *, field_name: str) -> None:
    expect(area.get_by_text(re.compile(r"^可選資料\s*\(\d+\)$"))).to_be_visible()
    option = button(area, value)
    if not option.first.is_visible():
        search = area.get_by_role("textbox", name="搜尋", exact=True).or_(
            area.get_by_role("searchbox", name="搜尋", exact=True),
        )
        if search.is_visible() and search.is_enabled():
            search.fill(value)
        try:
            expect(option.first).to_be_visible(timeout=10_000)
        except AssertionError as error:
            raise CaseSkipped(f"「{field_name}」的可選資料沒有符合基準值「{value}」的項目") from error
    expect(option).to_have_count(1)
    option.click()

    selected = area.get_by_text(re.compile(r"^已選資料\s*\(1\)$"))
    move_icon = page.get_by_test_id(re.compile(r"^(?:KeyboardDoubleArrowRight|KeyboardArrowRight|ChevronRight)Icon$"))
    move = area.get_by_role("button", name=re.compile(r"^(?:加入已選資料|移至已選資料|移到右側|Move selected right|>>|≫)$", re.I)).or_(
        area.get_by_role("button").filter(has=move_icon),
    ).and_(area.locator('button:enabled:not([aria-disabled="true"])'))
    expect(selected.or_(move).first).to_be_visible()
    if not selected.is_visible():
        move.click()
    expect(selected).to_be_visible()
    expect(area.get_by_text(value, exact=True).last).to_be_visible()


def add_dataset_value(page: Page, area: Locator, value: str, *, field_name: str, group: str = "") -> None:
    expect(area.locator(DATASET_FIELD_SELECTOR), "新增資料前應先選定資料集欄位").to_have_text(field_name)
    expect(area.get_by_text(re.compile(r"^已選資料\s*\(\d+\)$"))).to_be_visible()
    if group == "時" or field_name == "SQL 執行狀態":
        select_available_dataset_value(page, area, value, field_name=field_name)
        return

    add = button(area, "新增自訂資料")
    expect(add, f"欄位「{field_name}」選定後應提供可點選的新增自訂資料按鈕").to_be_enabled(timeout=10_000)
    add.click()

    popovers = page.locator(".MuiPopover-root:visible")
    popup_input = popovers.get_by_role("textbox").or_(popovers.get_by_role("spinbutton"))
    text_input = re.compile(r"^輸入\s*(?:字串|數字|整數|值|IP(?:\s*位址)?)$", re.I)
    named_input = page.get_by_role("textbox", name=text_input).or_(page.get_by_role("spinbutton", name=re.compile(r"輸入")))
    custom = popup_input.or_(named_input)
    expect(custom, f"欄位「{field_name}」應開啟可輸入自訂資料的欄位").to_be_editable()
    custom.fill(value)
    custom.press("Enter")
    if custom.is_visible() or popovers.count():
        page.keyboard.press("Escape")
    expect(custom).to_be_hidden()
    expect(popovers).to_have_count(0)
    expect(area.get_by_text(value, exact=True).last).to_be_visible()


def check_dataset_creation(page: Page) -> dict[str, object]:
    area = open_new_classification(page, "資料集", "/value-set/create")
    choose_dataset_field(page, area, CLASSIFICATION_FIELD)
    add_dataset_value(page, area, DATASET_CUSTOM_VALUE, field_name=CLASSIFICATION_FIELD)
    field = area.locator(DATASET_FIELD_SELECTOR)

    title = f"自動化測試資料集-{datetime.now():%Y%m%d-%H%M%S-%f}"
    name = area.get_by_role("textbox", name="資料集名稱", exact=True)
    name.fill(title)
    save_and_reopen_classification(page, title, "/api/valueSet", "/value-set/list")
    expect(name).to_have_value(title)
    expect(field).to_have_text(CLASSIFICATION_FIELD)
    expect(area.get_by_text(DATASET_CUSTOM_VALUE, exact=True)).to_be_visible()
    show_classification_result(page, title, "/value-set/list")
    return {"dataset_name": title, "field": CLASSIFICATION_FIELD, "custom_value": DATASET_CUSTOM_VALUE}


def check_filter_set_creation(page: Page) -> dict[str, object]:
    area = open_new_classification(page, "條件集", "/filter-set/create")
    source = area.locator('[draggable="true"]').filter(
        has=page.get_by_text(CLASSIFICATION_FIELD, exact=True)
    )
    group = button(area, "AND")
    source.drag_to(group)
    condition = group.locator("xpath=..")
    operator = condition.get_by_role("combobox")
    expect(condition.get_by_text(CLASSIFICATION_FIELD, exact=True)).to_be_visible()
    expect(operator).to_have_text("IS")
    operator.click()
    page.get_by_role("option", name="EXIST", exact=True).click()
    expect(operator).to_have_text("EXIST")

    title = f"自動化測試條件集-{datetime.now():%Y%m%d-%H%M%S-%f}"
    name = area.get_by_role("textbox", name="請輸入", exact=True)
    name.fill(title)
    save_and_reopen_classification(page, title, "/api/filterSet", "/filter-set/list")
    expect(name).to_have_value(title)
    expect(condition.get_by_text(CLASSIFICATION_FIELD, exact=True)).to_be_visible()
    expect(operator).to_have_text("EXIST")
    show_classification_result(page, title, "/filter-set/list")
    return {"filter_set_name": title, "field": CLASSIFICATION_FIELD, "operator": "EXIST"}


def open_crud_list(page: Page, route: str) -> Locator:
    page.goto(urljoin(page.url, route), wait_until="domcontentloaded")
    expect_route(page, route)
    grid = content(page).get_by_role("grid")
    expect(grid).to_be_visible()
    return grid


def crud_row(page: Page, grid: Locator, title: str) -> Locator:
    search = content(page).get_by_role("searchbox", name="搜尋", exact=True)
    search.fill(title)
    return grid.get_by_role("row").filter(
        has=page.get_by_role("cell", name=title, exact=True)
    )


def capture_operation_screenshot(operation: str, *, has_toast: bool, page: Page | None = None) -> None:
    record_screenshot = operation_screenshot_recorder.get()
    if record_screenshot:
        record_screenshot(operation, has_toast, page)


def save_change(
    page: Page, trigger: Locator, endpoint: str, methods: tuple[str, ...], *,
    capture_toast: bool = True, capture_update: bool = False,
) -> None:
    def matches(response: Response) -> bool:
        path = urlsplit(response.url).path
        method = response.request.method
        return method in methods and (
            path == endpoint or (method in ("PUT", "PATCH") and path.startswith(f"{endpoint}/"))
        )

    with page.expect_response(matches, timeout=20_000) as saved:
        trigger.click()
    response = saved.value
    method = response.request.method
    if not response.ok:
        raise SaveChangeFailed(method, endpoint, response.status)

    operation = {"POST": "create", "DELETE": "delete"}.get(method)
    if capture_update and method in ("PUT", "PATCH"):
        operation = "update"
    if operation and capture_toast:
        capture_operation_screenshot(operation, has_toast=True, page=page)


def rename_report(page: Page, row: Locator, title: str) -> None:
    row.get_by_role("link").click()
    icon_button(page, "EditSharpIcon").click()
    dialog = page.get_by_role("dialog", name="編輯報表", exact=True)
    dialog.locator('input[type="text"]').fill(title)
    button(dialog, "儲存").click()
    expect(dialog).to_be_hidden()
    save_change(page, button(content(page), "儲存"), "/api/qrys", ("PUT", "PATCH"))


def rename_chart(page: Page, row: Locator, title: str) -> None:
    row.get_by_role("link").click()
    button(content(page), "編輯").click()
    icon_button(page, "EditIcon").click()
    dialog = page.get_by_role("dialog").filter(has=page.get_by_text("編輯圖表", exact=True))
    dialog.locator('input[name="title"]').fill(title)
    button(dialog, "儲存").click()
    expect(dialog).to_be_hidden()
    save_change(page, button(content(page), "更新"), "/api/qrys", ("PUT", "PATCH"))


def rename_classification(
    page: Page, row: Locator, title: str, *, field_name: str, endpoint: str,
) -> None:
    row.get_by_role("link").click()
    area = content(page)
    name = area.get_by_role("textbox", name=field_name, exact=True)
    expect(name).not_to_have_value("")
    name.fill(title)
    save_change(page, button(area, "儲存"), endpoint, ("PUT", "PATCH"))
    if endpoint == "/api/valueSet":
        expect_route(page, "/value-set/list")


def create_regulation(page: Page) -> dict[str, object]:
    open_menu(page, "法規")
    area = content(page)
    button(area, "新增").click()
    dialog = page.get_by_role("dialog", name="新增法規", exact=True)
    title = f"自動化測試法規-{datetime.now():%Y%m%d-%H%M%S-%f}"
    dialog.get_by_role("textbox").fill(title)
    save_change(page, button(dialog, "送出"), "/api/regulations", ("POST",), capture_toast=False)
    expect(dialog).to_be_hidden()
    expect(crud_row(page, area.get_by_role("grid"), title)).to_be_visible()
    capture_operation_screenshot("create", has_toast=False)
    return {"regulation_name": title}


def set_dashboard_name(page: Page, title: str) -> None:
    icon_button(page, "EditSharpIcon").click()
    dialog = page.get_by_role("dialog", name="編輯儀表板", exact=True)
    dialog.locator('input[type="text"]').fill(title)
    button(dialog, "確認").click()
    expect(dialog).to_be_hidden()


def create_dashboard(page: Page) -> dict[str, object]:
    open_menu(page, "儀表板")
    area = content(page)
    button(area, "新增").click()
    expect_route(page, "/dashboard/editor")
    title = f"自動化測試儀表板-{datetime.now():%Y%m%d-%H%M%S-%f}"
    set_dashboard_name(page, title)
    save_change(page, button(area, "儲存"), "/api/qrys", ("POST",))
    return {"dashboard_name": title}


def rename_dashboard(page: Page, row: Locator, title: str) -> None:
    row.get_by_role("link").click()
    area = content(page)
    button(area, "編輯").click()
    set_dashboard_name(page, title)
    save_change(page, button(area, re.compile(r"^(儲存|更新)$")), "/api/qrys", ("PUT", "PATCH"))


def rename_regulation(page: Page, row: Locator, title: str) -> None:
    row.hover()
    row.get_by_role("button").filter(has=page.get_by_test_id("EditSharpIcon")).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("textbox").fill(title)
    save_change(page, button(dialog, "送出"), "/api/regulations", ("PUT", "PATCH"))
    expect(dialog).to_be_hidden()


def delete_crud_row(page: Page, grid: Locator, row: Locator, endpoint: str, record_id: str) -> None:
    row.get_by_role("checkbox", name="Select row", exact=True).check()
    expect(grid.get_by_role("row", selected=True)).to_have_count(1)
    expect(row).to_have_attribute("aria-selected", "true")
    button(content(page), "刪除").click()
    dialog = page.get_by_role("dialog", name="刪除確認", exact=True)
    expect(dialog).to_contain_text(re.compile(r"所選的\s*1\s*個項目"))
    save_change(
        page, button(dialog, "確認刪除"), f"{endpoint}/{record_id}", ("DELETE",),
        capture_toast=endpoint != "/api/regulations",
    )
    expect(dialog).to_be_hidden()


def check_crud_lifecycle(
    page: Page,
    *,
    create: Callable[[Page], dict[str, object]],
    name_key: str,
    route: str,
    endpoint: str,
    rename: Callable[[Page, Locator, str], None],
) -> dict[str, object]:
    record = create(page)
    title = str(record[name_key])
    grid = open_crud_list(page, route)
    row = crud_row(page, grid, title)
    record_id = row.get_attribute("data-id")
    if not record_id:
        raise AssertionError(f"找不到本次新增的資料識別碼「{title}」")

    updated_title = f"{title}-已編輯"
    print(f"    編輯 {title}", flush=True)
    try:
        rename(page, row, updated_title)
        remove_crud_record(page, route, endpoint, updated_title, record_id)
    except (Error, AssertionError) as error:
        raise AssertionError(f"臨時測試資料識別碼 {record_id}，名稱「{title}」。\n{error}") from error
    return {"created_name": title, "edited_name": updated_title, "record_id": record_id, "deleted": True}


def remove_crud_record(page: Page, route: str, endpoint: str, title: str, record_id: str) -> None:
    # 儲存回應可能早於清單更新。第一次查無同一筆時，只重新讀取清單。
    for attempt, timeout in enumerate((5_000, 15_000)):
        if attempt == 0 and urlsplit(page.url).path == route:
            grid = content(page).get_by_role("grid")
            expect(grid).to_be_visible()
        else:
            grid = open_crud_list(page, route)
        updated = crud_row(page, grid, title).and_(grid.locator(f"[data-id={json.dumps(record_id)}]"))
        try:
            expect(updated, f"清單應顯示改名後的同一筆資料「{title}」").to_be_visible(timeout=timeout)
        except AssertionError:
            if attempt == 1:
                raise
        else:
            break
    print(f"    刪除 {title}", flush=True)
    delete_crud_row(page, grid, updated, endpoint, record_id)
    grid = open_crud_list(page, route)
    removed = crud_row(page, grid, title)
    expect(grid.get_by_text(re.compile(r"^(?:No rows|No results found)\.?$"))).to_be_visible()
    expect(removed).to_have_count(0)
    if endpoint == "/api/regulations":
        capture_operation_screenshot("delete", has_toast=False)


def check_schedule_draft(page: Page) -> None:
    open_menu(page, "排程與告警", "排程")
    button(content(page), "新增").click()
    dialog = page.get_by_role("dialog", name="新增排程", exact=True)
    periodic = dialog.get_by_role("radio", name="週期性", exact=True)
    once = dialog.get_by_role("radio", name="一次性", exact=True)
    expect(periodic).to_be_checked()
    once.check()
    expect(once).to_be_checked()
    button(dialog, "取消").click()
    expect(dialog).to_be_hidden()
    expect_route(page, "/schedule/list")


def select_application_systems(page: Page, area: Locator) -> list[str]:
    field = area.get_by_placeholder("選擇應用系統", exact=True)
    expect(field).to_be_visible()
    field_id = field.get_attribute("id")
    control = area.locator(f"[id={json.dumps(field_id)}]") if field_id else field
    picker = control.locator("xpath=ancestor::*[contains(@class, 'MuiAutocomplete-root')][1]")
    menu = page.get_by_role("listbox")
    empty = page.locator(".MuiAutocomplete-noOptions:visible")

    def open_options() -> None:
        if not menu.is_visible():
            control.click()
        expect(menu.or_(empty).first).to_be_visible()

    def selection(name: str) -> Locator:
        chip = picker.get_by_text(name, exact=True).and_(picker.locator(".MuiChip-root, .MuiChip-label"))
        return (
            menu.get_by_role("option", name=name, exact=True, selected=True)
            .or_(chip)
            .or_(control.and_(area.locator(f"input[value={json.dumps(name, ensure_ascii=False)}]")))
        ).filter(visible=True)

    try:
        open_options()
        labels = menu.get_by_role("option", disabled=False).all_text_contents()
        systems = [name for label in labels if (name := label.strip()) and name not in ("全選", "全部", "全部選取")]
        requested = application_system_for_run.get()
        if requested and requested not in systems and not selection(requested).first.is_visible():
            raise CaseSkipped(f"找不到可選的指定應用系統「{requested}」")
        targets = [requested] if requested else systems
        if not targets:
            raise CaseSkipped("測資不足，新增表單沒有可選擇的應用系統")
        for system in targets:
            selected = selection(system)
            if not selected.first.is_visible():
                open_options()
                if not selected.first.is_visible():
                    menu.get_by_role("option", name=system, exact=True, disabled=False).click()
                if not selected.first.is_visible():
                    open_options()
            expect(selected.first, f"「{system}」應已選為應用系統").to_be_visible()
        if requested:
            open_options()
            for system in systems:
                if system != requested and selection(system).first.is_visible():
                    menu.get_by_role("option", name=system, exact=True, selected=True).click()
                    open_options()
                    expect(selection(system)).to_have_count(0)
            expect(selection(requested).first).to_be_visible()
        return targets
    finally:
        if menu.is_visible() or empty.is_visible():
            page.keyboard.press("Escape")


def select_test_recipient(page: Page, area: Locator, account: str) -> None:
    button(area, "選擇接收者").click()
    dialog = page.get_by_role("dialog", name="選擇接收者", exact=True)
    expect(dialog).to_be_visible()
    entries = dialog.get_by_role("row").or_(dialog.get_by_role("listitem")).or_(dialog.locator("label"))
    checkboxes = dialog.get_by_role("checkbox", name=account, exact=True).or_(
        entries.filter(has=page.get_by_text(account, exact=True)).get_by_role("checkbox"),
    )
    chip = button(dialog, account).and_(dialog.locator(".MuiChip-root"))
    candidates = checkboxes.or_(chip)
    try:
        search = dialog.get_by_placeholder("搜尋", exact=True)
        if not candidates.count() and search.is_visible():
            search.fill(account)
        try:
            expect(candidates).to_have_count(1, timeout=6_000)
        except AssertionError as error:
            capture_operation_screenshot("接收者搜尋結果", has_toast=False)
            if not candidates.count():
                raise CaseSkipped(f"測資不足，接收者清單找不到帳號「{account}」") from error
            raise AssertionError(f"接收者清單有多筆符合帳號「{account}」") from error
        use_chip = chip.is_visible()
        if use_chip:
            capture_operation_screenshot("接收者清單", has_toast=False)
            chip.click()
        else:
            checkboxes.check()
            expect(checkboxes).to_be_checked()
            capture_operation_screenshot("接收者已勾選", has_toast=False)
        button(dialog, re.compile(r"^確[認定]$")).click()
        expect(dialog).to_be_hidden()
        if use_chip:
            confirmed = area.get_by_role("listitem").filter(has=page.get_by_text(account, exact=True))
            expect(confirmed).to_be_visible()
            capture_operation_screenshot("接收者已選取", has_toast=False)
    finally:
        if dialog.is_visible():
            button(dialog, "取消").click()


def check_alert_draft(
    page: Page, *, label: str, route: str, periodic: bool,
) -> dict[str, object] | None:
    open_menu(page, "排程與告警", label)
    area = content(page)
    button(area, "新增").click()
    expect_route(page, route)
    name = area.get_by_role("textbox", name="輸入告警名稱", exact=True)
    title = f"自動化測試{label}草稿"
    name.fill(title)
    expect(name).to_have_value(title)
    level = button(area, "低")
    level.click()
    expect(level).to_have_attribute("aria-pressed", "true")
    delivery = area.get_by_role("tab", name="發送設定", exact=True)
    expect(delivery).to_be_visible()
    if periodic:
        expect(area.get_by_role("table").get_by_role("row")).to_have_count(4)
    else:
        group = button(area, "AND")
        area.locator('[draggable="true"]').filter(
            has=page.get_by_text(CLASSIFICATION_FIELD, exact=True)
        ).drag_to(group)
        expect(group.locator("xpath=..").get_by_role("combobox")).to_have_text("IS")

    account = recipient_account_for_run.get()
    if account or (periodic and application_system_for_run.get()):
        settings = area.get_by_role("tab", name="告警設定", exact=True)
        expect(settings).to_have_attribute("aria-selected", "true")
        if not area.get_by_placeholder("選擇應用系統", exact=True).is_visible():
            raise CaseSkipped(f"「{label}」的告警設定未提供應用系統選項，無法依應用系統選取測試接收者")
        systems = select_application_systems(page, area)
        capture_operation_screenshot("告警設定", has_toast=False)
        if not account:
            return {"applications": systems}
        delivery.click()
        expect(delivery).to_have_attribute("aria-selected", "true")
        data = {"applications": systems, "recipient_account": account}
        try:
            select_test_recipient(page, area, account)
        except CaseSkipped as error:
            raise CaseSkipped(str(error), data) from error
        return data


def check_approval_draft(page: Page) -> None:
    open_menu(page, "簽核流程")
    area = content(page)
    button(area, "新增").click()
    expect_route(page, "/approval/create")
    name = area.get_by_role("textbox", name="輸入簽核流程名稱", exact=True)
    name.fill("自動化測試簽核草稿")
    expect(name).to_have_value("自動化測試簽核草稿")
    expect(area.get_by_role("checkbox", name="啟用知會", exact=True)).not_to_be_checked()
    button(area, "取消").click()
    dialog = page.get_by_role("dialog", name="尚未儲存", exact=True)
    button(dialog, "離開").click()
    expect_route(page, "/approval/list")


def check_event_history_status(page: Page) -> None:
    check_page(page, ("事件管理", "審核歷程"), "/approval-trail", "審核歷程")
    area = content(page)
    status = area.get_by_role("combobox", name="狀態", exact=True)
    for option in ("處理中", "結案"):
        status.click()
        page.get_by_role("option", name=option, exact=True).click()
        expect(status).to_have_text(option)
        expect(area.get_by_role("grid").get_by_role("columnheader", name="狀態", exact=True)).to_be_visible()


def check_dam_spec(page: Page, case: str) -> dict[str, object]:
    from dam_spec import CHECKS

    return CHECKS[case](page)


CATEGORIES: dict[str, tuple[str, tuple[Case, ...]]] = {
    "home": ("首頁與側邊選單", (
        Case("sidebar", "收合與展開側邊選單，再回首頁", check_home_menu),
    )),
    "dashboards": ("儀表板", (
        Case("database-status", "資料庫狀態儀表板", check_database_status_dashboard),
        Case("dashboard-crud", "新增、編輯及刪除臨時儀表板", partial(
            check_crud_lifecycle, create=create_dashboard, name_key="dashboard_name",
            route="/dashboard", endpoint="/api/qrys", rename=rename_dashboard,
        ), "--crud"),
        # Case("system-resources", "系統資源儀表板", partial(
        #     check_dashboard, title="系統資源儀表板 (預設)", chart_title="系統CPU", optional=True,
        # )),
        # Case("node-resources", "節點資源儀表板", partial(
        #     check_dashboard, title="節點資源儀表板 (預設)", chart_title="節點CPU", optional=True,
        # )),
    )),
    "reports": ("報表查詢", (
        Case("sql-preset", "SQL 執行報表套用「過去 7 天」", check_report_preset),
        Case("sql-range", "SQL 執行報表套用指定日期區間", check_report_range),
        navigation_case("return-data", "/return-data", "報表查詢", "回傳值查詢"),
        Case("create-report", "新增報表，依人事時地物選欄位、查詢並儲存", check_report_creation, "--create-report"),
        Case("report-crud", "新增、編輯及刪除臨時報表", partial(
            check_crud_lifecycle, create=check_report_creation, name_key="report_name",
            route="/report-list", endpoint="/api/qrys", rename=rename_report,
        ), "--crud"),
        Case("dam-report-filters", "規格書｜複製報表、套用條件與核對查詢結果", partial(
            check_dam_spec, case="reports",
        ), "--dam-spec"),
    )),
    "charts": ("統計圖表", (
        Case("sql-trend", "搜尋並開啟資料庫 SQL 執行次數趨勢圖", check_chart),
        Case("database-user-counts", "核對資料庫使用者圖表分組與次數", check_database_user_chart_counts),
        Case("create-chart", "新增資料庫使用者次數圖表、重整並儲存", check_chart_creation, "--create-chart"),
        Case("chart-crud", "新增、編輯及刪除臨時圖表", partial(
            check_crud_lifecycle, create=check_chart_creation, name_key="chart_name",
            route="/chart", endpoint="/api/qrys", rename=rename_chart,
        ), "--crud"),
    )),
    "classification": ("資料分類", (
        navigation_case("datasets", "/value-set/list", "資料分類", "資料集"),
        navigation_case("filter-sets", "/filter-set/list", "資料分類", "條件集"),
        Case("create-dataset", "新增資料庫使用者資料集並自訂資料 test", check_dataset_creation, "--create-classification"),
        Case("create-filter-set", "新增資料庫使用者條件集並設為 EXIST", check_filter_set_creation, "--create-classification"),
        Case("dataset-crud", "新增、編輯及刪除臨時資料集", partial(
            check_crud_lifecycle, create=check_dataset_creation, name_key="dataset_name",
            route="/value-set/list", endpoint="/api/valueSet",
            rename=partial(rename_classification, field_name="資料集名稱", endpoint="/api/valueSet"),
        ), "--crud"),
        Case("filter-set-crud", "新增、編輯及刪除臨時條件集", partial(
            check_crud_lifecycle, create=check_filter_set_creation, name_key="filter_set_name",
            route="/filter-set/list", endpoint="/api/filterSet",
            rename=partial(rename_classification, field_name="請輸入", endpoint="/api/filterSet"),
        ), "--crud"),
        Case("dam-dataset-fields", "規格書｜DAM 五類全欄位資料集與欄位切換", partial(
            check_dam_spec, case="datasets",
        ), "--dam-spec"),
    )),
    "regulations": ("法規", (
        navigation_case("regulations", "/regulation/list", "法規", title="法規清單"),
        Case("regulation-crud", "新增、編輯及刪除臨時法規", partial(
            check_crud_lifecycle, create=create_regulation, name_key="regulation_name",
            route="/regulation/list", endpoint="/api/regulations", rename=rename_regulation,
        ), "--crud"),
    )),
    "alerts": ("排程與告警", (
        navigation_case("schedules", "/schedule/list", "排程與告警", "排程"),
        Case("schedule-draft", "切換排程類型並取消新增", check_schedule_draft),
        Case("dam-periodic-schedule", "規格書｜週期性排程設定與發送總覽", partial(
            check_dam_spec, case="periodic-schedule",
        ), "--dam-spec"),
        Case("dam-once-schedule", "規格書｜一次性排程設定與發送總覽", partial(
            check_dam_spec, case="once-schedule",
        ), "--dam-spec"),
        navigation_case("periodic-alerts", "/periodic-alert/list", "排程與告警", "週期告警"),
        Case("periodic-alert-draft", "填寫週期告警草稿並核對執行時間預覽", partial(
            check_alert_draft, label="週期告警", route="/periodic-alert/create", periodic=True,
        )),
        navigation_case("real-time-alerts", "/realtime-alert/list", "排程與告警", "即時告警"),
        Case("real-time-alert-draft", "填寫即時告警草稿並加入觸發條件", partial(
            check_alert_draft, label="即時告警", route="/realtime-alert/create", periodic=False,
        )),
        navigation_case("history", "/historical-record/list", "排程與告警", "歷史紀錄"),
    )),
    "events": ("事件管理", (
        navigation_case("review", "/approval-events", "事件管理", "事件審核"),
        navigation_case("history", "/approval-trail", "事件管理", "審核歷程"),
        Case("history-status-filter", "切換審核歷程的處理中與結案篩選", check_event_history_status),
    )),
    "approval": ("簽核流程", (
        navigation_case("flows", "/approval/list", "簽核流程"),
        Case("approval-draft", "填寫簽核流程草稿、檢查知會設定並取消", check_approval_draft),
    )),
    "system": ("系統管理", (
        navigation_case("audit-log", "/audit-log-list", "系統管理", "稽核日誌", title="稽核日誌清單"),
    )),
}


def run_cases(
    page: Page,
    categories: tuple[str, ...],
    output_dir: Path,
    *,
    create_report: bool = False,
    create_chart: bool = False,
    create_classification: bool = False,
    crud: bool = False,
    dam_spec: bool = False,
    recipient_account: str = "",
    application_system: str = "",
    no_screenshot_categories: tuple[str, ...] = (),
    case_ids: frozenset[str] | None = None,
    report_range: tuple[datetime, datetime] | None = None,
) -> int:
    start_url = page.url
    enabled = {
        "--create-report": create_report,
        "--create-chart": create_chart,
        "--create-classification": create_classification,
        "--crud": crud,
        "--dam-spec": dam_spec,
    }

    def run_attempt(key: str, category: str, case: Case, *, retry: bool = False) -> dict:
        screenshot_enabled = key not in no_screenshot_categories
        filename = f"{case.id}-retry" if retry else case.id
        result = {"category": category, "id": f"{key}/{case.id}", "name": case.name}
        if not screenshot_enabled:
            result["screenshot_enabled"] = False
        case_enabled = case_ids is not None or case.required_option is None or enabled[case.required_option]
        page_errors: list[str] = []
        status_screenshots: dict[str, str] = {}
        result_screenshots: dict[str, str] = {}
        operation_screenshot_errors: dict[str, str] = {}

        def record_page_error(error: Error) -> None:
            page_errors.append(str(error))

        def record_operation(operation: str, has_toast: bool, source: Page | None) -> None:
            kind = "status" if has_toast else "result"
            screenshots = status_screenshots if has_toast else result_screenshots
            sequence = 1
            label = operation
            while label in screenshots or f"{label}-{kind}" in operation_screenshot_errors:
                sequence += 1
                label = f"{operation}-{sequence}"
            screenshot = Path(key) / f"{filename}-{label}-{kind}.png"
            screen = source or page
            try:
                if has_toast:
                    toast = screen.get_by_role("alert").filter(has_text=STATUS_MESSAGES[operation]).last
                    expect(toast).to_be_in_viewport(ratio=0.9, timeout=8_000)
                (output_dir / screenshot).parent.mkdir(parents=True, exist_ok=True)
                screen.screenshot(path=output_dir / screenshot, timeout=5_000)
            except (AssertionError, Error, OSError) as error:
                operation_screenshot_errors[f"{label}-{kind}"] = str(error).strip()
            else:
                screenshots[label] = screenshot.as_posix()

        page.on("pageerror", record_page_error)
        screenshot_token = operation_screenshot_recorder.set(record_operation if screenshot_enabled else None)
        recipient_token = recipient_account_for_run.set(recipient_account)
        system_token = application_system_for_run.set(application_system)
        report_range_token = report_range_for_run.set(report_range)
        try:
            if not case_enabled:
                raise CaseSkipped(f"使用 {case.required_option} 執行此案例")
            page.goto(start_url, wait_until="domcontentloaded")
            expect(button(sidebar(page), "首頁")).to_be_visible()
            data = case.action(page)
        except CaseSkipped as error:
            result.update(status="SKIP", detail=str(error))
            if error.data:
                result["data"] = error.data
        except (AssertionError, Error) as error:
            result.update(status="FAIL", detail=str(error).strip())
            if isinstance(error, CaseFailed):
                result["data"] = error.data
            if page_errors:
                result["page_errors"] = page_errors
        else:
            result["status"] = "PASS"
            if data:
                result["data"] = data
        finally:
            report_range_for_run.reset(report_range_token)
            application_system_for_run.reset(system_token)
            recipient_account_for_run.reset(recipient_token)
            operation_screenshot_recorder.reset(screenshot_token)
            page.remove_listener("pageerror", record_page_error)

        if status_screenshots:
            result["status_screenshots"] = status_screenshots
        if result_screenshots:
            result["result_screenshots"] = result_screenshots
        if operation_screenshot_errors:
            result["operation_screenshot_errors"] = operation_screenshot_errors
            if result["status"] == "PASS":
                result.update(status="FAIL", detail="操作截圖取得失敗，詳見 operation_screenshot_errors。")

        if (
            screenshot_enabled and case_enabled
            and not page.is_closed() and not page.locator(USERNAME_SELECTOR).is_visible()
        ):
            screenshot = Path(key) / f"{filename}.png"
            try:
                (output_dir / screenshot).parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=output_dir / screenshot, full_page=True, timeout=5_000)
            except (Error, OSError) as error:
                result["screenshot_error"] = str(error).splitlines()[0]
            else:
                result["screenshot"] = screenshot.as_posix()

        return result

    results = []
    for key in categories:
        category, cases = CATEGORIES[key]
        print(f"\n【{category}】", flush=True)
        for case in cases:
            if case_ids is not None and f"{key}/{case.id}" not in case_ids:
                continue
            result = run_attempt(key, category, case)
            if result["status"] == "FAIL" and not page.is_closed():
                print(f"  [重試] {case.name}", flush=True)
                first_attempt = result
                result = run_attempt(key, category, case, retry=True)
                result["first_attempt"] = first_attempt
                result["retry_status"] = result["status"]
                if result["status"] == "SKIP":
                    result.update(status="FAIL", detail=f"重試略過。{result['detail']}")
            results.append(result)
            print(f"  [{result['status']}] {case.name}", flush=True)
            if result.get("detail"):
                print(f"    {result['detail'].splitlines()[0]}", flush=True)
            for error in result.get("page_errors", []):
                print(f"    網頁錯誤 {error}", flush=True)

    counts = {status: sum(result["status"] == status for result in results) for status in ("PASS", "FAIL", "SKIP")}
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = output_dir / "summary.json"
    summary.write_text(
        json.dumps({"counts": counts, "results": results}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"\n通過 {counts['PASS']}，失敗 {counts['FAIL']}，略過 {counts['SKIP']}")
    print(f"測試結果 {summary.resolve()}")
    return int(bool(counts["FAIL"]))


def select_login_company(page: Page, company_name: str) -> None:
    control = page.locator('input[name="domain"]').locator("..").get_by_role("combobox")
    try:
        control.click()
        page.get_by_role("listbox").get_by_role("option", name=company_name, exact=True, disabled=False).click()
        expect(control).to_have_text(company_name)
    except (Error, AssertionError) as error:
        raise AssertionError(f"{LOGIN_DOMAIN_ERROR}。請確認 DAM 登入頁的下拉選單有「{company_name}」。") from error


def run(
    playwright: Playwright,
    categories: tuple[str, ...],
    output_dir: Path,
    login_timeout: int,
    *,
    create_report: bool = False,
    create_chart: bool = False,
    create_classification: bool = False,
    crud: bool = False,
    dam_spec: bool = False,
    recipient_account: str = "",
    application_system: str = "",
    no_screenshot_categories: tuple[str, ...] = (),
    case_ids: frozenset[str] | None = None,
    report_range: tuple[datetime, datetime] | None = None,
) -> int:
    from load_env import load_config

    config = load_config()
    channel = os.environ.get("DAM_BROWSER_CHANNEL", "chrome") or None
    browser = playwright.chromium.launch(channel=channel, headless=False)
    try:
        context = browser.new_context(
            ignore_https_errors=True, locale="zh-TW",
            viewport={"width": 1280, "height": 720}, device_scale_factor=1,
        )
        try:
            page = context.new_page()
            page.set_default_timeout(10_000)
            page.goto(config.BASE_URL, timeout=20_000)
            if config.COMPANY_NAME:
                select_login_company(page, config.COMPANY_NAME)
            page.locator(USERNAME_SELECTOR).fill(config.TEST_USERNAME)
            page.locator('input[name="password"]').fill(config.TEST_PWD)
            captcha = page.locator('input[name="captcha"]')
            captcha.focus()
            print(f"請在 Chrome 輸入驗證碼並按「登入」，等待上限 {login_timeout} 秒。", flush=True)
            expect(button(sidebar(page), "首頁")).to_be_visible(timeout=login_timeout * 1_000)
            print("登入成功，開始測試。", flush=True)
            return run_cases(
                page, categories, output_dir,
                create_report=create_report, create_chart=create_chart,
                create_classification=create_classification,
                crud=crud,
                dam_spec=dam_spec,
                recipient_account=recipient_account,
                application_system=application_system,
                no_screenshot_categories=no_screenshot_categories,
                case_ids=case_ids,
                report_range=report_range,
            )
        finally:
            context.close()
    finally:
        browser.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DAM+ 網頁功能點擊測試")
    parser.add_argument("--list", action="store_true", help="列出功能分類與測試案例")
    parser.add_argument("--category", action="append", choices=CATEGORIES, help="指定分類，可重複使用。省略時執行完整測試")
    parser.add_argument("--case", action="append", metavar="分類/案例", help="只執行指定案例，可重複使用。以 --list 查詢案例代號")
    parser.add_argument(
        "--no-screenshot-category", action="append", choices=CATEGORIES, default=[],
        help="指定不截圖的分類，可重複使用",
    )
    parser.add_argument("--create-report", action="store_true", help="指定報表分類時，一併執行新增報表")
    parser.add_argument("--create-chart", action="store_true", help="指定圖表分類時，一併執行新增圖表")
    parser.add_argument("--create-classification", action="store_true", help="指定資料分類時，一併執行新增資料集與條件集")
    parser.add_argument("--crud", action="store_true", help="指定分類時，一併驗證臨時測試資料的新增、編輯與刪除")
    parser.add_argument("--dam-spec", action="store_true", help="執行 DAM 規格書的報表、資料集及排程案例")
    parser.add_argument("--report-start", default="", metavar="YYYY-MM-DDTHH:MM", help="報表規格案例的絕對開始時間")
    parser.add_argument("--report-end", default="", metavar="YYYY-MM-DDTHH:MM", help="報表規格案例的絕對結束時間")
    parser.add_argument(
        "--recipient-account", default=os.environ.get(RECIPIENT_ACCOUNT_ENV, ""),
        help="指定排程與告警發送設定中的測試接收者帳號或 Email",
    )
    parser.add_argument(
        "--application-system", default=os.environ.get(APPLICATION_SYSTEM_ENV, ""),
        help="需要選擇應用系統時，使用此完整名稱",
    )
    parser.add_argument("--output", type=Path, help="指定截圖及測試結果的輸出資料夾")
    parser.add_argument("--login-timeout", type=int, default=180, help="手動登入等待秒數，預設 180")
    args = parser.parse_args(argv)
    if args.login_timeout <= 0:
        parser.error("--login-timeout 必須大於 0")
    try:
        report_range = parse_report_range(args.report_start.strip(), args.report_end.strip())
    except ValueError as error:
        parser.error(str(error))

    full_suite = args.category is None
    categories = tuple(key for key in CATEGORIES if full_suite or key in args.category)
    case_ids = frozenset(args.case) if args.case is not None else None
    if case_ids is not None:
        available = {f"{key}/{case.id}" for key in categories for case in CATEGORIES[key][1]}
        invalid = case_ids - available
        if invalid:
            parser.error(f"案例代號不存在或未包含在所選分類中：{'、'.join(sorted(invalid))}")
        selected_categories = {case_id.split("/", 1)[0] for case_id in case_ids}
        categories = tuple(key for key in categories if key in selected_categories)
    if args.list:
        for key in categories:
            name, cases = CATEGORIES[key]
            print(f"【{name}】 {key}")
            for case in cases:
                case_id = f"{key}/{case.id}"
                if case_ids is not None and case_id not in case_ids:
                    continue
                option = f"（{case.required_option}）" if case.required_option and not full_suite and case_ids is None else ""
                print(f"  {case.name}{option} [{case_id}]")
        return 0

    from load_env import app_directory

    output_dir = args.output or app_directory() / "screenshots" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    try:
        with sync_playwright() as playwright:
            return run(
                playwright, categories, output_dir, args.login_timeout,
                create_report=full_suite or args.create_report,
                create_chart=full_suite or args.create_chart,
                create_classification=full_suite or args.create_classification,
                crud=full_suite or args.crud,
                dam_spec=full_suite or args.dam_spec,
                recipient_account=args.recipient_account.strip(),
                application_system=args.application_system.strip(),
                no_screenshot_categories=tuple(args.no_screenshot_category),
                case_ids=case_ids,
                report_range=report_range,
            )
    except (AssertionError, Error, KeyError, OSError) as error:
        print(f"測試執行中止。{str(error).strip().splitlines()[0]}")
        return 1


if __name__ == "__main__":
    sys.modules.setdefault("main", sys.modules[__name__])
    raise SystemExit(main())
