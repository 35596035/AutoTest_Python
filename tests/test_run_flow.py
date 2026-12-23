import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import main
import launcher
import web_app


class CommandLineTests(unittest.TestCase):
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

    def test_selected_change_password_requires_an_explicit_new_password(self):
        client = web_app.create_app(self.root).test_client()
        client.get("/")
        with client.session_transaction() as session:
            token = session["csrf"]
        defaults = {
            "BASE_URL": "https://dam.test/login", "TEST_USERNAME": "qa",
            "TEST_PASSWORD": "fixture-password", "TEST_CHANGE_PASSWORD": "env-password",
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
