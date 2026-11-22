"""Streamlit 화면: 표와 그래프를 보여 준다.

실행 (먼저 다른 터미널에서 uvicorn api:app --reload)
    streamlit run app.py

화면 규칙
    - 표: 선택 날짜의 박스오피스 1~10위 전체. 선택 주차(week_since_open) 영화는 이름 앞에 ⭐
    - 카드: ⭐ 영화만 판정. 기준은 전날(D-1)까지 최근 7일 상영 효율(efficiency_7d_prev, clean.py가 계산, 1.0 = 같은 7일 Top10 평균)
      확대 권고 > 1.10 / 현행 유지 0.90~1.10 / 축소 권고 < 0.90  (3단계 모두 표시)
"""
import os
from datetime import date

import altair as alt
import pandas as pd
import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://127.0.0.1:8000")
NO_DATA_MSG = "조건에 맞는 데이터가 없습니다"
NO_WEEK_MSG = "선택한 주차에 해당하는 영화가 없습니다."
STAR = "⭐ "

# 주차 선택 옵션 → 포함할 개봉 주차
WEEK_OPTIONS = {
    "2주차": [2],
    "3주차": [3],
    "4주차": [4],
    "5주차": [5],
    "6주차": [6],
}
UPPER, LOWER = 1.10, 0.90   # 확대 / 축소 기준 (efficiency_7d_prev)
MIN_DAYS_7D = 5             # 최근 7일 중 Top10에 든 날이 이보다 적으면 '참고' 표시

DECISION = {
    "expand": "확대 권고",
    "keep": "현행 유지",
    "reduce": "축소 권고",
    "unknown": "판정 불가",
}
# 판정별 카드 색과 설명 (판정 불가는 카드 없이 아래 안내 한 줄로)
CARDS = {
    "expand": (st.success, "최근 7일 상영 효율 우수, 상영 횟수 확대 추천"),
    "keep": (st.info, "최근 7일 상영 효율 평균 수준, 현재 상영 횟수 유지"),
    "reduce": (st.error, "최근 7일 상영 효율 저조, 상영 횟수 축소 검토"),
}

# 숫자 표기: 관객 수·상영 횟수·매출액은 천 단위 콤마, 회당 관객 수는 소수점 첫째 자리
NUM_FORMAT = {
    "rank": "%d",
    "week_since_open": "%d",
    "audi_cnt": "%,d",
    "show_cnt": "%,d",
    "scrn_cnt": "%,d",
    "sales_amt": "%,d",
    "audi_per_show": "%.1f",
    "audi_per_show_7d_prev": "%.1f",
    "efficiency_7d_prev": "%.2f",
    "day_avg_audi_per_show": "%.1f",
}
LABELS = {
    "date": "날짜",
    "rank": "전체 순위",
    "movie_nm": "영화명",
    "open_dt": "개봉일",
    "week_since_open": "개봉 주차",
    "audi_cnt": "관객 수",
    "show_cnt": "상영 횟수",
    "audi_per_show": "회당 관객 수",
    "audi_per_show_7d_prev": "최근 7일 회당 관객 수",
    "efficiency_7d_prev": "최근 7일 상영 효율",
    "decision_label": "판정",
    "day_avg_audi_per_show": "당일 평균 회당 관객 수",
    "scrn_cnt": "스크린 수",
    "sales_amt": "매출액(원)",
}

st.set_page_config(page_title="영화 상영 횟수 조정 도우미", page_icon="🎬", layout="wide")
st.title("🎬 영화 상영 횟수 조정 도우미")
st.caption(
    "선택한 개봉 주차 영화의 최근 7일 상영 효율(전날 기준)을 같은 기간 Top 10 평균과 비교해 "
    "상영 횟수 확대·유지·축소를 권고합니다."
)


# ── API 호출 ─────────────────────────────
class ApiDown(Exception):
    """FastAPI 서버에 연결할 수 없음."""


class ApiError(Exception):
    """API가 오류를 돌려줌 (화면에 그대로 보여 줄 한국어 문구를 담는다)."""


