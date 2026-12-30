import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import dam_spec
from dam_spec import Snapshot, expected_ids, intersection_sample, samples, verify_result
from main import CaseSkipped, SaveChangeFailed, chart_count_groups, checked_response


class QueryResponseTests(unittest.TestCase):
    def test_http_200_with_partial_shard_failure_fails(self):
        response = SimpleNamespace(
            ok=True, status=200, headers={"content-type": "application/json; charset=utf-8"},
            json=lambda: {"data": {"_shards": {"failed": 1}}},
        )
        with self.assertRaisesRegex(AssertionError, "分片查詢失敗"):
            checked_response(response, "報表查詢", require_json=True)

    def test_http_200_with_search_error_fails(self):
        response = SimpleNamespace(
            ok=True, status=200, headers={"content-type": "application/json"},
            json=lambda: {"result": {"error": {"reason": "all shards failed"}}},
        )
        with self.assertRaisesRegex(AssertionError, "all shards failed"):
            checked_response(response, "報表查詢", require_json=True)

    def test_http_error_with_json_body_preserves_reason(self):
        response = SimpleNamespace(
            ok=False, status=500, headers={"content-type": "application/json"},
            json=lambda: {"message": "all shards failed"},
        )
        with self.assertRaisesRegex(AssertionError, "HTTP 500.*all shards failed"):
            checked_response(response, "報表查詢", require_json=True)

    def test_query_treats_login_html_as_failure(self):
        response = SimpleNamespace(ok=True, status=200, headers={"content-type": "text/html"})
        with self.assertRaisesRegex(AssertionError, "預期為 JSON"):
            checked_response(response, "報表查詢", require_json=True)

    def test_zero_hits_is_valid_query_result(self):
        payload = {"hits": [], "count": 0}
        response = SimpleNamespace(
            ok=True, status=200, headers={"content-type": "application/json"}, json=lambda: payload,
        )
        self.assertEqual(checked_response(response, "報表查詢", require_json=True), payload)


class ReportPaginationTests(unittest.TestCase):
    def test_report_refresh_sets_and_waits_for_the_page_size_before_querying(self):
        for current_size in ("50", "1000"):
            with self.subTest(current_size=current_size):
                self.check_report_refresh(current_size)

    def check_report_refresh(self, current_size):
        page, area, result = MagicMock(), MagicMock(), MagicMock()
        size = area.locator.return_value.get_by_role.return_value
        size.inner_text.return_value = current_size
        option = page.get_by_role.return_value.get_by_role.return_value

        def query(*_):
            if current_size == "1000":
                size.click.assert_not_called()
                option.click.assert_not_called()
            else:
                size.click.assert_called_once_with()
                option.click.assert_called_once_with()
                expect.return_value.to_have_text.assert_called_once_with("1000")
                expect.return_value.to_have_count.assert_called_once_with(0, timeout=20_000)
            return {"count": 20}

        with (
            patch.object(dam_spec.ui, "content", return_value=area),
            patch.object(dam_spec.ui, "report_grid"),
            patch.object(dam_spec.ui, "expect") as expect,
            patch.object(dam_spec.ui, "refresh_query", side_effect=query),
        ):
            self.assertEqual(dam_spec.ui.refresh_report(page, result), {"count": 20})


class ReportResultTests(unittest.TestCase):
    def setUp(self):
        self.base = Snapshot(4, {"a": {"PORT": "123"}, "b": {"PORT": "124"}, "c": {"PORT": ""}, "d": {}})

    def test_equal_count_with_different_records_fails(self):
        with self.assertRaisesRegex(AssertionError, "缺少 1 筆.*多出 1 筆"):
            verify_result(Snapshot(1, {"b": {}}), {"a"})

    def test_exclusion_uses_only_records_with_a_value(self):
        self.assertEqual(samples(self.base, "PORT"), ("123", "124"))
        self.assertEqual(expected_ids(self.base, "PORT", "123", equal=True), {"a"})
        self.assertEqual(expected_ids(self.base, "PORT", "123", equal=False), {"b"})
        result = verify_result(Snapshot(2, {"b": {}, "c": {}}), {"b"}, ignore={"c", "d"})
        self.assertEqual(result["verified_total"], 1)
        self.assertEqual(result["report_total"], 2)

    def test_absent_or_single_value_is_insufficient(self):
        for baseline in (Snapshot(0, {}), Snapshot(1, {"a": {"PORT": "123"}})):
            with self.subTest(baseline=baseline):
                with self.assertRaisesRegex(CaseSkipped, "測資不足"):
                    samples(baseline, "PORT")

    def test_intersection_requires_independent_and_shared_matches(self):
        baseline = Snapshot(3, {
            "a": {"port": "1521", "user": "a"},
            "b": {"port": "1521", "user": "b"},
            "c": {"port": "1522", "user": "a"},
        })
        self.assertEqual(intersection_sample(baseline, ["user"], "port", {"a", "b"}), ("user", "a", {"a", "c"}))
        with self.assertRaisesRegex(CaseSkipped, "測資不足"):
            intersection_sample(baseline, ["user"], "port", {"a"})


