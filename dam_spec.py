"""Playwright cases for the DAM+ acceptance specification."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from hashlib import sha256
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error, Locator, Page, expect

import main as ui


REPORT_LIST = "/report-list"
DATASET_LIST = "/value-set/list"
FILTER_SET_LIST = "/filter-set/list"
PORT = "資料庫客戶端 PORT"
REPORT_ROW_LIMIT = 1000 #TAG: 報表查詢超過該筆數則會終止測試
EMPTY = re.compile(r"^(?:No rows|No results found)\.?$")
OPERATORS = {
    "IS": re.compile(r"^(?:IS|等於|=)$"),
    "IS NOT": re.compile(r"^(?:IS NOT|IS_NOT|ISNT|不等於|!=|≠)$"),
    "IN SET": re.compile(r"^IN SET$"),
    "NOT IN SET": re.compile(r"^NOT IN SET$"),
}


class Checks:
    def __init__(self):
        self.results: list[dict] = []

    def run(self, name: str, action: Callable[[], dict | None]) -> bool:
        try:
            data = action()
        except ui.CaseSkipped as error:
            entry = {"status": "SKIP", "detail": str(error)}
        except (AssertionError, Error) as error:
            entry = {"status": "FAIL", "detail": str(error).strip()}
        else:
            entry = {"status": "PASS", **(data or {})}
        self.results.append({"name": name, **entry})
        print(f"    [{entry['status']}] {name}", flush=True)
        return entry["status"] == "PASS"

    def finish(self, **data) -> dict:
        data["checks"] = self.results
        failures = [entry for entry in self.results if entry["status"] == "FAIL"]
        if failures:
            reasons = "\n".join(f"{entry['name']}：{entry['detail'].splitlines()[0]}" for entry in failures)
            raise ui.CaseFailed(reasons, data)
        incomplete = [entry for entry in self.results if entry["status"] == "SKIP"]
        if incomplete:
            raise ui.CaseSkipped(
                "\n".join(f"{entry['name']}：{entry['detail']}" for entry in incomplete), data,
            )
        return data


@dataclass
class Fixture:
    route: str
    endpoint: str
    title: str
    record_id: str | None = None

    def row(self, page: Page, grid: Locator) -> Locator:
        row = ui.crud_row(page, grid, self.title)
        if self.record_id:
            row = row.and_(grid.locator(f"[data-id={json.dumps(self.record_id)}]"))
        expect(row).to_have_count(1)
        return row

    def open(self, page: Page) -> None:
        grid = ui.open_crud_list(page, self.route)
        row = self.row(page, grid)
        if not self.record_id:
            self.record_id = row.get_attribute("data-id")
            assert self.record_id, f"找不到「{self.title}」的識別碼"
        link = row.get_by_role("link", name=self.title, exact=True)
        if self.route == REPORT_LIST:
            ui.open_detail(page, link, self.title)
        else:
            href = link.get_attribute("href")
            assert href, f"「{self.title}」沒有編輯連結"
            link.click()
            ui.expect_route(page, urlsplit(href).path)

    def delete(self, page: Page) -> None:
        grid = ui.open_crud_list(page, self.route)
        row = self.row(page, grid)
        record_id = row.get_attribute("data-id")
        assert record_id, f"找不到「{self.title}」的識別碼"
        ui.delete_crud_row(page, grid, row, self.endpoint, record_id)
        grid = ui.open_crud_list(page, self.route)
        remaining = ui.crud_row(page, grid, self.title).and_(
            grid.locator(f"[data-id={json.dumps(record_id)}]"),
        )
        expect(remaining).to_have_count(0)
        if self.route != REPORT_LIST:
            expect(grid.get_by_text(EMPTY)).to_be_visible()


def cleanup_fixtures(page: Page, checks: Checks, fixtures: list[Fixture]) -> None:
    if not fixtures:
        return
    # 清理使用另一頁，保留主要頁面的斷言結果與截圖位置。
    tab = page.context.new_page()
    try:
        tab.goto(urljoin(page.url, fixtures[-1].route), wait_until="commit")
        for fixture in reversed(fixtures):
            checks.run(f"清理 {fixture.title}", partial(fixture.delete, tab))
    finally:
        tab.close()


def clone_sql_report(page: Page, fixtures: list[Fixture]) -> Fixture:
    grid = ui.open_crud_list(page, REPORT_LIST)
    source = ui.crud_row(page, grid, ui.REPORT_NAME)
    expect(source).to_have_count(1)
    unrelated = grid.get_by_role("row").filter(
        has=page.get_by_role("link", name=re.compile(rf"^(?!{re.escape(ui.REPORT_NAME)}).+")),
    )
    expect(unrelated).to_have_count(0)
    source_id = source.get_attribute("data-id")
    assert source_id, "找不到 SQL 預設報表的識別碼"
    copy_title = re.compile(rf"^{re.escape(ui.REPORT_NAME)}\s*\(copy\)$")
    copies = grid.get_by_role("row").filter(has=page.get_by_role("link", name=copy_title))
    if copies.count():
        raise ui.CaseSkipped("清單已有同名的 (copy) 報表，無法在不修改該筆資料的情況下複製")
    source.get_by_role("checkbox", name="Select row", exact=True).check()
    expect(grid.get_by_role("row", selected=True)).to_have_count(1)
    expect(source).to_have_attribute("aria-selected", "true")

    def is_copy(response):
        path = urlsplit(response.url).path
        return response.request.method == "POST" and (path == "/api/qrys" or path.startswith("/api/qrys/"))

    with page.expect_response(is_copy, timeout=20_000) as pending:
        ui.button(ui.content(page), "複製").click()
    ui.checked_response(pending.value, "複製報表")
    expect(copies).to_have_count(1)
    record_id = copies.get_attribute("data-id")
    assert record_id and record_id != source_id, "複製後未取得獨立報表識別碼"
    title = copies.get_by_role("link", name=copy_title).inner_text()
    fixture = Fixture(REPORT_LIST, "/api/qrys", title, record_id)
    fixtures.append(fixture)
    toast = page.get_by_role("alert").filter(has_text=re.compile(r"(?:創建|建立|新增|複製)成功")).last
    expect(toast).to_be_visible()
    ui.capture_operation_screenshot("create", has_toast=True)
    ui.open_detail(page, copies.get_by_role("link", name=title, exact=True), title)
    return fixture


def save_all_report_fields(page: Page) -> dict:
    area = ui.content(page)
    available = ui.report_field_list(area, "可選欄位")
    selected = ui.report_field_list(area, "選擇欄位")
    if not available.is_visible():
        ui.icon_button(page, "MenuOpenOutlinedIcon").click()
    fields = {}
    for group in ui.REPORT_FIELD_GROUPS:
        ui.select_report_field_group(area, group)
        labels = available.locator("span.MuiTypography-root")
        candidates = [name.strip() for name in labels.all_text_contents() if name.strip()]
        for name in candidates:
            ui.add_report_field(page, available, selected, name)
        expect(labels).to_have_count(0)
        fields[group] = candidates
    if any(fields.values()):
        ui.save_change(page, ui.button(area, "儲存"), "/api/qrys", ("PUT", "PATCH"), capture_update=True)
    # 儲存後重新開啟並核對全部新增欄位。
    return {"added_fields": fields}


def verify_report_fields(page: Page, fields: dict[str, list[str]]) -> None:
    area = ui.content(page)
    selected = ui.report_field_list(area, "選擇欄位")
    if not selected.is_visible():
        ui.icon_button(page, "MenuOpenOutlinedIcon").click()
    for names in fields.values():
        for name in names:
            expect(selected.get_by_text(name, exact=True)).to_be_visible()
    ui.icon_button(page, "MenuOpenOutlinedIcon").click()


@dataclass(frozen=True)
class Snapshot:
    total: int
    records: dict[str, dict[str, str]]


class ReportRowLimitExceeded(ui.CaseSkipped):
    def __init__(self, total: int, max_rows: int):
        self.total = total
        super().__init__(f"同一時段有 {total} 筆，超過可逐筆核對的 {max_rows} 筆上限")


def read_report(page: Page, *, collect_values: bool = False, max_rows: int = REPORT_ROW_LIMIT) -> Snapshot:
    grid = ui.report_grid(page)
    body = ui.refresh_report(page, grid)
    assert isinstance(body, dict) and type(body.get("count")) is int, "報表查詢回應缺少 count"
    total = body["count"]
    assert total >= 0, "報表查詢回傳負數筆數"
    if total > max_rows:
        raise ReportRowLimitExceeded(total, max_rows)
    area = ui.content(page)
    pagination = area.locator(".MuiTablePagination-displayedRows")
    number = rf"(?:{total}|{total:,})"
    expect(pagination).to_have_text(re.compile(rf"^[\d,]+\s*[–-]\s*[\d,]+\s+of\s+{number}$"), timeout=20_000)
    expect(grid.get_by_role("progressbar")).to_have_count(0)
    if not total:
        expect(grid.get_by_text(EMPTY)).to_be_visible()
        return Snapshot(0, {})
    previous = ui.button(area, "Go to previous page")
    while previous.is_enabled():
        before = pagination.inner_text()
        previous.click()
        expect(pagination).not_to_have_text(before)

    scroller = grid.locator(".MuiDataGrid-virtualScroller")
    rows = grid.locator('[role="row"][data-id]')
    records = {}
    more = ui.button(area, "Go to next page")
    while True:
        scroller.evaluate("(node) => { node.scrollTop = 0; node.scrollLeft = 0; }")
        expect(rows.first).to_be_visible()
        page_ids = set()
        while True:
            while True:
                batch = rows.evaluate_all("""(rows, values) => Object.fromEntries(rows.map(row => [
                    row.dataset.id,
                    values ? Object.fromEntries(
                        [...row.querySelectorAll(':is([role="gridcell"],[role="cell"])[data-field]')]
                        .map(cell => [cell.dataset.field, cell.innerText.trim()]))
                    : {}
                ]))""", collect_values)
                page_ids.update(batch)
                header_names = {}
                if collect_values:
                    header_names = grid.get_by_role("columnheader").evaluate_all("""headers =>
                        Object.fromEntries(headers.map(h => [h.dataset.field, h.textContent.trim()]))
                    """)
                for record_id, cells in batch.items():
                    record = records.setdefault(record_id, {})
                    record.update({header_names.get(key, key): value for key, value in cells.items()})
                if not collect_values or not scroll_grid(scroller, "left"):
                    break
            if not scroll_grid(scroller, "top"):
                break
            scroller.evaluate("(node) => { node.scrollLeft = 0; }")
        if not more.is_enabled():
            break
        before = pagination.inner_text()
        more.click()
        expect(pagination).not_to_have_text(before)
        page.wait_for_function("""old => [...document.querySelectorAll('main [role="row"][data-id]')]
            .some(row => !old.includes(row.dataset.id))
        """, arg=list(page_ids), timeout=10_000)
    assert len(records) == total, f"清單總筆數 {total}，實際只收集到 {len(records)} 個不同紀錄識別值"
    return Snapshot(total, records)


def scroll_grid(scroller: Locator, axis: str) -> bool:
    return scroller.evaluate("""async (node, axis) => {
        const property = axis === 'top' ? 'scrollTop' : 'scrollLeft';
        const before = node[property];
        const size = axis === 'top' ? node.clientHeight : node.clientWidth;
        node[property] += Math.max(1, Math.floor(size * .75));
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        return node[property] > before;
    }""", axis)


def expected_ids(baseline: Snapshot, field: str, value: str, *, equal: bool) -> set[str]:
    return {
        record_id for record_id, fields in baseline.records.items()
        if fields.get(field) and (fields[field] == value) == equal
    }


def samples(baseline: Snapshot, field: str) -> tuple[str, str]:
    values = list(dict.fromkeys(values[field] for values in baseline.records.values() if values.get(field)))
    if len(values) < 2:
        raise ui.CaseSkipped(f"測資不足，固定時段內「{field}」需要兩種不同的非空值")
    return values[0], values[1]


def intersection_sample(
    baseline: Snapshot, fields: list[str], reference_field: str, reference_ids: set[str],
) -> tuple[str, str, set[str]]:
    for field in fields:
        if field == reference_field:
            continue
        partitions: dict[str, set[str]] = {}
        for record_id, row in baseline.records.items():
            if value := row.get(field):
                partitions.setdefault(value, set()).add(record_id)
        for value, ids in partitions.items():
            intersection = ids & reference_ids
            if intersection and intersection != ids and intersection != reference_ids:
                return field, value, ids
    raise ui.CaseSkipped("測資不足，找不到兩組皆有獨立命中且有共同命中的條件")


def verify_result(actual: Snapshot, expected: set[str], *, ignore: set[str] | None = None) -> dict:
    assert actual.total == len(actual.records), "查詢總筆數與紀錄識別值數量不符"
    actual_ids = set(actual.records) - (ignore or set())
    missing = expected - actual_ids
    unexpected = actual_ids - expected
    if missing or unexpected or len(actual_ids) != len(expected):
        def evidence(ids: set[str]) -> list[str]:
            return [sha256(value.encode()).hexdigest()[:12] for value in sorted(ids)[:5]]

        raise AssertionError(
            f"預期 {len(expected)} 筆，實際 {len(actual_ids)} 筆（報表總計 {actual.total}）。"
            f"缺少 {len(missing)} 筆 {evidence(missing)}，多出 {len(unexpected)} 筆 {evidence(unexpected)}。"
        )
    return {"expected_total": len(expected), "verified_total": len(actual_ids), "report_total": actual.total}


def custom_dialog(page: Page, field: str, operator: str) -> Locator:
    ui.button(ui.content(page), "自訂條件").click()
    dialog = page.get_by_role("dialog", name="新增自訂條件", exact=True)
    controls = dialog.get_by_role("combobox")
    expect(controls).to_have_count(2)
    controls.nth(0).click()
    page.get_by_role("option", name=field, exact=True).click()
    controls.nth(1).click()
    page.get_by_role("option", name=OPERATORS[operator]).click()
    return dialog


def condition_value_control(scope: Locator, preceding_selects: int) -> Locator:
    return scope.get_by_role("textbox").or_(scope.get_by_role("spinbutton")).or_(
        scope.get_by_role("combobox").nth(preceding_selects)
    )


def verify_condition_value(field: Locator, value: str) -> None:
    tag = field.evaluate("(node) => node.tagName")
    if tag == "INPUT":
        expect(field).to_have_value(value)
    elif tag == "SELECT":
        expect(field.locator("option:checked")).to_have_text(value)
    else:
        expect(field).to_have_text(value)


def type_condition_value(page: Page, scope: Locator, value: str, *, preceding_selects: int) -> None:
    field = condition_value_control(scope, preceding_selects)
    expect(field).to_be_visible()
    tag, role = field.evaluate("(node) => [node.tagName, node.getAttribute('role')]")
    if tag == "INPUT":
        field.fill(value)
        if role == "combobox":
            field.press("Enter")
    elif tag == "SELECT":
        field.select_option(label=value)
    else:
        field.click()
        menu = page.get_by_role("listbox")
        expect(menu).to_be_visible()
        multiple = menu.get_attribute("aria-multiselectable") == "true"
        menu.get_by_role("option", name=value, exact=True).click()
        if multiple:
            page.keyboard.press("Escape")
    verify_condition_value(field, value)


def choose_dataset_reference(page: Page, scope: Locator, name: str) -> None:
    selector = scope.get_by_role("combobox").last
    selector.click()
    page.get_by_role("option", name=name, exact=True).click()


def custom_condition(page: Page, field: str, operator: str, value: str) -> None:
    dialog = custom_dialog(page, field, operator)
    if operator in ("IN SET", "NOT IN SET"):
        choose_dataset_reference(page, dialog, value)
    else:
        type_condition_value(page, dialog, value, preceding_selects=2)
    ui.button(dialog, "儲存").click()
    expect(dialog).to_be_hidden()
    expect(condition_chip(page, field)).to_contain_text(value)


def condition_chip(page: Page, text: str) -> Locator:
    return ui.content(page).locator(".MuiChip-root").filter(has_text=text)


def quick_condition(page: Page, field: str, value: str, record_ids: set[str], *, equal: bool) -> None:
    grid = ui.report_grid(page)
    ui.refresh_report(page, grid)
    expect(grid.get_by_role("progressbar")).to_have_count(0)
    column = grid.get_by_role("columnheader", name=field, exact=True)
    scroller = grid.locator(".MuiDataGrid-virtualScroller")
    while not column.is_visible() and scroll_grid(scroller, "left"):
        pass
    key = column.get_attribute("data-field")
    assert key, f"找不到「{field}」的報表欄位鍵"
    rows = grid.locator('[role="row"][data-id]')
    targets = ", ".join(f'[role="row"][data-id={json.dumps(record_id)}]' for record_id in sorted(record_ids))
    cell = grid.locator(targets).locator(f':is([role="gridcell"],[role="cell"])[data-field={json.dumps(key)}]').first
    area = ui.content(page)
    pagination = area.locator(".MuiTablePagination-displayedRows")
    next_page = ui.button(area, "Go to next page")
    while not cell.is_visible():
        if scroll_grid(scroller, "top"):
            continue
        if not next_page.is_enabled():
            raise AssertionError(f"報表清單找不到可用於「{field}」加減號的基準紀錄")
        before = pagination.inner_text()
        old_ids = rows.evaluate_all("(rows) => rows.map(row => row.dataset.id)")
        next_page.click()
        expect(pagination).not_to_have_text(before)
        page.wait_for_function("""old => [...document.querySelectorAll('main [role="row"][data-id]')]
            .some(row => !old.includes(row.dataset.id))
        """, arg=old_ids, timeout=10_000)
        scroller.evaluate("(node) => { node.scrollTop = 0; }")
    expect(cell).to_contain_text(value)
    cell.hover()
    family = "Add" if equal else "Remove"
    icon = page.get_by_test_id(re.compile(rf"^{family}(?:Circle(?:Outline|Outlined)?)?Icon$"))
    names = re.compile(r"^(?:[+＋]|加入條件|包含)$" if equal else r"^(?:[-−－]|排除條件|排除)$")
    command = cell.get_by_role("button", name=names).or_(cell.get_by_role("button").filter(has=icon))
    command.click()
    expect(condition_chip(page, field)).to_contain_text(value)


def dataset_group(area: Locator, group: str) -> None:
    toggle = ui.button(area, group)
    expect(toggle).to_be_visible()
    if toggle.get_attribute("aria-pressed") != "true":
        toggle.click()
    expect(toggle).to_have_attribute("aria-pressed", "true")


def dataset_catalog(page: Page) -> dict[str, list[str]]:
    area = open_classification_editor(page, DATASET_LIST, "/value-set/create")
    expect(area.get_by_role("combobox").filter(has_text=re.compile("^DAM$"))).to_be_visible()
    options = page.get_by_role("option")
    catalog = {}
    for group in ui.REPORT_FIELD_GROUPS:
        dataset_group(area, group)
        area.locator(ui.DATASET_FIELD_SELECTOR).click()
        expect(page.get_by_role("listbox")).to_be_visible()
        names = [text.strip() for text in options.all_text_contents() if text.strip()]
        assert names and len(set(names)) == len(names), f"「{group}」分類欄位清單為空或有重複名稱"
        catalog[group] = names
        page.keyboard.press("Escape")
    return catalog


def edit_dataset(page: Page, group: str, field: str, *, existing: Fixture | None = None) -> Locator:
    if existing:
        existing.open(page)
        area = ui.content(page)
    else:
        area = open_classification_editor(page, DATASET_LIST, "/value-set/create")
    dataset_group(area, group)
    ui.choose_dataset_field(page, area, field)
    return area


def open_classification_editor(page: Page, list_route: str, create_route: str) -> Locator:
    ui.open_crud_list(page, list_route)
    area = ui.content(page)
    ui.button(area, "新增").click()
    ui.expect_route(page, create_route)
    return area


def create_dataset(
    page: Page, group: str, field: str, stamp: str, fixtures: list[Fixture], *, value: str | None = None,
) -> Fixture:
    area = edit_dataset(page, group, field)
    title = f"QA_資料集_{field}_{stamp}"
    name = area.get_by_role("textbox", name="資料集名稱", exact=True)
    name.fill(title)
    if value is not None:
        ui.add_dataset_value(page, area, value, field_name=field, group=group)
        expect(area.get_by_text(re.compile(r"^已選資料\s*\(1\)"))).to_be_visible()
    save = ui.button(area, "儲存")
    expect(save).to_be_enabled()
    ui.save_change(page, save, "/api/valueSet", ("POST",))
    fixture = Fixture(DATASET_LIST, "/api/valueSet", title)
    fixtures.append(fixture)
    fixture.open(page)
    expect(name).to_have_value(title)
    expect(area.locator(ui.DATASET_FIELD_SELECTOR)).to_have_text(field)
    if value is not None:
        expect(area.get_by_text(re.compile(r"^已選資料\s*\(1\)"))).to_be_visible()
        expect(area.get_by_text(value, exact=True).last).to_be_visible()
    return fixture


def create_filter_set(
    page: Page, group: str, field: str, operator: str, value: str, stamp: str, fixtures: list[Fixture],
) -> Fixture:
    area = open_classification_editor(page, FILTER_SET_LIST, "/filter-set/create")
    expect(area.get_by_role("checkbox", name="適用於單一維度", exact=True)).not_to_be_checked()
    source = area.locator('[draggable="true"]').filter(has=page.get_by_text(field, exact=True))
    category = ui.button(area, group)
    expect(category).to_be_visible()
    if category.get_attribute("aria-pressed") != "true":
        category.click()
    expect(source).to_be_visible()
    and_button = ui.button(area, "AND")
    source.drag_to(and_button)
    rule = and_button.locator("xpath=..")
    expect(rule.get_by_text(field, exact=True)).to_be_visible()
    rule.get_by_role("combobox").first.click()
    option = page.get_by_role("option", name=OPERATORS[operator])
    expect(page.get_by_role("listbox")).to_be_visible()
    if operator == "IN SET" and not option.is_visible():
        raise ui.CaseSkipped(f"「{field}」的條件集未提供 IN SET")
    option.click()
    if operator == "IN SET":
        choose_dataset_reference(page, rule, value)
    else:
        type_condition_value(page, rule, value, preceding_selects=1)
    title = f"QA_條件集_{field}_{operator.replace(' ', '_')}_{stamp}"
    name = area.get_by_role("textbox", name="請輸入", exact=True)
    name.fill(title)
    ui.save_change(page, ui.button(area, "儲存"), "/api/filterSet", ("POST",))
    fixture = Fixture(FILTER_SET_LIST, "/api/filterSet", title)
    fixtures.append(fixture)
    fixture.open(page)
    expect(name).to_have_value(title)
    expect(rule.get_by_text(field, exact=True)).to_be_visible()
    expect(rule.get_by_role("combobox").first).to_have_text(OPERATORS[operator])
    if operator == "IN SET":
        expect(rule.get_by_role("combobox").last).to_have_value(value)
    else:
        verify_condition_value(condition_value_control(rule, 1), value)
    return fixture


def toggle_filter_set(page: Page, name: str, *, apply: bool) -> None:
    area = ui.content(page)
    ui.button(area, "套用條件").click()
    dialog = page.get_by_role("dialog").filter(has=page.get_by_text("過濾條件", exact=True))
    expect(dialog).to_be_visible()
    # 法規與條件集各有搜尋框，且條件項目是可點擊的卡片。
    heading = dialog.get_by_text("條件集", exact=True)
    search = heading.locator("..").get_by_placeholder("搜尋", exact=True)
    expect(search).to_be_editable()
    search.fill(name)
    option = heading.locator("xpath=../..").get_by_text(name, exact=True)
    expect(option, f"條件集選單載入後應找到唯一項目「{name}」").to_have_count(1, timeout=20_000)
    count_pattern = re.compile(r"^已選取[：:]\s*(\d+)\s*個$")
    selection = dialog.get_by_text(count_pattern)
    expect(selection).to_be_visible()
    before = count_pattern.fullmatch(selection.inner_text().strip())
    assert before, "無法讀取條件集目前的選取數"
    count = int(before[1]) + (1 if apply else -1)
    option.click()
    expect(selection).to_have_text(re.compile(rf"^已選取[：:]\s*{count}\s*個$"))
    ui.button(dialog, "確認").click()
    expect(dialog).to_be_hidden()


def dataset_switch(page: Page, catalog: dict[str, list[str]], stamp: str) -> dict:
    fields = catalog["人"]
    assert ui.CLASSIFICATION_FIELD in fields and len(fields) >= 2, "缺少測試切換所需的兩個人員欄位"
    target = next(field for field in fields if field != ui.CLASSIFICATION_FIELD)
    area = edit_dataset(page, "人", ui.CLASSIFICATION_FIELD)
    value = f"QA_{stamp}"
    ui.add_dataset_value(page, area, value, field_name=ui.CLASSIFICATION_FIELD)
    expect(area.get_by_text(re.compile(r"^已選資料\s*\(1\)"))).to_be_visible()
    ui.choose_dataset_field(page, area, target)
    expect(area.get_by_text(re.compile(r"^已選資料\s*\(0\)"))).to_be_visible()
    expect(area.get_by_text(value, exact=True)).to_have_count(0)
    return {"from_field": ui.CLASSIFICATION_FIELD, "to_field": target, "selected_count": 0}


def check_all_datasets(page: Page) -> dict:
    checks = Checks()
    catalog = dataset_catalog(page)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    checks.run("切換欄位後清空舊的選取值", partial(dataset_switch, page, catalog, stamp))
    fields = [(group, field) for group, names in catalog.items() for field in names]
    fields.sort(key=lambda pair: pair[1] != PORT)
    for group, field in fields:
        fixtures = []

        def exercise_field() -> dict:
            fixture = create_dataset(page, group, field, stamp, fixtures)
            return {"group": group, "field": field, "name_saved": fixture.title}

        try:
            checks.run(f"新增及重新開啟資料集｜{group}／{field}", exercise_field)
        finally:
            cleanup_fixtures(page, checks, fixtures)
    return checks.finish(fields=catalog)


def save_report(page: Page, *, capture: bool = False) -> None:
    ui.save_change(
        page, ui.button(ui.content(page), "儲存"), "/api/qrys", ("PUT", "PATCH"), capture_update=capture,
    )


def fixed_baseline(
    page: Page, fixture: Fixture, attempts: list[dict],
    *, requested_range: tuple[datetime, datetime] | None = None,
) -> tuple[Snapshot, str, str]:
    ui.select_report_page_size(page)
    minutes = 15
    end = None
    if requested_range:
        requested_start, requested_end = requested_range
        minutes = (requested_end - requested_start) // timedelta(minutes=1)
        end = requested_end.strftime(ui.DATE_FORMAT)
    empty_minutes = 0
    oversized = None
    while True:
        start, end = ui.select_report_range(
            page, timedelta(minutes=minutes), end=end, absolute_end=requested_range is not None,
        )
        attempt = {"start": start, "end": end, "minutes": minutes}
        try:
            baseline = read_report(page, collect_values=True, max_rows=REPORT_ROW_LIMIT - 1)
        except ReportRowLimitExceeded as error:
            attempt["count"] = error.total
            oversized = attempt
        else:
            attempt["count"] = baseline.total
        attempts.append(attempt)
        print(f"    報表基準時段 {start} 至 {end}（{minutes} 分鐘）：{attempt['count']} 筆", flush=True)
        if 0 < attempt["count"] < REPORT_ROW_LIMIT:
            break

        if not attempt["count"]:
            empty_minutes = minutes
        if oversized is None:
            if requested_range is None and minutes == 15:
                minutes = 24 * 60
                continue
            raise ui.CaseSkipped(f"測資不足，{start} 至 {end} 的 SQL 執行報表沒有紀錄")

        # 查詢結束時間固定，以分鐘為單位在無資料與超量的時段之間縮小範圍。
        oversized_minutes = oversized["minutes"]
        if oversized_minutes - empty_minutes <= 1:
            raise ui.CaseSkipped(
                f"固定結束時間 {end}，無法以分鐘為單位取得 1 至 {REPORT_ROW_LIMIT - 1} 筆基準資料。"
                f"最短的超量時段為 {oversized_minutes} 分鐘，共 {oversized['count']} 筆。",
            )
        minutes = (empty_minutes + oversized_minutes) // 2

    save_report(page)
    fixture.open(page)
    expect(ui.button(ui.content(page), f"{start} - {end}")).to_be_visible()
    verify_result(read_report(page), set(baseline.records))
    return baseline, start, end


def filter_result(
    page: Page, fixture: Fixture, interval: str, apply: Callable[[], None], expected: set[str],
    *, ignore: set[str] | None = None,
) -> dict:
    fixture.open(page)
    time = ui.button(ui.content(page), interval)
    expect(time).to_be_visible()
    apply()
    expect(time).to_be_visible()
    return verify_result(read_report(page), expected, ignore=ignore)


def check_filter_set_contents(page: Page, fixture: Fixture, dataset: Fixture) -> None:
    fixture.open(page)
    root = ui.button(ui.content(page), "AND").locator("xpath=..")
    expect(root.get_by_role("combobox").first).to_have_text("IN SET")
    expect(root.get_by_role("combobox").last).to_have_value(dataset.title)


def update_referenced_value(page: Page, dataset: Fixture, value: str, *, field_name: str, group: str) -> None:
    dataset.open(page)
    area = ui.content(page)
    area.get_by_text("全部清除", exact=True).click()
    expect(area.get_by_text(re.compile(r"^已選資料\s*\(0\)"))).to_be_visible()
    ui.add_dataset_value(page, area, value, field_name=field_name, group=group)
    ui.save_change(page, ui.button(area, "儲存"), dataset.endpoint, ("PUT", "PATCH"), capture_update=True)
    dataset.open(page)
    expect(area.get_by_text(re.compile(r"^已選資料\s*\(1\)"))).to_be_visible()
    expect(area.get_by_text(value, exact=True).last).to_be_visible()


def check_referenced_field_change(
    page: Page, dataset: Fixture, condition: Fixture, field: str, alternatives: list[str],
) -> dict:
    alternative = next((name for name in alternatives if name != field), None)
    if alternative is None:
        raise ui.CaseSkipped(f"「{field}」的分類沒有可切換的其他欄位")
    dataset.open(page)
    area = ui.content(page)
    selector = area.locator(ui.DATASET_FIELD_SELECTOR)
    if not selector.is_enabled():
        return {"referenced_field_locked": True}
    ui.choose_dataset_field(page, area, alternative)
    expect(area.get_by_text(re.compile(r"^已選資料\s*\(0\)"))).to_be_visible()
    save = ui.button(area, "儲存")
    if not save.is_enabled():
        dataset.open(page)
        expect(selector).to_have_text(field)
        return {"referenced_field_locked": True}
    try:
        ui.save_change(page, save, dataset.endpoint, ("PUT", "PATCH"), capture_update=True)
    except ui.SaveChangeFailed as error:
        if error.status != 409:
            raise
        dataset.open(page)
        expect(selector).to_have_text(field)
        check_filter_set_contents(page, condition, dataset)
        return {"referenced_field_locked": True, "http_status": error.status}
    dataset.open(page)
    expect(selector).to_have_text(alternative)
    expect(area.get_by_text(re.compile(r"^已選資料\s*\(0\)"))).to_be_visible()
    condition.open(page)
    rule = ui.button(area, "AND").locator("xpath=..")
    stale = rule.locator(f'input[value={json.dumps(dataset.title, ensure_ascii=False)}]')
    expect(stale).to_have_count(0)
    return {"field_changed_to": alternative, "old_reference_removed": True}


def check_field_filters(
    page: Page, checks: Checks, report: Fixture, fixtures: list[Fixture], baseline: Snapshot,
    interval: str, group: str, field: str, stamp: str, catalog: dict[str, list[str]],
) -> None:
    try:
        value, alternate = samples(baseline, field)
    except ui.CaseSkipped as error:
        checks.results.append({"name": field, "status": "SKIP", "detail": str(error)})
        return
    equal_ids = expected_ids(baseline, field, value, equal=True)
    unequal_ids = expected_ids(baseline, field, value, equal=False)
    empty_ids = set(baseline.records) - equal_ids - unequal_ids
    query = partial(filter_result, page, report, interval)

    for operator, ids in (("IS", equal_ids), ("IS NOT", unequal_ids)):
        ignore = empty_ids if operator == "IS NOT" else None
        checks.run(
            f"{field}｜自訂條件 {operator}",
            partial(query, partial(custom_condition, page, field, operator, value), ids, ignore=ignore),
        )
        checks.run(
            f"{field}｜欄位{'＋' if operator == 'IS' else '－'}",
            partial(query, partial(quick_condition, page, field, value, equal_ids, equal=operator == "IS"), ids,
                    ignore=ignore),
        )
    if empty_ids:
        checks.results.append({
            "name": f"{field}｜空值與排除條件", "status": "SKIP",
            "detail": f"固定時段有 {len(empty_ids)} 筆空值，規格未定義排除條件的空值預期",
        })

    def build_dataset() -> dict:
        dataset = create_dataset(page, group, field, stamp, fixtures, value=value)
        return {"dataset_name": dataset.title}

    if not checks.run(f"{field}｜建立單值資料集", build_dataset):
        return
    dataset = fixtures[-1]
    for operator, ids in (("IN SET", equal_ids), ("NOT IN SET", unequal_ids)):
        checks.run(
            f"{field}｜自訂條件 {operator}",
            partial(
                query, partial(custom_condition, page, field, operator, dataset.title), ids,
                ignore=empty_ids if operator == "NOT IN SET" else None,
            ),
        )

    def build_and_apply(operator: str, reference: str) -> dict:
        condition = create_filter_set(page, group, field, operator, reference, stamp, fixtures)
        report.open(page)
        expect(ui.button(ui.content(page), interval)).to_be_visible()
        toggle_filter_set(page, condition.title, apply=True)
        try:
            summary = verify_result(read_report(page), equal_ids)
            return {"filter_set_name": condition.title, **summary}
        finally:
            checks.run(f"{field}｜移除 {operator} 條件集後恢復基準", partial(restore, condition, set(baseline.records)))

    def restore(condition: Fixture, ids: set[str]) -> dict:
        toggle_filter_set(page, condition.title, apply=False)
        return verify_result(read_report(page), ids)

    checks.run(f"{field}｜單一 IS 條件集", partial(build_and_apply, "IS", value))
    if not checks.run(f"{field}｜IN SET 條件集", partial(build_and_apply, "IN SET", dataset.title)):
        return
    condition = fixtures[-1]

    def combined() -> dict:
        other, other_value, a_ids = intersection_sample(
            baseline, [name for names in catalog.values() for name in names], field, equal_ids,
        )
        report.open(page)
        expect(ui.button(ui.content(page), interval)).to_be_visible()
        custom_condition(page, other, "IS", other_value)
        verify_result(read_report(page), a_ids)
        toggle_filter_set(page, condition.title, apply=True)
        try:
            return verify_result(read_report(page), a_ids & equal_ids)
        finally:
            checks.run(f"{field}｜移除條件集後保留自訂條件", partial(restore, condition, a_ids))

    checks.run(f"{field}｜自訂條件與條件集交集及移除", combined)

    def after_edit() -> dict:
        update_referenced_value(page, dataset, alternate, field_name=field, group=group)
        check_filter_set_contents(page, condition, dataset)
        matches = expected_ids(baseline, field, alternate, equal=True)
        report.open(page)
        expect(ui.button(ui.content(page), interval)).to_be_visible()
        toggle_filter_set(page, condition.title, apply=True)
        try:
            return verify_result(read_report(page), matches)
        finally:
            checks.run("移除已修改的條件集後恢復基準", partial(restore, condition, set(baseline.records)))

    if checks.run(f"{field}｜修改引用值、重新查詢及回到基準", after_edit):
        checks.run(
            f"{field}｜變更引用資料集欄位後檢查相容性",
            partial(check_referenced_field_change, page, dataset, condition, field, catalog[group]),
        )


def check_report_spec(page: Page) -> dict:
    checks = Checks()
    fixtures: list[Fixture] = []
    data = {}
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")

    def prepare_report() -> dict:
        report = clone_sql_report(page, fixtures)
        data["report_name"] = report.title
        data["report_id"] = report.record_id
        field_data = save_all_report_fields(page)
        data.update(field_data)
        report.open(page)
        verify_report_fields(page, field_data["added_fields"])
        return {"report_id": report.record_id, **field_data}

    def exercise(report: Fixture) -> dict:
        attempts = []
        data["baseline_attempts"] = attempts
        requested_range = ui.report_range_for_run.get()
        if requested_range:
            data["requested_time_range"] = " - ".join(value.strftime(ui.DATE_FORMAT) for value in requested_range)
        baseline, start, end = fixed_baseline(page, report, attempts, requested_range=requested_range)
        interval = f"{start} - {end}"
        data.update(time_range=interval, baseline_total=baseline.total, timezone=page.evaluate(
            "() => Intl.DateTimeFormat().resolvedOptions().timeZone",
        ))
        available = dataset_catalog(page)
        groups = {field: category for category, fields in available.items() for field in fields}
        fields = sorted(groups, key=lambda field: field != PORT)
        for field in fields:
            check_field_filters(page, checks, report, fixtures, baseline, interval, groups[field], field, stamp, available)

        def reopen_saved() -> dict:
            field = next(
                (candidate for candidate in fields
                 if len({row[candidate] for row in baseline.records.values() if row.get(candidate)}) >= 2),
                None,
            )
            if not field:
                raise ui.CaseSkipped("測資不足，沒有可用於篩選後儲存的欄位")
            value, _ = samples(baseline, field)
            report.open(page)
            expect(ui.button(ui.content(page), interval)).to_be_visible()
            custom_condition(page, field, "IS", value)
            ids = expected_ids(baseline, field, value, equal=True)
            verify_result(read_report(page), ids)
            save_report(page, capture=True)
            report.open(page)
            expect(condition_chip(page, field)).to_contain_text(value)
            expect(ui.button(ui.content(page), interval)).to_be_visible()
            return verify_result(read_report(page), ids)

        checks.run("儲存報表並重開，比對保留的條件和查詢結果", reopen_saved)
        return {"baseline_total": baseline.total, "time_range": interval}

    try:
        if checks.run("複製 SQL 執行報表、補齊欄位並重開核對", prepare_report):
            checks.run("固定起訖時間並比對報表篩選結果", partial(exercise, fixtures[0]))
    finally:
        cleanup_fixtures(page, checks, fixtures)
    return checks.finish(**data)


def set_schedule_date(area: Locator, name: str, date: datetime) -> str:
    expected = date.strftime("%Y-%m-%d %H:%M")
    control = area.locator(f'input[name="{name}"]')
    control.fill(expected)
    control.press("Tab")
    expect(control).to_have_value(expected)
    return expected


def select_schedule_recipient(page: Page, area: Locator) -> dict:
    from load_env import load_config

    account = ui.recipient_account_for_run.get()
    if not account:
        config = load_config()
        account = config.TEST_USERNAME
        if config.COMPANY_NAME:
            account += f"@{config.COMPANY_NAME}"
    ui.select_test_recipient(page, area, account)
    email = area.get_by_role("checkbox", name=re.compile(r"^E-?mail$", re.I))
    email.check()
    expect(email).to_be_checked()
    return {"recipient_account": account}


def check_schedule_spec(page: Page, *, periodic: bool) -> dict:
    checks = Checks()
    mode = "週期性" if periodic else "一次性"
    area = ui.content(page)
    ui.open_menu(page, "排程與告警", "排程")
    ui.button(area, "新增").click()
    dialog = page.get_by_role("dialog", name="新增排程", exact=True)
    radio = dialog.get_by_role("radio", name=mode, exact=True)
    radio.check()
    expect(radio).to_be_checked()
    ui.button(dialog, "確認").click()
    expect(area.get_by_text(f"新增{mode}排程", exact=True)).to_be_visible()

    def tab(name: str) -> Locator:
        return area.get_by_role("tab", name=name, exact=True)

    now = datetime.now().replace(second=0, microsecond=0)
    short = "週" if periodic else "一次"
    title = f"QA{short}_{now:%m%d}_CSV_{now:%H%M}"
    data = {"schedule_name": title, "type": mode, "output_format": "CSV"}
    name = area.get_by_role("textbox", name="輸入排程名稱", exact=True)
    name.fill(title)
    expect(name).to_have_value(title)

    def schedule_settings() -> dict:
        expect(tab("排程設定")).to_have_attribute("aria-selected", "true")
        data["applications"] = ui.select_application_systems(page, area)
        ui.capture_operation_screenshot("排程設定", has_toast=False)
        reports = area.get_by_placeholder("選擇圖表 / 報表", exact=True)
        reports.click()
        option = f"報表 - {ui.REPORT_NAME}"
        page.get_by_role("option", name=option, exact=True).click()
        selected = area.get_by_text(option, exact=True).or_(
            area.locator(f'input[value={json.dumps(option, ensure_ascii=False)}]:visible'),
        )
        expect(selected.first).to_be_visible()
        if periodic:
            hours = ui.button(area, "時")
            if hours.get_attribute("aria-pressed") != "true":
                hours.click()
            expect(hours).to_have_attribute("aria-pressed", "true")
            interval = area.locator('input[name="interval"]')
            interval.fill("1")
            expect(interval).to_have_value("1")
        data["start"] = set_schedule_date(area, "startTime", now - timedelta(minutes=55))
        if not periodic:
            data["end"] = set_schedule_date(area, "endTime", now + timedelta(minutes=5))
        data["report"] = ui.REPORT_NAME
        return {}

    checks.run(f"{mode}排程名稱、應用系統、報表與時間", schedule_settings)

    def delivery() -> dict:
        expect(area.get_by_role("combobox").filter(has_text=re.compile(r"^CSV$"))).to_be_visible()
        for key in ("messageSubject", "messageContent"):
            field = area.locator(f'[name="{key}"]:visible')
            field.fill(title)
            expect(field).to_have_value(title)
        limit = area.locator('input[name="maxResults"]')
        maximum = limit.get_attribute("max")
        if not maximum:
            raise ui.CaseSkipped("筆數上限欄位未公開最大值，無法從表單核對")
        limit.fill(maximum)
        expect(limit).to_have_value(maximum)
        return {"max_results": int(maximum)}

    if data.get("applications"):
        tab("發送設定").click()
        expect(tab("發送設定")).to_have_attribute("aria-selected", "true")
        checks.run("CSV、標題、訊息內容與筆數上限", delivery)
        checks.run("選取測試帳號及 Email", partial(select_schedule_recipient, page, area))
    else:
        checks.results.append({
            "name": "選取測試帳號及 Email", "status": "SKIP",
            "detail": "排程設定尚未確認應用系統，接收者清單需先依應用系統篩選",
        })

    def overview() -> dict:
        tab("總覽").click()
        expect(tab("總覽")).to_have_attribute("aria-selected", "true")
        for label in ("排程資訊", "圖表 / 報表資訊", "使用者資訊", "發送資訊"):
            expect(area.get_by_text(label, exact=True).filter(visible=True)).to_be_visible()
        expect(area.get_by_text(title, exact=False).filter(visible=True).first).to_be_visible()
        if "report" in data:
            expect(area.get_by_text(data["report"], exact=False).filter(visible=True).first).to_be_visible()
        for system in data.get("applications", ()):
            expect(area.get_by_text(system, exact=False).filter(visible=True).first).to_be_visible()
        if "start" in data:
            expect(area.get_by_text(data["start"], exact=False).filter(visible=True).first).to_be_visible()
        ui.capture_operation_screenshot("排程總覽", has_toast=False)
        ui.button(area, "取消").click()
        ui.expect_route(page, "/schedule/list")
        return {}

    checks.run("核對排程總覽並取消草稿", overview)
    checks.results.append({
        "name": "排程儲存、啟用、執行與歷史紀錄", "status": "SKIP",
        "detail": "此案例驗證發送草稿。實際發信與執行歷程需具備核准的測試信箱及環境",
    })
    return checks.finish(**data)


CHECKS = {
    "reports": check_report_spec,
    "datasets": check_all_datasets,
    "periodic-schedule": partial(check_schedule_spec, periodic=True),
    "once-schedule": partial(check_schedule_spec, periodic=False),
}
