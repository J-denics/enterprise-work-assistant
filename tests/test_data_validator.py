import csv
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.data_validator import load_requirements, main, validate_pairs_csv


def requirement(req_id, text=None):
    return dict(req_id=req_id, doc_name="문서.hwp", doc_type="HWP",
                source_location="표 1", req_text=text or f"요구사항 {req_id}")


def pair(case="C1", a="A", b="B", split="train"):
    return dict(case_id=case, req_a_id=a, req_a_text=f"요구사항 {a}",
                req_b_id=b, req_b_text=f"요구사항 {b}", label="무관",
                reason="서로 다른 의무", diff_conditions="없음", split=split)


class DataValidatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write_pairs(self, rows, headers=None):
        path = self.root / "pairs.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=headers or list(pair()))
            writer.writeheader()
            writer.writerows(rows)
        return path

    def validate(self, path):
        return validate_pairs_csv(path, {}, allow_unknown_req_id=True,
                                  check_text_mismatch=False)

    def assert_error(self, result, error_type):
        self.assertFalse(result["is_valid"])
        self.assertIn(error_type, {error["error_type"] for error in result["errors"]})

    def write_requirements(self, value):
        path = self.root / "requirements.json"
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def test_parser_metadata_lists_and_optional_values_remain_supported(self):
        item = {**requirement("A"), "warnings": ["기호 확인", "원문 확인"],
                "extra": {"page": 1}, "optional": None}
        rows, errors = load_requirements(self.write_requirements([item]))
        self.assertEqual(errors, [])
        self.assertEqual(rows["A"]["warnings"], "기호 확인; 원문 확인")
        self.assertEqual(rows["A"]["req_text"], "요구사항 A")

    def test_json_missing_required_metadata_is_reported(self):
        rows, errors = load_requirements(self.write_requirements([
            {"req_id": "A", "req_text": "본문"}]))
        self.assertEqual(rows, {})
        self.assertIn("SCHEMA_ERROR", {error["error_type"] for error in errors})

    def test_json_required_fields_are_not_coerced_from_lists(self):
        item = {**requirement("A"), "req_text": ["본문", "문자열 아님"]}
        rows, errors = load_requirements(self.write_requirements([item]))
        self.assertEqual(rows, {})
        self.assertIn("SCHEMA_ERROR", {error["error_type"] for error in errors})

    def test_json_requirements_container_must_be_a_list(self):
        for value in (None, {"req_id": "A"}, "wrong"):
            with self.subTest(value=value):
                rows, errors = load_requirements(self.write_requirements({"requirements": value}))
                self.assertEqual(rows, {})
                self.assertIn("SCHEMA_ERROR", {error["error_type"] for error in errors})

    def test_empty_pairs_does_not_pass(self):
        self.assert_error(self.validate(self.write_pairs([])), "EMPTY_DATASET")

    def test_duplicate_csv_headers_do_not_silently_overwrite_values(self):
        path = self.write_pairs([pair()], headers=[*pair(), "label"])
        self.assert_error(self.validate(path), "SCHEMA_ERROR")

    def test_extra_csv_values_are_reported(self):
        path = self.write_pairs([pair()])
        content = path.read_text(encoding="utf-8-sig").rstrip("\n")
        path.write_text(content + ",잘못된 추가 열\n", encoding="utf-8-sig")
        self.assert_error(self.validate(path), "CSV_FORMAT_ERROR")

    def test_unclosed_csv_quote_is_reported(self):
        path = self.write_pairs([pair()])
        path.write_text(path.read_text(encoding="utf-8-sig") + '"잘린 행', encoding="utf-8-sig")
        self.assert_error(self.validate(path), "CSV_FORMAT_ERROR")

    def test_spreadsheet_error_is_rejected_even_when_source_checks_are_skipped(self):
        row = {**pair(), "req_a_text": "#NAME?"}
        self.assert_error(self.validate(self.write_pairs([row])), "SPREADSHEET_ERROR")

    def test_equal_text_with_different_ids_cannot_cross_splits(self):
        first, second = pair(), pair("C2", "C", "D", "test")
        first["req_a_text"] = "● 백업을 매일 수행한다."
        second["req_a_text"] = "백업을 매일 수행한다"
        self.assert_error(self.validate(self.write_pairs([first, second])), "TEXT_DATA_LEAKAGE")

    def test_same_id_with_conflicting_pair_text_is_reported(self):
        first, second = pair(), pair("C2", "A", "C")
        second["req_a_text"] = "다른 본문"
        self.assert_error(self.validate(self.write_pairs([first, second])), "CONFLICTING_REQ_TEXT")

    def test_valid_rows_and_same_split_duplicates_of_text_still_pass(self):
        first, second = pair(), pair("C2", "C", "D")
        first["req_a_text"] = second["req_a_text"] = "백업을 매일 수행한다"
        result = self.validate(self.write_pairs([first, second]))
        self.assertTrue(result["is_valid"])
        self.assertEqual(result["total_rows"], 2)

    def test_success_replaces_stale_error_report_and_discloses_skipped_checks(self):
        req_path = self.write_requirements([requirement("Z")])
        pair_path = self.write_pairs([pair()])
        report = self.root / "errors.csv"
        report.write_text("stale failure", encoding="utf-8")
        output = io.StringIO()
        argv = ["data_validator", "--req", str(req_path), "--pairs", str(pair_path),
                "--error_out", str(report), "--allow_unknown_req_id", "--ignore_text_mismatch"]
        with patch("sys.argv", argv), contextlib.redirect_stdout(output):
            self.assertEqual(main(), 0)
        self.assertIn("미등록 ID 검사 생략", output.getvalue())
        self.assertIn("원문 대조 생략", output.getvalue())
        self.assertIn("생략한 검사는 통과 판정에 포함되지 않습니다", output.getvalue())
        with report.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(list(reader), [])
            self.assertEqual(reader.fieldnames, ["row", "case_id", "error_type", "detail"])

    def test_report_cannot_overwrite_input(self):
        req_path = self.write_requirements([requirement("A"), requirement("B")])
        pair_path = self.write_pairs([pair()])
        original = pair_path.read_bytes()
        argv = ["data_validator", "--req", str(req_path), "--pairs", str(pair_path),
                "--error_out", str(pair_path)]
        with patch("sys.argv", argv), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                main()
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(pair_path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
