import csv
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

import fetch_data  # noqa: E402
import strategy  # noqa: E402

ET = ZoneInfo("America/New_York")
KST = ZoneInfo("Asia/Seoul")


def load_fixture():
    with open(os.path.join(HERE, "fixtures", "qqq_yahoo_2026H2.csv")) as f:
        return [(date.fromisoformat(r["date"]), float(r["close"]), float(r["adjclose"]))
                for r in csv.DictReader(f)]


def by_date(series):
    return {r["date"]: r for r in series}


def synthetic(start: date, n: int, skip=()):
    """평일만 n개 거래일 생성 (skip 날짜는 휴장)."""
    rows, d, i, px = [], start, 0, 100.0
    while len(rows) < n:
        if d.weekday() < 5 and d not in skip:
            px *= 1 + (0.01 if i % 2 == 0 else -0.008)
            rows.append((d, px, px))
            i += 1
        d += timedelta(days=1)
    return rows


class TestKnownValues(unittest.TestCase):
    """실제 QQQ 수정종가(Yahoo) 기준 검증값."""

    @classmethod
    def setUpClass(cls):
        cls.s = by_date(strategy.compute_series(load_fixture()))

    def check(self, d, hv_pct, tv, w_pct):
        r = self.s[d]
        self.assertAlmostEqual(r["hv"] * 100, hv_pct, delta=0.01)
        self.assertAlmostEqual(r["tv_hv"], tv, delta=0.01)
        self.assertAlmostEqual(r["w"] * 100, w_pct, delta=0.1)
        # w = 18 ÷ TradingView HV(20)
        self.assertAlmostEqual(r["w"], min(1, 18 / r["tv_hv"]), places=5)

    def test_2026_11_20_friday(self):
        self.check("2026-11-20", 39.45, 47.48, 37.9)  # TradingView HV(20) 47.48

    def test_2026_11_23_monday(self):
        self.check("2026-11-23", 46.92, 56.47, 31.9)  # TradingView HV(20) 56.47


class TestWeeklySignal(unittest.TestCase):
    def test_confirmed_signal_is_friday_monday_not_confirmed(self):
        series = strategy.compute_series(load_fixture())
        now = datetime(2026, 11, 24, 8, 10, tzinfo=KST).astimezone(ET)
        sigs = strategy.weekly_signals(series, now)
        self.assertEqual(sigs[-1]["date"], "2026-11-20")
        self.assertAlmostEqual(sigs[-1]["w"] * 100, 37.9, delta=0.1)
        self.assertIn("delta_w", sigs[-1])
        self.assertTrue(all(date.fromisoformat(s["date"]).weekday() == 4 or
                            date.fromisoformat(s["date"]).weekday() < 4 for s in sigs))

    def test_friday_holiday_uses_last_trading_day(self):
        good_friday = date(2026, 4, 3)
        rows = synthetic(date(2026, 1, 5), 70, skip={good_friday})
        series = strategy.compute_series(rows)
        now = datetime(2026, 4, 20, 20, 0, tzinfo=ET)
        sigs = {s["date"]: s for s in strategy.weekly_signals(series, now)}
        self.assertIn("2026-04-02", sigs)       # 목요일이 신호일
        self.assertNotIn("2026-04-03", sigs)
        self.assertEqual(sigs["2026-04-02"]["weekday"], 3)

    def test_friday_holiday_confirmed_on_friday_evening(self):
        good_friday = date(2026, 4, 3)
        rows = [r for r in synthetic(date(2026, 1, 5), 70, skip={good_friday})
                if r[0] <= date(2026, 4, 2)]
        series = strategy.compute_series(rows)
        before = datetime(2026, 4, 3, 10, 0, tzinfo=ET)
        after = datetime(2026, 4, 3, 19, 10, tzinfo=ET)  # 토요일 08:10 KST
        self.assertNotEqual(strategy.weekly_signals(series, before)[-1]["date"], "2026-04-02")
        self.assertEqual(strategy.weekly_signals(series, after)[-1]["date"], "2026-04-02")

    def test_incomplete_week_excluded(self):
        rows = [r for r in synthetic(date(2026, 1, 5), 60) if r[0] <= date(2026, 3, 25)]  # 수요일
        series = strategy.compute_series(rows)
        now = datetime(2026, 3, 25, 19, 0, tzinfo=ET)
        self.assertEqual(strategy.weekly_signals(series, now)[-1]["date"], "2026-03-20")


