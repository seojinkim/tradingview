import os
import sys
import unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

import build_history as bh  # noqa: E402


def weekdays(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def rows_from_returns(ds, rets, p0=100.0):
    rows, p = [(ds[0], p0, 0.0)], p0
    for d, r in zip(ds[1:], rets):
        p *= 1 + r
        rows.append((d, p, 0.0))
    return rows


class TestSynthetic(unittest.TestCase):
    def setUp(self):
        self.ds = weekdays(date(2001, 1, 1), 300)
        self.qrets = [0.01 if i % 3 else -0.015 for i in range(299)]
        self.qqq = rows_from_returns(self.ds, self.qrets)
        self.irx = [(d, 4.0, 4.0) for d in self.ds]

    def test_rate_uses_previous_day(self):
        irx = [(self.ds[0], 1.0, 1.0), (self.ds[1], 2.0, 2.0), (self.ds[2], 3.0, 3.0)]
        r = bh.rate_lookup(irx, self.ds[:4])
        self.assertAlmostEqual(r[self.ds[1]], 0.01)
        self.assertAlmostEqual(r[self.ds[2]], 0.02)
        self.assertAlmostEqual(r[self.ds[3]], 0.03)  # 결측일은 직전 값

    def test_formula(self):
        q = bh.daily_returns(self.qqq)
        rates = {d: 0.04 for d in q}
        syn = bh.synth_returns(q, rates, k=2, fee=0.0095, s=0.005)
        d = self.ds[5]
        self.assertAlmostEqual(syn[d], 2 * q[d] - (0.04 + 0.005) / 252 - 0.0095 / 252)
        syn3 = bh.synth_returns(q, rates, k=3, fee=0.0095, s=0.005)
        self.assertAlmostEqual(syn3[d], 3 * q[d] - 2 * (0.04 + 0.005) / 252 - 0.0095 / 252)

    def test_formula_unlevered(self):
        """k=1(VOO): 금리 항 없이 기준 수익률 − (보수+차이)/252."""
        q = bh.daily_returns(self.qqq)
        rates = {d: 0.05 for d in q}
        syn = bh.synth_returns(q, rates, k=1, fee=0.0, s=-0.0003)
        d = self.ds[7]
        self.assertAlmostEqual(syn[d], q[d] + 0.0003 / 252)
        actual = bh.synth_returns(q, rates, 1, 0.0, -0.0005)
        s = bh.calibrate(q, rates, actual, 1, 0.0, self.ds[0], self.ds[-1])
        self.assertAlmostEqual(s, -0.0005, places=7)

    def test_calibrate_recovers_spread(self):
        q = bh.daily_returns(self.qqq)
        rates = {d: 0.03 for d in q}
        true_s = 0.0063
        actual = bh.synth_returns(q, rates, 2, 0.0095, true_s)
        s = bh.calibrate(q, rates, actual, 2, 0.0095, self.ds[0], self.ds[-1])
        self.assertAlmostEqual(s, true_s, places=6)

    def test_splice_continuity(self):
        q = bh.daily_returns(self.qqq)
        syn = bh.synth_returns(q, {d: 0.0 for d in q}, 2, 0.0, 0.0)
        inception = 150
        act_rets = [0.005] * (len(self.ds) - inception - 1)
        actual = rows_from_returns(self.ds[inception:], act_rets, p0=37.0)
        out = bh.splice(self.ds, syn, actual)
        self.assertEqual(out[0]["tr"], 1.0)
        self.assertEqual(out[inception - 1]["source"], "synthetic")
        self.assertEqual(out[inception]["source"], "actual")
        self.assertEqual(out[inception]["close"], 37.0)
        # 상장 다음 날부터는 실제 수익률
        r = out[inception + 1]["tr"] / out[inception]["tr"] - 1
        self.assertAlmostEqual(r, 0.005)
        # 상장일 자체는 복원 수익률로 이어짐(점프 없음)
        r0 = out[inception]["tr"] / out[inception - 1]["tr"] - 1
        self.assertAlmostEqual(r0, syn[self.ds[inception]])

    def test_cash_priority(self):
        ds = self.ds[:10]
        sgov = rows_from_returns(ds[6:], [0.001] * 3)
        bil = rows_from_returns(ds[3:], [0.0005] * 6)
        rates = {d: 0.0365 for d in ds}
        out = bh.cash_series(ds, sgov, bil, rates)
        self.assertEqual(out[2]["source"], "irx")
        self.assertEqual(out[5]["source"], "BIL")
        self.assertEqual(out[8]["source"], "SGOV")
        self.assertAlmostEqual(out[8]["tr"] / out[7]["tr"] - 1, 0.001)

    def test_dividend_included(self):
        """배당락일: 종가가 배당만큼 떨어져도 총수익률은 0이어야 한다."""
        ds = self.ds[:3]
        rows = [(ds[0], 100.0, 0.0), (ds[1], 99.5, 0.5), (ds[2], 99.5, 0.0)]
        r = bh.daily_returns(rows)
        self.assertAlmostEqual(r[ds[1]], 0.0)
        self.assertAlmostEqual(r[ds[2]], 0.0)

    def test_parse_chart_dividends(self):
        import json as _j
        from datetime import datetime as _dt, timezone as _tz
        t0 = int(_dt(2024, 3, 18, 14, 30, tzinfo=_tz.utc).timestamp())
        ts = [t0 + 86400 * i for i in range(3)]
        raw = _j.dumps({"chart": {"result": [{
            "meta": {"exchangeTimezoneName": "America/New_York"},
            "timestamp": ts,
            "events": {"dividends": {str(ts[1]): {"amount": 0.57, "date": ts[1]}}},
            "indicators": {"quote": [{"close": [440.0, 439.5, 441.0]}],
                           "adjclose": [{"adjclose": [438.1, 437.9, 441.0]}]},
        }]}}).encode()
        rows = bh.parse_chart(raw)
        self.assertEqual([r[2] for r in rows], [0.0, 0.57, 0.0])
        self.assertEqual(rows[0][1], 440.0)


if __name__ == "__main__":
    unittest.main()
