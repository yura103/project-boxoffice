"""clean.py 값 확인 테스트

실행 (프로젝트 맨 위 폴더에서)
    pytest -v

A. 함수 테스트  : 일부러 문제를 넣은 작은 표로 clean.py 함수가 제대로 고치는지 확인 (데이터 파일 없이 실행됨)
                 (전날(D-1)까지 최근 7일 지표, 30일 샘플 만들기 포함)
B. 결과 테스트  : clean.py가 만든 data/clean/boxoffice_clean.csv 가 규칙을 지키는지 확인
                 (먼저 python clean.py 를 실행해야 함. 파일이 없으면 건너뜀)
C. api.py 테스트 : data/clean 이 없으면 data/sample 을 읽는지, 예전 형식 CSV에도 멈추지 않는지 (데이터 파일 없이 실행됨)
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import api  # noqa: E402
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


def test_개봉일이_빈_행은_지우지_않고_건수를_기록한다():
    no_open = ["2026-11-01", "3", "20260003", "영화C", "", "1000", "10", "1", "5"]   # 개봉일 빈칸 → 남김
    log = {}
    out = clean.clean_boxoffice(make_box([ROW_A, ROW_B, no_open]), log)
    assert "20260003" in set(out["movie_cd"])
    assert log["na"] == 0                      # 개봉일은 필수값이 아니라 제거 건수에 들어가지 않음
    assert log["no_open_dt"] == 1
    assert list(log["no_open_dt_rows"]["movie_nm"]) == ["영화C"]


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


def merged_days(rows):
    """make_box → 정리 → 결합까지 한 번에 (상세정보·공휴일 없이)"""
    log = {}
    box = clean.clean_boxoffice(make_box(rows), log)
    clean.clean_info(None, log)
    return clean.merge_all(box, None, None, log)


def on(m, day):
    return m[m["date"] == pd.Timestamp(day)].set_index("movie_cd")


def test_저장_컬럼에_화면이_쓰지_않는_옛_컬럼이_없다():
    # 점유율·당일 효율·평균 관람료·당일 포함 7일·전주 비교 컬럼은 api.py·app.py가 쓰지 않아 저장하지 않는다
    removed = ["show_share", "audi_share", "efficiency", "avg_price", "days_in_7d", "audi_7d", "show_7d",
               "audi_per_show_7d", "efficiency_7d", "window_days_7d", "audi_avg_7d",
               "days_in_prev7d", "audi_avg_prev7d", "audi_change_7d", "window_days_prev7d", "audi_prev7d"]
    assert not set(removed) & set(clean.OUT_COLS)
    assert {"days_in_7d_prev", "audi_per_show_7d_prev", "efficiency_7d_prev", "week_since_open"} <= set(clean.OUT_COLS)


def test_샘플은_마지막_30일만_남기고_예전_샘플은_지운다(tmp_path, monkeypatch):
    monkeypatch.setattr(clean, "SAMPLE_DIR", tmp_path)
    (tmp_path / "boxoffice_20261108_20261114.csv").write_text("old", encoding="utf-8")
    (tmp_path / ".gitkeep").write_text("", encoding="utf-8")
    out = pd.DataFrame({"date": pd.date_range("2026-01-01", periods=40).strftime("%Y-%m-%d"), "movie_cd": "A"})

    clean.make_sample(out, days=30)

    csvs = sorted(p.name for p in tmp_path.glob("*.csv"))
    assert csvs == ["boxoffice_clean_sample_20260111_20260209.csv"]   # 예전 샘플은 지워짐
    assert (tmp_path / ".gitkeep").exists()
    saved = pd.read_csv(tmp_path / csvs[0], encoding="utf-8-sig")
    assert saved["date"].nunique() == 30 and saved["date"].min() == "2026-01-11"


def test_키_중복이면_가장_나중에_수집한_값을_남긴다():
    old = make_box([ROW_A]).assign(fetched_at="2026-11-16T09:00:00")
    new = make_box([ROW_A]).assign(fetched_at="2026-11-19T06:00:00")
    new["audi_cnt"] = "99"
    log = {}
    out = clean.clean_boxoffice(pd.concat([new, old]), log)   # 순서를 일부러 거꾸로
    assert out["audi_cnt"].iloc[0] == 99


def test_효율지수는_반올림_전_값으로_계산():
    # 11/1~11/7 매일 A 10.06명, B 9.94명 → 11/8의 최근 7일(11/1~11/7) 전체 평균 10명
    rows = []
    for i in range(1, 9):
        d = f"2026-11-{i:02d}"
        rows.append([d, "1", "20260001", "영화A", "2026-10-25", "0", "1006", "1", "100"])
        rows.append([d, "2", "20260002", "영화B", "2026-10-25", "0", "994", "1", "100"])
    last = on(merged_days(rows), "2026-11-08")
    assert last.loc["20260001", "efficiency_7d_prev"] == 1.01   # 10.06 ÷ 10 (반올림한 10.1로 나누면 1.01이 아닌 값이 나올 수 있음)
    assert last.loc["20260002", "efficiency_7d_prev"] == 0.99


def test_최근_7일_효율지수는_전날까지로_계산():
    # 11/1~11/8: 영화A 매일 관객 300·상영 100(회당 3명), 영화Z 매일 관객 100·상영 100(회당 1명)
    # 11/8 당일 A 관객이 크게 늘어도 11/8의 최근 7일(11/1~11/7)에는 들어가면 안 된다
    rows = []
    for i in range(1, 9):
        d = f"2026-11-{i:02d}"
        rows.append([d, "1", "20260001", "영화A", "2026-10-25", "0", "9999" if i == 8 else "300", "1", "100"])
        rows.append([d, "2", "20260009", "영화Z", "2026-10-25", "0", "100", "1", "100"])
    rows.append(["2026-11-08", "3", "20260002", "영화B", "2026-11-08", "0", "100", "1", "100"])   # 11/8 개봉 (1주차)
    m = merged_days(rows)
    last = on(m, "2026-11-08")
    # 11/1~11/7 합계: 전체 관객 2800 ÷ 상영 1400 = 2명 / 영화A 2100 ÷ 700 = 3명 → 효율 1.5
    assert last.loc["20260001", "days_in_7d_prev"] == 7
    assert last.loc["20260001", "audi_per_show_7d_prev"] == 3.0
    assert last.loc["20260001", "efficiency_7d_prev"] == 1.5
    assert last.loc["20260009", "efficiency_7d_prev"] == 0.5
    # 1주차 영화도 행은 남기고, 최근 7일 기록이 없으니 일수 0·효율 빈칸
    assert last.loc["20260002", "days_in_7d_prev"] == 0
    assert pd.isna(last.loc["20260002", "efficiency_7d_prev"])


def test_수집_초기라_7일이_안_차면_빈칸():
    # 11/1~11/7 데이터만 있으면, 어느 날도 '전날까지 7일'이 모두 수집되어 있지 않다 → 행은 남고 값은 빈칸
    rows = [[f"2026-11-{i:02d}", "1", "20260001", "영화A", "2026-10-25", "0", "300", "1", "100"] for i in range(1, 8)]
    m = merged_days(rows)
    assert len(m) == 7
    assert m["days_in_7d_prev"].isna().all() and m["efficiency_7d_prev"].isna().all()


def test_Top10_일수가_적으면_그_날들만으로_계산():
    # 11/1~11/7 영화A 매일(회당 1명), 영화D는 11/5·11/6 이틀만 Top10(회당 4명) → 11/8의 최근 7일 = 11/1~11/7
    rows = [[f"2026-11-{i:02d}", "1", "20260001", "영화A", "2026-10-25", "0", "100", "1", "100"] for i in range(1, 9)]
    rows += [[f"2026-11-{i:02d}", "2", "20260004", "영화D", "2026-10-25", "0", "400", "1", "100"] for i in (5, 6, 8)]
    d = on(merged_days(rows), "2026-11-08").loc["20260004"]
    assert d["days_in_7d_prev"] == 2
    assert d["audi_per_show_7d_prev"] == 4.0
    # 11/1~11/7 전체: 관객 100×7 + 400×2 = 1,500 / 상영 100×9 = 900 → 1.67명, D 효율 = 4 ÷ 1.67
    assert d["efficiency_7d_prev"] == round(4 / (1500 / 900), 2)


def test_7일_창은_8일_전_데이터를_포함하지_않음():
    # 11/9의 최근 7일 = 11/2~11/8. 11/1의 튀는 값(관객 999·상영 1)은 들어가면 안 된다
    rows = []
    for i in range(1, 10):
        d = f"2026-11-{i:02d}"
        audi, show = ("999", "1") if i == 1 else ("100", "100")
        rows.append([d, "1", "20260001", "영화A", "2026-10-25", "0", audi, "1", show])
    r = on(merged_days(rows), "2026-11-09").loc["20260001"]
    assert r["days_in_7d_prev"] == 7
    assert r["audi_per_show_7d_prev"] == 1.0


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
    # 평균 관람료 = 매출액 ÷ 관객 수 (저장 컬럼에서는 뺐지만, 매출액·관객 수 이상값 검증용으로 여기서 계산)
    price = (df["sales_amt"] / df["audi_cnt"].where(df["audi_cnt"] > 0)).dropna()
    # 너무 넓게 잡으면 의미가 없고, 좁게 잡으면 특별관 때문에 실패함. 실제 데이터를 보고 조정하기
    assert price.between(1000, 50000).all(), price[~price.between(1000, 50000)]


def test_상영_1회당_관객수가_맞게_계산됨(df):
    ok = df.dropna(subset=["audi_per_show"])
    assert ((ok["audi_cnt"] / ok["show_cnt"]).round(1) - ok["audi_per_show"]).abs().max() < 0.01
    assert (ok["audi_per_show"] >= 0).all()


def test_7일_값의_범위(df):
    dates = sorted(df["date"].unique())
    # 일수가 빈칸인 행은 수집 첫 7일뿐 ('전날까지 7일'이 모두 수집되어 있지 않은 날)
    assert set(df.loc[df["days_in_7d_prev"].isna(), "date"]) <= set(dates[:7])
    assert set(df.loc[df["date"].isin(dates[7:]), "days_in_7d_prev"].dropna().unique()) <= set(range(0, 8))
    assert df.loc[df["date"].isin(dates[7:]), "days_in_7d_prev"].notna().all()
    # 최근 7일 Top10 기록이 없으면(0일) 효율 빈칸, 있으면 효율은 0보다 큼
    assert df.loc[df["days_in_7d_prev"] == 0, "efficiency_7d_prev"].isna().all()
    has = df[df["days_in_7d_prev"] > 0]
    assert has["efficiency_7d_prev"].notna().all() and (has["efficiency_7d_prev"] > 0).all()


def test_최근_7일_효율을_다시_계산해도_같음(df):
    # 마지막 날 기준으로 '전날까지 7일'을 직접 계산해 저장된 값과 비교
    d = df.assign(day=pd.to_datetime(df["date"]))
    last = d["day"].max()
    win = d[(d["day"] >= last - pd.Timedelta(days=7)) & (d["day"] <= last - pd.Timedelta(days=1))]
    base = win["audi_cnt"].sum() / win["show_cnt"].sum()
    per = win.groupby("movie_cd")[["audi_cnt", "show_cnt"]].sum()
    for _, r in d[d["day"] == last].iterrows():
        if r["movie_cd"] not in per.index:
            assert pd.isna(r["efficiency_7d_prev"])
            continue
        a, s = per.loc[r["movie_cd"]]
        assert abs(r["efficiency_7d_prev"] - (a / s) / base) < 0.0051
        assert abs(r["audi_per_show_7d_prev"] - a / s) < 0.051


# ── C. api.py 데이터 읽기 (data/clean 이 없으면 data/sample) ─────────────────────────────

def write_clean_like(path, day="2026-01-08"):
    pd.DataFrame([{
        "date": day, "rank": 1, "movie_cd": "A", "movie_nm": "영화A", "open_dt": "2025-12-28",
        "week_since_open": 2, "sales_amt": 1000, "audi_cnt": 100, "scrn_cnt": 5, "show_cnt": 10,
        "audi_per_show": 10.0, "days_in_7d_prev": 7, "audi_per_show_7d_prev": 12.0, "efficiency_7d_prev": 1.2,
    }]).to_csv(path, index=False, encoding="utf-8-sig")


def test_api는_data_clean이_없으면_샘플을_읽는다(tmp_path, monkeypatch):
    clean_dir, sample_dir = tmp_path / "clean", tmp_path / "sample"
    clean_dir.mkdir()
    sample_dir.mkdir()
    write_clean_like(sample_dir / "boxoffice_clean_sample_x.csv")
    monkeypatch.setattr(api, "CLEAN_DIR", clean_dir)
    monkeypatch.setattr(api, "SAMPLE_DIR", sample_dir)

    files, source = api.data_files()
    assert source == "sample" and len(files) == 1
    data = api.read_data(files)
    assert data.loc[0, "efficiency_7d_prev"] == 1.2 and data.loc[0, "week_since_open"] == 2

    write_clean_like(clean_dir / "boxoffice_clean.csv")       # data/clean 이 생기면 그쪽을 우선
    assert api.data_files()[1] == "clean"


def test_api는_컬럼이_빠진_예전_CSV도_멈추지_않는다(tmp_path):
    old = tmp_path / "old.csv"
    pd.DataFrame([{"date": "2026-11-08", "rank": 1, "movie_cd": "A", "movie_nm": "영화A",
                   "open_dt": "2026-10-28", "sales_amt": 1, "audi_cnt": 100, "scrn_cnt": 1, "show_cnt": 10}]
                 ).to_csv(old, index=False, encoding="utf-8-sig")
    data = api.read_data([old])
    assert data.loc[0, "audi_per_show"] == 10.0
    assert data.loc[0, "week_since_open"] == 2
    assert pd.isna(data.loc[0, "efficiency_7d_prev"])           # 화면에서는 '판정 불가'


@pytest.fixture
def client(tmp_path, monkeypatch):
    """빈 data/clean·data/sample 폴더를 가진 새 서버 (테스트마다 캐시 초기화)"""
    from fastapi.testclient import TestClient
    clean_dir, sample_dir = tmp_path / "clean", tmp_path / "sample"
    clean_dir.mkdir()
    sample_dir.mkdir()
    monkeypatch.setattr(api, "CLEAN_DIR", clean_dir)
    monkeypatch.setattr(api, "SAMPLE_DIR", sample_dir)
    monkeypatch.setattr(api, "store", api.DataStore())
    return TestClient(api.app), clean_dir, sample_dir


def test_api_데이터_파일이_없으면_503과_안내(client):
    c, _, _ = client
    r = c.get("/api/dates")
    assert r.status_code == 503 and "clean.py" in r.json()["detail"]


def test_api_깨진_CSV나_필수_컬럼이_없으면_503(client):
    c, clean_dir, _ = client
    (clean_dir / "boxoffice_clean.csv").write_bytes(b"\xff\xfe\x00broken")
    assert c.get("/api/dates").status_code == 503
    pd.DataFrame({"date": ["2026-11-08"], "movie_nm": ["영화A"]}).to_csv(clean_dir / "boxoffice_clean.csv", index=False)
    r = c.get("/api/dates")
    assert r.status_code == 503 and "movie_cd" in r.json()["detail"]


def test_api_형식이_틀린_행만_빼고_나머지는_서비스(client):
    c, _, sample_dir = client
    write_clean_like(sample_dir / "boxoffice_clean_sample_x.csv")
    with open(sample_dir / "boxoffice_clean_sample_x.csv", "a", encoding="utf-8") as f:
        f.write("날짜아님,2,B,영화B,2026-01-01,2,1,1,1,1,1.0,7,1.0,1.0\n")     # 날짜가 틀린 행
    r = c.get("/api/dates")
    assert r.status_code == 200 and r.json()["dates"] == ["2026-01-08"] and r.json()["source"] == "sample"
    movies = c.get("/api/movies", params={"target_date": "2026-01-08"}).json()["movies"]
    assert [m["movie_cd"] for m in movies] == ["A"]


def test_api_범위_밖_날짜는_404_형식_오류는_422(client):
    c, _, sample_dir = client
    write_clean_like(sample_dir / "boxoffice_clean_sample_x.csv")
    r = c.get("/api/movies", params={"target_date": "2027-01-01"})
    assert r.status_code == 404 and r.json()["detail"] == "조건에 맞는 데이터가 없습니다"
    assert c.get("/api/movies", params={"target_date": "2026-13-45"}).status_code == 422
    assert c.get("/api/movies").status_code == 422
    assert c.get("/api/trend", params={"movie_cd": "없는코드"}).status_code == 404
    assert c.get("/api/trend", params={"movie_cd": ""}).status_code == 422


def test_api_데이터가_있다가_깨지면_직전_데이터를_계속_쓴다(client):
    c, clean_dir, _ = client
    write_clean_like(clean_dir / "boxoffice_clean.csv")
    assert c.get("/api/dates").status_code == 200
    (clean_dir / "boxoffice_clean.csv").write_bytes(b"\xff\xfe\x00broken!!")   # clean.py가 쓰는 도중 같은 상황
    r = c.get("/api/dates")
    assert r.status_code == 200 and r.json()["dates"] == ["2026-01-08"]
