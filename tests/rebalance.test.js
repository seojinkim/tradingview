const test = require("node:test");
const assert = require("node:assert");
const { plan, contribution } = require("../rebalance.js");

const base = { qldPx: 100, sgovPx: 100, cash: 0, useSgov: true };

test("비대칭 기준: 11%p 초과 / 15%p 부족이면 유지", () => {
  assert.strictEqual(plan({ ...base, qldQty: 65, sgovQty: 35, w: 0.54 }).rebalance, false);
  assert.strictEqual(plan({ ...base, qldQty: 30, sgovQty: 70, w: 0.45 }).rebalance, false);
});

test("실제 65% / 목표 48% → 정확히 48%로 조정 (17%p 초과)", () => {
  const r = plan({ ...base, qldQty: 65, sgovQty: 35, w: 0.48 });
  assert.strictEqual(r.rebalance, true);
  assert.strictEqual(r.qldShares, -17);
  assert.strictEqual(r.sgovShares, 17);
  assert.strictEqual(r.cashAfter, 0);
});

test("정확히 15%p 초과 / 20%p 부족이면 조정", () => {
  assert.strictEqual(plan({ ...base, qldQty: 65, sgovQty: 35, w: 0.50 }).rebalance, true);
  assert.strictEqual(plan({ ...base, qldQty: 30, sgovQty: 70, w: 0.50 }).rebalance, true);
});

test("예수금 포함: 온주 수량, 남는 예수금은 SGOV 1주 값 미만", () => {
  const r = plan({ qldQty: 10, sgovQty: 5, cash: 1234.56, qldPx: 123.45, sgovPx: 100.37, w: 0.2, useSgov: true });
  assert.strictEqual(r.rebalance, true);
  assert.ok(Number.isInteger(r.qldShares) && Number.isInteger(r.sgovShares));
  assert.ok(r.cashAfter >= 0 && r.cashAfter < 100.37);
  assert.ok(Math.abs(r.qldAfter - 0.2) < 123.45 / r.total);   // 목표와 1주 이내
});

test("QLD 100% → 매도는 보유 수량 이내, SGOV 온주 매수", () => {
  const r = plan({ qldQty: 1400, sgovQty: 0, cash: 0, qldPx: 70.08, sgovPx: 100.47, w: 0.179, useSgov: true });
  assert.ok(Number.isInteger(r.qldShares) && r.qldShares < 0 && -r.qldShares <= 1400);
  assert.ok(Number.isInteger(r.sgovShares) && r.sgovShares > 0);
  assert.ok(r.cashAfter >= 0 && r.cashAfter < 100.47);
});

test("QLD 매수 자금이 모자라면 SGOV를 올림으로 매도", () => {
  const r = plan({ qldQty: 0, sgovQty: 100, cash: 0, qldPx: 70, sgovPx: 100, w: 0.5, useSgov: true });
  assert.strictEqual(r.qldShares, Math.round(5000 / 70));           // 71주
  assert.strictEqual(r.sgovShares, -Math.ceil(71 * 70 / 100));      // 50주 매도
  assert.ok(r.cashAfter >= 0);
});

test("적립금 온주", () => {
  const { wholeShares } = require("../rebalance.js");
  assert.deepStrictEqual(wholeShares(120, 70.08), { shares: 1, cost: 70.08, left: 49.92 });
  assert.strictEqual(wholeShares(600, 70.08).shares, 8);
  assert.strictEqual(wholeShares(50, 70.08).shares, 0);
});

test("SGOV 미사용 시 예수금으로 조정", () => {
  const r = plan({ ...base, qldQty: 65, sgovQty: 0, cash: 3500, w: 0.45, useSgov: false });
  assert.strictEqual(r.sgovShares, 0);
  assert.strictEqual(r.qldShares, -20);
  assert.strictEqual(r.cashAfter, 3500 + 2000);
});

test("적립 분배", () => {
  const c = contribution(100, 0.32, 80, 100);
  assert.strictEqual(c.qld, 32);
  assert.strictEqual(c.sgov, 68);
  assert.strictEqual(c.qldShares, 0.4);
});

const { daysToUpperBand } = require("../rebalance.js");

test("매일 QLD 적립: 목표+10%p까지 걸리는 거래일", () => {
  // 계좌 $100,000, QLD $18,000(18%), 목표 18% → 상한 33% (초과 15%p)
  // x = (0.33*100000 - 18000) / 0.67 = 22388.1 → $120/일 → 187일
  assert.strictEqual(daysToUpperBand({ qldVal: 18000, total: 100000, w: 0.18, daily: 120 }), 187);
});

test("이미 상한 이상이면 0, 상한이 100% 이상이면 Infinity", () => {
  assert.strictEqual(daysToUpperBand({ qldVal: 34000, total: 100000, w: 0.18, daily: 120 }), 0);
  assert.strictEqual(daysToUpperBand({ qldVal: 50000, total: 100000, w: 0.95, daily: 120 }), Infinity);
  assert.strictEqual(daysToUpperBand({ qldVal: 10000, total: 100000, w: 0.18, daily: 0 }), Infinity);
  assert.strictEqual(daysToUpperBand({ qldVal: 0, total: 0, w: 0.18, daily: 120 }), null);
});
