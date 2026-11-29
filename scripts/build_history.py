"""장기 가격 기록(총수익 지수) 생성: data/prices/*.csv

- QQQ, SPY : 실제 (1999-03-10 ~)
- QLD  : 상장(2006-06-21) 전은 QQQ로 복원, 이후 실제
- TQQQ : 상장(2010-02-11) 전은 QQQ로 복원, 이후 실제
- SSO  : 상장(2006-06-21) 전은 SPY로 복원, 이후 실제
- VOO  : 상장(2010-09-09) 전은 SPY로 복원(보수 차이 보정), 이후 실제
- CASH : SGOV(2020-06~) → BIL(2007-05~) → 13주 국채금리(^IRX) 일할 이자

복원식 (k배 레버리지, 일간):
    r_L = k·r_기준 − (k−1)·(i_{t−1} + s)/252 − fee/252   (k=1이면 r = r_기준 − (fee+s)/252)
    i: 전일 13주 국채금리, s: 보정 스프레드(실제 ETF와 겹치는 구간에서 추정), fee: 운용보수

총수익 지수(tr)는 (종가 + 배당금) / 전일 종가로 직접 이어 붙여 만든다.
Yahoo 수정종가는 배당 때마다 과거 전체가 재조정되고 요청마다 미세한 잡음도 있어 쓰지 않는다.
수집이 하나라도 실패하면 기존 파일을 그대로 둔다. 표준 라이브러리만 사용.
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys
import time as _time
import urllib.request
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "data", "prices")
ET = ZoneInfo("America/New_York")
UA = "Mozilla/5.0"
PERIOD1 = 915148800  # 1999-01-01

# 기준 지수: 1999년부터 실제 기록이 있는 ETF
BASES = ["QQQ", "SPY"]
DERIVED = {
    # 기호: (기준, 배수, 운용보수, 검증용 구간 분할일)
    # 배수>1: 스프레드 s를 실제 ETF 전체 기간으로 추정하고, 앞/뒤 구간별 오차를 함께 기록한다.
    #   (TQQQ는 구간별 최적 s가 0.24%~0.80%로 달라 한 구간만 쓰면 다른 구간 오차가 커짐)
    # 배수=1(VOO): 금리 항이 없으므로 기준 대비 연간 차이(보수 차이+추적오차)를 추정한다.
    "QLD": ("QQQ", 2, 0.0095, date(2016, 1, 1)),
    "TQQQ": ("QQQ", 3, 0.0095, date(2018, 1, 1)),
    "SSO": ("SPY", 2, 0.0089, date(2016, 1, 1)),
    "VOO": ("SPY", 1, 0.0, date(2018, 1, 1)),
}
FETCH = BASES + list(DERIVED) + ["SGOV", "BIL", "^IRX"]
# 스프레드 추정 구간의 끝을 고정한다. 새 데이터가 쌓일 때마다 s가 바뀌어
# 복원 구간 전체가 매일 미세하게 달라지는 것을 막기 위함 (재추정이 필요하면 이 날짜만 옮김)
FIT_END = date(2026, 10, 30)


# ---------------------------------------------------------------- 수집
def fetch(sym: str) -> list[tuple[date, float, float]]:
    """(날짜, 종가, 수정종가) 오름차순."""
    q = urllib.request.quote(sym)
    last = None
    for host in ("query1", "query2"):
        url = (f"https://{host}.finance.yahoo.com/v8/finance/chart/{q}"
               f"?period1={PERIOD1}&period2={int(_time.time()) + 86400}&interval=1d&events=div%2Csplit")
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return parse_chart(r.read())
            except Exception as e:  # noqa: BLE001
                last = e
                _time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{sym}: {last}")


def parse_chart(raw: bytes) -> list[tuple[date, float, float]]:
    """(날짜, 종가, 그날 배당락 배당금). 종가는 분할만 반영된 값(배당 미반영)으로 요청마다 동일하다.
    수정종가(adjclose)는 요청마다 1e-6 수준의 부동소수 잡음이 달라 쓰지 않는다."""
    res = json.loads(raw)["chart"]["result"][0]
    tz = ZoneInfo(res["meta"].get("exchangeTimezoneName") or "America/New_York")
    ts = res.get("timestamp") or []
    closes = res["indicators"]["quote"][0].get("close") or []
    divs = {}
    for ev in (res.get("events") or {}).get("dividends", {}).values():
        dd = datetime.fromtimestamp(ev["date"], tz).date()
        divs[dd] = divs.get(dd, 0.0) + float(ev["amount"])
    rows = {}
    for t, c in zip(ts, closes):
        if c is None or c <= 0:
            continue
        rows[datetime.fromtimestamp(t, tz).date()] = float(c)
    # 장 마감 직후 마지막 봉 종가가 null인 경우 meta 정규장 종가로 보충
    meta = res["meta"]
    if ts and closes and closes[-1] is None and meta.get("regularMarketPrice") and meta.get("regularMarketTime"):
        last_d = datetime.fromtimestamp(ts[-1], tz).date()
        mdt = datetime.fromtimestamp(meta["regularMarketTime"], tz)
        if mdt.date() == last_d and mdt.hour >= 16 and last_d not in rows:
            rows[last_d] = float(meta["regularMarketPrice"])
    return [(d, c, divs.get(d, 0.0)) for d, c in sorted(rows.items())]


# ---------------------------------------------------------------- 계산
def daily_returns(rows) -> dict[date, float]:
    """일간 총수익률 = (오늘 종가 + 오늘 배당락 배당금) / 어제 종가 − 1. 첫날은 없음."""
    out = {}
    for (d0, c0, _), (d1, c1, div1) in zip(rows, rows[1:]):
        out[d1] = (c1 + div1) / c0 - 1
    return out


def rate_lookup(irx_rows, dates: list[date]) -> dict[date, float]:
    """각 거래일의 '전일' 13주 금리(소수). 결측은 직전 값으로 채움."""
    raw = {d: c / 100 for d, c, *_ in irx_rows}
    out, cur = {}, None
    dset = set(dates)
    all_days = sorted(set(raw) | dset)
    prev_rate = None
    for d in all_days:
        if d in dset:
            out[d] = prev_rate if prev_rate is not None else (raw.get(d) or 0.0)
        if d in raw:
            cur = raw[d]
        prev_rate = cur
    return out


def synth_returns(base_ret: dict, rates: dict, k: int, fee: float, s: float) -> dict[date, float]:
    """k>1: s는 차입 스프레드. k=1: 금리 항이 0이므로 s를 기준 대비 연간 차이(−면 기준보다 높음)로 쓴다."""
    if k == 1:
        return {d: r - (fee + s) / 252 for d, r in base_ret.items()}
    return {d: k * r - (k - 1) * (rates.get(d, 0.0) + s) / 252 - fee / 252 for d, r in base_ret.items()}


def cum(rets: dict, d0: date, d1: date) -> float:
    v = 1.0
    for d, r in rets.items():
        if d0 < d <= d1:
            v *= 1 + r
    return v


def calibrate(base_ret, rates, actual_ret, k, fee, d0, d1) -> float:
    """보정 구간 누적수익이 실제와 같아지는 스프레드 s (이분법)."""
    target = math.log(cum(actual_ret, d0, d1))
    lo, hi = -0.05, 0.10
    for _ in range(60):
        mid = (lo + hi) / 2
        if math.log(cum(synth_returns(base_ret, rates, k, fee, mid), d0, d1)) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def splice(dates: list[date], synth: dict, actual_rows) -> list[dict]:
    """복원 수익률로 시작해 상장일부터 실제 수익률로 이어 붙인 총수익 지수."""
    act = {d: c for d, c, _ in actual_rows}
    act_ret = daily_returns(actual_rows)
    first_actual = actual_rows[0][0]
    out, tr = [], 1.0
    for i, d in enumerate(dates):
        if i > 0:
            r = act_ret.get(d) if d > first_actual else synth.get(d)
            if r is None:  # 실제 구간 결측 → 복원값으로 메움
                r = synth.get(d, 0.0)
            tr *= 1 + r
        src = "actual" if d >= first_actual and d in act else "synthetic"
        close = act.get(d)
        out.append({"date": d, "close": close, "tr": tr, "source": src})
    return out


def cash_series(dates, sgov_rows, bil_rows, rates) -> list[dict]:
    sg, bl = daily_returns(sgov_rows), daily_returns(bil_rows)
    out, tr = [], 1.0
    for i, d in enumerate(dates):
        src = "irx"
        if i > 0:
            if d in sg:
                r, src = sg[d], "SGOV"
            elif d in bl:
                r, src = bl[d], "BIL"
            else:
                gap = (d - dates[i - 1]).days
                r = rates.get(d, 0.0) * gap / 365
            tr *= 1 + r
        out.append({"date": d, "close": None, "tr": tr, "source": src})
    return out


def mdd(vals) -> float:
    pk, m = vals[0], 0.0
    for v in vals:
        pk = max(pk, v)
        m = min(m, v / pk - 1)
    return m


def tr_index(rows) -> dict[date, float]:
    rets, v, out = daily_returns(rows), 1.0, {}
    for d, _, _ in rows:
        v *= 1 + rets.get(d, 0.0)
        out[d] = v
    return out


def validate(series, actual_rows, start: date) -> dict:
    """검증 구간: 복원식만으로 만든 값 vs 실제."""
    act = {d: v for d, v in tr_index(actual_rows).items() if d >= start}
    syn = {r["date"]: r["syn_only"] for r in series if r["date"] >= start and r["date"] in act}
    ds = sorted(set(act) & set(syn))
    yrs = (ds[-1] - ds[0]).days / 365.25
    ca = (act[ds[-1]] / act[ds[0]]) ** (1 / yrs) - 1
    cs = (syn[ds[-1]] / syn[ds[0]]) ** (1 / yrs) - 1
    # 주간(금요일 기준) 수익률 상관
    wk_a, wk_s, last_week, pa, ps = [], [], None, None, None
    for d in ds:
        wk = d.isocalendar()[:2]
        if last_week is not None and wk != last_week and pa is not None:
            wk_a.append(act[prev_d] / pa - 1)
            wk_s.append(syn[prev_d] / ps - 1)
            pa, ps = act[prev_d], syn[prev_d]
        if pa is None:
            pa, ps = act[d], syn[d]
        last_week, prev_d = wk, d
    ma, ms = sum(wk_a) / len(wk_a), sum(wk_s) / len(wk_s)
    cov = sum((x - ma) * (y - ms) for x, y in zip(wk_a, wk_s))
    corr = cov / math.sqrt(sum((x - ma) ** 2 for x in wk_a) * sum((y - ms) ** 2 for y in wk_s))
    return {"from": ds[0].isoformat(), "to": ds[-1].isoformat(),
            "cagr_actual": round(ca, 5), "cagr_synthetic": round(cs, 5),
            "cagr_diff_pp": round((cs - ca) * 100, 3), "weekly_corr": round(corr, 5)}


def window_mdd(rows_by_date: dict, d0: date, d1: date) -> float:
    vals = [v for d, v in sorted(rows_by_date.items()) if d0 <= d <= d1]
    return round(mdd(vals), 4) if vals else None


# ---------------------------------------------------------------- 저장
def write_csv(path, series) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "close", "tr", "source"])
        for r in series:
            w.writerow([r["date"].isoformat(),
                        "" if r["close"] is None else f"{r['close']:.4f}",
                        f"{r['tr']:.10g}", r["source"]])
    os.replace(tmp, path)


def read_csv(path) -> dict[date, float]:
    try:
        with open(path) as f:
            return {date.fromisoformat(r["date"]): float(r["tr"]) for r in csv.DictReader(f)}
    except OSError:
        return {}


def compare_with_old(name, new_series) -> list[str]:
    """기존 파일과 겹치는 날의 일간 수익률이 달라졌으면 경고."""
    old = read_csv(os.path.join(OUT_DIR, f"{name}.csv"))
    if not old:
        return []
    new = {r["date"]: r["tr"] for r in new_series}
    ds = sorted(set(old) & set(new))
    warns = []
    for d0, d1 in zip(ds, ds[1:]):
        ro, rn = old[d1] / old[d0] - 1, new[d1] / new[d0] - 1
        if abs(ro - rn) > 0.002:
            warns.append(f"{name} {d1}: 기존 {ro:+.4%} → 새 {rn:+.4%}")
    return warns


def build() -> int:
    try:
        data = {s: fetch(s) for s in FETCH}
    except Exception as e:  # noqa: BLE001
        print(f"수집 실패 — 기존 가격 기록 유지: {e}", file=sys.stderr)
        return 0
    dates = [d for d, _, _ in data["QQQ"]]  # 기준 거래일: QQQ 첫 거래일(1999-03-10)부터
    dset = set(dates)
    rates = rate_lookup(data["^IRX"], dates)

    out, base_ret, dotcom = {}, {}, {}
    for b in BASES:
        rows = [r for r in data[b] if r[0] in dset]
        base_ret[b] = daily_returns(rows)
        missing = [d for d in dates if d not in {r[0] for r in rows}]
        if missing:
            print(f"경고: {b} 결측 {len(missing)}일 (수익률 0으로 처리)", file=sys.stderr)
        series, tr = [], 1.0
        closes = {d: c for d, c, _ in rows}
        for i, d in enumerate(dates):
            if i:
                tr *= 1 + base_ret[b].get(d, 0.0)
            series.append({"date": d, "close": closes.get(d), "tr": tr, "source": "actual"})
        out[b] = series
        dotcom[b] = window_mdd({r["date"]: r["tr"] for r in series}, date(2000, 3, 1), date(2002, 12, 31))

    meta = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "rate_source": "Yahoo ^IRX (13주 국채 할인율, 전일값)",
            "formula": {"k>1": "r = k*r_base - (k-1)*(i_prev + s)/252 - fee/252",
                        "k=1": "r = r_base - (fee + s)/252"},
            "bases": BASES, "leveraged": {}}
    for sym, (base, k, fee, split) in DERIVED.items():
        act_rows = data[sym]
        act_ret = daily_returns(act_rows)
        fit_end = FIT_END
        s = calibrate(base_ret[base], rates, act_ret, k, fee, act_rows[0][0], fit_end)
        syn = synth_returns(base_ret[base], rates, k, fee, s)
        series = splice(dates, syn, act_rows)
        v = 1.0  # 검증용: 복원식만으로 만든 지수
        for i, r in enumerate(series):
            if i:
                v *= 1 + syn[r["date"]]
            r["syn_only"] = v
        val = {"전체": validate(series, act_rows, act_rows[0][0]),
               "앞구간": validate(series, [r for r in act_rows if r[0] < split], act_rows[0][0]),
               "뒷구간": validate(series, act_rows, split)}
        act_tr = tr_index(act_rows)
        syn_tr = {r["date"]: r["syn_only"] for r in series}
        checks = {}
        for label, (d0, d1) in {"2008": (date(2007, 10, 1), date(2009, 6, 30)),
                                "2020": (date(2020, 2, 1), date(2020, 6, 30)),
                                "2022": (date(2021, 11, 1), date(2023, 6, 30))}.items():
            if d0 >= act_rows[0][0]:
                checks[label] = {"mdd_actual": window_mdd(act_tr, d0, d1),
                                 "mdd_synthetic": window_mdd(syn_tr, d0, d1)}
        meta["leveraged"][sym] = {"base": base, "k": k, "fee": fee,
                                  ("spread_s" if k > 1 else "annual_gap_vs_base"): round(s, 6),
                                  "fit": f"{act_rows[0][0]} ~ {fit_end}", "inception": act_rows[0][0].isoformat(),
                                  "validation": val, "drawdown_check": checks,
                                  "dotcom_mdd_2000_2002": window_mdd(
                                      {r["date"]: r["tr"] for r in series}, date(2000, 3, 1), date(2002, 12, 31))}
        out[sym] = series
    meta["base_dotcom_mdd_2000_2002"] = dotcom
    out["CASH"] = cash_series(dates, data["SGOV"], data["BIL"], rates)

    os.makedirs(OUT_DIR, exist_ok=True)
    warns = []
    for name, series in out.items():
        warns += compare_with_old(name, series)
        write_csv(os.path.join(OUT_DIR, f"{name}.csv"), series)
    meta["last_date"] = dates[-1].isoformat()
    meta["warnings"] = warns[:50]
    with open(os.path.join(OUT_DIR, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
        f.write("\n")
    for w in warns[:20]:
        print("경고:", w, file=sys.stderr)
    print(json.dumps(meta["leveraged"], ensure_ascii=False, indent=1), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(build())
