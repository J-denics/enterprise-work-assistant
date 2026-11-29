# 데이터 검증·평가 실행 가이드

현재 구현 범위는 요구사항 쌍 데이터의 학습·검증·평가 분할(`separate.py`), 정답 데이터 형식·참조·누수 검증(`src/data_validator.py`), 모델 예측의 단일 평가 및 파인튜닝 전후 비교(`src/evaluate.py`), 최종 그룹 결과의 추적 가능성 검증입니다.

## 1. 환경 준비

팀 저장소에 병합된 최신 코드를 받은 뒤 저장소 최상위 폴더(`enterprise-work-assistant`)에서 실행합니다. 검증 환경은 Windows, Python 3.13입니다.

```powershell
git pull origin main
uv sync --locked --extra training --python 3.13
uv pip install pandas
```

`separate.py` 실행에는 `pandas`가 필요합니다. `uv pip install pandas`로 설치한 뒤 `uv run`을 사용할 때는 잠금 파일 기준으로 추가 패키지가 제거되지 않도록 `--no-sync`를 함께 지정하거나, `.venv`의 Python을 직접 실행하세요.

| 경로 | 역할 |
| --- | --- |
| `separate.py` | 요구사항 쌍 CSV를 `train`·`val`·`test`로 분할 |
| `src/data_validator.py` | 요구사항 목록과 정답 쌍 CSV의 형식·라벨·ID 참조·중복·분할 누수 검사 |
| `src/evaluate.py` | 모델 예측 CSV의 정확도·Macro F1·혼동행렬·오분류 리포트 산출 및 전후 비교 |
| `src/data/output/pairs_gt_relabelled.csv` | 검증 완료된 기준 정답 쌍 데이터 (총 115건: `train` 88, `val` 9, `test` 18) |
| `src/data/output/base_pred.csv` | Qwen3 기본 모델의 `test` 18건 기준선 예측 결과 |

## 2. 데이터 분할 (`separate.py`)

원본 쌍 데이터를 `train`·`val`·`test`로 나눌 때 실행합니다. 이미 분할이 확정된 `pairs_gt_relabelled.csv`를 그대로 사용할 때는 이 단계를 건너뛰고 3단계 검증부터 진행하세요.

```powershell
uv run --no-sync python -X utf8 separate.py
```

기존 가상환경을 직접 사용할 때는 다음 명령도 가능합니다.

```powershell
.\.venv\Scripts\python.exe -X utf8 separate.py
```

분할 후에는 반드시 `src/data_validator.py`를 실행해 동일한 `req_id`가 서로 다른 분할에 동시에 들어가는 데이터 누수(`DATA_LEAKAGE`)가 0건인지 확인해야 합니다.

## 3. 데이터 검증 (`src/data_validator.py`)

요구사항 목록(`.json` 또는 `.csv`)과 정답 쌍 CSV를 대조해 필수 항목 누락, `case_id` 중복, 허용 분류값(`중복`, `유사·관련`, `무관`), 요구사항 ID 참조 무결성, 자기 자신 비교(`SELF_PAIR`), 순서 무관 중복 쌍(`DUPLICATE_PAIR`), 분할 간 동일 `req_id` 누수(`DATA_LEAKAGE`)를 검사합니다.

- `--req`에는 요구사항 파일을 한 개 또는 여러 개 지정할 수 있습니다.
- HWP·PDF 파서 JSON의 `warnings` 배열 등 문자열이 아닌 필드도 문자열로 정규화해 처리합니다.
- 여러 문서가 병합된 쌍 데이터에서 일부 원본 `.requirements.json`이 로컬에 없는 경우 `--allow_unknown_req_id`를 지정해 미등록 ID 오류를 건너뛸 수 있습니다.
- 리라벨링 과정에서 원문 공백·기호가 다듬어져 출력되는 `TEXT_MISMATCH_WARNING`을 생략하려면 `--ignore_text_mismatch`를 함께 지정합니다.

```powershell
uv run --no-sync python -X utf8 src/data_validator.py `
  --req "src/data/output/제안요청서.pdf.requirements.json" `
  --pairs "src/data/output/pairs_gt_relabelled.csv" `
  --allow_unknown_req_id `
  --ignore_text_mismatch `
  --error_out "src/data/output/validation_errors.csv"
```

로컬 `src/data/output/`에 모든 문서의 `.requirements.json` 파일이 준비되어 있다면 `--allow_unknown_req_id` 없이 전체 ID 참조까지 검사할 수 있습니다.

```powershell
.\.venv\Scripts\python.exe -X utf8 src/data_validator.py `
  --req (Get-ChildItem "src/data/output/*.requirements.json") `
  --pairs "src/data/output/pairs_gt_relabelled.csv" `
  --ignore_text_mismatch `
  --error_out "src/data/output/validation_errors.csv"
