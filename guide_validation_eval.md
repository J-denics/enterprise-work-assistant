# 데이터 분리·검증·평가 파이프라인 연동 및 실행 가이드

## 1. 최신 코드 가져오기 (GitHub Pull)

팀원1이 올린 Pull Request(PR)가 팀 저장소(`upstream`)에 병합(Merge)된 후, 각자 로컬 프로젝트 루트 폴더에서 최신 코드를 반영합니다.

```powershell
git pull origin main
```

*(※ PR 병합 전 팀원1의 Fork 저장소 내용을 먼저 받아서 테스트해야 하는 경우 아래 명령으로 가져올 수 있습니다.)*

```powershell
git pull https://github.com/haeun1221/enterprise-work-assistant.git main
```

---

## 2. 반영된 주요 변경 사항 및 파일 목록

| 구분 | 파일 경로 | 주요 수정·추가 내용 |
| :--- | :--- | :--- |
| **데이터 검증기 (수정)** | `src/data_validator.py` | • HWP 파서 JSON의 `warnings` 리스트 처리 시 `AttributeError` 종료 오류 해결<br>• `--req` 옵션에 여러 `.requirements.json` 파일 동시 지정 지원<br>• 외부 문서 ID 허용 옵션(`--allow_unknown_req_id`) 추가 |
| **모델 평가기 (수정)** | `src/evaluate.py` | • 누락 및 JSON 파싱 실패 예측을 전체 모수(`gt_total`)와 클래스별 FN에 포함하여 점수 부풀림 방지<br>• `error_cases.csv`에 오분류뿐만 아니라 누락·파싱 실패 사례까지 통합 기록<br>• 불완전 예측 시 목표 달성(`PASS`) 오판 차단 |
| **데이터 분리 스크립트** | `separate.py` *(또는 `src/separate.py`)* | • 정답 쌍 데이터를 `train` / `val` / `test`로 분리 (`pandas` 패키지 필요) |
| **정답 데이터셋** | `src/data/output/pairs_gt_relabelled.csv` | • 최종 리라벨링 및 분할이 완료된 정답 쌍 CSV (총 115건: `train` 88 / `val` 9 / `test` 18) |
| **Base 모델 예측 결과** | `src/data/output/base_pred.csv` | • 파인튜닝 전 Base 모델(`Qwen/Qwen3-1.7B`)의 `test` 분할(18건) 기준선 예측 결과 |

---

## 3. 환경 설정 (`uv sync` 및 `pandas` 설치)

팀원2·3의 기존 프로젝트 환경(`uv` + Python 3.13)에서 가상환경을 동기화한 뒤, `separate.py` 실행에 필요한 `pandas`를 설치합니다.

### ① 프로젝트 기본 패키지 동기화

```powershell
uv sync --locked --extra training --python 3.13
```

### ② `pandas` 설치 (`separate.py` 실행용)

`uv` 가상환경(`.venv`)에 `pandas`를 추가로 설치합니다.

```powershell
uv pip install pandas
```

> **주의:** `uv pip install pandas`로 패키지를 수동 설치한 이후에는 명령 실행 시 `--locked` 대신 **`--no-sync`** 옵션을 사용해야 설치한 `pandas`가 초기화되지 않고 유지됩니다.

---

## 4. 단계별 실행 가이드

모든 명령은 **프로젝트 루트 디렉터리**에서 실행하며, Windows 한글 인코딩 오류 방지를 위해 `python -X utf8` 옵션을 사용합니다.

### Step 1. 학습·평가 데이터 분리 (`separate.py`)

`pandas` 설치 후 데이터 분리 스크립트를 실행해 분할 데이터를 확인·생성합니다. *(이미 `pairs_gt_relabelled.csv`를 그대로 사용하는 경우 생략 가능합니다.)*

```powershell
uv run --no-sync python -X utf8 separate.py
```

*(※ `separate.py`가 `src/` 폴더 내부에 있다면 `src/separate.py`로 실행합니다.)*

### Step 2. 정답 데이터 정합성 검증 (`src/data_validator.py`)

