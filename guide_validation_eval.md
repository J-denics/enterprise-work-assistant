# 데이터 검증·평가 실행 가이드

현재 구현 범위는 요구사항을 먼저 분할한 뒤 라벨링용 쌍 CSV 초안을 생성하는 `src/separate.py`, 정답 데이터 형식·참조·누수 검증(`src/data_validator.py`), 모델 예측의 단일 평가 및 파인튜닝 전후 비교(`src/evaluate.py`), 최종 그룹 결과의 추적 가능성 검증입니다.

## 1. 환경 준비

팀 저장소에 병합된 최신 코드를 받은 뒤 저장소 최상위 폴더(`enterprise-work-assistant`)에서 실행합니다. 검증 환경은 Windows, Python 3.13입니다.

```powershell
git pull origin main
uv sync --locked --extra training --python 3.13
```

분할·검증·평가 스크립트는 Python 표준 라이브러리만 사용합니다. 아래 `--no-sync` 명령은 위에서 준비한 가상환경을 그대로 사용합니다.

| 경로 | 역할 |
| --- | --- |
| `src/separate.py` | 요구사항 JSON의 ID를 먼저 `train`·`val`·`test`로 나누고, 각 분할 내부의 쌍 CSV 초안 생성 |
| `src/data_validator.py` | 요구사항 목록과 정답 쌍 CSV의 형식·라벨·ID 참조·중복·분할 누수 검사 |
| `src/evaluate.py` | 모델 예측 CSV의 정확도·Macro F1·혼동행렬·오분류 리포트 산출 및 전후 비교 |
| `src/data/output/pairs_gt_relabelled.csv` | 아래 명령에서 사용하는 정답 CSV 예시 경로. 확정한 라벨 데이터를 별도로 준비 |
| `src/data/output/base_pred.csv` | 같은 정답 데이터의 `test` 쌍으로 생성한 기본 모델 예측 CSV 예시 경로 |

`src/data/output/`은 `.gitignore` 대상이며 위 CSV 두 개는 이 PR에 포함되어 있지 않습니다. `git pull`만으로 준비되지 않습니다. 팀에서 받은 정답 파일과 요구사항 목록을 준비하고, [추론 가이드](./guide_inference.md)로 예측 CSV를 생성하세요. 실제 파일이 다른 폴더에 있으면 아래 명령의 경로를 바꿉니다.

## 2. 데이터 분할 (`src/separate.py`)

파서가 생성한 요구사항 JSON으로 새 라벨링 초안을 만들 때 실행합니다. 이미 분할이 확정된 정답 CSV를 사용할 때는 이 단계를 건너뛰고 3단계 검증부터 진행하세요. 기존 라벨링 폴더와 구분되는 새 출력 폴더를 지정하는 것이 좋습니다.

```powershell
uv run --no-sync python -X utf8 src/separate.py `
  --input "src/data/output/제안요청서.pdf.requirements.json" `
  --out-dir "src/data/output/label_draft"
```

기존 가상환경을 직접 사용할 때는 다음 명령도 가능합니다.

```powershell
.\.venv\Scripts\python.exe -X utf8 src/separate.py `
  --input "src/data/output/제안요청서.pdf.requirements.json" `
  --out-dir "src/data/output/label_draft"
```

출력은 `requirements.csv`와 `pairs_gt_draft.csv`입니다. ID를 70:15:15로 나누고, 분할 내부에서 최대 50/15/15쌍을 선택합니다. 적은 입력에서는 일부 분할에 쌍이 없을 수 있으며, 쌍이 0건이어도 헤더는 저장합니다. 초안의 `label`, `reason`, `diff_conditions`를 채운 뒤 검증하세요. ID 누수(`DATA_LEAKAGE`)뿐 아니라 ID가 달라도 정규화한 본문이 여러 분할에 나타나는 `TEXT_DATA_LEAKAGE`도 확인해야 합니다.

## 3. 데이터 검증 (`src/data_validator.py`)

요구사항 목록(`.json` 또는 `.csv`)과 정답 쌍 CSV를 대조해 필수 항목 누락, `case_id` 중복, 허용 분류값(`중복`, `유사·관련`, `무관`), 요구사항 ID 참조 무결성, 자기 자신 비교(`SELF_PAIR`), 순서 무관 중복 쌍(`DUPLICATE_PAIR`), 분할 간 동일 `req_id` 누수(`DATA_LEAKAGE`)를 검사합니다.

