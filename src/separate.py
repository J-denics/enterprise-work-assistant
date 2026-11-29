"""요구사항 ID를 70:15:15로 분리한 뒤 라벨링용 쌍 CSV 초안을 생성합니다."""

import argparse
import csv
import itertools
import json
import random
from collections import Counter
from pathlib import Path

DATA_OUTPUT = Path(__file__).resolve().parent / "data" / "output"
REQ_COLUMNS = ["req_id", "doc_name", "doc_type", "source_location", "req_text"]
PAIR_COLUMNS = [
    "case_id", "req_a_id", "req_a_text", "req_b_id", "req_b_text",
    "label", "reason", "diff_conditions", "split",
]
MAX_PAIRS = {"train": 50, "val": 15, "test": 15}


def load_requirements(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig") as stream:
        rows = json.load(stream)
    if isinstance(rows, dict):
        rows = rows.get("requirements")
    if not isinstance(rows, list):
        raise ValueError("입력 JSON은 요구사항 목록 또는 requirements 목록을 포함해야 합니다.")
    seen = set()
    normalized = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"요구사항 {index}번 항목은 객체여야 합니다.")
        req_id, req_text = row.get("req_id"), row.get("req_text")
        if not isinstance(req_id, str) or not req_id.strip():
            raise ValueError(f"요구사항 {index}번의 req_id는 비어 있지 않은 문자열이어야 합니다.")
        req_id = req_id.strip()
        if req_id in seen:
            raise ValueError(f"중복 req_id: {req_id}. 문서별 ID를 구분한 뒤 분할해 주세요.")
        if not isinstance(req_text, str) or not req_text.strip():
            raise ValueError(f"요구사항 {req_id}의 req_text는 비어 있지 않은 문자열이어야 합니다.")
        seen.add(req_id)
        normalized.append({**row, "req_id": req_id})
    return normalized


def build_pairs(requirements: list[dict]) -> tuple[list[dict], dict[str, list[str]]]:
    rng = random.Random(42)
    all_ids = [row["req_id"] for row in requirements]
    rng.shuffle(all_ids)
    n_train, n_val = int(len(all_ids) * 0.7), int(len(all_ids) * 0.15)
    splits = {
        "train": all_ids[:n_train],
        "val": all_ids[n_train:n_train + n_val],
        "test": all_ids[n_train + n_val:],
    }
    req_text_map = {row["req_id"]: row["req_text"] for row in requirements}
    pair_rows = []
    for split_name, id_group in splits.items():
        combos = list(itertools.combinations(sorted(id_group), 2))
        rng.shuffle(combos)
        for req_a_id, req_b_id in combos[:MAX_PAIRS[split_name]]:
            pair_rows.append({
                "case_id": f"CASE-{len(pair_rows) + 1:03d}",
                "req_a_id": req_a_id, "req_a_text": req_text_map[req_a_id],
                "req_b_id": req_b_id, "req_b_text": req_text_map[req_b_id],
                "label": "", "reason": "", "diff_conditions": "",
                "split": split_name,
            })
    return pair_rows, splits


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows({
            key: json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value
            for key, value in row.items()
        } for row in rows)


def generate_drafts(input_path: Path, out_dir: Path) -> dict:
    # 모든 입력 검증과 쌍 생성을 마친 뒤 출력 파일을 엽니다.
    requirements = load_requirements(input_path)
    pairs, splits = build_pairs(requirements)
    req_path = out_dir / "requirements.csv"
    pair_path = out_dir / "pairs_gt_draft.csv"
    if input_path.resolve() in {req_path.resolve(), pair_path.resolve()}:
        raise ValueError("출력 경로가 입력 파일과 같습니다.")
    columns = list(REQ_COLUMNS)
    for row in requirements:
        columns.extend(key for key in row if key not in columns)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(req_path, columns, requirements)
    write_csv(pair_path, PAIR_COLUMNS, pairs)
    pair_counts = Counter(row["split"] for row in pairs)
    return {
        "requirement_count": len(requirements), "pair_count": len(pairs),
        "requirement_counts": {name: len(ids) for name, ids in splits.items()},
        "pair_counts": {name: pair_counts[name] for name in splits},
        "requirements_path": str(req_path), "pairs_path": str(pair_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DATA_OUTPUT / "제안요청서.pdf.requirements.json")
    parser.add_argument("--out-dir", type=Path, default=DATA_OUTPUT)
    args = parser.parse_args(argv)
    try:
        result = generate_drafts(args.input, args.out_dir)
    except (OSError, ValueError) as error:
        parser.exit(1, f"초안 생성 실패: {error}\n")
    print(f"[1] requirements.csv 저장 완료: {result['requirement_count']}건 -> {result['requirements_path']}")
    print(f"[2] pairs_gt_draft.csv 생성 완료: 총 {result['pair_count']}쌍 -> {result['pairs_path']}")
    print("    분할별 요구사항 수:", result["requirement_counts"])
    print("    분할별 쌍 후보 수:", result["pair_counts"])
    if not result["pair_count"]:
        print("    각 분할 안에 비교 가능한 요구사항이 부족하여 헤더만 있는 초안을 저장했습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
