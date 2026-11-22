"""전날(D-1) 기준 최근 7일 지표, 30일 샘플 만들기, api.py 샘플 폴백 테스트

실행 (프로젝트 맨 위 폴더에서)
    pytest -v tests/test_window_sample.py

데이터 파일 없이 작은 가짜 표로 확인한다.
    영화 A: 매일 관객 100 / 상영 10  (회당 10명)
    영화 B: 매일 관객 300 / 상영 10  (회당 30명)
    → 7일 Top10 전체 회당 관객 수 = 20명, A 효율 0.5, B 효율 1.5
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import api  # noqa: E402
import clean  # noqa: E402

START = pd.Timestamp("2026-01-01")


def make_days(n_days, extra=()):
    """1/1부터 n_days일 동안 A·B가 매일 상영. extra = (날짜, 영화코드, 관객, 상영) 추가 행"""
    rows = []
    for i in range(n_days):
        d = START + pd.Timedelta(days=i)
        rows += [(d, "A", 100, 10), (d, "B", 300, 10)]
    rows += list(extra)
    return pd.DataFrame(rows, columns=["date", "movie_cd", "audi_cnt", "show_cnt"])


def row(df, day, movie):
    return df[(df["date"] == START + pd.Timedelta(days=day - 1)) & (df["movie_cd"] == movie)].iloc[0]


# ── 전날(D-1) 기준 최근 7일 ─────────────────────────────
def test_최근_7일은_전날까지이고_당일은_빼고_계산한다():
    # 1/8 당일에 A 관객이 크게 늘어도, 1/8의 최근 7일(1/1~1/7) 값에는 들어가면 안 된다
    base = make_days(10)
    base.loc[(base["date"] == START + pd.Timedelta(days=7)) & (base["movie_cd"] == "A"), "audi_cnt"] = 1000
    out = clean.add_window_columns(base)

    a8 = row(out, 8, "A")
    assert a8["days_in_7d_prev"] == 7
    assert a8["audi_per_show_7d_prev"] == 10.0
    assert a8["efficiency_7d_prev"] == 0.5
    assert row(out, 8, "B")["efficiency_7d_prev"] == 1.5
    # 1/9는 1/2~1/8이라 1/8의 큰 관객 수가 들어간다
    assert row(out, 9, "A")["audi_per_show_7d_prev"] > 10.0


def test_수집_초기라_7일이_안_차면_빈칸이고_행은_남는다():
    out = clean.add_window_columns(make_days(10))
    assert len(out) == 20                                   # 행은 하나도 지우지 않음
    for day in range(1, 8):                                 # 1/1~1/7: 최근 7일 중 수집 안 한 날이 있음
        r = row(out, day, "A")
        assert pd.isna(r["days_in_7d_prev"]) and pd.isna(r["efficiency_7d_prev"])
    assert row(out, 8, "A")["days_in_7d_prev"] == 7          # 1/8부터 1/1~1/7이 모두 있음


def test_기간은_온전한데_Top10에_없던_영화는_일수_0이고_효율은_빈칸():
    # C는 1/10 개봉(1주차) — 1/3~1/9에 기록이 없음
    out = clean.add_window_columns(make_days(10, extra=[(START + pd.Timedelta(days=9), "C", 500, 10)]))
    c = row(out, 10, "C")
    assert c["days_in_7d_prev"] == 0
    assert pd.isna(c["audi_per_show_7d_prev"]) and pd.isna(c["efficiency_7d_prev"])


def test_Top10_일수가_적으면_그_날들만으로_계산한다():
    # D는 1/5, 1/6 이틀만 Top10 (회당 40명). 1/8의 최근 7일 = 1/1~1/7
    extra = [(START + pd.Timedelta(days=i), "D", 400, 10) for i in (4, 5)]
    extra.append((START + pd.Timedelta(days=7), "D", 400, 10))
    out = clean.add_window_columns(make_days(10, extra=extra))
    d = row(out, 8, "D")
    assert d["days_in_7d_prev"] == 2
    assert d["audi_per_show_7d_prev"] == 40.0
    # 1/1~1/7 전체: 관객 (100+300)×7 + 400×2 = 3,600 / 상영 20×7 + 10×2 = 160 → 22.5명, D 효율 = 40 ÷ 22.5
    assert d["efficiency_7d_prev"] == round(40 / 22.5, 2)


def test_7일_지표_컬럼만_붙는다():
    out = clean.add_window_columns(make_days(10))
    assert list(out.columns) == ["date", "movie_cd", "audi_cnt", "show_cnt", *clean.WINDOW_COLS]


# ── 30일 샘플 ─────────────────────────────
def test_샘플은_마지막_30일만_남기고_예전_샘플은_지운다(tmp_path, monkeypatch):
    monkeypatch.setattr(clean, "SAMPLE_DIR", tmp_path)
    (tmp_path / "boxoffice_20261108_20261114.csv").write_text("old", encoding="utf-8")
    (tmp_path / ".gitkeep").write_text("", encoding="utf-8")
    dates = pd.date_range("2026-01-01", periods=40).strftime("%Y-%m-%d")
    out = pd.DataFrame({"date": dates, "movie_cd": "A"})

    clean.make_sample(out, days=30)

    csvs = sorted(p.name for p in tmp_path.glob("*.csv"))
    assert csvs == ["boxoffice_clean_sample_20260111_20260209.csv"]
    assert (tmp_path / ".gitkeep").exists()
    saved = pd.read_csv(tmp_path / csvs[0], encoding="utf-8-sig")
    assert saved["date"].nunique() == 30 and saved["date"].min() == "2026-01-11"


# ── api.py 폴백 ─────────────────────────────
def _write_clean_like(path, day="2026-01-08"):
    pd.DataFrame([{
        "date": day, "rank": 1, "movie_cd": "A", "movie_nm": "영화A", "open_dt": "2025-12-28",
        "week_since_open": 2, "sales_amt": 1000, "audi_cnt": 100, "scrn_cnt": 5, "show_cnt": 10,
        "audi_per_show": 10.0, "days_in_7d_prev": 7, "audi_per_show_7d_prev": 12.0, "efficiency_7d_prev": 1.2,
    }]).to_csv(path, index=False, encoding="utf-8-sig")


def test_api는_data_clean이_없으면_샘플을_읽는다(tmp_path, monkeypatch):
    clean_dir, sample_dir = tmp_path / "clean", tmp_path / "sample"
    clean_dir.mkdir(); sample_dir.mkdir()
    _write_clean_like(sample_dir / "boxoffice_clean_sample_x.csv")
    monkeypatch.setattr(api, "CLEAN_DIR", clean_dir)
    monkeypatch.setattr(api, "SAMPLE_DIR", sample_dir)

    files, source = api.data_files()
    assert source == "sample" and len(files) == 1
    df = api.read_data(files)
    assert df.loc[0, "efficiency_7d_prev"] == 1.2 and df.loc[0, "week_since_open"] == 2

    _write_clean_like(clean_dir / "boxoffice_clean.csv")      # data/clean 이 생기면 그쪽을 우선
    assert api.data_files()[1] == "clean"


def test_api는_컬럼이_빠진_예전_CSV도_멈추지_않는다(tmp_path):
    old = tmp_path / "old.csv"
    pd.DataFrame([{"date": "2026-11-08", "rank": 1, "movie_cd": "A", "movie_nm": "영화A",
                   "open_dt": "2026-10-28", "sales_amt": 1, "audi_cnt": 100, "scrn_cnt": 1, "show_cnt": 10}]
                 ).to_csv(old, index=False, encoding="utf-8-sig")
    df = api.read_data([old])
    assert df.loc[0, "audi_per_show"] == 10.0
    assert df.loc[0, "week_since_open"] == 2
    assert pd.isna(df.loc[0, "efficiency_7d_prev"])           # 화면에서는 '판정 불가'