- `--req`에는 요구사항 파일을 한 개 또는 여러 개 지정할 수 있습니다.
- HWP·PDF 파서 JSON의 `warnings` 배열 등 문자열이 아닌 필드도 문자열로 정규화해 처리합니다.
- 여러 문서의 `req_id`는 전체 입력에서 유일해야 합니다. 파서는 문서마다 `REQ-001`부터 부여할 수 있으므로, 병합할 때 문서 접두사를 붙이고 쌍 데이터의 ID도 동일하게 맞춰야 합니다. 절 단위로 분리한 데이터는 그 절의 ID·본문에 맞는 요구사항 목록을 사용합니다.
- 원본 일부가 없을 때 `--allow_unknown_req_id`로 미등록 ID 검사를 생략할 수 있지만, 이 실행은 전체 원문 참조 검증을 완료한 것이 아닙니다.
- `TEXT_MISMATCH_WARNING`은 실제 내용 변경도 뜻할 수 있으므로 원문과 먼저 대조합니다. 확인한 공백·기호 차이를 생략할 때만 `--ignore_text_mismatch`를 사용하세요. `#NAME?` 같은 손상 값은 이 옵션으로도 통과하지 않습니다.

```powershell
uv run --no-sync python -X utf8 src/data_validator.py `
  --req "src/data/output/제안요청서.pdf.requirements.json" `
  --pairs "src/data/output/pairs_gt_relabelled.csv" `
  --error_out "src/data/output/validation_errors.csv"
```

문서별 ID를 구분해 둔 여러 요구사항 목록을 사용할 때는 다음과 같이 모두 지정합니다. 파일마다 같은 `REQ-001`이 들어 있다면 먼저 ID 충돌을 해결해야 합니다.

```powershell
.\.venv\Scripts\python.exe -X utf8 src/data_validator.py `
  --req (Get-ChildItem "src/data/output/*.requirements.json") `
  --pairs "src/data/output/pairs_gt_relabelled.csv" `
  --error_out "src/data/output/validation_errors.csv"
```

검증은 실제 입력 파일을 기준으로 실행합니다. 빈 데이터, 잘못된 CSV 열 개수·중복 헤더, JSON 필수 항목·타입 오류, 손상된 본문, 같은 ID의 상충 본문도 검사합니다. 오류가 있으면 종료 코드 1과 `validation_errors.csv`를 반환합니다. 성공 시에도 헤더만 있는 최신 오류 파일로 갱신하며, 생략한 검사와 원문 대조 경고는 별도로 확인해야 합니다. 부모 요구사항에서 나눈 절 사이의 누수 검사는 학습 단계의 `--provenance` 검증도 필요합니다.

## 4. 모델 성능 평가 및 전후 비교 (`src/evaluate.py`)

정답 CSV(`--gt`)와 모델 예측 CSV(`--pred` 또는 `--base_pred`·`--ft_pred`)를 `case_id` 기준으로 연결해 평가합니다.

- 예측 누락(`missing_pred_ids`), 빈 라벨, JSON 파싱 실패 등 유효하지 않은 예측(`invalid_pred_labels`)은 평가 모수에서 제외하지 않고 **전체 정답 건수(`gt_total`) 기준 분모와 해당 정답 클래스의 False Negative(FN)**로 반영합니다.
- 유효 응답만 모수로 계산한 수치는 `valid_only_accuracy`와 `valid_only_macro_f1`에 별도 참고값으로 기록합니다.
- `status`/`error` 열이 있는 예측에서는 실패 상태를 정상 라벨로 채점하지 않습니다. 중복 `case_id`는 첫 행을 임의로 선택하지 않고 해당 사례를 무효 처리합니다. 예측 CSV에 요구사항 ID·본문 열이 있으면 정답 데이터와 같은 입력인지도 대조합니다. 설명을 생략하는 빠른 분석의 빈 근거·차이 조건은 정상입니다.
- 누락·중복·무효 예측이 1건이라도 있으면 `is_complete`는 `false`가 되며, 파인튜닝 전후 비교에서 목표 달성(`PASS`)으로 판정하지 않습니다.

### 단일 모델 평가 (`--pred`)

```powershell
uv run --no-sync python -X utf8 src/evaluate.py `
  --gt "src/data/output/pairs_gt_relabelled.csv" `
  --split test `
  --pred "src/data/output/base_pred.csv" `
  --error_out "src/data/output/base_error_cases.csv" `
  --report_out "src/data/output/base_eval_report.json"
