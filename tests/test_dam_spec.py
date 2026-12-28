import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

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