요구사항 JSON 파일들과 `pairs_gt_relabelled.csv`의 필수 항목, 라벨, 중복 쌍, 분할 간 데이터 누수(Data Leakage) 여부를 검증합니다.

* **로컬 `src/data/output/`에 모든 문서의 `.requirements.json` 파일이 있는 경우 (권장):**
  ```powershell
  uv run --no-sync python -X utf8 src/data_validator.py `
    --req (Get-ChildItem "src/data/output/*.requirements.json") `
    --pairs "src/data/output/pairs_gt_relabelled.csv" `
    --ignore_text_mismatch `
    --error_out "src/data/output/validation_errors.csv"
  ```

* **일부 문서의 요구사항 JSON만 로컬에 있는 경우:**
  ```powershell
  uv run --no-sync python -X utf8 src/data_validator.py `
    --req "src/data/output/제안요청서.pdf.requirements.json" `
    --pairs "src/data/output/pairs_gt_relabelled.csv" `
    --allow_unknown_req_id `
    --ignore_text_mismatch `
    --error_out "src/data/output/validation_errors.csv"
  ```

* **정상 통과 기준:** `[검증 통과] 형식, 라벨, ID 참조, 중복 쌍, 분할 데이터 누수 오류가 0건입니다.` 출력 확인

### Step 3. 파인튜닝 모델 추론 실행 (`ft_pred.csv` 생성 — 팀원3 진행)

학습된 QLoRA 어댑터를 적용하여 `test` 분할(18건)에 대한 예측 파일 `src/data/output/ft_pred.csv`를 생성합니다.

```powershell
uv run --no-sync python -X utf8 main.py `
  --pairs "src/data/output/pairs_gt_relabelled.csv" `
  --split test `
  --adapter "<학습된_QLoRA_어댑터_경로>" `
  --out "src/data/output/ft_pred.csv"
```

*(※ 어댑터 인자명은 팀원3의 `main.py` 구현 옵션에 맞춰 실행합니다.)*

### Step 4. 파인튜닝 전·후 성능 비교 평가 (`src/evaluate.py`)

기준선 파일 `base_pred.csv`와 새로 생성한 `ft_pred.csv`를 함께 입력해 **성능 향상 폭과 프로젝트 목표 달성 여부**를 확인합니다.

```powershell
uv run --no-sync python -X utf8 src/evaluate.py `
  --gt "src/data/output/pairs_gt_relabelled.csv" `
  --split test `
  --base_pred "src/data/output/base_pred.csv" `
  --ft_pred "src/data/output/ft_pred.csv" `
  --error_out "src/data/output/compare_error_cases.csv" `
  --report_out "src/data/output/compare_eval_report.json"
```

* **목표 달성 판정 기준:**
  * **목표 1:** Fine-Tuned 모델의 `Macro F1 >= 0.75`
  * **목표 2:** Base 모델 대비 `Macro F1 향상 폭 >= +0.05` (`Base Macro F1: 0.7407` 기준 `0.7907` 이상)
  * **완전성 조건:** `test` 18건 전체에 대해 예측 누락 및 JSON 파싱 실패가 0건(`is_complete: true`)이어야 최종 `PASS`로 판정

### Step 5. 최종 결과 CSV 추적 가능성(Traceability) 검증 (팀원2 후처리 연동 후)

후처리·그룹핑을 거쳐 최종 산출물(`final_results.csv`)이 생성되면 원본 요구사항 ID(`req_id`)가 100% 반영되었는지 검증합니다.

```powershell
uv run --no-sync python -X utf8 src/evaluate.py `
  --gt "src/data/output/pairs_gt_relabelled.csv" `
  --split test `
  --base_pred "src/data/output/base_pred.csv" `
  --ft_pred "src/data/output/ft_pred.csv" `
  --req "src/data/output/제안요청서.pdf.requirements.json" `
  --final_results "src/data/output/final_results.csv" `
  --error_out "src/data/output/compare_error_cases.csv" `
  --report_out "src/data/output/compare_eval_report.json"
```