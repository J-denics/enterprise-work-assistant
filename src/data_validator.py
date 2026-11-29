# 팀원1) 학습·평가용 CSV 데이터의 오류 검사

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

VALID_LABELS = {"중복", "유사·관련", "무관"}
VALID_SPLITS = {"train", "val", "test"}
SPREADSHEET_ERRORS = {"#NAME?", "#REF!", "#VALUE!", "#DIV/0!", "#N/A", "#NUM!", "#NULL!"}

REQUIRED_REQ_COLUMNS = {"req_id", "doc_name", "doc_type", "source_location", "req_text"}
REQUIRED_PAIR_COLUMNS = {
    "case_id",
    "req_a_id",
    "req_a_text",
    "req_b_id",
    "req_b_text",
    "label",
    "reason",
    "diff_conditions",
    "split",
}


def _normalize_value(value: object) -> str:
    """JSON/CSV의 None, list, dict, 숫자 등 모든 값을 안전하게 문자열로 변환합니다."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "; ".join(_normalize_value(item) for item in value if _normalize_value(item))
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def _read_csv_rows(path: Path, required_columns: set[str]) -> tuple[list[dict], list[dict]]:
    """잘린 CSV나 중복 헤더를 정상 데이터로 해석하지 않고 검증 오류로 반환합니다."""
    rows, errors = [], []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        try:
            headers = reader.fieldnames or []
            missing = required_columns - set(headers)
            if missing or len(headers) != len(set(headers)) or any(not header.strip() for header in headers):
                errors.append({"row": 1, "case_id": "-", "error_type": "SCHEMA_ERROR",
                               "detail": f"{path.name}: 필수 열 누락 {sorted(missing)}, 중복 또는 빈 헤더를 확인하세요."})
                return rows, errors
            for row in reader:
                rows.append(row)
                if None in row or any(value is None for value in row.values()):
                    errors.append({"row": reader.line_num, "case_id": row.get("case_id") or "-",
                                   "error_type": "CSV_FORMAT_ERROR",
                                   "detail": f"{path.name}: 헤더와 값 개수가 다릅니다. 쉼표·따옴표·잘린 행을 확인하세요."})
        except csv.Error as error:
            errors.append({"row": reader.line_num, "case_id": "-", "error_type": "CSV_FORMAT_ERROR",
                           "detail": f"{path.name}: CSV 구문 오류: {error}"})
    return rows, errors


def load_requirements(path: Path) -> tuple[dict[str, dict[str, str]], list[dict[str, str]]]:
    """requirements.csv 또는 .requirements.json 파일을 읽어 req_id 매핑과 오류 목록을 반환합니다."""
    errors = []
    req_map: dict[str, dict[str, str]] = {}

    if not path.exists():
        raise FileNotFoundError(f"요구사항 파일을 찾을 수 없습니다: {path}")

    if path.suffix.lower() == ".json":
        with path.open("r", encoding="utf-8-sig") as f:
            raw_data = json.load(f)
        if isinstance(raw_data, dict) and "requirements" in raw_data:
            rows = raw_data["requirements"]
        elif isinstance(raw_data, list):
            rows = raw_data
        else:
            raise ValueError(f"지원하지 않는 JSON 구조입니다(리스트 또는 requirements 키 필요): {path}")
    elif path.suffix.lower() == ".csv":
        rows, errors = _read_csv_rows(path, REQUIRED_REQ_COLUMNS)
    else:
        raise ValueError(f"지원하지 않는 요구사항 파일 형식입니다(.csv 또는 .json만 가능): {path}")

    if not isinstance(rows, list):
        errors.append({"row": 1, "case_id": "-", "error_type": "SCHEMA_ERROR",
                       "detail": "requirements 값은 요구사항 객체의 리스트여야 합니다."})
        return req_map, errors
    if not rows and not errors:
        errors.append({"row": 1, "case_id": "-", "error_type": "EMPTY_DATASET",
                       "detail": "요구사항 목록에 데이터가 없습니다."})

    for idx, row in enumerate(rows, start=2):
        if not isinstance(row, dict):
            errors.append(
                {
                    "row": idx,
                    "case_id": "-",
                    "error_type": "SCHEMA_ERROR",
                    "detail": "요구사항 항목이 객체(dict) 형식이 아닙니다.",
                }
            )
            continue

        if path.suffix.lower() == ".csv" and (None in row or any(value is None for value in row.values())):
            continue  # CSV 열 개수 오류는 위에서 보고했습니다.
        missing_cols = REQUIRED_REQ_COLUMNS - set(row)
        invalid_types = [key for key in REQUIRED_REQ_COLUMNS & set(row) if not isinstance(row[key], str)]
        if missing_cols or invalid_types:
            errors.append({"row": idx, "case_id": _normalize_value(row.get("req_id")) or "-",
                           "error_type": "SCHEMA_ERROR",
                           "detail": f"필수 항목 누락 {sorted(missing_cols)}, 문자열이 아닌 필수 항목 {sorted(invalid_types)}"})
            continue

        req_id = _normalize_value(row.get("req_id"))
        req_text = _normalize_value(row.get("req_text"))

        if not req_id:
            errors.append(
                {
                    "row": idx,
                    "case_id": "-",
                    "error_type": "MISSING_REQ_ID",
                    "detail": "requirements 파일에 req_id가 비어 있습니다.",
                }
            )
            continue

        if req_id in req_map:
            errors.append(
                {
                    "row": idx,
                    "case_id": req_id,
                    "error_type": "DUPLICATE_REQ_ID",
                    "detail": f"요구사항 ID '{req_id}'가 중복 등록되어 있습니다.",
                }
            )
            continue

        if not req_text:
            errors.append(
                {
                    "row": idx,
                    "case_id": req_id,
                    "error_type": "EMPTY_REQ_TEXT",
                    "detail": f"요구사항 '{req_id}'의 본문(req_text)이 비어 있습니다.",
                }
            )

        if req_text.upper() in SPREADSHEET_ERRORS:
            errors.append({"row": idx, "case_id": req_id, "error_type": "SPREADSHEET_ERROR",
                           "detail": f"요구사항 '{req_id}'의 본문이 스프레드시트 오류 값입니다: {req_text}"})

        req_map[req_id] = {k: _normalize_value(v) for k, v in row.items()}

    return req_map, errors


def load_multiple_requirements(paths: list[Path]) -> tuple[dict[str, dict[str, str]], list[dict[str, str]]]:
    """여러 요구사항 파일을 병합해 전체 req_id 매핑과 오류 목록을 반환합니다."""
    merged_map: dict[str, dict[str, str]] = {}
    all_errors: list[dict[str, str]] = []

    for path in paths:
        req_map, errors = load_requirements(path)
        all_errors.extend(errors)
        for req_id, item in req_map.items():
            if req_id in merged_map:
                all_errors.append(
                    {
                        "row": "-",
                        "case_id": req_id,
                        "error_type": "DUPLICATE_REQ_ID",
                        "detail": f"요구사항 ID '{req_id}'가 여러 requirements 파일에 중복됩니다.",
                    }
                )
            else:
                merged_map[req_id] = item

    return merged_map, all_errors


def validate_pairs_csv(
    pairs_path: Path,
    req_map: dict[str, dict[str, str]],
    check_text_mismatch: bool = True,
    allow_unknown_req_id: bool = False,
) -> dict:
    """pairs_gt.csv의 형식, 라벨, 참조 무결성, 중복 쌍, 분할 데이터 누수를 검사합니다."""
    if not pairs_path.exists():
        raise FileNotFoundError(f"정답 쌍 CSV 파일을 찾을 수 없습니다: {pairs_path}")

    rows, errors = _read_csv_rows(pairs_path, REQUIRED_PAIR_COLUMNS)
    warnings = []
    if not rows and not errors:
        errors.append({"row": 1, "case_id": "-", "error_type": "EMPTY_DATASET",
                       "detail": "정답 쌍 CSV에 검사할 데이터가 없습니다."})

    seen_case_ids: dict[str, int] = {}
    seen_pairs: dict[tuple[str, str], str] = {}
    req_id_to_splits: dict[str, set[str]] = defaultdict(set)
    req_text_to_splits: dict[str, set[str]] = defaultdict(set)
    req_text_to_ids: dict[str, set[str]] = defaultdict(set)
    text_by_req_id: dict[str, str] = {}

    label_counts: Counter = Counter()
    split_counts: Counter = Counter()
    split_label_counts: dict[str, Counter] = defaultdict(Counter)

    required_non_empty = [
        "case_id",
        "req_a_id",
        "req_a_text",
        "req_b_id",
        "req_b_text",
        "label",
        "reason",
        "diff_conditions",
        "split",
    ]

    for idx, row in enumerate(rows, start=2):
        if None in row or any(value is None for value in row.values()):
            continue  # CSV 열 개수 오류는 위에서 보고했습니다.
        case_id = _normalize_value(row.get("case_id")) or f"ROW-{idx}"
        req_a_id = _normalize_value(row.get("req_a_id"))
        req_b_id = _normalize_value(row.get("req_b_id"))
        req_a_text = _normalize_value(row.get("req_a_text"))
        req_b_text = _normalize_value(row.get("req_b_text"))
        label = _normalize_value(row.get("label"))
        split = _normalize_value(row.get("split"))

        for req_id, req_text in ((req_a_id, req_a_text), (req_b_id, req_b_text)):
            if req_text.upper() in SPREADSHEET_ERRORS:
                errors.append({"row": idx, "case_id": case_id, "error_type": "SPREADSHEET_ERROR",
                               "detail": f"요구사항 '{req_id}'의 본문이 스프레드시트 오류 값입니다: {req_text}"})
            if req_id and req_text:
                if req_id in text_by_req_id and text_by_req_id[req_id] != req_text:
                    errors.append({"row": idx, "case_id": case_id, "error_type": "CONFLICTING_REQ_TEXT",
                                   "detail": f"같은 요구사항 ID '{req_id}'가 서로 다른 본문으로 사용되었습니다."})
                else:
                    text_by_req_id[req_id] = req_text

        # 1. 필수 항목 누락 검사
        for col in required_non_empty:
            val = _normalize_value(row.get(col))
            if not val:
                errors.append(
                    {
                        "row": idx,
                        "case_id": case_id,
                        "error_type": "MISSING_VALUE",
                        "detail": f"필수 항목 '{col}' 값이 비어 있습니다.",
                    }
                )

        # 2. case_id 중복 검사
        raw_case_id = _normalize_value(row.get("case_id"))
        if raw_case_id:
            if raw_case_id in seen_case_ids:
                errors.append(
                    {
                        "row": idx,
                        "case_id": raw_case_id,
                        "error_type": "DUPLICATE_CASE_ID",
                        "detail": f"case_id '{raw_case_id}'가 {seen_case_ids[raw_case_id]}행과 중복됩니다.",
                    }
                )
            else:
                seen_case_ids[raw_case_id] = idx

        # 3. 허용 분류값(label) 검사
        if label:
            if label not in VALID_LABELS:
                errors.append(
                    {
                        "row": idx,
                        "case_id": case_id,
                        "error_type": "INVALID_LABEL",
                        "detail": f"허용되지 않은 분류값 '{label}'입니다. (허용: {sorted(VALID_LABELS)})",
                    }
                )
            else:
                label_counts[label] += 1

        # 4. 요구사항 ID 참조 무결성 및 원문 대조 검사
        if req_a_id and req_a_id not in req_map:
            if not allow_unknown_req_id:
                errors.append(
                    {
                        "row": idx,
                        "case_id": case_id,
                        "error_type": "UNKNOWN_REQ_ID",
                        "detail": f"req_a_id '{req_a_id}'가 requirements 목록에 존재하지 않습니다.",
                    }
                )
        elif req_a_id and check_text_mismatch and req_a_text:
            orig_a = req_map[req_a_id].get("req_text", "")
            if orig_a and req_a_text != orig_a:
                warnings.append(
                    {
                        "row": idx,
                        "case_id": case_id,
                        "error_type": "TEXT_MISMATCH_WARNING",
                        "detail": f"req_a_id '{req_a_id}'의 원문이 requirements 파일과 다릅니다.",
                    }
                )

        if req_b_id and req_b_id not in req_map:
            if not allow_unknown_req_id:
                errors.append(
                    {
                        "row": idx,
                        "case_id": case_id,
                        "error_type": "UNKNOWN_REQ_ID",
                        "detail": f"req_b_id '{req_b_id}'가 requirements 목록에 존재하지 않습니다.",
                    }
                )
        elif req_b_id and check_text_mismatch and req_b_text:
            orig_b = req_map[req_b_id].get("req_text", "")
            if orig_b and req_b_text != orig_b:
                warnings.append(
                    {
                        "row": idx,
                        "case_id": case_id,
                        "error_type": "TEXT_MISMATCH_WARNING",
                        "detail": f"req_b_id '{req_b_id}'의 원문이 requirements 파일과 다릅니다.",
                    }
                )

        # 5. 자기 자신 비교 및 순서 무관 중복 요구사항 쌍 검사
        if req_a_id and req_b_id:
            if req_a_id == req_b_id:
                errors.append(
                    {
                        "row": idx,
                        "case_id": case_id,
                        "error_type": "SELF_PAIR",
                        "detail": f"동일한 요구사항('{req_a_id}')끼리 쌍으로 구성되었습니다.",
                    }
                )
            else:
                pair_key = tuple(sorted([req_a_id, req_b_id]))
                if pair_key in seen_pairs:
                    errors.append(
                        {
                            "row": idx,
                            "case_id": case_id,
                            "error_type": "DUPLICATE_PAIR",
                            "detail": f"요구사항 쌍 ({req_a_id}, {req_b_id})가 '{seen_pairs[pair_key]}'와 중복됩니다.",
                        }
                    )
                else:
                    seen_pairs[pair_key] = case_id

        # 6. 분할(split) 유효성 및 누수 추적
        if split:
            if split not in VALID_SPLITS:
                errors.append(
                    {
                        "row": idx,
                        "case_id": case_id,
                        "error_type": "INVALID_SPLIT",
                        "detail": f"허용되지 않은 split 값 '{split}'입니다. (허용: {sorted(VALID_SPLITS)})",
                    }
                )
            else:
                split_counts[split] += 1
                if label in VALID_LABELS:
                    split_label_counts[split][label] += 1
                if req_a_id:
                    req_id_to_splits[req_a_id].add(split)
                if req_b_id:
                    req_id_to_splits[req_b_id].add(split)
                for req_id, req_text in ((req_a_id, req_a_text), (req_b_id, req_b_text)):
                    # 학습 코드 read_gold와 같은 기준으로 공백·글머리 차이를 제거합니다.
                    text_key = re.sub(r"[^가-힣A-Za-z0-9]", "", req_text)
                    if text_key:
                        req_text_to_splits[text_key].add(split)
                        req_text_to_ids[text_key].add(req_id)

    # 7. 분할 간 동일 req_id 중복(데이터 누수) 검사
    for req_id, splits in sorted(req_id_to_splits.items()):
        if len(splits) > 1:
            errors.append(
                {
                    "row": "-",
                    "case_id": req_id,
                    "error_type": "DATA_LEAKAGE",
                    "detail": f"요구사항 '{req_id}'가 여러 분할({sorted(splits)})에 동시에 포함되어 데이터 누수가 발생했습니다.",
                }
            )

    for text_key, splits in req_text_to_splits.items():
        if len(splits) > 1:
            ids = sorted(req_text_to_ids[text_key])
            errors.append({"row": "-", "case_id": " | ".join(ids), "error_type": "TEXT_DATA_LEAKAGE",
                           "detail": f"동일한 본문의 요구사항 {ids}가 여러 분할({sorted(splits)})에 포함되었습니다."})

    return {
        "is_valid": len(errors) == 0,
        "total_rows": len(rows),
        "errors": errors,
        "warnings": warnings,
        "label_counts": dict(label_counts),
        "split_counts": dict(split_counts),
        "split_label_counts": {k: dict(v) for k, v in split_label_counts.items()},
    }


def save_error_report(errors: list[dict], output_path: Path) -> None:
    """검출된 오류 목록을 CSV 파일로 저장합니다."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["row", "case_id", "error_type", "detail"]
    with output_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(errors)


