"""FastAPI 서버: 조건을 받아 결과를 돌려준다.

실행 (프로젝트 맨 위 폴더에서)
    uvicorn api:app --reload

확인
    http://127.0.0.1:8000/api/movies?target_date=2026-11-08
    http://127.0.0.1:8000/api/movie-list
    http://127.0.0.1:8000/api/trend?movie_cd=20261807
    http://127.0.0.1:8000/docs   (자동 문서)

데이터 갱신
    clean.py를 다시 실행해 CSV가 바뀌면, 다음 요청 때 자동으로 다시 읽는다 (서버 재시작 불필요).

편성 판단 지표
    최근 7일(D-7 ~ D-1) 값(*_7d_prev)은 clean.py가 계산해 CSV에 넣어 둔다. 서버는 그대로 읽어 전달만 한다.

오류 응답
    404 조건에 맞는 데이터 없음 (범위 밖 날짜, 없는 영화코드)
    422 입력 형식 오류 (날짜 형식, 빈 영화코드 → 한국어 안내)
    503 데이터 파일이 없거나 읽을 수 없음 (clean.py 실행 필요)
"""
import logging
import threading
from datetime import date
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

ROOT = Path(__file__).resolve().parent
CLEAN_DIR = ROOT / "data" / "clean"
SAMPLE_DIR = ROOT / "data" / "sample"

NO_DATA_MSG = "조건에 맞는 데이터가 없습니다"

COLUMNS = [
    "date", "rank", "movie_cd", "movie_nm", "open_dt", "week_since_open",
    "sales_amt", "audi_cnt", "scrn_cnt", "show_cnt", "audi_per_show",
    # 편성 판단용: 전날(D-1)까지 최근 7일 값. clean.py가 계산해 둔 값을 그대로 쓴다
    "days_in_7d_prev", "audi_per_show_7d_prev", "efficiency_7d_prev",
]
REQUIRED = ["date", "movie_cd", "audi_cnt", "show_cnt"]        # 없으면 서비스할 수 없는 컬럼
NUMBERS = ["rank", "sales_amt", "audi_cnt", "scrn_cnt", "show_cnt", "audi_per_show", "week_since_open",
           "days_in_7d_prev", "audi_per_show_7d_prev", "efficiency_7d_prev"]
INTEGERS = ["rank", "week_since_open", "days_in_7d_prev"]

log = logging.getLogger("uvicorn.error")


class DataError(Exception):
    """데이터 파일이 없거나 읽을 수 없음 → 503"""


# ── 데이터 읽기 ─────────────────────────────
def data_files() -> tuple[list[Path], str]:
    """정리된 CSV 목록과 출처. data/clean/ 이 비어 있으면 data/sample/ (clean.py --make-sample 결과)을 쓴다."""
    files = sorted(CLEAN_DIR.glob("*.csv"))
    if files:
        return files, "clean"
    return sorted(SAMPLE_DIR.glob("*.csv")), "sample"


def read_one(path: Path) -> pd.DataFrame:
    try:
        return pd.read_csv(path, encoding="utf-8-sig", dtype={"movie_cd": str})
    except (OSError, UnicodeDecodeError, pd.errors.ParserError, pd.errors.EmptyDataError) as e:
        raise DataError(f"{path.parent.name}/{path.name} 파일을 읽을 수 없습니다 ({type(e).__name__}). "
                        "python clean.py 를 다시 실행해 주세요.") from e