class TestDataHandling(unittest.TestCase):
    def test_missing_values_dropped(self):
        rows = synthetic(date(2026, 1, 5), 40)
        broken = list(rows)
        broken[10] = (broken[10][0], None, None)
        broken.insert(5, rows[5])  # 중복 행
        s = strategy.compute_series(broken)
        self.assertEqual(len(s), 39)
        self.assertNotIn(rows[10][0].isoformat(), by_date(s))
        self.assertTrue(all(r.get("hv", 0) >= 0 for r in s))

    def test_hv_needs_21_prices(self):
        s = strategy.compute_series(synthetic(date(2026, 1, 5), 21))
        self.assertNotIn("hv", s[19])
        self.assertIn("hv", s[20])

    def test_sma250(self):
        s = strategy.compute_series(synthetic(date(2025, 1, 6), 260))
        self.assertNotIn("sma250", s[248])
        self.assertIn("sma250", s[249])
        last = s[-1]
        self.assertEqual(last["above_sma"], last["close"] > last["sma250"])

    def test_drop_unfinished_bar(self):
        rows = synthetic(date(2026, 1, 5), 30)
        d = rows[-1][0]
        intraday = datetime.combine(d, datetime.min.time(), ET).replace(hour=11)
        self.assertEqual(len(fetch_data.drop_unfinished_bar(rows, intraday)), 29)
        evening = intraday.replace(hour=18)
        self.assertEqual(len(fetch_data.drop_unfinished_bar(rows, evening)), 30)

    def test_parse_stooq(self):
        lines = ["Date,Open,High,Low,Close,Volume"]
        lines += [f"{(date(2026,1,1)+timedelta(days=i)).isoformat()},1,1,1,{100+i},10" for i in range(40)]
        rows = fetch_data.parse_stooq("\n".join(lines).encode())
        self.assertEqual(len(rows), 40)
        self.assertEqual(rows[0][2], 100.0)
        with self.assertRaises(ValueError):
            fetch_data.parse_stooq(b"No data")

    def test_parse_yahoo_with_nulls(self):
        ts = [int(datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc).timestamp()) + 86400 * i for i in range(40)]
        closes = [100 + i for i in range(40)]
        closes[3] = None
        raw = json.dumps({"chart": {"result": [{
            "meta": {"exchangeTimezoneName": "America/New_York"},
            "timestamp": ts,
            "indicators": {"quote": [{"close": closes}], "adjclose": [{"adjclose": closes}]},
        }]}}).encode()
        rows = fetch_data.parse_yahoo(raw)
        self.assertEqual(len(rows), 39)


class TestYahooNullLastBar(unittest.TestCase):
    def make(self, mkt_hour_utc):
        base = int(datetime(2026, 10, 1, 14, 30, tzinfo=timezone.utc).timestamp())
        ts = [base + 86400 * i for i in range(40)]
        closes = [100.0 + i for i in range(40)]
        closes[-1] = None
        last_day = datetime.fromtimestamp(ts[-1], timezone.utc).date()
        mkt = int(datetime.combine(last_day, datetime.min.time(), timezone.utc).timestamp()) + mkt_hour_utc * 3600
        return json.dumps({"chart": {"result": [{
            "meta": {"exchangeTimezoneName": "America/New_York",
                     "regularMarketTime": mkt, "regularMarketPrice": 150.5},
            "timestamp": ts,
            "indicators": {"quote": [{"close": closes}], "adjclose": [{"adjclose": closes}]},
        }]}}).encode(), last_day

    def test_fill_after_close(self):
        raw, last_day = self.make(21)  # 16:00 ET
        rows = fetch_data.parse_yahoo(raw)
        self.assertEqual(rows[-1], (last_day, 150.5, 150.5))

    def test_no_fill_intraday(self):
        raw, last_day = self.make(17)  # 12:00 ET (장중)
        rows = fetch_data.parse_yahoo(raw)
        self.assertNotEqual(rows[-1][0], last_day)


