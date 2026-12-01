# 영화 상영 횟수 조정 도우미

'AI개발환경의 이해' 기말 팀 프로젝트입니다.

**경영 질문**: 멀티플렉스 편성 담당자가 특정 날짜에 개봉 2~6주차 영화 중 어느 영화의 상영 횟수를 확대·유지·축소해야 할까?

**판정 기준**: 전날까지 최근 7일 상영 효율(같은 7일 Top 10 평균 대비)이 110% 초과면 확대, 90~110%면 유지, 90% 미만이면 축소

## 데이터

| 데이터 | 출처 | 결합 기준 |
|---|---|---|
| 일별 박스오피스 (관객 수·매출액·스크린 수·상영 횟수) | 영화진흥위원회 오픈API | 날짜, 영화코드 |
| 공휴일 | 한국천문연구원 특일 정보 API (공공데이터포털) | 날짜 |
| 영화 상세정보 (장르·관람등급) | 영화진흥위원회 오픈API | 영화코드 |

행 하나 = 날짜 × 영화. 핵심 지표는 상영 1회당 관객 수(관객 수 ÷ 상영 횟수)입니다.

## 설치

```bash
git clone https://github.com/profitj/project-boxoffice.git
cd project-boxoffice
python -m venv .venv
.venv\Scripts\Activate.ps1      # Windows PowerShell
# source .venv/Scripts/activate  # Windows Git Bash
# source .venv/bin/activate      # macOS / Linux
pip install -r requirements.txt
```

> PowerShell에서 "스크립트를 실행할 수 없으므로…" 오류가 나면 `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`를 한 번 실행한 뒤 다시 시도하세요.

## 실행

```bash
uvicorn api:app --reload        # API 서버
streamlit run app.py            # 화면 (다른 터미널에서)
```

서버는 `data/clean/boxoffice_clean.csv`를 읽고, 없으면 `data/sample/`의 샘플을 읽습니다.

| 상황 | 할 일 | 화면에 나오는 기간 |
|---|---|---|
| 인증키 없음, 정리도 안 함 | 바로 실행 | 샘플 30일 (2026-10-17 ~ 11-15) |
| 인증키 없음, 전체 기간을 보고 싶음 | `python clean.py` (저장소의 `data/raw/`로 정리) | 전체 182일 (2026-05-18 ~ 11-15) |
| 새로 수집 | `.env.example`을 복사해 `.env`에 키를 넣고 `python collect.py` → `python collect_extra.py` → `python clean.py` | 수집한 기간 |

- 샘플은 정리가 끝난 결과(전체 기간으로 계산한 7일 지표 포함)라 샘플 첫날부터 판정 카드가 나옵니다.
- 샘플을 다시 만들려면 `python clean.py --make-sample` (마지막 30일, 예전 샘플은 지워짐).
- `data/clean/`은 git에 올리지 않습니다 (`.gitignore`).

## 테스트

```bash
python clean.py     # 정리 결과 만들기 (결과 파일 테스트에 필요)
pytest -q           # 37 passed
```

`python clean.py`를 안 하면 정리 결과를 확인하는 테스트 11개는 건너뜁니다 (26 passed, 11 skipped).

## 폴더 구조

```
collect.py        수집 1: 일별 박스오피스
collect_extra.py  수집 2: 공휴일·영화 상세정보 (collect.py 다음에 실행)
clean.py          정리·결합
api.py            FastAPI 서버
app.py            Streamlit 화면
data/raw/         수집 원본 (박스오피스·공휴일·상세정보 CSV)
data/clean/       정리 결과 (clean.py가 만듦, git 제외)
data/sample/      data/clean이 없을 때 서버가 쓰는 정리된 30일 샘플
reports/          건수 검증표 (count_check.md)
docs/prompts.md   AI와 작업한 과정 기록
tests/            테스트
```

## 팀

| 이름 | 담당 |
|---|---|
| 이윤정 | 수집, 배포, README |
| 이승주 | 정리·결합, 건수 검증표, 테스트 |
| 김유라 | 서버, 화면 |