def read_data(files: list[Path]) -> pd.DataFrame:
    if not files:
        raise DataError("data/clean/ 과 data/sample/ 에 CSV 파일이 없습니다. python clean.py 를 실행해 주세요.")

    df = pd.concat([read_one(f) for f in files], ignore_index=True)
    lost = [c for c in REQUIRED if c not in df.columns]
    if lost:
        raise DataError(f"데이터 파일에 필수 컬럼이 없습니다: {', '.join(lost)}. python clean.py 를 다시 실행해 주세요.")
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        # 예전 형식 CSV여도 서버는 멈추지 않게 빈칸으로 두고 경고만 남긴다 (해당 값은 화면에서 '판정 불가')
        log.warning("정리 결과에 없는 컬럼이 있어 빈칸으로 둡니다: %s (python clean.py 를 다시 실행하세요)", missing)
    df = df.reindex(columns=COLUMNS).copy()

    # 형식이 틀린 칸은 빈칸으로 (한 칸 때문에 전체 로딩이 실패하지 않도록)
    for c in NUMBERS:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    day = pd.to_datetime(df["date"], errors="coerce")
    opened = pd.to_datetime(df["open_dt"], errors="coerce")
    df["date"] = day.dt.strftime("%Y-%m-%d")
    df["open_dt"] = opened.dt.strftime("%Y-%m-%d")
    df["movie_cd"] = df["movie_cd"].astype("string").str.strip()

    # 날짜·영화코드가 없는 행은 키를 만들 수 없어 제외
    bad = df["date"].isna() | df["movie_cd"].isna() | (df["movie_cd"] == "")
    if bad.any():
        log.warning("날짜나 영화코드가 비어 있거나 형식이 틀린 행 %d개를 제외합니다.", int(bad.sum()))
        df, day, opened = df[~bad], day[~bad], opened[~bad]

    df["movie_nm"] = df["movie_nm"].fillna(df["movie_cd"])   # 영화명이 비면 영화코드로 표시
    if df["audi_per_show"].isna().all():
        df["audi_per_show"] = (df["audi_cnt"] / df["show_cnt"].where(df["show_cnt"] > 0)).round(1)
    # 개봉 주차 = (조회 날짜 - 개봉일) // 7 + 1. clean.py 값이 있으면 그대로 쓴다 (같은 공식)
    if df["week_since_open"].isna().all():
        df["week_since_open"] = (day - opened).dt.days // 7 + 1
    for c in INTEGERS:
        df[c] = df[c].round().astype("Int64")
    return df.drop_duplicates(subset=["date", "movie_cd"]).reset_index(drop=True)