class ReportBaselineTests(unittest.TestCase):
    def test_absolute_end_uses_the_to_control_and_keeps_an_already_selected_end(self):
        start, end = "2026/12/29 11:02", "2026/12/29 11:08"
        for current_end in ("2026/12/29 14:59", end):
            with self.subTest(current_end=current_end):
                page, area = MagicMock(), MagicMock()
                end_control = page.locator.return_value
                end_control.inner_text.return_value = current_end
                field = MagicMock()
                page.get_by_role.side_effect = lambda role, **kwargs: field if role == "textbox" else MagicMock()
                with patch.object(dam_spec.ui, "content", return_value=area), patch.object(dam_spec.ui, "expect") as expect:
                    self.assertEqual(dam_spec.ui.select_report_range(
                        page, timedelta(minutes=6), end=end, absolute_end=True,
                    ), (start, end))

                page.locator.assert_called_once_with('button[value="to"]:visible')
                self.assertIn(call(end_control), expect.call_args_list)
                expect.return_value.to_have_text.assert_called_once_with(end)
                self.assertEqual(end_control.click.call_count, int(current_end != end))
                expected_values = [start, end] if current_end != end else [start]
                self.assertEqual(field.fill.call_args_list, [call(value) for value in expected_values])

    def test_oversized_query_stops_before_reading_the_report_rows(self):
        limit = dam_spec.REPORT_ROW_LIMIT
        with (
            patch.object(dam_spec.ui, "report_grid"),
            patch.object(dam_spec.ui, "refresh_report", return_value={"count": limit}),
            patch.object(dam_spec.ui, "content") as content,
        ):
            with self.assertRaises(dam_spec.ReportRowLimitExceeded) as error:
                dam_spec.read_report(MagicMock(), collect_values=True, max_rows=limit - 1)
        self.assertEqual(error.exception.total, limit)
        content.assert_not_called()

    def test_baseline_selects_and_reopens_a_nonempty_window_below_the_limit(self):
        limit = dam_spec.REPORT_ROW_LIMIT
        for counts in (
            {15: limit * 2, 7: limit, 3: limit - 1},
            {15: limit * 2, 7: 0, 11: limit // 2},
            {15: 0, 1440: limit * 2, 727: limit - 1},
        ):
            with self.subTest(counts=counts):
                self.check_baseline(counts)

    def test_baseline_reports_the_reason_if_no_window_is_usable(self):
        limit = dam_spec.REPORT_ROW_LIMIT
        self.check_baseline({15: limit * 2, 7: limit + 200, 3: limit + 100, 1: limit}, skip=f"1 分鐘，共 {limit} 筆")
        self.check_baseline({15: 0, 1440: 0}, skip="測資不足.*沒有紀錄")

    def test_requested_absolute_range_bounds_every_query_and_does_not_expand_when_empty(self):
        limit = dam_spec.REPORT_ROW_LIMIT
        end = datetime(2026, 12, 28, 0, 15)
        self.check_baseline(
            {60: limit * 4, 30: limit * 2, 15: 0, 22: limit - 1},
            requested_range=(end - timedelta(hours=1), end),
        )
        self.check_baseline(
            {15: 0}, skip="測資不足.*沒有紀錄", requested_range=(end - timedelta(minutes=15), end),
        )

    def check_baseline(self, counts, *, skip=None, requested_range=None):
        page = MagicMock()
        fixture = MagicMock()
        attempts = []
        end_time = datetime(2026, 12, 28, 0, 15)
        end_label = end_time.strftime(dam_spec.ui.DATE_FORMAT)
        candidates = iter(counts.items())

        def select_range(_, duration, *, end=None, absolute_end=False):
            self.assertEqual(end, end_label if attempts or requested_range else None)
            self.assertEqual(absolute_end, requested_range is not None)
            if requested_range:
                self.assertGreaterEqual(end_time - duration, requested_range[0])
            return (end_time - duration).strftime(dam_spec.ui.DATE_FORMAT), end_label

        accepted_total = list(counts.values())[-1]
        accepted = Snapshot(accepted_total, {str(i): {} for i in range(accepted_total)})

        def read_report(_, *, collect_values=False, max_rows=dam_spec.REPORT_ROW_LIMIT):
            if not collect_values:
                return accepted
            self.assertEqual(max_rows, dam_spec.REPORT_ROW_LIMIT - 1)
            _, count = next(candidates)
            if count > max_rows:
                raise dam_spec.ReportRowLimitExceeded(count, max_rows)
            return accepted if count else Snapshot(0, {})

        with (
            patch.object(dam_spec.ui, "select_report_page_size") as page_size,
            patch.object(dam_spec.ui, "select_report_range", side_effect=select_range),
            patch.object(dam_spec, "read_report", side_effect=read_report),
            patch.object(dam_spec, "save_report") as save,
            patch.object(dam_spec, "expect") as expect,
        ):
            if skip:
                with self.assertRaisesRegex(CaseSkipped, skip):
                    dam_spec.fixed_baseline(page, fixture, attempts, requested_range=requested_range)
                save.assert_not_called()
                fixture.open.assert_not_called()
            else:
                total, start, end = dam_spec.fixed_baseline(page, fixture, attempts, requested_range=requested_range)
                self.assertEqual(total, accepted)
                self.assertEqual((start, end), (attempts[-1]["start"], end_label))
                save.assert_called_once_with(page)
                fixture.open.assert_called_once_with(page)
                expect.return_value.to_be_visible.assert_called_once()
        self.assertEqual([(attempt["minutes"], attempt["count"]) for attempt in attempts], list(counts.items()))
        self.assertTrue(all(attempt["end"] == end_label for attempt in attempts))
        page_size.assert_called_once_with(page)


class ChartCountTests(unittest.TestCase):
    def setUp(self):
        self.body = {"result": {
            "chart": {"category": ["qa_reader", "qa_writer"], "series": [{"data": [2, 3]}]},
            "table": {
                "columns": [{"field": "db_user"}, {"field": "count"}],
                "rows": [{"db_user": "qa_reader", "count": 2}, {"db_user": "qa_writer", "count": 3}],
            },
        }}

    def test_matches_each_group_regardless_of_table_order(self):
        self.body["result"]["table"]["rows"].reverse()
        self.body["result"]["table"]["columns"].reverse()
        self.assertEqual(chart_count_groups(self.body), ("db_user", "count", {"qa_reader": 2, "qa_writer": 3}))

    def test_equal_total_does_not_hide_incorrect_group_counts(self):
        self.body["result"]["chart"]["series"][0]["data"] = [3, 2]
        with self.assertRaisesRegex(AssertionError, "分組筆數不符"):
            chart_count_groups(self.body)

    def test_empty_result_is_skipped_and_invalid_response_fails(self):
        with self.assertRaisesRegex(CaseSkipped, "測資不足"):
            chart_count_groups({"result": {"table": {"rows": []}, "chart": {"category": [], "series": []}}})
        with self.assertRaisesRegex(CaseSkipped, "測資不足"):
            chart_count_groups({"result": {"chart": {"category": [], "series": []}}})
        with self.assertRaisesRegex(AssertionError, "缺少資料表格列"):
            chart_count_groups({"result": {"chart": {"category": ["qa_reader"], "series": [{"data": [2]}]}}})


class DatasetValueTests(unittest.TestCase):
    def test_fields_with_only_predefined_values_use_the_available_data_list(self):
        for group, field, value in (
            ("事", "SQL 執行狀態", "成功"),
            ("時", "SQL 執行時間的星期", "星期二"),
            ("時", "警戒時段", "測試時段"),
        ):
            with self.subTest(field=field):
                page, area = MagicMock(), MagicMock()
                with (
                    patch.object(dam_spec.ui, "expect") as expect,
                    patch.object(dam_spec.ui, "select_available_dataset_value") as select,
                ):
                    dam_spec.ui.add_dataset_value(page, area, value, field_name=field, group=group)
                expect.return_value.to_have_text.assert_called_once_with(field)
                select.assert_called_once_with(page, area, value, field_name=field)
                area.get_by_role.assert_not_called()


class ReferencedDatasetTests(unittest.TestCase):
    def test_conflict_requires_verifying_the_original_field_and_reference(self):
        dataset = SimpleNamespace(open=MagicMock(), endpoint="/api/valueSet")
        condition = MagicMock()
        page = MagicMock()
        area = MagicMock()
        with (
            patch.object(dam_spec.ui, "content", return_value=area),
            patch.object(dam_spec.ui, "choose_dataset_field"),
            patch.object(dam_spec.ui, "save_change", side_effect=SaveChangeFailed("PUT", dataset.endpoint, 409)),
            patch.object(dam_spec, "check_filter_set_contents") as reference,
            patch.object(dam_spec, "expect") as expect,
        ):
            result = dam_spec.check_referenced_field_change(page, dataset, condition, "原欄位", ["替代欄位"])
        self.assertEqual(result, {"referenced_field_locked": True, "http_status": 409})
        self.assertEqual(dataset.open.call_count, 2)
        expect.return_value.to_have_text.assert_called_once_with("原欄位")
        reference.assert_called_once_with(page, condition, dataset)


if __name__ == "__main__":
    unittest.main()
