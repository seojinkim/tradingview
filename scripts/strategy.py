"""QQQ 변동성 타깃 전략 계산 (표준 라이브러리만 사용).

- r      = ln(오늘 QQQ 수정종가 / 어제 수정종가)   (로그 수익률, TradingView HV와 동일)
- hv     = 최근 20개 r의 모집단 표준편차 × √252
- tv_hv  = hv × √(365/252) × 100   (TradingView HV(20) 표시값)
- w_base = min(1, TARGET_TV / tv_hv)  — TradingView HV 기준 숫자 하나로 정의 (현재 18 ÷ HV)
- w      = w_base × ½  (QQQ 종가가 250일 단순이동평균 아래일 때), 위면 w_base 그대로
           (계산 기준 목표 변동성으로는 18 / √(365/252) ≈ 14.96%)
- 신호   = 매주 마지막 거래일(보통 금요일) 종가 기준 확정
"""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta

HV_WINDOW = 20
ANNUAL = 252
TARGET_TV = 18.0  # 기본 목표 비중 = TARGET_TV ÷ TradingView HV(20)
SMA_BELOW_FACTOR = 0.5  # QQQ가 250일선 아래면 기본 목표 비중에 곱하는 값
SMA_WINDOW = 250
REBALANCE_BAND_OVER = 0.15   # QLD가 목표보다 이만큼 많으면 줄임
REBALANCE_BAND_UNDER = 0.20  # QLD가 목표보다 이만큼 적으면 늘림
REBALANCE_BAND = REBALANCE_BAND_OVER
TV_FACTOR = math.sqrt(365 / 252)
TARGET_VOL = TARGET_TV / 100 / TV_FACTOR  # 참고용: √252 기준 목표 변동성(≈14.96%)
MARKET_CLOSE_ET = time(16, 30)  # 종가 확정으로 보는 시각(여유 포함)


def pstdev(xs: list[float]) -> float:
    n = len(xs)
    m = sum(xs) / n
    return math.sqrt(sum((x - m) ** 2 for x in xs) / n)


def target_weight(tv_hv: float) -> float:
    """tv_hv: TradingView HV(20) 표시값 (예: 47.48)."""
    if tv_hv <= 0:
        return 1.0
    return min(1.0, TARGET_TV / tv_hv)


def compute_series(rows: list[tuple[date, float, float]]) -> list[dict]:
    """rows: (날짜, 종가, 수정종가) — 날짜 오름차순, 거래일만.

    결측(None/0 이하) 행은 제거하고, 남은 연속 거래일 사이로 수익률을 계산한다.
    """
    clean = sorted(
        {d: (c, a) for d, c, a in rows if a is not None and a > 0 and c is not None and c > 0}.items()
    )
    out = []
    rets: list[float] = []
    closes: list[float] = []
    prev_adj = None
    for d, (close, adj) in clean:
        if prev_adj is not None:
            rets.append(math.log(adj / prev_adj))
        prev_adj = adj
        closes.append(close)
        row = {"date": d.isoformat(), "close": round(close, 4), "adjclose": round(adj, 6)}
        if len(closes) >= SMA_WINDOW:
            sma = sum(closes[-SMA_WINDOW:]) / SMA_WINDOW
            row["sma250"] = round(sma, 4)
            row["above_sma"] = close > sma
            row["sma_gap_pct"] = round((close / sma - 1) * 100, 4)
        if len(rets) >= HV_WINDOW:
            hv = pstdev(rets[-HV_WINDOW:]) * math.sqrt(ANNUAL)
            row["hv"] = round(hv, 6)
            row["tv_hv"] = round(hv * TV_FACTOR * 100, 4)
            w_base = target_weight(hv * TV_FACTOR * 100)
            row["w_base"] = round(w_base, 6)
            # 250일선 판정이 가능한데 아래면 절반 (자료 부족 시에는 적용하지 않음)
            factor = SMA_BELOW_FACTOR if row.get("above_sma") is False else 1.0
            row["sma_factor"] = factor
            row["w"] = round(w_base * factor, 6)
        out.append(row)
    return out


def week_key(d: date) -> tuple[int, int]:
    iso = d.isocalendar()
    return (iso[0], iso[1])


def week_friday(d: date) -> date:
    return d + timedelta(days=4 - d.weekday())


def week_complete(last_trading_day: date, now_et: datetime, has_later_data: bool) -> bool:
    """해당 주가 끝났는지(=신호 확정 가능한지)."""
    if has_later_data:
        return True
    fri = week_friday(last_trading_day)
    return now_et >= datetime.combine(fri, MARKET_CLOSE_ET, tzinfo=now_et.tzinfo)


def weekly_signals(series: list[dict], now_et: datetime) -> list[dict]:
    """주별 마지막 거래일을 신호일로 잡아 확정 신호 목록을 만든다.

    금요일이 휴장이면 그 주 마지막 거래일(예: 목요일)이 신호일이 된다.
    아직 끝나지 않은 이번 주는 제외한다.
    """
    by_week: dict[tuple[int, int], dict] = {}
    order: list[tuple[int, int]] = []
    for row in series:
        if "hv" not in row:
            continue
        k = week_key(date.fromisoformat(row["date"]))
        if k not in by_week:
            order.append(k)
        by_week[k] = row
    out = []
    for i, k in enumerate(order):
        row = by_week[k]
        d = date.fromisoformat(row["date"])
        if not week_complete(d, now_et, has_later_data=i < len(order) - 1):
            continue
        sig = {
            "date": row["date"],
            "weekday": d.weekday(),
            "hv": row["hv"],
            "tv_hv": row["tv_hv"],
            "w": row["w"],
            "w_base": row["w_base"],
            "sma_factor": row["sma_factor"],
            "close": row["close"],
        }
        for key in ("sma250", "above_sma", "sma_gap_pct"):
            if key in row:
                sig[key] = row[key]
        if out:
            sig["prev_w"] = out[-1]["w"]
            sig["delta_w"] = round(row["w"] - out[-1]["w"], 6)
        out.append(sig)
    return out


def rebalance(qld_value: float, total: float, w: float,
              over: float = REBALANCE_BAND_OVER, under: float = REBALANCE_BAND_UNDER) -> dict:
    """실제가 목표보다 over 이상 많거나 under 이상 적을 때만 정확히 w로 조정 (웹 화면 로직과 동일)."""
    actual = qld_value / total if total > 0 else 0.0
    diff = actual - w
    act = diff >= over - 1e-9 or -diff >= under - 1e-9
    return {
        "actual": actual,
        "target": w,
        "diff": diff,
        "rebalance": act,
        "new_weight": w if act else actual,
        "qld_trade_value": (w * total - qld_value) if act else 0.0,
    }