class DataStore:
    """CSV가 바뀌었을 때만 다시 읽는 캐시.

    - 파일 목록과 수정 시각을 비교해 바뀐 경우에만 다시 읽는다.
    - 여러 요청이 동시에 와도 한 번만 읽도록 잠금(lock)을 건다.
    - 다시 읽다 실패하면 (예: clean.py가 파일을 쓰는 중) 직전 데이터를 계속 쓴다.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._df: pd.DataFrame | None = None
        self._signature = None
        self.source = None   # "clean" 또는 "sample"

    @staticmethod
    def _signature_of(files: list[Path]):
        return tuple((str(f), f.stat().st_mtime_ns, f.stat().st_size) for f in files)

    def get(self) -> pd.DataFrame:
        with self._lock:
            try:
                files, source = data_files()
                sig = self._signature_of(files)
                if sig != self._signature:
                    self._df = read_data(files)
                    self._signature, self.source = sig, source
                    log.info("데이터를 다시 읽었습니다 (%s): %d행", source, len(self._df))
            except Exception as e:
                if self._df is None:
                    if isinstance(e, DataError):
                        raise
                    log.exception("데이터를 읽지 못했습니다.")
                    raise DataError("데이터를 읽는 중 오류가 났습니다. python clean.py 를 다시 실행해 주세요.") from e
                log.exception("데이터를 다시 읽지 못해 직전 데이터를 사용합니다.")
            return self._df


store = DataStore()


def to_records(rows: pd.DataFrame) -> list[dict]:
    # NaN/NA는 JSON으로 보낼 수 없으므로 None으로 바꿈
    return rows.astype(object).where(rows.notna(), None).to_dict(orient="records")


def day_average(rows: pd.DataFrame) -> float | None:
    """당일 전체 평균 회당 관객 수 = 전체 관객 수 ÷ 전체 상영 횟수."""
    shows = rows["show_cnt"].sum()
    return round(float(rows["audi_cnt"].sum() / shows), 1) if shows else None


# ── API ─────────────────────────────
app = FastAPI(title="영화 상영 횟수 조정 도우미 API")


def msg(text: str) -> dict:
    """/docs 에 보여 줄 오류 응답 설명과 예시"""
    return {"description": text, "content": {"application/json": {"example": {"detail": text}}}}


ERR_503 = msg("데이터 파일이 없거나 읽을 수 없습니다. python clean.py 를 실행해 주세요.")
ERR_404 = msg(NO_DATA_MSG)
ERR_422_DATE = msg("날짜는 YYYY-MM-DD 형식의 실제 날짜로 넣어 주세요. 예: 2026-11-14")
ERR_422_MOVIE = msg("영화코드를 넣어 주세요. 예: 20261807")


@app.exception_handler(DataError)
def data_error_handler(_: Request, exc: DataError):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


# 입력 형식 오류(422)도 영어 원문 대신 한국어 안내로 돌려준다
INPUT_HELP = {
    "target_date": "날짜는 YYYY-MM-DD 형식의 실제 날짜로 넣어 주세요. 예: 2026-11-14",
    "movie_cd": "영화코드를 넣어 주세요. 예: 20261807",
}


@app.exception_handler(RequestValidationError)
def validation_error_handler(_: Request, exc: RequestValidationError):
    fields = [e["loc"][-1] for e in exc.errors() if e.get("loc")]
    messages = [INPUT_HELP.get(f, f"{f} 값의 형식이 올바르지 않습니다.") for f in dict.fromkeys(fields)]
    return JSONResponse(status_code=422, content={"detail": " / ".join(messages) or "입력 형식이 올바르지 않습니다."})


@app.get("/api/dates", responses={404: ERR_404, 503: ERR_503})
def get_dates():
    """조회 가능한 날짜 범위 (화면에서 날짜 선택 범위로 사용)와 데이터 출처(clean / sample)."""
    dates = sorted(store.get()["date"].unique())
    if not dates:
        raise HTTPException(status_code=404, detail=NO_DATA_MSG)
    return {"min_date": dates[0], "max_date": dates[-1], "dates": dates, "source": store.source}


@app.get("/api/movies", responses={404: ERR_404, 422: ERR_422_DATE, 503: ERR_503})
def get_movies(target_date: date = Query(..., description="조회할 날짜 (YYYY-MM-DD)")):
    """해당 날짜의 영화 목록과 당일 평균 회당 관객 수.

    각 영화에 개봉 주차(week_since_open)와 clean.py가 계산한 최근 7일(D-7~D-1) 지표(*_7d_prev)를 담는다.
    편성 판단(주차 필터, 확대/유지/축소)은 화면(app.py)에서 한다.
    """
    df = store.get()
    key = target_date.isoformat()
    rows = df[df["date"] == key].sort_values("rank")
    if rows.empty:
        raise HTTPException(status_code=404, detail=NO_DATA_MSG)

    return {
        "date": key,
        "count": len(rows),
        "day_avg_audi_per_show": day_average(rows),
        "movies": to_records(rows),
    }


@app.get("/api/movie-list", responses={503: ERR_503})
def get_movie_list():
    """수집 기간에 한 번이라도 나온 영화 목록 (누적 관객 수 많은 순)."""
    df = store.get()
    movies = (
        df.groupby("movie_cd", as_index=False)
        .agg(movie_nm=("movie_nm", "last"), total_audi=("audi_cnt", "sum"), days=("date", "nunique"))
        .sort_values("total_audi", ascending=False)
    )
    return {"count": len(movies), "movies": to_records(movies)}


@app.get("/api/trend", responses={404: ERR_404, 422: ERR_422_MOVIE, 503: ERR_503})
def get_trend(movie_cd: str = Query(..., min_length=1, max_length=20, description="영화코드")):
    """선택한 영화의 날짜별 추이 (당일 평균 회당 관객 수도 함께)."""
    df = store.get()
    rows = df[df["movie_cd"] == movie_cd.strip()].sort_values("date")
    if rows.empty:
        raise HTTPException(status_code=404, detail=NO_DATA_MSG)

    day_avg = df.groupby("date").apply(day_average, include_groups=False).rename("day_avg_audi_per_show")
    rows = rows.join(day_avg, on="date")
    cols = ["date", "rank", "week_since_open", "audi_cnt", "show_cnt", "audi_per_show", "day_avg_audi_per_show"]
    return {
        "movie_cd": movie_cd.strip(),
        "movie_nm": rows["movie_nm"].iloc[-1],
        "points": to_records(rows[cols]),
    }