```

`pairs_gt_relabelled.csv` 115건 검증 결과 형식·라벨·ID 참조·중복 쌍·분할 데이터 누수 오류는 모두 0건입니다. 오류가 1건이라도 발견되면 프로세스 종료 코드 1을 반환하고 `validation_errors.csv`에 상세 내역을 저장합니다.

## 4. 모델 성능 평가 및 전후 비교 (`src/evaluate.py`)

정답 CSV(`--gt`)와 모델 예측 CSV(`--pred` 또는 `--base_pred`·`--ft_pred`)를 `case_id` 기준으로 연결해 평가합니다.

- 예측 누락(`missing_pred_ids`), 빈 라벨, JSON 파싱 실패 등 유효하지 않은 예측(`invalid_pred_labels`)은 평가 모수에서 제외하지 않고 **전체 정답 건수(`gt_total`) 기준 분모와 해당 정답 클래스의 False Negative(FN)**로 반영합니다.
- 유효 응답만 모수로 계산한 수치는 `valid_only_accuracy`와 `valid_only_macro_f1`에 별도 참고값으로 기록합니다.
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

현재 저장소에 포함된 `base_pred.csv`를 `test` 분할 18건 기준으로 평가한 결과는 다음과 같습니다. JSON 형식 오류 3건(`CASE-061`, `CASE-067`, `CASE-070`)이 오답(FN)으로 반영됩니다.

| 항목 | 측정값 | 비고 |
| --- | --- | --- |
| 전체 정답 수 (`gt_total`) | 18건 | `무관` 15, `유사·관련` 2, `중복` 1 |
| 유효 예측 수 (`valid_count`) | 15건 (83.3%) | 파싱 실패 3건 (`CASE-061`, `CASE-067`, `CASE-070`) |
| 정답 일치 (`correct`) | 14건 | 유효 응답 중 `CASE-089` 1건 오분류 |
| Accuracy (전체 18건 기준) | 0.7778 (77.78%) | 유효 예측만 계산 시 0.9333 (93.33%) |
| Macro F1 (전체 18건 기준) | 0.7407 | 목표 기준 `>= 0.75` (유효 예측만 계산 시 0.7778) |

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
- 목표 2: 기본 모델 대비 `Macro F1` 향상 폭 `>= +0.05`

### 최종 그룹 결과 추적 가능성 검증 (선택)

최종 그룹화 결과 CSV(`final_results.csv`)에 원본 요구사항 ID가 빠짐없이 포함되었는지 확인하려면 `--req`와 `--final_results`를 함께 지정합니다.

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
| `validation_errors.csv` | UTF-8 BOM CSV | 검증 실패 시 생성. `row`, `case_id`, `error_type`, `detail` 기록 |
| `*_error_cases.csv` | UTF-8 BOM CSV | 오분류 사례 및 예측 누락(`[MISSING]`), 파싱 실패(`[INVALID_JSON_OR_EMPTY]`) 상세 기록 |
| `*_eval_report.json` | UTF-8 JSON | `accuracy`, `macro_f1`, `valid_only_*`, 클래스별 `precision`·`recall`·`f1`, 혼동행렬, 전후 비교 판정 |

`*_error_cases.csv`에는 두 요구사항의 ID·원문, 정답 라벨·근거·차이 조건, 모델 예측 라벨·근거·차이 조건이 함께 저장됩니다. `valid_count < gt_total`인 경우 `base_pred.json` 또는 `ft_pred.json`에서 해당 `case_id`의 모델 원응답과 오류 원인을 확인하세요.

## 6. 문제가 있을 때

| 증상 | 확인할 내용 |
| --- | --- |
| `No module named 'pandas'` | `uv pip install pandas` 실행 후 `uv run --no-sync` 또는 `.\.venv\Scripts\python.exe`로 실행 |
| `FileNotFoundError: 요구사항 파일을 찾을 수 없습니다` | `src/data/output/`에 `.requirements.json` 파일이 있는지 확인. 없으면 [파서 가이드](./guide_parser.md)로 먼저 생성 |
| `[UNKNOWN_REQ_ID]` 오류가 다수 발생 | `--req`에 모든 문서의 `.requirements.json` 파일을 함께 넘기거나 `--allow_unknown_req_id` 옵션 추가 |
| `[TEXT_MISMATCH_WARNING]` 경고가 다수 출력 | 리라벨링 문구 차이 경고이므로 명령에 `--ignore_text_mismatch` 추가 |
| `is_complete: false` 또는 `invalid_pred_labels` 경고 | 예측 CSV에 빈 값이나 JSON 파싱 실패 건이 포함된 상태. 동명의 `.json` 로그에서 실패 원인을 확인하고 추론을 재실행 |
| `can't open file ... data_validator.py` | 터미널의 현재 위치가 저장소 최상위 폴더(`enterprise-work-assistant`)인지 확인 |