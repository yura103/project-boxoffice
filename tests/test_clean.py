"""clean.py 값 확인 테스트

실행 (프로젝트 맨 위 폴더에서)
    pytest -v

A. 함수 테스트  : 일부러 문제를 넣은 작은 표로 clean.py 함수가 제대로 고치는지 확인 (데이터 파일 없이 실행됨)
B. 결과 테스트  : clean.py가 만든 data/clean/boxoffice_clean.csv 가 규칙을 지키는지 확인
                 (먼저 python clean.py 를 실행해야 함. 파일이 없으면 건너뜀)
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import clean  # noqa: E402


def make_box(rows):
    cols = ["date", "rank", "movie_cd", "movie_nm", "open_dt", "sales_amt", "audi_cnt", "scrn_cnt", "show_cnt"]
    return pd.DataFrame(rows, columns=cols).astype(str)


ROW_A = ["2026-11-01", "1", "20260001", "영화A", "2026-10-01", "1000000", "100", "50", "200"]
ROW_B = ["2026-11-01", "2", "20260002", "영화B", "2026-10-15", "500000", "50", "20", "80"]


# ── A. 함수 테스트 ─────────────────────────────

def test_완전히_같은_중복은_하나만_남긴다():
    log = {}
    out = clean.clean_boxoffice(make_box([ROW_A, ROW_A, ROW_B]), log)
    assert len(out) == 2
    assert log["dup_exact"] == 1


def test_키는_같고_값이_다르면_마지막_값을_남긴다():
    fixed = ROW_A.copy()
    fixed[6] = "120"  # 관객수만 다름 (보정된 값)
    log = {}
    out = clean.clean_boxoffice(make_box([ROW_A, fixed]), log)
    assert len(out) == 1
    assert log["dup_key"] == 1
    assert out["audi_cnt"].iloc[0] == 120


def test_필수값이_비면_지우고_0은_지우지_않는다():
    empty = ROW_B.copy()
    empty[6] = ""       # 관객수 빈칸 → 지움
    zero = ["2026-11-01", "3", "20260003", "영화C", "2026-10-01", "0", "0", "1", "1"]  # 관객수 0 → 남김
    log = {}
    out = clean.clean_boxoffice(make_box([ROW_A, empty, zero]), log)
    assert log["na"] == 1
    assert "20260003" in set(out["movie_cd"])


def test_날짜_두_형식_모두_읽는다():
    s = clean.to_date(pd.Series(["2026-11-01", "20261101", "날짜아님"]))
    assert s.iloc[0] == s.iloc[1] == pd.Timestamp("2026-11-01")
    assert pd.isna(s.iloc[2])


def test_쉼표가_있는_숫자도_읽는다():
    assert clean.to_number(pd.Series(["1,234"])).iloc[0] == 1234


def test_결합해도_행_수가_그대로이고_실패도_센다():
    log = {}
    box = clean.clean_boxoffice(make_box([ROW_A, ROW_B]), log)
    info = clean.clean_info(pd.DataFrame({"movie_cd": ["20260001", "20260001"], "genre_nm": ["드라마", "드라마"]}), log)
    merged = clean.merge_all(box, info, None, log)
    assert len(merged) == 2                       # 상세정보 중복이 있어도 행이 늘지 않음
    assert log["info_ok"] == 1 and log["info_fail"] == 1
    assert merged.loc[merged["movie_cd"] == "20260002", "genre_nm"].iloc[0] == "정보없음"


def test_공휴일_표시():
    log = {}
    box = clean.clean_boxoffice(make_box([ROW_A, ROW_B]), log)
    clean.clean_info(None, log)
    hol = clean.clean_holidays(pd.DataFrame({"locdate": ["20261101"], "dateName": ["테스트휴일"], "isHoliday": ["Y"]})
                               .rename(columns=clean.RENAME), log)
    merged = clean.merge_all(box, None, hol, log)
    assert merged["is_holiday"].all()
    assert (merged["day_type"] == "공휴일").all()


def test_재개봉작은_정리_단계에서_제거하고_기록한다():
    rerun = ["2026-11-01", "3", "20160001", "옛날영화", "2016-12-07", "900000", "90", "26", "30"]
    year_ago = ["2026-11-01", "4", "20250001", "딱1년", "2025-11-01", "100000", "10", "5", "10"]   # 366일째 → 남김
    log = {}
    out = clean.clean_boxoffice(make_box([ROW_A, rerun, year_ago]), log)
    assert "20160001" not in set(out["movie_cd"])
    assert "20250001" in set(out["movie_cd"])
    assert log["rerelease"] == 1
    assert log["box_raw"] - log["dup_exact"] - log["dup_key"] - log["na"] - log["rerelease"] == log["box_clean"]


def test_상영_1회당_관객수_계산():
    zero_show = ["2026-11-01", "3", "20260003", "영화C", "2026-10-01", "1000", "10", "1", "0"]  # 상영 0회
    log = {}
    box = clean.clean_boxoffice(make_box([ROW_A, zero_show]), log)
    clean.clean_info(None, log)
    merged = clean.merge_all(box, None, None, log)
    a = merged.set_index("movie_cd")["audi_per_show"]
    assert a["20260001"] == 0.5          # 관객 100명 ÷ 상영 200회
    assert pd.isna(a["20260003"])        # 상영 0회면 나누지 않고 빈칸


def test_개봉_주차_계산():
    rows = [["2026-11-14", "1", "20260001", "영화A", "2026-11-14", "1000", "10", "1", "5"],   # 개봉일 = 1일째, 1주차
            ["2026-11-14", "2", "20260002", "영화B", "2026-11-07", "1000", "10", "1", "5"],   # 8일째, 2주차
            ["2026-11-14", "3", "20260003", "영화C", "2026-11-15", "1000", "10", "1", "5"],   # 개봉 전 시사회, 0주차
            ["2026-11-14", "4", "20260004", "영화D", "", "1000", "10", "1", "5"]]             # 개봉일 없음
    log = {}
    box = clean.clean_boxoffice(make_box(rows), log)
    clean.clean_info(None, log)
    m = clean.merge_all(box, None, None, log).set_index("movie_cd")
    assert m.loc["20260001", "days_since_open"] == 1 and m.loc["20260001", "week_since_open"] == 1
    assert m.loc["20260002", "days_since_open"] == 8 and m.loc["20260002", "week_since_open"] == 2
    assert m.loc["20260003", "week_since_open"] == 0
    assert pd.isna(m.loc["20260004", "week_since_open"])


def test_점유율과_효율지수():
    a = ["2026-11-14", "1", "20260001", "영화A", "2026-11-01", "0", "300", "1", "100"]   # 상영 1회당 3명
    b = ["2026-11-14", "2", "20260002", "영화B", "2026-11-01", "0", "100", "1", "100"]   # 상영 1회당 1명
    log = {}
    box = clean.clean_boxoffice(make_box([a, b]), log)
    clean.clean_info(None, log)
    m = clean.merge_all(box, None, None, log).set_index("movie_cd")
    assert m.loc["20260001", "show_share"] == 50.0 and m.loc["20260001", "audi_share"] == 75.0
    assert m.loc["20260001", "efficiency"] == 1.5     # 3명 ÷ 그날 평균 2명
    assert m.loc["20260002", "efficiency"] == 0.5


def test_키_중복이면_가장_나중에_수집한_값을_남긴다():
    old = make_box([ROW_A]).assign(fetched_at="2026-11-16T09:00:00")
    new = make_box([ROW_A]).assign(fetched_at="2026-11-19T06:00:00")
    new["audi_cnt"] = "99"
    log = {}
    out = clean.clean_boxoffice(pd.concat([new, old]), log)   # 순서를 일부러 거꾸로
    assert out["audi_cnt"].iloc[0] == 99


def test_효율지수는_반올림_전_값으로_계산():
    a = ["2026-11-14", "1", "20260001", "영화A", "2026-11-01", "0", "1006", "1", "100"]   # 10.06명
    b = ["2026-11-14", "2", "20260002", "영화B", "2026-11-01", "0", "994", "1", "100"]    # 9.94명
    log = {}
    box = clean.clean_boxoffice(make_box([a, b]), log)
    clean.clean_info(None, log)
    m = clean.merge_all(box, None, None, log).set_index("movie_cd")
    assert m.loc["20260001", "efficiency"] == 1.01      # 10.06 ÷ 10 (반올림한 10.1로 나누면 1.01이 아닌 값이 나올 수 있음)
    assert m.loc["20260002", "efficiency"] == 0.99


def test_최근_7일_효율지수():
    # 영화A: 3일 모두 Top10 (매일 관객 300, 상영 100) / 영화B: 마지막 날만 (관객 100, 상영 100)
    rows = []
    for d in ["2026-11-01", "2026-11-02", "2026-11-03"]:
        rows.append([d, "1", "20260001", "영화A", "2026-10-25", "0", "300", "1", "100"])
        rows.append([d, "2", "20260009", "영화Z", "2026-10-25", "0", "100", "1", "100"])
    rows.append(["2026-11-03", "3", "20260002", "영화B", "2026-10-25", "0", "100", "1", "100"])
    log = {}
    box = clean.clean_boxoffice(make_box(rows), log)
    clean.clean_info(None, log)
    m = clean.merge_all(box, None, None, log)
    last = m[m["date"] == pd.Timestamp("2026-11-03")].set_index("movie_cd")
    # 3일 합계: 전체 관객 1300 ÷ 상영 700 = 1.857... / 영화A 900 ÷ 300 = 3 → 1.62
    assert last.loc["20260001", "days_in_7d"] == 3
    assert last.loc["20260001", "audi_7d"] == 900 and last.loc["20260001", "show_7d"] == 300
    assert last.loc["20260001", "efficiency_7d"] == round(3 / (1300 / 700), 2)
    assert last.loc["20260002", "days_in_7d"] == 1
    assert last.loc["20260001", "window_days_7d"] == 3          # 데이터가 3일뿐


def test_7일_창은_8일_전_데이터를_포함하지_않음():
    rows = [["2026-11-01", "1", "20260001", "영화A", "2026-10-25", "0", "999", "1", "1"],
            ["2026-11-08", "1", "20260001", "영화A", "2026-10-25", "0", "100", "1", "100"]]
    log = {}
    box = clean.clean_boxoffice(make_box(rows), log)
    clean.clean_info(None, log)
    m = clean.merge_all(box, None, None, log)
    r = m[m["date"] == pd.Timestamp("2026-11-08")].iloc[0]
    assert r["audi_7d"] == 100 and r["days_in_7d"] == 1


def test_전주_대비_하루_평균_관객_증감률():
    rows = []
    for i in range(1, 15):   # 11/1~11/14, 영화A: 전주 매일 1000명, 이번 주 매일 500명
        d = f"2026-11-{i:02d}"
        audi = "1000" if i <= 7 else "500"
        rows.append([d, "1", "20260001", "영화A", "2026-10-25", "0", audi, "1", "100"])
    rows.append(["2026-11-14", "2", "20260002", "영화B", "2026-11-12", "0", "300", "1", "30"])   # 이번 주 개봉
    log = {}
    box = clean.clean_boxoffice(make_box(rows), log)
    clean.clean_info(None, log)
    m = clean.merge_all(box, None, None, log)
    last = m[m["date"] == pd.Timestamp("2026-11-14")].set_index("movie_cd")
    assert last.loc["20260001", "audi_avg_7d"] == 500
    assert last.loc["20260001", "audi_avg_prev7d"] == 1000
    assert last.loc["20260001", "audi_change_7d"] == -50.0
    assert last.loc["20260001", "window_days_prev7d"] == 7
    assert pd.isna(last.loc["20260002", "audi_change_7d"])       # 전주 기록 없음 → 빈칸
    assert last.loc["20260002", "days_in_prev7d"] == 0


# ── B. 결과 테스트 ─────────────────────────────

OUT = ROOT / "data" / "clean" / "boxoffice_clean.csv"


@pytest.fixture(scope="module")
def df():
    if not OUT.exists():
        pytest.skip("data/clean/boxoffice_clean.csv 가 없습니다. 먼저 python clean.py 를 실행하세요.")
    return pd.read_csv(OUT, dtype={"movie_cd": str})


def test_키_중복_없음(df):
    assert not df.duplicated(subset=["date", "movie_cd"]).any()


def test_필수값_빈칸_없음(df):
    assert df[["date", "movie_cd", "audi_cnt"]].notna().all().all()


def test_관객수와_매출액은_0_이상(df):
    assert (df["audi_cnt"] >= 0).all()
    assert (df["sales_amt"] >= 0).all()


def test_순위는_1부터_10(df):
    assert df["rank"].between(1, 10).all()


def test_재개봉작이_남아_있지_않음(df):
    assert not (df["days_since_open"] > clean.RERELEASE_DAYS).any()
    assert "is_rerelease" not in df.columns


def test_하루에_10편_이하(df):
    assert (df.groupby("date").size() <= 10).all()


def test_같은_날_순위가_겹치면_관객수가_같아야_함(df):
    # KOBIS는 관객 수가 같으면 공동 순위를 준다 (예: 2026-06-24 슈퍼걸·눈동자 34,938명 공동 2위, 3위 없음)
    tied = df[df.duplicated(subset=["date", "rank"], keep=False)]
    assert (tied.groupby(["date", "rank"])["audi_cnt"].nunique() == 1).all(), tied


def test_평균_관람료가_상식적인_범위(df):
    price = df["avg_price"].dropna()
    # 너무 넓게 잡으면 의미가 없고, 좁게 잡으면 특별관 때문에 실패함. 실제 데이터를 보고 조정하기
    assert price.between(1000, 50000).all(), price[~price.between(1000, 50000)]


def test_상영_1회당_관객수가_맞게_계산됨(df):
    ok = df.dropna(subset=["audi_per_show"])
    assert ((ok["audi_cnt"] / ok["show_cnt"]).round(1) - ok["audi_per_show"]).abs().max() < 0.01
    assert (ok["audi_per_show"] >= 0).all()


def test_하루_점유율_합계는_100(df):
    for col in ["show_share", "audi_share"]:
        total = df.groupby("date")[col].sum()
        assert ((total - 100).abs() < 1).all(), total     # 반올림 때문에 1% 이내 오차 허용


def test_7일_값의_범위(df):
    assert df["days_in_7d"].between(1, 7).all()
    assert df["window_days_7d"].between(1, 7).all()
    assert (df["days_in_7d"] <= df["window_days_7d"]).all()
    assert (df["audi_7d"] >= df["audi_cnt"]).all()       # 7일 합은 그날 값 이상
    assert df["days_in_prev7d"].between(0, 7).all()
    ok = df.dropna(subset=["audi_change_7d"])
    if ok.empty:          # 전주 데이터가 없는 짧은 기간(예: 일주일치만)이면 비교할 값이 없음
        return
    re = (ok["audi_7d"] / ok["days_in_7d"]) / (ok["audi_prev7d"] / ok["days_in_prev7d"]) * 100 - 100
    assert (re - ok["audi_change_7d"]).abs().max() < 0.06     # 소수 첫째 자리 반올림 허용