def api_get(path: str, **params):
    """API를 호출한다. 데이터가 없으면(404) None, 그 밖의 오류는 ApiDown / ApiError."""
    try:
        res = requests.get(f"{API_URL}{path}", params=params, timeout=10)
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
        raise ApiDown from e
    except requests.exceptions.RequestException as e:
        raise ApiError(f"API 요청을 보내지 못했습니다 ({type(e).__name__}).") from e

    if res.status_code == 404:
        return None
    if res.status_code >= 400:
        try:
            detail = res.json().get("detail")
        except ValueError:
            detail = None
        if res.status_code == 503:          # 서버에 데이터 파일이 없거나 읽을 수 없음
            raise ApiError(f"서버에 데이터가 준비되지 않았습니다. {detail or 'python clean.py 를 실행해 주세요.'}")
        if res.status_code == 422:
            raise ApiError("조회 조건 형식이 올바르지 않습니다. 날짜나 영화를 다시 골라 주세요.")
        raise ApiError(f"API 서버 오류가 났습니다 (응답 코드 {res.status_code}). 잠시 후 다시 시도해 주세요.")
    try:
        return res.json()
    except ValueError as e:
        raise ApiError("API 응답 형식이 올바르지 않습니다. API 서버 주소를 확인해 주세요.") from e


def show_api_down():
    st.error(f"API 서버({API_URL})에 연결할 수 없습니다. 먼저 `uvicorn api:app --reload`를 실행해 주세요.")


@st.cache_data(ttl=60, show_spinner=False)
def fetch_dates():
    return api_get("/api/dates")


@st.cache_data(ttl=60, show_spinner=False)
def fetch_movie_list():
    return api_get("/api/movie-list")


def fmt_int(x, default="-") -> str:
    return default if x is None or pd.isna(x) else f"{int(x)}"


def fmt_num(x, digits=1, default="-") -> str:
    return default if x is None or pd.isna(x) else f"{x:.{digits}f}"


def show_table(df: pd.DataFrame, cols: list[str]):
    config = {
        c: st.column_config.NumberColumn(LABELS[c], format=NUM_FORMAT[c]) if c in NUM_FORMAT
        else LABELS.get(c, c)
        for c in cols
    }
    st.dataframe(df[cols], hide_index=True, width="stretch", column_config=config)


# ── 판정 ─────────────────────────────
def decide(eff) -> str:
    """전날(D-1)까지 최근 7일 상영 효율로 판정한다.
    값이 없으면 판정 불가: 최근 7일 동안 Top10 기록이 없거나(개봉 첫 주 등), 수집 시작 직후라 7일이 안 쌓임."""
    if eff is None or pd.isna(eff):
        return "unknown"
    if eff > UPPER:
        return "expand"
    if eff < LOWER:
        return "reduce"
    return "keep"


DAY_COLUMNS = ["rank", "movie_cd", "movie_nm", "open_dt", "week_since_open", "audi_cnt", "show_cnt", "audi_per_show",
               "days_in_7d_prev", "audi_per_show_7d_prev", "efficiency_7d_prev", "scrn_cnt", "sales_amt"]