def main() -> int:
    parser = argparse.ArgumentParser(description="RFP 요구사항 쌍 정답 데이터 검증기")
    parser.add_argument(
        "--req",
        nargs="+",
        type=Path,
        default=[Path("src/data/output/requirements.csv")],
        help="요구사항 목록 파일 경로 (.csv 또는 .json, 여러 개 지정 가능)",
    )
    parser.add_argument(
        "--pairs",
        type=Path,
        default=Path("src/data/output/pairs_gt.csv"),
        help="검증할 정답 쌍 CSV 파일 경로",
    )
    parser.add_argument(
        "--error_out",
        type=Path,
        default=Path("src/data/output/validation_errors.csv"),
        help="오류 발견 시 저장할 CSV 경로",
    )
    parser.add_argument(
        "--ignore_text_mismatch",
        action="store_true",
        help="원문 텍스트 불일치 경고 무시",
    )
    parser.add_argument(
        "--allow_unknown_req_id",
        action="store_true",
        help="요구사항 목록에 없는 외부 문서 req_id 오류 허용",
    )
    args = parser.parse_args()
    if args.error_out.resolve() in {path.resolve() for path in [*args.req, args.pairs]}:
        parser.error("오류 보고서 경로는 입력 요구사항·정답 쌍 파일과 달라야 합니다.")

    print("=" * 60)
    print("[데이터 검증 시작]")
    print(f"- 요구사항 목록: {[str(p) for p in args.req]}")
    print(f"- 정답 쌍 파일 : {args.pairs}")
    skipped_checks = []
    if args.allow_unknown_req_id:
        skipped_checks.append("미등록 ID 검사 생략 (--allow_unknown_req_id)")
    if args.ignore_text_mismatch:
        skipped_checks.append("원문 대조 생략 (--ignore_text_mismatch)")
    for check in skipped_checks:
        print(f"- 검사 범위: {check}")
    print("=" * 60)

    req_map, req_errors = load_multiple_requirements(args.req)
    result = validate_pairs_csv(
        pairs_path=args.pairs,
        req_map=req_map,
        check_text_mismatch=not args.ignore_text_mismatch,
        allow_unknown_req_id=args.allow_unknown_req_id,
    )

    all_errors = req_errors + result["errors"]

    print(f"총 요구사항 수 : {len(req_map)}건")
    print(f"총 검사 쌍 수  : {result['total_rows']}건")
    print(f"전체 라벨 분포 : {result['label_counts']}")
    print(f"분할별 쌍 분포 : {result['split_counts']}")
    if result["split_label_counts"]:
        print("분할별 세부 라벨 분포:")
        for sp in ["train", "val", "test"]:
            if sp in result["split_label_counts"]:
                print(f"  - {sp:5s}: {result['split_label_counts'][sp]}")

    if result["warnings"]:
        print(f"\n[경고 {len(result['warnings'])}건]")
        for w in result["warnings"]:
            print(f"  - (행 {w['row']} | {w['case_id']}) [{w['error_type']}] {w['detail']}")

    # 성공한 실행에서도 지난 실패 보고서를 남겨 두지 않습니다.
    save_error_report(all_errors, args.error_out)
    if all_errors:
        print(f"\n[검증 실패] 총 {len(all_errors)}건의 오류가 발견되었습니다:")
        for err in all_errors:
            print(f"  - (행 {err['row']} | {err['case_id']}) [{err['error_type']}] {err['detail']}")
        print(f"\n오류 목록 저장 완료 -> {args.error_out}")
        return 1

    print("\n[검증 통과] 수행한 검사에서 오류가 0건입니다.")
    if skipped_checks:
        print("생략한 검사는 통과 판정에 포함되지 않습니다: " + "; ".join(skipped_checks))
    print(f"오류 목록 갱신 완료 (0건) -> {args.error_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
