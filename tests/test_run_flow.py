import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import main
import launcher
import web_app
from load_env import Config, env_defaults, load_config


class CommandLineTests(unittest.TestCase):
    def test_report_range_is_validated_and_passed_to_the_runner(self):
        start = "2026-12-29T10:00"
        end = "2026-12-29T11:00"
        with patch.object(main, "sync_playwright"), patch.object(main, "run", return_value=0) as run:
            self.assertEqual(main.main(["--report-start", start, "--report-end", end]), 0)
            self.assertEqual(run.call_args.kwargs["report_range"], (datetime(2026, 12, 29, 10), datetime(2026, 12, 29, 11)))
        for invalid in ([], ["--report-end", "2026-12-29T09:00"], ["--report-end", "2026-02-30T10:00"]):
            with self.subTest(invalid=invalid), patch.object(main, "sync_playwright") as playwright, redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    main.main(["--report-start", start, *invalid])
                self.assertEqual(error.exception.code, 2)
                playwright.assert_not_called()

    def test_browser_can_use_playwrights_bundled_chromium(self):
        playwright = MagicMock()
        config = Config(BASE_URL="https://dam.test/login", TEST_USERNAME="qa", TEST_PWD="fixture", TEST_CH_PWD="")
        with (
            patch.dict(os.environ, {"DAM_BROWSER_CHANNEL": ""}),
            patch("load_env.load_config", return_value=config),
            patch.object(main, "expect"),
            patch.object(main, "run_cases", return_value=0),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main.run(playwright, ("home",), Path("screenshots"), 180), 0)
        playwright.chromium.launch.assert_called_once_with(channel=None, headless=False)
        browser = playwright.chromium.launch.return_value
        self.assertEqual(browser.new_context.call_args.kwargs["locale"], "zh-TW")
        page = browser.new_context.return_value.new_page.return_value
        page.locator.assert_any_call('input[name="captcha"]')

    def test_legacy_login_account_loads_as_separate_username_and_company(self):
        with TemporaryDirectory() as folder:
            env = Path(folder) / ".env"
            env.write_text(
                "BASE_URL=https://dam.test/login\nTEST_USERNAME=qa@abc.com\n"
                "TEST_PASSWORD=fixture-password\nTEST_CHANGE_PASSWORD=\n", encoding="utf-8",
            )
            with patch("load_env.env_path", return_value=env), patch.dict(os.environ, {}, clear=True):
                defaults = env_defaults()
                config = load_config()
        self.assertEqual((defaults["TEST_USERNAME"], defaults["COMPANY_NAME"]), ("qa", "abc.com"))
        self.assertEqual((config.TEST_USERNAME, config.COMPANY_NAME), ("qa", "abc.com"))

    def test_launcher_opens_bound_local_url(self):
        server = MagicMock()
        server.__enter__.return_value.server_port = 40123
        with (
            patch.object(sys, "argv", ["DAM-Test.exe"]),
            patch.object(launcher, "create_app"),
            patch.object(launcher, "make_server", return_value=server) as make_server,
            patch.object(launcher.webbrowser, "open") as open_browser,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(launcher.main(), 0)
        self.assertEqual(make_server.call_args.args[:2], ("127.0.0.1", 0))
        open_browser.assert_called_once_with("http://127.0.0.1:40123/")
        server.__enter__.return_value.serve_forever.assert_called_once()

    def test_full_run_includes_dam_spec(self):
        with (
            patch.object(sys, "argv", ["main.py"]),
            patch.object(main, "sync_playwright"),
            patch.object(main, "run", return_value=0) as run,
        ):
            self.assertEqual(main.main(), 0)
        self.assertEqual(run.call_args.args[1], tuple(main.CATEGORIES))
        self.assertTrue(run.call_args.kwargs["dam_spec"])
        self.assertTrue(run.call_args.kwargs["crud"])

    def test_explicit_category_respects_dam_spec_option(self):
        for options, enabled in (([], False), (["--dam-spec"], True)):
            with self.subTest(options=options):
                arguments = ["main.py", "--category", "reports", *options]
                with (
                    patch.object(sys, "argv", arguments),
                    patch.object(main, "sync_playwright"),
                    patch.object(main, "run", return_value=0) as run,
                ):
                    self.assertEqual(main.main(), 0)
                self.assertEqual(run.call_args.args[1], ("reports",))
                self.assertEqual(run.call_args.kwargs["dam_spec"], enabled)

    def test_recipient_option_overrides_environment_value(self):
        with (
            patch.dict(os.environ, {main.RECIPIENT_ACCOUNT_ENV: "default-recipient"}),
            patch.object(sys, "argv", ["main.py", "--recipient-account", " qa@example.test "]),
            patch.object(main, "sync_playwright"),
            patch.object(main, "run", return_value=0) as run,
        ):
            self.assertEqual(main.main(), 0)
        self.assertEqual(run.call_args.kwargs["recipient_account"], "qa@example.test")

    def test_explicit_case_runs_without_its_category_flag_and_omits_unselected_cases(self):
        chosen, unselected = MagicMock(return_value=None), MagicMock(return_value=None)
        cases = (
            main.Case("chosen", "已勾選", chosen, "--create-report"),
            main.Case("unselected", "未勾選", unselected),
        )
        page = MagicMock()
        with (
            TemporaryDirectory() as output,
            patch.dict(main.CATEGORIES, {"reports": ("報表", cases)}),
            patch.object(main, "sync_playwright"),
            patch.object(main, "run", return_value=0) as run,
            patch.object(main, "expect"),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main.main(["--case", "reports/chosen", "--output", output]), 0)
            _, categories, destination, _ = run.call_args.args
            self.assertEqual(categories, ("reports",))
            self.assertEqual(main.run_cases(
                page, categories, destination, case_ids=run.call_args.kwargs["case_ids"],
            ), 0)
            report = json.loads((destination / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual([(case["id"], case["status"]) for case in report["results"]], [("reports/chosen", "PASS")])
        chosen.assert_called_once_with(page)
        unselected.assert_not_called()

    def test_executed_skip_keeps_reason_and_screenshot(self):
        reason = "測資不足，固定時段沒有 SQL 紀錄"

        def no_records(_):
            raise main.CaseSkipped(reason)

        page = MagicMock()
        page.is_closed.return_value = False
        page.locator.return_value.is_visible.return_value = False
        page.screenshot.side_effect = lambda path, **kwargs: path.write_bytes(b"screenshot")
        cases = (
            main.Case("insufficient", "測資不足", no_records, "--dam-spec"),
            main.Case("disabled", "未啟用", MagicMock(), "--crud"),
        )
        with (
            TemporaryDirectory() as output,
            patch.dict(main.CATEGORIES, {"reports": ("報表", cases)}),
            patch.object(main, "expect"),
            redirect_stdout(io.StringIO()),
        ):
            destination = Path(output)
            self.assertEqual(main.run_cases(page, ("reports",), destination, dam_spec=True), 0)
            report = json.loads((destination / "summary.json").read_text(encoding="utf-8"))
            executed, disabled = report["results"]
            self.assertEqual(executed["detail"], reason)
            self.assertEqual(executed["status"], "SKIP")
            self.assertTrue((destination / executed["screenshot"]).is_file())
            self.assertNotIn("screenshot", disabled)

    def test_screenshot_settings_apply_to_operation_and_final_images_by_category(self):
        def record_operation(page):
            main.capture_operation_screenshot("create", has_toast=True, page=page)
            main.capture_operation_screenshot("清單", has_toast=False, page=page)
            return {"assertion": "checked"}

        def skipped(page):
            record_operation(page)
            raise main.CaseSkipped("測資不足")

        page = MagicMock()
        page.is_closed.return_value = False
        page.locator.return_value.is_visible.return_value = False
        page.screenshot.side_effect = lambda path, **kwargs: path.write_bytes(b"image")
        cases = {
            "reports": ("報表", (main.Case("succeeded", "成功", record_operation),)),
            "charts": ("圖表", (main.Case("skipped", "略過", skipped),)),
        }
        with (
            TemporaryDirectory() as output,
            patch.dict(main.CATEGORIES, cases, clear=True),
            patch.object(main, "expect"),
            redirect_stdout(io.StringIO()),
        ):
            destination = Path(output)
            for name, excluded, expected_images in (
                ("mixed", ("charts",), {"reports/succeeded.png", "reports/succeeded-create-status.png",
                                         "reports/succeeded-清單-result.png"}),
                ("none", ("reports", "charts"), set()),
            ):
                with self.subTest(name=name):
                    directory = destination / name
                    self.assertEqual(
                        main.run_cases(page, tuple(cases), directory, no_screenshot_categories=excluded), 0,
                    )
                    report = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
                    passed, skipped_case = report["results"]
                    self.assertEqual(passed["data"], {"assertion": "checked"})
                    self.assertEqual(skipped_case["status"], "SKIP")
                    self.assertEqual(skipped_case["detail"], "測資不足")
                    self.assertFalse(skipped_case["screenshot_enabled"])
                    self.assertEqual({item.relative_to(directory).as_posix() for item in directory.rglob("*.png")},
                                     expected_images)

    def test_failed_cases_retry_once_and_keep_separate_evidence(self):
        page = MagicMock()
        page.is_closed.return_value = False
        page.locator.return_value.is_visible.return_value = False
        page.screenshot.side_effect = lambda path, **kwargs: path.write_bytes(b"image")
        passes_on_retry = MagicMock(side_effect=[AssertionError("首次失敗"), {"checked": True}])
        fails_on_retry = MagicMock(side_effect=[AssertionError("首次失敗"), AssertionError("仍然失敗")])
        skips_on_retry = MagicMock(side_effect=[AssertionError("首次失敗"), main.CaseSkipped("測資不足")])
        skipped = MagicMock(side_effect=main.CaseSkipped("測資不足"))
        cases = (
            main.Case("recovered", "重試通過", passes_on_retry),
            main.Case("failed", "重試失敗", fails_on_retry),
            main.Case("skipped-retry", "重試略過", skips_on_retry),
            main.Case("skipped", "略過", skipped),
        )
        with (
            TemporaryDirectory() as output,
            patch.dict(main.CATEGORIES, {"reports": ("報表", cases)}),
            patch.object(main, "expect"),
            redirect_stdout(io.StringIO()),
        ):
            directory = Path(output)
            self.assertEqual(main.run_cases(page, ("reports",), directory), 1)
            report = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
            recovered, failed, retry_skipped, originally_skipped = report["results"]
            self.assertEqual(report["counts"], {"PASS": 1, "FAIL": 2, "SKIP": 1})
            self.assertEqual(recovered["status"], "PASS")
            self.assertEqual(recovered["first_attempt"]["detail"], "首次失敗")
            first = recovered["first_attempt"]["screenshot"]
            retry = recovered["screenshot"]
            self.assertNotEqual(first, retry)
            self.assertTrue((directory / first).is_file())
            self.assertTrue((directory / retry).is_file())
            self.assertEqual(failed["detail"], "仍然失敗")
            self.assertEqual(retry_skipped["retry_status"], "SKIP")
            self.assertEqual(retry_skipped["status"], "FAIL")
            self.assertNotIn("first_attempt", originally_skipped)
            self.assertEqual([action.call_count for action in (passes_on_retry, fails_on_retry, skips_on_retry, skipped)],
                             [2, 2, 2, 1])


class WebFlowTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        defaults = patch.object(web_app, "env_defaults", return_value=dict.fromkeys(web_app.ENV_FIELDS, ""))
        defaults.start()
        self.addCleanup(defaults.stop)

    def write_cli_run(self, name, age_days, results=()):
        directory = self.root / name
        directory.mkdir()
        summary = directory / web_app.SUMMARY
        summary.write_text(json.dumps({"results": list(results)}), encoding="utf-8")
        timestamp = (datetime.now(timezone.utc) - timedelta(days=age_days)).timestamp()
        os.utime(summary, (timestamp, timestamp))
        return directory

    def test_configured_container_browser_is_linked_while_waiting_for_login(self):
        address = "http://127.0.0.1:6080/vnc.html?autoconnect=true"
        with patch.dict(os.environ, {"DAM_BROWSER_VIEW_URL": address}), patch.object(web_app, "Thread"):
            client = web_app.create_app(self.root).test_client()
            client.get("/")
            with client.session_transaction() as session:
                token = session["csrf"]
            run = client.post("/runs", data={
                "csrf": token, "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa",
                "TEST_PASSWORD": "fixture-password", "category": "home",
            })
            self.assertEqual(run.status_code, 303)
            response = client.get(run.location).get_data(as_text=True)
            self.assertIn(address, response)
            self.assertIn("開啟測試瀏覽器", response)

    def write_web_run(self, name, age_days, *, finished=True):
        directory = self.root / name
        directory.mkdir()
        now = datetime.now(timezone.utc) - timedelta(days=age_days)
        metadata = {"started_at": now.isoformat()}
        if finished:
            metadata["finished_at"] = (now + timedelta(minutes=1)).isoformat()
        web_app.TestRuns.write_marker(directory, metadata)
        return directory

    def test_category_selection_starts_matching_mutation_and_spec_cases(self):
        client = web_app.create_app(self.root).test_client()
        form = client.get("/").get_data(as_text=True)
        self.assertIn('name="category"', form)
        self.assertNotIn('name="option"', form)
        self.assertIn("保留 7 天", form)
        self.assertIn('name="recipient_account"', form)
        self.assertIn('data-theme-choice="light"', form)
        self.assertIn('data-theme-choice="dark"', form)
        with client.session_transaction() as session:
            token = session["csrf"]
        with patch.object(web_app, "Thread") as thread, patch.object(web_app.subprocess, "Popen") as popen:
            request = {
                "csrf": token,
                "BASE_URL": "https://dam.test/login",
                "TEST_USERNAME": "qa",
                "TEST_PASSWORD": "test-only",
                "recipient_account": " qa-recipient@example.test ",
                "application_system": " QA System ",
                "change_password": "1",
                "TEST_CHANGE_PASSWORD": "fixture-new-password",
                "category": ["reports", "alerts", "unknown"],
            }
            self.assertEqual(client.post("/runs", data=request).status_code, 303)
            job = thread.call_args.kwargs
            job["target"](*job["args"])
        command = popen.call_args.args[0]
        self.assertEqual(command[command.index("--category"):], [
            "--category", "reports", "--category", "alerts", "--create-report", "--crud", "--dam-spec",
        ])
        environment = popen.call_args.kwargs["env"]
        self.assertEqual(environment["TEST_USERNAME"], "qa")
        self.assertEqual(environment[main.RECIPIENT_ACCOUNT_ENV], "qa-recipient@example.test")
        self.assertEqual(environment[main.APPLICATION_SYSTEM_ENV], "QA System")
        self.assertEqual(environment["TEST_CHANGE_PASSWORD"], "fixture-new-password")

    def test_screenshot_preferences_reach_worker_and_global_mode_overrides_them(self):
        for mode, enabled, expected in (
            ("configured", ["reports"], ("charts",)),
            ("none", ["reports", "charts"], ("reports", "charts")),
            ("configured", [], ("reports", "charts")),
        ):
            with self.subTest(mode=mode, enabled=enabled):
                client = web_app.create_app(self.root).test_client()
                client.get("/")
                with client.session_transaction() as session:
                    token = session["csrf"]
                with patch.object(web_app, "Thread") as thread, patch.object(web_app.subprocess, "Popen") as popen:
                    response = client.post("/runs", data={
                        "csrf": token, "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa",
                        "TEST_PASSWORD": "fixture-password", "category": ["reports", "charts"],
                        "screenshot_preferences": "1", "screenshot_category": enabled, "screenshot_mode": mode,
                    })
                    self.assertEqual(response.status_code, 303)
                    job = thread.call_args.kwargs
                    job["target"](*job["args"])
                command = popen.call_args.args[0]
                self.assertEqual(tuple(command[i + 1] for i, arg in enumerate(command)
                                       if arg == "--no-screenshot-category"), expected)

    def test_explicit_selection_saves_and_dispatches_only_cases_allowed_for_the_role(self):
        allowed = web_app.ROLE_SCOPES["security-admin"][1]
        security_cases = [
            f"{key}/{case.id}" for key, (_, cases) in main.CATEGORIES.items() if key in allowed for case in cases
        ]
        self.assertEqual(len(security_cases), 36)
        for expected in (["reports/create-report"], security_cases):
            with self.subTest(count=len(expected)):
                client = web_app.create_app(self.root).test_client()
                client.get("/")
                with client.session_transaction() as session:
                    token = session["csrf"]
                with patch.object(web_app, "Thread") as thread, patch.object(web_app.subprocess, "Popen") as popen:
                    response = client.post("/runs", data={
                        "csrf": token, "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa",
                        "TEST_PASSWORD": "fixture-password", "role": "security-admin", "category": list(main.CATEGORIES),
                        "case_preferences": "1", "case": [*expected, "system/audit-log", "reports/unknown", expected[0]],
                    })
                    self.assertEqual(response.status_code, 303)
                    job = thread.call_args.kwargs
                    job["target"](*job["args"])
                command = popen.call_args.args[0]
                self.assertEqual([command[i + 1] for i, arg in enumerate(command) if arg == "--case"], expected)
                preset = json.loads((self.root / web_app.LAST_SETTINGS).read_text(encoding="utf-8"))
                self.assertEqual(preset["case_ids"], expected)

    def test_explicit_empty_selection_does_not_fall_back_to_checked_categories(self):
        client = web_app.create_app(self.root).test_client()
        client.get("/")
        with client.session_transaction() as session:
            token = session["csrf"]
        with patch.object(web_app.TestRuns, "start") as start:
            response = client.post("/runs", data={
                "csrf": token, "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa",
                "TEST_PASSWORD": "fixture-password", "category": "home", "case_preferences": "1",
            })
        self.assertEqual(response.status_code, 400)
        self.assertIn("請至少選取一項測試案例。", response.get_data(as_text=True))
        start.assert_not_called()

    def test_report_range_is_dispatched_and_restored_only_for_the_report_spec_case(self):
        client = web_app.create_app(self.root).test_client()
        client.get("/")
        with client.session_transaction() as session:
            token = session["csrf"]
        form = {
            "csrf": token, "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa", "TEST_PASSWORD": "fixture-password",
            "case_preferences": "1", "case": main.REPORT_SPEC_CASE_ID,
            "report_start": "2026-12-29T10:00", "report_end": "2026-12-29T11:00",
        }
        with patch.object(web_app, "Thread") as worker, patch.object(web_app.subprocess, "Popen") as popen:
            response = client.post("/runs", data={**form, "report_end": ""})
            self.assertEqual(response.status_code, 400)
            self.assertIn("請同時填寫報表的開始時間與結束時間。", response.get_data(as_text=True))
            worker.assert_not_called()

            self.assertEqual(client.post("/runs", data=form).status_code, 303)
            job = worker.call_args.kwargs
            job["target"](*job["args"])
            command = popen.call_args.args[0]
            self.assertEqual(command[command.index("--report-start") + 1], form["report_start"])
            self.assertEqual(command[command.index("--report-end") + 1], form["report_end"])
            settings = json.loads((self.root / web_app.LAST_SETTINGS).read_text(encoding="utf-8"))
            self.assertEqual((settings["report_start"], settings["report_end"]), (form["report_start"], form["report_end"]))

            self.assertEqual(client.post("/runs", data={**form, "case": "reports/sql-preset"}).status_code, 303)
            other_job = worker.call_args.kwargs
            other_job["target"](*other_job["args"])
            self.assertNotIn("--report-start", popen.call_args.args[0])

    def test_last_settings_survive_restart_without_passwords(self):
        client = web_app.create_app(self.root).test_client()
        empty = client.get("/").get_data(as_text=True)
        self.assertIn('id="apply-last-settings" disabled', empty)
        with client.session_transaction() as session:
            token = session["csrf"]
        with patch.object(web_app, "Thread"):
            response = client.post("/runs", data={
                "csrf": token, "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa",
                "COMPANY_NAME": "abc.com", "TEST_PASSWORD": "fixture-password", "change_password": "1",
                "TEST_CHANGE_PASSWORD": "fixture-new", "category": ["reports", "alerts"],
                "screenshot_preferences": "1", "screenshot_category": ["reports"], "screenshot_mode": "none",
                "recipient_account": "qa@abc.com", "application_system": "QA System",
            })
        self.assertEqual(response.status_code, 303)
        preset = (self.root / web_app.LAST_SETTINGS).read_text(encoding="utf-8")
        self.assertNotIn("fixture-password", preset)
        self.assertNotIn("fixture-new", preset)
        self.assertEqual(json.loads(preset), {
            "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa", "COMPANY_NAME": "abc.com",
            "role": "", "change_password": True, "categories": ["reports", "alerts"], "screenshot_categories": [],
            "recipient_account": "qa@abc.com", "application_system": "QA System",
        })
        fresh = web_app.create_app(self.root).test_client().get("/").get_data(as_text=True)
        self.assertIn("QA System", fresh)
        self.assertNotIn('id="apply-last-settings" disabled', fresh)

    def test_submission_only_runs_categories_allowed_for_the_selected_role(self):
        client = web_app.create_app(self.root).test_client()
        client.get("/")
        with client.session_transaction() as session:
            token = session["csrf"]
        cases = {
            "system-admin": ["home", "dashboards", "events", "system"],
            "security-admin": [
                "home", "dashboards", "reports", "charts", "classification", "regulations", "alerts", "events", "approval",
            ],
            "auditor": ["home", "dashboards", "reports", "charts", "events"],
            "user": ["home", "dashboards", "reports", "charts", "events"],
        }
        for role, expected in cases.items():
            with self.subTest(role=role), patch.object(web_app.TestRuns, "start", return_value="role-test") as start:
                response = client.post("/runs", data={
                    "csrf": token, "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa",
                    "TEST_PASSWORD": "fixture-password", "role": role, "category": list(main.CATEGORIES),
                    "recipient_account": "qa@example.test", "application_system": "QA System",
                })
                self.assertEqual(response.status_code, 303)
                environment, categories = start.call_args.args
                self.assertEqual(categories, expected)
                self.assertEqual(environment[main.RECIPIENT_ACCOUNT_ENV], "qa@example.test" if "alerts" in expected else "")
                self.assertEqual(environment[main.APPLICATION_SYSTEM_ENV], "QA System" if "alerts" in expected else "")

    def test_submission_requires_a_valid_role_and_an_allowed_category(self):
        client = web_app.create_app(self.root).test_client()
        client.get("/")
        with client.session_transaction() as session:
            token = session["csrf"]
        for role, message in (
            ("unknown", "請選擇有效的測試角色。"),
            ("system-admin", "請至少選取一個測試分類。"),
        ):
            with self.subTest(role=role), patch.object(web_app.TestRuns, "start") as start:
                response = client.post("/runs", data={
                    "csrf": token, "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa",
                    "TEST_PASSWORD": "fixture-password", "role": role, "category": ["charts", "reports"],
                })
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.get_data(as_text=True))
                start.assert_not_called()

    def test_selected_change_password_requires_an_explicit_new_password(self):
        client = web_app.create_app(self.root).test_client()
        client.get("/")
        with client.session_transaction() as session:
            token = session["csrf"]
        defaults = {
            "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa",
            "TEST_PASSWORD": "fixture-password", "TEST_CHANGE_PASSWORD": "env-password",
            "COMPANY_NAME": "abc.com",
        }
        with (
            patch.object(web_app, "env_defaults", return_value=defaults),
            patch.object(web_app.TestRuns, "start") as start,
        ):
            response = client.post("/runs", data={
                "csrf": token, "category": "alerts", "change_password": "1",
                "TEST_CHANGE_PASSWORD": "   ", "application_system": "QA System",
            })
        self.assertEqual(response.status_code, 400)
        self.assertIn("請填寫變更用密碼", response.get_data(as_text=True))
        self.assertIn('value="QA System"', response.get_data(as_text=True))
        start.assert_not_called()

    def test_recipient_field_reappears_with_value_on_validation_error(self):
        client = web_app.create_app(self.root).test_client()
        client.get("/")
        with client.session_transaction() as session:
            token = session["csrf"]
        response = client.post("/runs", data={
            "csrf": token, "category": "alerts", "recipient_account": "qa@example.test",
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('value="qa@example.test"', response.get_data(as_text=True))

    def test_default_password_reuse_requires_the_same_company(self):
        client = web_app.create_app(self.root).test_client()
        defaults = {
            "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa",
            "TEST_PASSWORD": "fixture-password", "TEST_CHANGE_PASSWORD": "",
            "COMPANY_NAME": "abc.com",
        }
        with (
            patch.object(web_app, "env_defaults", return_value=defaults),
            patch.object(web_app.TestRuns, "start", return_value="domain-test") as start,
        ):
            form = client.get("/").get_data(as_text=True)
            self.assertIn('name="COMPANY_NAME" type="text" value="abc.com"', form)
            self.assertIn("已讀到環境密碼", form)
            self.assertNotIn(defaults["TEST_PASSWORD"], form)
            with client.session_transaction() as session:
                token = session["csrf"]
            fields = {
                "csrf": token, "category": "home", "BASE_URL": defaults["BASE_URL"],
                "TEST_USERNAME": "qa", "COMPANY_NAME": "other.test",
            }
            mismatch = client.post("/runs", data=fields)
            self.assertEqual(mismatch.status_code, 400)
            self.assertIn("站台來源、帳號或網域與環境預設不同", mismatch.get_data(as_text=True))
            start.assert_not_called()
            fields["COMPANY_NAME"] = "abc.com"
            self.assertEqual(client.post("/runs", data=fields).status_code, 303)
            self.assertEqual(start.call_args.args[0]["COMPANY_NAME"], "abc.com")
            self.assertEqual(start.call_args.args[0]["TEST_PASSWORD"], defaults["TEST_PASSWORD"])

    def test_login_domain_failure_reason_appears_in_the_run_detail(self):
        runs = web_app.TestRuns(self.root)
        run = self.root / "missing-company"
        run.mkdir()
        runs.phase = "starting"
        message = f"{main.LOGIN_DOMAIN_ERROR}。找不到「other.test」。"
        with patch.object(web_app.subprocess, "Popen") as popen:
            popen.return_value.__enter__.return_value.stdout = [f"測試執行中止。{message}\n"]
            runs.execute(run, {"categories": ["home"]}, {})
        response = web_app.create_app(self.root).test_client().get("/runs/missing-company")
        self.assertIn(message, response.get_data(as_text=True))

    def test_cleanup_removes_expired_records_and_their_screenshots(self):
        old_run = self.write_cli_run("old-cli", 8)
        (old_run / "case.png").write_bytes(b"screenshot")
        expired_web = self.write_web_run("old-web", 8)
        recent = self.write_cli_run("recent-cli", 6)
        running = self.write_web_run("in-progress", 8, finished=False)
        other = self.root / "reference-photos"
        other.mkdir()
        (other / web_app.SUMMARY).write_text('{"notes": []}', encoding="utf-8")

        client = web_app.create_app(self.root).test_client()
        self.assertFalse(old_run.exists())
        self.assertFalse(expired_web.exists())
        self.assertTrue(recent.is_dir())
        self.assertTrue(running.is_dir())
        self.assertTrue(other.is_dir())
        late = self.write_cli_run("expired-after-startup", 9)
        self.assertEqual(client.get("/").status_code, 200)
        self.assertFalse(late.exists())
        self.assertEqual(client.get("/runs/old-cli").status_code, 404)

    def test_retention_override_and_active_run_guard(self):
        retained = self.write_cli_run("ten-days", 10)
        expired = self.write_web_run("sixteen-days", 16)
        active = self.write_cli_run("active", 16)
        runs = web_app.TestRuns(self.root, retention_days=14)
        runs.active_id = active.name
        runs.prune_history()
        self.assertTrue(retained.is_dir())
        self.assertFalse(expired.exists())
        self.assertTrue(active.is_dir())

    def test_frozen_web_runner_invokes_the_executable_as_worker(self):
        exe = self.root / "DAM-Test.exe"
        run = self.root / "latest"
        run.mkdir()
        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", str(exe)),
            patch.object(web_app.subprocess, "Popen") as popen,
        ):
            web_app.TestRuns(self.root).execute(run, {"categories": ["home"]}, {})
        self.assertEqual(popen.call_args.args[0], [
            str(exe), "--run-tests", "--output", str(run), "--category", "home",
        ])
        self.assertEqual(popen.call_args.kwargs["cwd"], self.root.resolve())

    def test_skip_reason_and_screenshot_are_visible_in_run_detail(self):
        reason = "測資不足，固定時段沒有 SQL 紀錄"
        directory = self.write_cli_run("skipped", 1, [{
            "id": "reports/dam-report-filters", "status": "SKIP", "detail": reason, "screenshot": "case.png",
        }])
        (directory / "case.png").write_bytes(b"screenshot")
        client = web_app.create_app(self.root).test_client()
        detail = client.get("/runs/skipped").get_data(as_text=True)
        self.assertRegex(detail, rf"<summary>\s*{reason}\s*</summary>")
        self.assertIn("/runs/skipped/images/case.png", detail)
        with client.get("/runs/skipped/images/case.png") as response:
            self.assertEqual(response.data, b"screenshot")


if __name__ == "__main__":
    unittest.main()