def prepare_day(movies: list[dict], weeks: list[int]) -> pd.DataFrame:
    """당일 1~10위 전체를 순위순으로 두고, 선택 주차 영화에만 ⭐ 표시와 판정을 붙인다."""
    # 응답에 컬럼이 빠져 있어도(예전 형식 데이터) 화면이 깨지지 않게 빈칸으로 채운다
    df = pd.DataFrame(movies).reindex(columns=DAY_COLUMNS)
    for c in DAY_COLUMNS:
        if c not in ("movie_cd", "movie_nm", "open_dt"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    df["movie_nm"] = df["movie_nm"].fillna(df["movie_cd"]).fillna("(제목 없음)").astype(str)
    df = df.sort_values("rank", na_position="last").reset_index(drop=True)
    df["is_target"] = df["week_since_open"].isin(weeks)
    df["decision"] = df["efficiency_7d_prev"].map(decide).where(df["is_target"])
    df["decision_label"] = df["decision"].map(DECISION).fillna("")
    df["movie_nm_star"] = df["movie_nm"].where(~df["is_target"], STAR + df["movie_nm"])
    return df


def render_cards(target: pd.DataFrame):
    """선택 주차(⭐) 영화마다 확대·유지·축소 카드를 효율 높은 순으로 보여 준다."""
    judged = target[target["decision"] != "unknown"].sort_values("efficiency_7d_prev", ascending=False)
    for _, m in judged.iterrows():
        card, reason = CARDS[m["decision"]]
        eff = m["efficiency_7d_prev"]
        detail = (
            f"{fmt_int(m['week_since_open'])}주차 · 당일 {fmt_int(m['rank'])}위 · "
            f"최근 7일 상영 효율 {eff:.2f} (Top 10 평균 대비 {eff * 100:.0f}%) · "
            f"최근 7일 회당 관객 수 {fmt_num(m['audi_per_show_7d_prev'])}명"
        )
        days = m.get("days_in_7d_prev")
        if pd.notna(days) and days < MIN_DAYS_7D:
            detail += f"  \n⚠ 최근 7일 중 Top 10에 든 날이 {int(days)}일뿐이라 참고용으로만 보세요."
        card(f"**[{DECISION[m['decision']]}] {m['movie_nm']}: {reason}**  \n{detail}")

    unknown = target[target["decision"] == "unknown"]
    if not unknown.empty:
        st.caption(
            f"판정 불가 {len(unknown)}편 (최근 7일 Top 10 기록이 없거나 수집 초기라 7일 효율을 알 수 없음): "
            + ", ".join(unknown["movie_nm"])
        )


# ── 1. 날짜별 조회: 편성 권고 + 선택 주차 현황 ─────────────────────────────
def render_daily(info: dict):
    min_d = date.fromisoformat(info["min_date"])
    max_d = date.fromisoformat(info["max_date"])

    c_date, c_week, c_btn = st.columns([3, 2, 1], vertical_alignment="bottom")
    with c_date:
        target = st.date_input("조회 날짜", value=max_d, min_value=min_d, max_value=max_d)
    with c_week:
        selected_week = st.selectbox(
            "개봉 주차", options=list(WEEK_OPTIONS),
            help="2~6주차 중 하나를 고릅니다. 1주차는 배급 계약상 의무 상영 기간, 7주차 이후는 장기 상영작이라 제외",
        )
    with c_btn:
        if st.button("조회", type="primary", width="stretch"):
            st.session_state["target"] = target

    if "target" not in st.session_state:
        st.info(f"날짜를 고르고 **조회** 버튼을 눌러 주세요. (조회 가능: {min_d} ~ {max_d})")
        return

    key = st.session_state["target"].isoformat()
    with st.spinner("불러오는 중..."):
        data = api_get("/api/movies", target_date=key)
    if not data or not data.get("movies"):
        st.warning(NO_DATA_MSG)          # 범위 밖 날짜이거나 그날 데이터가 0건
        return

    week_name = selected_week
    df = prepare_day(data["movies"], WEEK_OPTIONS[selected_week])
    target = df[df["is_target"]]

    # 상단: 선택 주차(⭐) 영화 편성 의사결정 권고 카드
    st.subheader(f"🎯 {key} · {week_name} 대상 편성 의사결정 권고")
    st.caption(
        f"⭐ {week_name} 영화를 전날까지 최근 7일 상영 효율(1.00 = 같은 7일 Top 10 평균)로 판정 · "
        f"확대 > {UPPER:.2f} · 유지 {LOWER:.2f}~{UPPER:.2f} · 축소 < {LOWER:.2f}"
    )
    if target.empty:
        st.info(NO_WEEK_MSG)
    else:
        counts = target["decision"].value_counts()
        m1, m2, m3, m4 = st.columns(4)
        m1.metric(f"⭐ {week_name} 영화", f"{len(target)}편")
        m2.metric("확대 권고", f"{counts.get('expand', 0)}편")
        m3.metric("현행 유지", f"{counts.get('keep', 0)}편")
        m4.metric("축소 권고", f"{counts.get('reduce', 0)}편")
        render_cards(target)

    # 전체 박스오피스 순위 표 (1~10위 전부, 선택 주차 영화는 ⭐)
    st.subheader(f"📊 {key} 전체 박스오피스 순위 ({len(df)}편)")
    st.caption(f"⭐ = {week_name} 영화 (판정 칸은 ⭐ 영화만 표시)")
    show_table(df.assign(movie_nm=df["movie_nm_star"]),
               ["rank", "movie_nm", "open_dt", "week_since_open", "audi_cnt", "show_cnt",
                "audi_per_show", "audi_per_show_7d_prev", "efficiency_7d_prev", "decision_label"])

    # 차트: 지표마다 크기가 달라 따로 그림 (⭐ 표시 포함 전체 영화)
    chart_df = df.assign(movie_nm=df["movie_nm_star"])
    charts = {
        "audi_cnt": ("관객 수", "#4c78a8"),
        "show_cnt": ("상영 횟수", "#72b7b2"),
        "efficiency_7d_prev": ("최근 7일 상영 효율", "#e4572e"),
    }
    for col, (field, (name, color)) in zip(st.columns(3), charts.items()):
        with col:
            st.markdown(f"**{name}**")
            st.bar_chart(
                chart_df.rename(columns={field: name}), x="movie_nm", y=name,
                horizontal=True, sort=f"-{name}", color=color,
                x_label="", y_label="", height=380,
            )


# ── 2. 영화별 추이 ─────────────────────────────
def render_trend(info: dict):
    st.subheader("📈 영화별 상영 1회당 관객 수 추이")
    movie_list = fetch_movie_list()
    movies = [m for m in (movie_list or {}).get("movies", []) if m.get("movie_cd")]
    if not movies:
        st.warning(NO_DATA_MSG)
        return

    names = {m["movie_cd"]: (m.get("movie_nm") or m["movie_cd"]) for m in movies}
    movie_cd = st.selectbox("영화 선택", options=list(names), format_func=lambda c: names.get(c, c),
                            help="수집 기간 누적 관객 수가 많은 순서")

    trend = api_get("/api/trend", movie_cd=movie_cd)
    if not trend or not trend.get("points"):
        st.warning(NO_DATA_MSG)
        return

    pts = pd.DataFrame(trend["points"]).reindex(
        columns=["date", "rank", "week_since_open", "audi_cnt", "show_cnt", "audi_per_show", "day_avg_audi_per_show"])
    for c in pts.columns.drop("date"):
        pts[c] = pd.to_numeric(pts[c], errors="coerce")

    # Altair로 y축이 0부터 시작하고 상단이 잘리지 않도록 명시
    # 긴 형태(Long-form) 데이터로 변환
    pts_melted = pts.melt(
        id_vars=["date"],
        value_vars=["audi_per_show", "day_avg_audi_per_show"],
        var_name="구분",
        value_name="회당관객수",
    )
    pts_melted["구분"] = pts_melted["구분"].map(
        {"audi_per_show": "회당 관객 수", "day_avg_audi_per_show": "당일 평균"}
    )

    chart = (
        alt.Chart(pts_melted)
        .mark_line(point=True)
        .encode(
            x=alt.X("date:T", title="날짜"),
            y=alt.Y(
                "회당관객수:Q",
                title="회당 관객 수 (명)",
                scale=alt.Scale(zero=True),  # 0부터 시작하도록 고정하여 음수(-5) 방지
            ),
            color=alt.Color(
                "구분:N",
                scale=alt.Scale(
                    domain=["회당 관객 수", "당일 평균"],
                    range=["#e4572e", "#9e9e9e"],
                ),
                title="",
            ),
            tooltip=[
                alt.Tooltip("date:T", title="날짜"),
                alt.Tooltip("구분:N", title="구분"),
                alt.Tooltip("회당관객수:Q", format=".1f", title="관객 수(명)"),
            ],
        )
        .properties(height=340)
    )

    st.altair_chart(chart, width="stretch")
    st.caption(f"수집 기간 {len(info.get('dates', []))}일 중 {len(pts)}일 박스오피스 순위에 포함된 날만 표시")

    show_table(pts, ["date", "rank", "week_since_open", "audi_cnt", "show_cnt",
                     "audi_per_show", "day_avg_audi_per_show"])


# ── 화면 구성 ─────────────────────────────
def main():
    info = fetch_dates()
    if not info or not info.get("min_date") or not info.get("max_date"):
        st.warning(NO_DATA_MSG)
        return
    if info.get("source") == "sample":
        st.info(
            f"📦 샘플 데이터({info['min_date']} ~ {info['max_date']}, {len(info.get('dates', []))}일)로 실행 중입니다. "
            "전체 기간을 보려면 `python clean.py`로 data/clean/을 만들어 주세요."
        )

    render_daily(info)
    st.divider()
    render_trend(info)


try:
    main()
except ApiDown:
    show_api_down()
except ApiError as e:
    st.error(str(e))
except Exception as e:  # 예상하지 못한 오류도 화면 전체가 멈추지 않게
    st.error("화면을 그리는 중 예상하지 못한 오류가 났습니다. 새로고침하거나 날짜를 다시 골라 주세요.")
    with st.expander("오류 자세히 보기"):
        st.exception(e)
