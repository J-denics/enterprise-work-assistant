import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.evaluate import check_traceability, evaluate_single_predictions, load_csv_rows, main


def write_csv(path, rows, fields=None):
    fields = fields or list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def ground_truth():
    return {
        "C1": {"case_id": "C1", "label": "중복", "split": "test",
               "req_a_id": "A", "req_b_id": "B", "req_a_text": "요구사항 A", "req_b_text": "요구사항 B"},
        "C2": {"case_id": "C2", "label": "무관", "split": "test",
               "req_a_id": "C", "req_b_id": "D", "req_a_text": "요구사항 C", "req_b_text": "요구사항 D"},
    }


class EvaluationTests(unittest.TestCase):
    def evaluate(self, rows, gt=None):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "pred.csv"
            write_csv(path, rows)
            return evaluate_single_predictions(gt or ground_truth(), path)

    def test_missing_and_invalid_labels_remain_in_denominator(self):
        result = self.evaluate([{"case_id": "C1", "pred_label": "중복"}])
        self.assertEqual(result["accuracy"], 0.5)
        self.assertEqual(result["per_class"]["무관"]["unpredicted_count"], 1)
        self.assertFalse(result["is_complete"])
        result = self.evaluate([{"case_id": "C1", "pred_label": ""},
                                {"case_id": "C2", "pred_label": "무관"}])
        self.assertEqual(result["accuracy"], 0.5)
        self.assertEqual(result["error_cases"][0]["pred_label"], "[INVALID_JSON_OR_EMPTY]")
        result = self.evaluate([{"case_id": "C1", "pred_label": "", "status": "error", "error": "JSON parsing failed"},
                                {"case_id": "C2", "pred_label": "무관", "status": "ok", "error": ""}])
        self.assertEqual(result["error_cases"][0]["pred_label"], "[INVALID_JSON_OR_EMPTY]")
        self.assertEqual(result["accuracy"], 0.5)

    def test_ambiguous_or_broken_csv_is_rejected_instead_of_scored(self):
        cases = (
            ("case_id,pred_label,pred_label\nC1,무관,중복\n", "중복된 헤더"),
            ("case_id,,pred_label\nC1,x,중복\n", "헤더가 비어"),
            ("case_id,pred_label\nC1,중복,unexpected\n", "열 개수"),
            ("case_id,pred_label\nC1\n", "열 개수"),
            ('case_id,pred_label\nC1,"중복\n', "CSV 형식"),
            ('case_id,pred_label\nC1,"중복"trailing\n', "CSV 형식"),
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "malformed.csv"
            for content, message in cases:
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, message):
                        load_csv_rows(path)

    def test_csv_reader_keeps_quoted_multiline_text_and_empty_cells(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "valid.csv"
            rows = [{"case_id": "C1", "pred_label": "", "pred_reason": '본문, "인용"\n다음 줄'}]
            write_csv(path, rows)
            _, actual = load_csv_rows(path)
            self.assertEqual(actual, rows)

    def test_cli_output_paths_cannot_overwrite_any_input_or_each_other(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            paths = {name: folder / name for name in ("gt.csv", "pred.csv", "base.csv", "ft.csv", "req.json", "groups.csv")}
            write_csv(paths["gt.csv"], list(ground_truth().values()))
            predictions = [{"case_id": "C1", "pred_label": "중복"}, {"case_id": "C2", "pred_label": "무관"}]
            for name in ("pred.csv", "base.csv", "ft.csv"):
                write_csv(paths[name], predictions)
            paths["req.json"].write_text('[{"req_id":"A"}]', encoding="utf-8")
            write_csv(paths["groups.csv"], [{"req_ids": "A"}])
            snapshots = {path: path.read_bytes() for path in paths.values()}
            common = ["evaluate", "--gt", str(paths["gt.csv"]), "--req", str(paths["req.json"]),
                      "--final_results", str(paths["groups.csv"])]
            for single in (True, False):
                prediction_args = (["--pred", str(paths["pred.csv"])] if single else
                                   ["--base_pred", str(paths["base.csv"]), "--ft_pred", str(paths["ft.csv"])])
                protected_names = ("gt.csv", "req.json", "groups.csv", "pred.csv") if single else (
                    "gt.csv", "req.json", "groups.csv", "base.csv", "ft.csv")
                for target in protected_names:
                    for option in ("--error_out", "--report_out"):
                        with self.subTest(single=single, target=target, option=option):
                            argv = [*common, *prediction_args, "--error_out", str(folder / "errors.csv"),
                                    "--report_out", str(folder / "report.json"), option, str(paths[target])]
                            with patch("sys.argv", argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                                main()
                            self.assertEqual(raised.exception.code, 2)
                            self.assertEqual({path: path.read_bytes() for path in snapshots}, snapshots)
            same = folder / "shared.csv"
            argv = [*common, "--pred", str(paths["pred.csv"]), "--error_out", str(same), "--report_out", str(same)]
            with patch("sys.argv", argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                main()
            self.assertEqual(raised.exception.code, 2)
            self.assertFalse(same.exists())
            self.assertFalse((folder / "errors.csv").exists())
            self.assertFalse((folder / "report.json").exists())

    def test_error_status_cannot_count_as_correct_even_with_a_valid_label(self):
        result = self.evaluate([{"case_id": "C1", "pred_label": "중복", "status": "error", "error": "incomplete output"},
                                {"case_id": "C2", "pred_label": "무관", "status": "ok", "error": ""}])
        self.assertEqual(result["accuracy"], 0.5)
        self.assertEqual(result["valid_count"], 1)
        self.assertFalse(result["is_complete"])
        self.assertEqual(result["failed_pred_ids"], ["C1"])
        self.assertIn("incomplete output", result["error_cases"][0]["pred_reason"])

    def test_duplicate_predictions_are_invalid_independent_of_row_order(self):
        first = {"case_id": "C1", "pred_label": "중복"}
        second = {"case_id": "C1", "pred_label": "무관"}
        other = {"case_id": "C2", "pred_label": "무관"}
        for rows in ([first, second, other], [second, first, other], [first, first, other]):
            with self.subTest(rows=rows):
                result = self.evaluate(rows)
                self.assertEqual(result["accuracy"], 0.5)
                self.assertEqual(result["valid_count"], 1)
                self.assertEqual(result["duplicate_pred_ids"], ["C1"])
                self.assertFalse(result["is_complete"])
                self.assertEqual(result["error_cases"][0]["pred_label"], "[DUPLICATE]")

    def test_same_case_id_with_different_source_is_not_scored(self):
        gold = ground_truth()
        for field in ("req_a_id", "req_b_id", "req_a_text", "req_b_text"):
            with self.subTest(field=field):
                first = {**gold["C1"], "pred_label": "중복", field: "다른 원문"}
                second = {**gold["C2"], "pred_label": "무관"}
                result = self.evaluate([first, second], gold)
                self.assertEqual(result["accuracy"], 0.5)
                self.assertFalse(result["is_complete"])
                self.assertEqual(result["source_mismatch_ids"], ["C1"])
                self.assertIn(field, result["error_cases"][0]["pred_reason"])

    def test_minimal_csv_and_fast_mode_without_explanations_are_supported(self):
        minimal = [{"case_id": "C1", "pred_label": "중복"}, {"case_id": "C2", "pred_label": "무관"}]
        self.assertEqual(self.evaluate(minimal)["accuracy"], 1.0)
        fast = [{**row, "status": "ok", "pred_reason": "", "pred_diff_conditions": "",
                 "response_format": "label_prefix", "explanation_status": "not_requested"} for row in minimal]
        self.assertTrue(self.evaluate(fast)["is_complete"])

    def test_successful_rerun_replaces_stale_error_csv_with_header_only(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            gt, pred, errors, report = (folder / name for name in ("gt.csv", "pred.csv", "errors.csv", "report.json"))
            write_csv(gt, list(ground_truth().values()))
            write_csv(pred, [{"case_id": "C1", "pred_label": "無効"}, {"case_id": "C2", "pred_label": "무관"}])
            argv = ["evaluate", "--gt", str(gt), "--pred", str(pred), "--error_out", str(errors), "--report_out", str(report)]
            with patch("sys.argv", argv), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(), 0)
            with errors.open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual(len(list(csv.DictReader(stream))), 1)
            write_csv(pred, [{"case_id": "C1", "pred_label": "중복"}, {"case_id": "C2", "pred_label": "무관"}])
            with patch("sys.argv", argv), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(), 0)
            with errors.open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual(list(csv.DictReader(stream)), [])
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["model"]["accuracy"], 1.0)

    def test_traceability_requires_each_source_id_exactly_once(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source, result = folder / "requirements.json", folder / "groups.csv"
            source.write_text(json.dumps([{"req_id": "A"}, {"req_id": "B"}]), encoding="utf-8-sig")
            for groups, expected in (([{"req_ids": "A|B"}], True),
                                     ([{"req_ids": "A|B"}, {"req_ids": "A"}], False),
                                     ([{"req_ids": "A|A|B"}], False),
                                     ([{"req_ids": "A|B"}, {"req_ids": ""}], False),
                                     ([{"req_ids": "A|B|UNKNOWN"}], False),
                                     ([], False)):
                with self.subTest(groups=groups):
                    write_csv(result, groups, fields=["req_ids"])
                    with contextlib.redirect_stdout(io.StringIO()):
                        report = check_traceability(source, result)
                    self.assertEqual(report["is_complete"], expected)

    def test_traceability_rejects_empty_or_invalid_sources_and_flags_duplicate_ids(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source, result = folder / "requirements.json", folder / "groups.csv"
            write_csv(result, [{"req_ids": "A"}])
            for rows in ([], [None], [{"req_id": ""}], [{"req_id": 1}], {"requirements": {"req_id": "A"}}):
                with self.subTest(rows=rows):
                    source.write_text(json.dumps(rows), encoding="utf-8")
                    with self.assertRaises(ValueError), contextlib.redirect_stdout(io.StringIO()):
                        check_traceability(source, result)
            source.write_text(json.dumps([{"req_id": "A"}, {"req_id": "A"}]), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                report = check_traceability(source, result)
            self.assertFalse(report["is_complete"])
            self.assertEqual(report["duplicate_source_ids"], ["A"])

    def test_traceability_failure_is_reported_and_cli_returns_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            gt, pred, errors, report, source, result = (
                folder / name for name in ("gt.csv", "pred.csv", "errors.csv", "report.json", "requirements.json", "groups.csv"))
            write_csv(gt, list(ground_truth().values()))
            write_csv(pred, [{"case_id": "C1", "pred_label": "중복"}, {"case_id": "C2", "pred_label": "무관"}])
            source.write_text(json.dumps([{"req_id": "A"}, {"req_id": "B"}]), encoding="utf-8")
            write_csv(result, [{"req_ids": "A"}])
            argv = ["evaluate", "--gt", str(gt), "--pred", str(pred), "--error_out", str(errors),
                    "--report_out", str(report), "--req", str(source), "--final_results", str(result)]
            with patch("sys.argv", argv), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(), 1)
            self.assertFalse(json.loads(report.read_text(encoding="utf-8"))["traceability"]["is_complete"])


if __name__ == "__main__":
    unittest.main()
