import argparse
import sys
import webbrowser

from werkzeug.serving import make_server

from web_app import DEFAULT_RETENTION_DAYS, create_app


def main() -> int:
    arguments = sys.argv[1:]
    if arguments[:1] == ["--run-tests"]:
        from main import main as run_tests

        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        return run_tests(arguments[1:])

    parser = argparse.ArgumentParser(description="DAM+ 本機自動化測試台")
    parser.add_argument("--retention-days", type=int, default=DEFAULT_RETENTION_DAYS)
    parser.add_argument("--no-browser", action="store_true", help="啟動測試台並在終端機顯示網址")
    args = parser.parse_args(arguments)
    if args.retention_days < 1:
        parser.error("--retention-days 必須大於 0")

    app = create_app(retention_days=args.retention_days)
    with make_server("127.0.0.1", 0, app, threaded=True) as server:
        address = f"http://127.0.0.1:{server.server_port}/"
        print(f"DAM+ 自動化測試台 {address}", flush=True)
        print("測試期間請保持此視窗開啟。按 Ctrl+C 可關閉測試台。", flush=True)
        if not args.no_browser:
            try:
                webbrowser.open(address)
            except (OSError, webbrowser.Error):
                print(f"請在瀏覽器開啟 {address}", flush=True)
        server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
