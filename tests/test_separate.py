import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.separate import PAIR_COLUMNS, REQ_COLUMNS, generate_drafts


ROOT = Path(__file__).resolve().parents[1]


def requirement(index):
    return {
        "req_id": f"REQ-{index:03d}", "doc_name": "문서.pdf", "doc_type": "PDF",
        "source_location": f"p.{index}", "req_text": f'● 본문 {index}, "조건"\n- 하위 조건',
        "warnings": ["글머리 확인"],
    }


class SeparateTests(unittest.TestCase):
    def run_generation(self, directory, rows):
        source = directory / "문서.pdf.requirements.json"
        source.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return generate_drafts(source, directory / "draft")

    def test_empty_and_small_inputs_write_readable_headers_without_crashing(self):
        for count in (0, 1, 2):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as temp:
                result = self.run_generation(Path(temp), [requirement(i) for i in range(count)])
                self.assertEqual(result["pair_count"], 0)
                with Path(result["pairs_path"]).open(encoding="utf-8-sig", newline="") as stream:
                    reader = csv.DictReader(stream)
                    self.assertEqual(reader.fieldnames, PAIR_COLUMNS)
                    self.assertEqual(list(reader), [])
                with Path(result["requirements_path"]).open(encoding="utf-8-sig", newline="") as stream:
                    reader = csv.DictReader(stream)
                    self.assertEqual(reader.fieldnames[:5], REQ_COLUMNS)
                    self.assertEqual(len(list(reader)), count)

    def test_duplicate_id_and_invalid_body_rejected_before_existing_outputs_change(self):
        invalid_inputs = [
            [requirement(1), {**requirement(2), "req_id": " REQ-001 "}],
            [{**requirement(1), "req_text": []}],
            [{**requirement(1), "req_id": ""}],
            {"requirements": {}},
        ]
        for rows in invalid_inputs:
            with self.subTest(rows=rows), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                out = root / "draft"
                out.mkdir()
                for name in ("requirements.csv", "pairs_gt_draft.csv"):
                    (out / name).write_bytes(b"previous draft")
                with self.assertRaises(ValueError):
                    self.run_generation(root, rows)
                for name in ("requirements.csv", "pairs_gt_draft.csv"):
                    self.assertEqual((out / name).read_bytes(), b"previous draft")

    def test_reproducible_split_disjoint_ids_caps_and_original_text(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rows = [requirement(i) for i in range(60)]
            result = self.run_generation(root, rows)
            first_bytes = Path(result["pairs_path"]).read_bytes()
            self.run_generation(root, rows)
            self.assertEqual(Path(result["pairs_path"]).read_bytes(), first_bytes)
            self.assertEqual(result["requirement_counts"], {"train": 42, "val": 9, "test": 9})
            self.assertEqual(result["pair_counts"], {"train": 50, "val": 15, "test": 15})
            with Path(result["pairs_path"]).open(encoding="utf-8-sig", newline="") as stream:
                pairs = list(csv.DictReader(stream))
            seen = {}
            source_texts = {row["req_id"]: row["req_text"] for row in rows}
            for pair in pairs:
                self.assertNotEqual(pair["req_a_id"], pair["req_b_id"])
                self.assertEqual([pair[key] for key in ("label", "reason", "diff_conditions")], ["", "", ""])
                for side in ("a", "b"):
                    req_id = pair[f"req_{side}_id"]
                    self.assertEqual(pair[f"req_{side}_text"], source_texts[req_id])
                    self.assertEqual(seen.setdefault(req_id, pair["split"]), pair["split"])
            self.assertEqual(len({pair["case_id"] for pair in pairs}), 80)

    def test_cli_accepts_parser_filename_and_custom_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "다른 이름.pdf.requirements.json"
            source.write_text(json.dumps([requirement(i) for i in range(10)], ensure_ascii=False), encoding="utf-8-sig")
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(ROOT / "src/separate.py"),
                 "--input", str(source), "--out-dir", str(root / "custom")],
                cwd=root, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((root / "custom/pairs_gt_draft.csv").is_file())
            self.assertEqual(len(json.loads(source.read_text(encoding="utf-8-sig"))), 10)

    def test_import_does_not_read_or_write_data(self):
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", "-c",
                 "import sys; sys.path.insert(0, sys.argv[1]); import src.separate", str(ROOT)],
                cwd=temp, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual(list(Path(temp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