class TestSmaFilter(unittest.TestCase):
    """250일선 아래면 기본 목표 비중(18 ÷ HV)의 절반."""

    def series_with(self, last_jump):
        # 260거래일: 앞 259일은 등락 반복, 마지막 날 last_jump 만큼 변동
        rows = synthetic(date(2025, 1, 6), 259)
        d_last = rows[-1][0] + timedelta(days=3 if rows[-1][0].weekday() == 4 else 1)
        px = rows[-1][1] * (1 + last_jump)
        rows.append((d_last, px, px))
        return strategy.compute_series(rows)

    def test_below_sma_halves(self):
        r = self.series_with(-0.30)[-1]
        self.assertFalse(r["above_sma"])
        self.assertEqual(r["sma_factor"], 0.5)
        self.assertAlmostEqual(r["w"], r["w_base"] * 0.5, places=5)
        self.assertAlmostEqual(r["w_base"], min(1, 18 / r["tv_hv"]), places=5)

    def test_above_sma_full(self):
        r = self.series_with(+0.30)[-1]
        self.assertTrue(r["above_sma"])
        self.assertEqual(r["sma_factor"], 1.0)
        self.assertAlmostEqual(r["w"], r["w_base"], places=6)

    def test_not_enough_history_no_halving(self):
        s = strategy.compute_series(synthetic(date(2026, 1, 5), 100))
        r = s[-1]
        self.assertNotIn("above_sma", r)
        self.assertEqual(r["sma_factor"], 1.0)
        self.assertEqual(r["w"], r["w_base"])

    def test_weekly_signal_carries_base_and_factor(self):
        s = self.series_with(-0.30)
        now = datetime(2030, 1, 1, tzinfo=ET)
        sig = strategy.weekly_signals(s, now)[-1]
        self.assertIn("w_base", sig)
        self.assertIn("sma_factor", sig)

    def test_real_qqq_2026_11_20(self):
        """실제 QQQ(1999~): 11/20 HV 47.48, 250일선 아래 → 37.9% × ½ ≈ 18.95%."""
        path = os.path.join(os.path.dirname(HERE), "data", "prices", "QQQ.csv")
        if not os.path.exists(path):
            self.skipTest("data/prices/QQQ.csv 없음")
        with open(path) as f:
            rows = [(date.fromisoformat(r["date"]), float(r["close"]), float(r["tr"]))
                    for r in csv.DictReader(f) if r["close"]]
        r = by_date(strategy.compute_series(rows))["2026-11-20"]
        self.assertAlmostEqual(r["tv_hv"], 47.48, delta=0.01)
        self.assertFalse(r["above_sma"])
        self.assertAlmostEqual(r["w_base"] * 100, 37.9, delta=0.1)
        self.assertAlmostEqual(r["w"] * 100, 18.95, delta=0.1)


class TestTargetWeight(unittest.TestCase):
    def test_formula_tv_units(self):
        self.assertEqual(strategy.TARGET_TV, 18.0)
        self.assertAlmostEqual(strategy.target_weight(36.0), 0.5)
        self.assertEqual(strategy.target_weight(18.0), 1.0)
        self.assertEqual(strategy.target_weight(9.0), 1.0)   # 최대 100%
        self.assertAlmostEqual(strategy.target_weight(57.6), 18 / 57.6)


class TestRebalance(unittest.TestCase):
    """비대칭 기준: 초과 15%p 이상이면 줄임, 부족 20%p 이상이면 늘림."""

    def test_hold_when_within_band(self):
        self.assertFalse(strategy.rebalance(65, 100, 0.54)["rebalance"])   # 11%p 초과 → 유지
        self.assertFalse(strategy.rebalance(30, 100, 0.45)["rebalance"])   # 15%p 부족 → 유지

    def test_adjust_to_exact_target(self):
        r = strategy.rebalance(65, 100, 0.48)
        self.assertTrue(r["rebalance"])
        self.assertAlmostEqual(r["new_weight"], 0.48)
        self.assertAlmostEqual(r["qld_trade_value"], -17)

    def test_exact_thresholds_trigger(self):
        self.assertTrue(strategy.rebalance(65, 100, 0.50)["rebalance"])    # 정확히 15%p 초과
        self.assertTrue(strategy.rebalance(30, 100, 0.50)["rebalance"])    # 정확히 20%p 부족


class TestStaleFallback(unittest.TestCase):
    def test_all_sources_fail_keeps_old_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = {"stale": False, "last_success": "2026-11-21T23:10:00+00:00",
                   "today": {"date": "2026-11-21", "tv_hv": 46.7}}
            with open(os.path.join(tmp, "latest.json"), "w") as f:
                json.dump(old, f)
            with mock.patch.object(fetch_data, "DATA_DIR", tmp), \
                 mock.patch.object(fetch_data, "fetch_yahoo", side_effect=RuntimeError("down")), \
                 mock.patch.object(fetch_data, "fetch_stooq", side_effect=RuntimeError("down")):
                fetch_data.build(datetime(2026, 11, 24, 23, 10, tzinfo=timezone.utc))
            with open(os.path.join(tmp, "latest.json")) as f:
                new = json.load(f)
            self.assertTrue(new["stale"])
            self.assertEqual(new["last_success"], old["last_success"])
            self.assertEqual(new["today"]["tv_hv"], 46.7)
            self.assertTrue(new["errors"])

    def test_yahoo_fails_stooq_used(self):
        rows = load_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(fetch_data, "DATA_DIR", tmp), \
                 mock.patch.object(fetch_data, "fetch_yahoo", side_effect=RuntimeError("down")), \
                 mock.patch.object(fetch_data, "fetch_stooq", return_value=rows):
                fetch_data.build(datetime(2026, 11, 23, 23, 10, tzinfo=timezone.utc))
            with open(os.path.join(tmp, "latest.json")) as f:
                new = json.load(f)
            self.assertFalse(new["stale"])
            self.assertEqual(new["sources"]["QQQ"], "stooq")
            self.assertEqual(new["signal"]["date"], "2026-11-20")
            self.assertEqual(new["today"]["date"], "2026-11-23")


if __name__ == "__main__":
    unittest.main()
