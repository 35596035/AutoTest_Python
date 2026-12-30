import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath
from secrets import compare_digest, token_hex
from threading import Lock, Thread
from urllib.parse import urlsplit

from flask import Flask, abort, redirect, render_template, request, send_file, session, url_for

from app_version import resolve_app_version
from load_env import ENV_FIELDS, app_directory, env_defaults, split_login_account
from main import (
    APPLICATION_SYSTEM_ENV, CATEGORIES, LOGIN_DOMAIN_ERROR, RECIPIENT_ACCOUNT_ENV,
    REPORT_SPEC_CASE_ID, parse_report_range,
)


PROJECT_DIR = Path(__file__).resolve().parent
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
RUN_MARKER = "web-run.json"
LAST_SETTINGS = "last-settings.json"
SUMMARY = "summary.json"
DEFAULT_RETENTION_DAYS = 7
logger = logging.getLogger(__name__)
FIELD_LABELS = {
    "BASE_URL": "測試站台網址",
    "TEST_USERNAME": "測試帳號",
    "TEST_PASSWORD": "測試密碼",
    "TEST_CHANGE_PASSWORD": "變更用密碼",
}
ROLE_SCOPES = {
    "system-admin": ("系統管理員", {"home", "dashboards", "events", "system"}),
    "security-admin": (
        "安控管理員",
        {"home", "dashboards", "reports", "charts", "classification", "regulations", "alerts", "events", "approval"},
    ),
    "auditor": ("稽核人員", {"home", "dashboards", "reports", "charts", "events"}),
    "user": ("使用者", {"home", "dashboards", "reports", "charts", "events"}),
}
CASE_STATES = {"PASS": "通過", "FAIL": "失敗", "SKIP": "略過"}
RUN_STATES = {
    "starting": "啟動中",
    "login": "等待登入",
    "running": "測試中",
    "complete": "已完成",
    "aborted": "執行中止",
}
ACTIVE_STATES = ("starting", "login", "running")
RUN_MESSAGES = {
    "starting": "正在啟動 Chrome。",
    "login": "請到測試開啟的 Chrome 視窗輸入驗證碼並按下「登入」。",
    "running": "已登入，正在執行測試。完成後會自動顯示報告。",
    "aborted": "測試未完成，請返回測試設定重新執行。",
}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def run_file(directory: Path, relative_path: str) -> Path | None:
    path = PurePosixPath(relative_path.replace("\\", "/"))
    if path.is_absolute() or not path.parts or ".." in path.parts or ":" in relative_path:
        return None
    try:
        filename = directory.joinpath(*path.parts).resolve()
        if filename.is_relative_to(directory) and filename.is_file():
            return filename
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def read_json(directory: Path, name: str) -> dict | None:
    filename = run_file(directory, name)
    if filename is None:
        return None
    try:
        data = json.loads(filename.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def screenshots(case: dict):
    first_attempt = case.get("first_attempt")
    if isinstance(first_attempt, dict):
        yield from attempt_screenshots(first_attempt, "首次 · ")
        yield from attempt_screenshots(case, "重試 · ")
    else:
        yield from attempt_screenshots(case, "")


def attempt_screenshots(case: dict, prefix: str):
    if isinstance(case.get("screenshot"), str):
        yield f"{prefix}案例截圖", case["screenshot"]
    for field, kind in (("status_screenshots", "成功提示"), ("result_screenshots", "操作結果")):
        files = case.get(field)
        if isinstance(files, dict):
            for operation, path in files.items():
                if isinstance(path, str):
                    action, _, sequence = operation.partition("-")
                    label = {"create": "新增", "update": "編輯", "delete": "刪除"}.get(action, action)
                    if sequence:
                        label = f"{label} {sequence}"
                    yield f"{prefix}{label} · {kind}", path


class TestRuns:
    def __init__(self, root: Path, retention_days: int = DEFAULT_RETENTION_DAYS):
        if retention_days < 1:
            raise ValueError("執行紀錄保留天數必須大於 0")
        self.root = root.resolve()
        self.retention_days = retention_days
        self.lock = Lock()
        self.active_id = None
        self.phase = None

    def start(
        self, environment: dict[str, str], categories: list[str], *,
        no_screenshot_categories: tuple[str, ...] = (), preset: dict | None = None,
        case_ids: tuple[str, ...] | None = None,
        report_range: tuple[datetime, datetime] | None = None,
    ) -> str | None:
        with self.lock:
            if self.active_id is not None:
                return None
            now = datetime.now().astimezone()
            run_id = now.strftime("%Y%m%d-%H%M%S-%f")
            directory = self.root / run_id
            directory.mkdir(parents=True, exist_ok=False)
            metadata = {"started_at": now.isoformat(timespec="seconds"), "categories": categories}
            if case_ids is not None:
                metadata["case_ids"] = case_ids
            if no_screenshot_categories:
                metadata["no_screenshot_categories"] = no_screenshot_categories
            if report_range:
                metadata["report_range"] = [value.isoformat(timespec="minutes") for value in report_range]
            self.write_marker(directory, metadata)
            self.active_id = run_id
            self.phase = "starting"
            Thread(target=self.execute, args=(directory, metadata, environment), daemon=True).start()
            if preset is not None:
                pending = self.root / f".settings-{token_hex(8)}.tmp"
                try:
                    pending.write_text(json.dumps(preset, ensure_ascii=False), encoding="utf-8")
                    pending.replace(self.root / LAST_SETTINGS)
                except OSError:
                    logger.warning("無法儲存上次測試設定", exc_info=True)
                    try:
                        pending.unlink(missing_ok=True)
                    except OSError:
                        logger.warning("無法清理測試設定暫存檔", exc_info=True)
            return run_id

    @staticmethod
    def write_marker(directory: Path, metadata: dict) -> None:
        (directory / RUN_MARKER).write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")

    def execute(self, directory: Path, metadata: dict, environment: dict[str, str]) -> None:
        frozen = getattr(sys, "frozen", False)
        entry = ["--run-tests"] if frozen else ["-u", str(PROJECT_DIR / "main.py")]
        command = [sys.executable, *entry, "--output", str(directory)]
        for category in metadata["categories"]:
            command.extend(("--category", category))
        for category in metadata.get("no_screenshot_categories", ()):
            command.extend(("--no-screenshot-category", category))
        if "report_range" in metadata:
            report_start, report_end = metadata["report_range"]
            command.extend(("--report-start", report_start, "--report-end", report_end))
        if "case_ids" in metadata:
            for case_id in metadata["case_ids"]:
                command.extend(("--case", case_id))
        else:
            command.extend(dict.fromkeys(
                case.required_option
                for category in metadata["categories"]
                for case in CATEGORIES[category][1]
                if case.required_option
            ))
        try:
            with subprocess.Popen(
                command, cwd=app_directory(), env={**os.environ, **environment, "PYTHONIOENCODING": "utf-8"},
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW if frozen and os.name == "nt" else 0,
            ) as process:
                for line in process.stdout:
                    if line.startswith("請在 Chrome 輸入驗證碼"):
                        with self.lock:
                            self.phase = "login"
                    elif line.startswith("登入成功，開始測試。"):
                        with self.lock:
                            self.phase = "running"
                    elif line.startswith(f"測試執行中止。{LOGIN_DOMAIN_ERROR}"):
                        metadata["login_error"] = line.removeprefix("測試執行中止。").strip()
        except OSError:
            pass
        finally:
            with self.lock:
                metadata["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
                metadata["last_phase"] = self.phase
                try:
                    self.write_marker(directory, metadata)
                finally:
                    self.active_id = None
                    self.phase = None

    def run_directory(self, run_id: str) -> Path | None:
        if not RUN_ID.fullmatch(run_id):
            return None
        directory = self.root / run_id
        try:
            if directory.resolve() != directory or not directory.is_dir():
                return None
        except (OSError, RuntimeError):
            return None
        return directory

    def get(self, run_id: str) -> dict | None:
        directory = self.run_directory(run_id)
        if directory is None:
            return None

        with self.lock:
            metadata = read_json(directory, RUN_MARKER) or {}
            active_phase = self.phase if self.active_id == run_id else None
        report = read_json(directory, SUMMARY)
        results = report.get("results") if report else None
        counts = None
        message = ""
        if active_phase:
            state = active_phase
        elif isinstance(results, list):
            state = "complete"
            results = [case for case in results if isinstance(case, dict)]
            counts = {status: sum(case.get("status") == status for case in results) for status in CASE_STATES}
        elif metadata:
            state = "aborted"
            if metadata.get("login_error"):
                message = metadata["login_error"]
            elif metadata.get("last_phase") == "starting":
                message = "測試在登入前中止。請確認已安裝 Chrome，並檢查測試站台可連線。"
            elif metadata.get("last_phase") == "login":
                message = "尚未完成登入。請確認測試帳號、密碼及驗證碼，並在 Chrome 關閉前完成登入。"
        else:
            return None

        try:
            started_at = metadata.get("started_at") or datetime.fromtimestamp(
                directory.stat().st_mtime,
            ).astimezone().isoformat(timespec="seconds")
        except FileNotFoundError:
            return None
        return {
            "id": run_id, "directory": directory, "state": state, "results": results or [], "counts": counts,
            "message": message or RUN_MESSAGES.get(state, ""), "started_at": started_at,
            "finished_at": metadata.get("finished_at"), "categories": metadata.get("categories", []),
        }

    def history(self) -> list[dict]:
        self.prune_history()
        if not self.root.is_dir():
            return []
        records = [run for directory in self.root.iterdir() if (run := self.get(directory.name))]
        return sorted(records, key=lambda run: run["started_at"], reverse=True)

    def prune_history(self) -> None:
        try:
            entries = list(self.root.iterdir())
        except FileNotFoundError:
            return
        except OSError:
            logger.warning("無法讀取執行紀錄資料夾", exc_info=True)
            return
        now = datetime.now().timestamp()
        max_age = self.retention_days * 86_400
        with self.lock:
            for entry in entries:
                if entry.name == self.active_id:
                    continue
                directory = self.run_directory(entry.name)
                if directory is None:
                    continue
                try:
                    completed_at = self.completed_timestamp(directory)
                    if completed_at is not None and now - completed_at > max_age:
                        shutil.rmtree(directory)
                except FileNotFoundError:
                    continue
                except OSError:
                    logger.warning("無法清理執行紀錄 %s", directory.name, exc_info=True)

    @staticmethod
    def completed_timestamp(directory: Path) -> float | None:
        marker = directory / RUN_MARKER
        if marker.exists() or marker.is_symlink():
            metadata = read_json(directory, RUN_MARKER) or {}
            finished_at = metadata.get("finished_at")
            if not isinstance(finished_at, str) or not isinstance(metadata.get("started_at"), str):
                return None
            try:
                finished = datetime.fromisoformat(finished_at)
                return finished.timestamp() if finished.tzinfo else None
            except (ValueError, OverflowError, OSError):
                return None

        summary = run_file(directory, SUMMARY)
        if summary is not None and isinstance((read_json(directory, SUMMARY) or {}).get("results"), list):
            return summary.stat().st_mtime
        return None


def target_origin(value: str) -> tuple[str, str, int] | None:
    if "\\" in value or any(character.isspace() or ord(character) < 32 for character in value):
        return None
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return None
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None or port == 0:
        return None
    return url.scheme, url.hostname, port or (443 if url.scheme == "https" else 80)


def create_app(
    output_root: Path | None = None, *, retention_days: int = DEFAULT_RETENTION_DAYS,
) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.urandom(32), TRUSTED_HOSTS=["127.0.0.1", "localhost"],
        SESSION_COOKIE_SAMESITE="Strict", MAX_CONTENT_LENGTH=32_768,
    )
    app.json.ensure_ascii = False
    runs = TestRuns(output_root or (app_directory() / "screenshots"), retention_days)
    runs.prune_history()
    browser_view_url = os.environ.get("DAM_BROWSER_VIEW_URL", "").strip()
    app.jinja_env.globals.update(
        case_states=CASE_STATES, run_states=RUN_STATES, categories=CATEGORIES,
        active_states=ACTIVE_STATES, screenshots=screenshots,
        app_version=resolve_app_version(PROJECT_DIR),
        browser_view_url=browser_view_url if target_origin(browser_view_url) else "",
    )

    @app.after_request
    def protect_local_data(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    def form(values, selected, error="", status=200, *, defaults=None):
        token = session.setdefault("csrf", token_hex(32))
        if defaults is None:
            defaults = env_defaults()
        return render_template(
            "index.html", fields=FIELD_LABELS, values=values, selected=selected, role_scopes=ROLE_SCOPES,
            report_spec_case_id=REPORT_SPEC_CASE_ID,
            runs=runs.history(), retention_days=runs.retention_days, token=token, error=error,
            last_settings=read_json(runs.root, LAST_SETTINGS),
            has_environment_password=bool(defaults["TEST_PASSWORD"]),
        ), status

    @app.get("/")
    def index():
        defaults = env_defaults()
        base_url = defaults["BASE_URL"].strip()
        values = {
            "BASE_URL": base_url if target_origin(base_url) else "",
            "TEST_USERNAME": defaults["TEST_USERNAME"],
            "COMPANY_NAME": defaults["COMPANY_NAME"],
        }
        return form(values, CATEGORIES, defaults=defaults)

    @app.post("/runs")
    def start():
        expected = session.get("csrf")
        posted = request.form.get("csrf", "")
        if not expected or not compare_digest(posted.encode(), expected.encode()):
            abort(403)

        environment = {key: request.form.get(key, "") for key in ENV_FIELDS}
        screenshot_categories = (
            set(request.form.getlist("screenshot_category"))
            if "screenshot_preferences" in request.form else CATEGORIES.keys()
        )
        username, company_name = split_login_account(environment["TEST_USERNAME"], environment["COMPANY_NAME"])
        values = {
            "BASE_URL": environment["BASE_URL"].strip(),
            "TEST_USERNAME": username,
            "COMPANY_NAME": company_name,
            "recipient_account": request.form.get("recipient_account", "").strip(),
            "application_system": request.form.get("application_system", "").strip(),
            "report_start": request.form.get("report_start", "").strip(),
            "report_end": request.form.get("report_end", "").strip(),
            "change_password": request.form.get("change_password") == "1",
            "role": request.form.get("role", ""),
            "screenshot_categories": screenshot_categories,
        }
        role = values["role"]
        if role and role not in ROLE_SCOPES:
            return form(values, [], "請選擇有效的測試角色。", 400)
        allowed = ROLE_SCOPES[role][1] if role else CATEGORIES
        case_ids = None
        if "case_preferences" in request.form:
            requested_cases = set(request.form.getlist("case"))
            case_ids = tuple(
                f"{key}/{case.id}"
                for key, (_, cases) in CATEGORIES.items() if key in allowed
                for case in cases if f"{key}/{case.id}" in requested_cases
            )
            values["case_ids"] = case_ids
            requested = {case_id.split("/", 1)[0] for case_id in case_ids}
        else:
            requested = set(request.form.getlist("category"))
        selected = [key for key in CATEGORIES if key in requested and key in allowed]
        report_range = None
        if "reports" in selected and (case_ids is None or REPORT_SPEC_CASE_ID in case_ids):
            try:
                report_range = parse_report_range(values["report_start"], values["report_end"])
            except ValueError as error:
                return form(values, selected, str(error), 400)
        no_screenshots = request.form.get("screenshot_mode") == "none"
        no_screenshot_categories = tuple(key for key in selected if no_screenshots or key not in screenshot_categories)
        environment["BASE_URL"] = values["BASE_URL"]
        defaults = env_defaults()
        environment["BASE_URL"] = environment["BASE_URL"] or defaults["BASE_URL"].strip()
        environment["TEST_USERNAME"] = username or defaults["TEST_USERNAME"]
        default_company = defaults["COMPANY_NAME"]
        environment["COMPANY_NAME"] = company_name or (default_company if "COMPANY_NAME" not in request.form else "")
        origin = target_origin(environment["BASE_URL"])
        environment[RECIPIENT_ACCOUNT_ENV] = values["recipient_account"] if "alerts" in selected else ""
        environment[APPLICATION_SYSTEM_ENV] = values["application_system"] if "alerts" in selected else ""
        if not values["change_password"]:
            environment["TEST_CHANGE_PASSWORD"] = ""
        if origin is None:
            return form(values, selected, "請輸入有效的 HTTP 或 HTTPS 測試站台網址。", 400)
        same_origin = origin == target_origin(defaults["BASE_URL"].strip())
        same_account = environment["TEST_USERNAME"] == defaults["TEST_USERNAME"]
        same_company = environment["COMPANY_NAME"] == default_company
        if same_origin and same_account and same_company:
            environment["TEST_PASSWORD"] = environment["TEST_PASSWORD"] or defaults["TEST_PASSWORD"]
        if values["change_password"] and not environment["TEST_CHANGE_PASSWORD"].strip():
            return form(values, selected, "請填寫變更用密碼。", 400)
        if not environment["TEST_USERNAME"].strip():
            return form(values, selected, "請填寫測試帳號。", 400, defaults=defaults)
        if not environment["TEST_PASSWORD"]:
            message = (
                "目前的站台來源、帳號或網域與環境預設不同，請填寫測試密碼。"
                if defaults["TEST_PASSWORD"]
                else "尚未讀到環境密碼。請填寫測試密碼，或設定 .env 的 TEST_PASSWORD。"
            )
            return form(values, selected, message, 400, defaults=defaults)
        if not selected:
            message = "請至少選取一項測試案例。" if case_ids is not None else "請至少選取一個測試分類。"
            return form(values, selected, message, 400)
        if any("\0" in value for value in environment.values()):
            return form(values, selected, "測試參數包含無法使用的字元。", 400)
        preset = {key: environment[key] for key in ("BASE_URL", "TEST_USERNAME", "COMPANY_NAME")}
        preset.update(
            role=role, change_password=values["change_password"], categories=selected,
            screenshot_categories=[
                key for key in CATEGORIES if key in screenshot_categories and key not in no_screenshot_categories
            ],
            recipient_account=environment[RECIPIENT_ACCOUNT_ENV],
            application_system=environment[APPLICATION_SYSTEM_ENV],
        )
        if case_ids is not None:
            preset["case_ids"] = case_ids
        if report_range:
            preset["report_start"], preset["report_end"] = (
                value.isoformat(timespec="minutes") for value in report_range
            )
        try:
            run_id = runs.start(
                environment, selected, no_screenshot_categories=no_screenshot_categories, preset=preset, case_ids=case_ids,
                report_range=report_range,
            )
        except OSError:
            return form(values, selected, "無法建立測試結果資料夾，請檢查 screenshots 的寫入權限。", 500)
        if run_id is None:
            return form(values, selected, "已有測試在執行，請等它完成後再啟動下一次測試。", 409)
        return redirect(url_for("detail", run_id=run_id), code=303)

    def find_run(run_id):
        run = runs.get(run_id)
        if run is None:
            abort(404)
        return run

    @app.get("/runs/<run_id>")
    def detail(run_id):
        return render_template("run.html", run=find_run(run_id))

    @app.get("/runs/<run_id>/state")
    def state(run_id):
        run = find_run(run_id)
        return {"state": run["state"], "label": RUN_STATES[run["state"]], "message": run["message"]}

    @app.get("/runs/<run_id>/images/<path:filename>")
    def image(run_id, filename):
        run = find_run(run_id)
        relative_path = filename.replace("\\", "/")
        if run["state"] != "complete" or not any(
            path.replace("\\", "/") == relative_path for case in run["results"] for _, path in screenshots(case)
        ):
            abort(404)
        path = run_file(run["directory"], relative_path)
        if path is None or path.suffix.lower() not in IMAGE_TYPES:
            abort(404)
        try:
            return send_file(path, mimetype=IMAGE_TYPES[path.suffix.lower()])
        except FileNotFoundError:
            abort(404)

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DAM+ 本機測試台")
    parser.add_argument(
        "--retention-days", type=int, default=DEFAULT_RETENTION_DAYS,
        help=f"保留執行紀錄及截圖的天數，預設 {DEFAULT_RETENTION_DAYS}",
    )
    parser.add_argument("--host", default="127.0.0.1", help="測試台監聽位址")
    args = parser.parse_args()
    if args.retention_days < 1:
        parser.error("--retention-days 必須大於 0")
    create_app(retention_days=args.retention_days).run(host=args.host, port=8765, debug=False, load_dotenv=False)