```

점수는 실제 정답·예측 파일과 생성 설정에 따라 달라집니다. 이번 PR에는 기준 예측 CSV가 없으므로 특정 점수를 저장소의 재현 결과로 간주하지 않습니다. 실행 후 보고서의 `gt_total`, `valid_count`, `correct`, `accuracy`, `macro_f1`을 함께 확인하세요.

### 파인튜닝 전후 비교 (`--base_pred` / `--ft_pred`)

[추론 가이드](./guide_inference.md)에 따라 학습된 Adapter로 `src/data/output/ft_pred.csv`를 생성한 뒤 `--pred` 없이 실행하면 두 모델을 동시에 평가하고 목표 달성 여부를 판정합니다.

```powershell
uv run --no-sync python -X utf8 src/evaluate.py `
  --gt "src/data/output/pairs_gt_relabelled.csv" `
  --split test `
  --base_pred "src/data/output/base_pred.csv" `
  --ft_pred "src/data/output/ft_pred.csv" `
  --error_out "src/data/output/compare_error_cases.csv" `
  --report_out "src/data/output/compare_eval_report.json"
```

- 목표 1: 파인튜닝 모델의 전체 정답 기준 `Macro F1 >= 0.75` 및 `is_complete == true`
- 목표 2: 기본 모델 대비 `Macro F1` 향상 폭 `>= +0.05` 및 파인튜닝 예측 `is_complete == true`

### 최종 그룹 결과 추적 가능성 검증 (선택)

최종 그룹화 결과 CSV(`final_results.csv`)에 원본 요구사항 ID가 정확히 한 번씩 포함되었는지 확인하려면 `--req`와 `--final_results`를 함께 지정합니다. 누락·미등록 ID, 원본·결과의 중복 ID, 빈 그룹 ID 목록을 검사합니다. 빈 원본이나 잘못된 원본 형식은 거부하며, 추적 검증 실패 시 JSON 보고서를 저장하고 종료 코드 1을 반환합니다. 일반 모델 평가의 종료 코드 0은 점수 계산 완료를 뜻하며 정확도 목표 달성 여부는 보고서로 확인합니다.

```powershell
uv run --no-sync python -X utf8 src/evaluate.py `
  --gt "src/data/output/pairs_gt_relabelled.csv" `
  --split test `
  --pred "src/data/output/ft_pred.csv" `
  --req "src/data/output/제안요청서.pdf.requirements.json" `
  --final_results "src/data/output/final_results.csv"
```

## 5. 출력 파일 형식

| 출력 파일 | 형식 | 주요 내용 |
| --- | --- | --- |
| `validation_errors.csv` | UTF-8 BOM CSV | 매 실행 갱신. `row`, `case_id`, `error_type`, `detail` 기록, 오류 0건이면 헤더만 저장 |
| `*_error_cases.csv` | UTF-8 BOM CSV | 매 실행 갱신. 오분류, 누락, 파싱·추론 실패, 중복·입력 불일치 사례 기록 |
| `*_eval_report.json` | UTF-8 JSON | `accuracy`, `macro_f1`, `valid_only_*`, 클래스별 `precision`·`recall`·`f1`, 혼동행렬, 전후 비교 판정 |

`*_error_cases.csv`에는 두 요구사항의 ID·원문, 정답 라벨·근거·차이 조건, 모델 예측 라벨·근거·차이 조건이 함께 저장됩니다. `valid_count < gt_total`인 경우 `base_pred.json` 또는 `ft_pred.json`에서 해당 `case_id`의 모델 원응답과 오류 원인을 확인하세요.

## 6. 문제가 있을 때

| 증상 | 확인할 내용 |
| --- | --- |
| `can't open file ... separate.py` | 저장소 루트에서 `src/separate.py` 경로로 실행 |
| `FileNotFoundError: 요구사항 파일을 찾을 수 없습니다` | `src/data/output/`에 `.requirements.json` 파일이 있는지 확인. 없으면 [파서 가이드](./guide_parser.md)로 먼저 생성 |
| `[UNKNOWN_REQ_ID]` 오류가 다수 발생 | 쌍의 ID·절 단위에 맞는 요구사항 목록을 `--req`에 모두 지정. 검사 생략은 전체 원문 검증이 아님 |
| `[TEXT_MISMATCH_WARNING]` 경고가 다수 출력 | 원문과 비교해 손상·내용 변경인지 확인. 확인된 차이에 한해 `--ignore_text_mismatch` 사용 |
| `is_complete: false` 또는 `invalid_pred_labels` 경고 | 예측 CSV에 빈 값이나 JSON 파싱 실패 건이 포함된 상태. 동명의 `.json` 로그에서 실패 원인을 확인하고 추론을 재실행 |
| `can't open file ... data_validator.py` | 터미널의 현재 위치가 저장소 최상위 폴더(`enterprise-work-assistant`)인지 확인 |
