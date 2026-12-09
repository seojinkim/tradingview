// 리밸런싱 · 적립 계산 (브라우저와 Node 테스트에서 공용)
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.Rebalance = factory();
})(typeof self !== "undefined" ? self : this, function () {
  // 비대칭 기준: QLD가 목표보다 15%p 이상 많으면 줄이고, 20%p 이상 적으면 늘림
  // (부족분은 매일 QLD 적립이 채워 주므로 늘리는 쪽 기준을 넓게)
  const BAND_OVER = 0.15;
  const BAND_UNDER = 0.20;
  const BAND = BAND_OVER;
  const EPS = 1e-9;
  const r4 = (x) => Math.round(x * 1e4) / 1e4;
  const r2 = (x) => Math.round(x * 100) / 100;

  /**
   * @param {object} p
   *  qldQty, sgovQty, cash, qldPx, sgovPx, w (목표 0~1),
   *  useSgov: true면 나머지(1-w)를 전부 SGOV로, false면 SGOV는 그대로 두고 예수금으로 조절
   */
  function plan(p) {
    const qldVal = p.qldQty * p.qldPx;
    const sgovVal = p.sgovQty * p.sgovPx;
    const cash = p.cash || 0;
    const total = qldVal + sgovVal + cash;
    const actual = total > 0 ? qldVal / total : 0;
    const diff = actual - p.w;
    const rebalance = total > 0 && (diff >= BAND_OVER - EPS || -diff >= BAND_UNDER - EPS);
    const out = { total, qldVal, sgovVal, cash, actual, target: p.w, diff, rebalance,
      qldShares: 0, qldAmount: 0, sgovShares: 0, sgovAmount: 0, cashAfter: cash };
    if (!rebalance) return out;

    // 온주(정수 주) 매매
    // QLD: 목표 금액에 가장 가까운 정수 주 (보유 수량보다 많이 팔지 않음)
    const qldTarget = p.w * total;
    let qSh = Math.round((qldTarget - qldVal) / p.qldPx);
    qSh = Math.max(qSh, -Math.floor(p.qldQty + EPS));
    out.qldShares = qSh;                               // +매수 / -매도
    out.qldAmount = r2(qSh * p.qldPx);
    let cashAvail = cash - qSh * p.qldPx;
    if (p.useSgov !== false && p.sgovPx > 0) {
      // SGOV: 남는 돈으로 살 수 있는 만큼(내림), 모자라면 부족분을 채울 만큼 매도(올림)
      let sSh;
      if (cashAvail >= 0) sSh = Math.floor(cashAvail / p.sgovPx + EPS);
      else sSh = -Math.min(Math.ceil(-cashAvail / p.sgovPx - EPS), Math.floor(p.sgovQty + EPS));
      out.sgovShares = sSh;
      out.sgovAmount = r2(sSh * p.sgovPx);
      cashAvail -= sSh * p.sgovPx;
    }
    out.cashAfter = r2(cashAvail);
    out.qldAfter = (qldVal + qSh * p.qldPx) / total;  // 매매 후 실제 QLD 비중
    return out;
  }

  /** 적립금으로 살 수 있는 QLD 온주와 남는 금액 (남는 돈은 예수금으로 모아 다음에) */
  function wholeShares(amount, px) {
    if (!(px > 0) || !(amount > 0)) return { shares: 0, cost: 0, left: amount > 0 ? r2(amount) : 0 };
    const shares = Math.floor(amount / px + EPS);
    return { shares, cost: r2(shares * px), left: r2(amount - shares * px) };
  }

  function contribution(amount, w, qldPx, sgovPx) {
    const qld = r2(amount * w);
    const sgov = r2(amount - qld);
    return { qld, sgov,
      qldShares: qldPx > 0 ? r4(qld / qldPx) : 0,
      sgovShares: sgovPx > 0 ? r4(sgov / sgovPx) : 0 };
  }

  /**
   * 매일 QLD만 적립할 때, 가격 변동이 없다고 가정하면 며칠 뒤 QLD 비중이
   * 목표 + 초과 기준(15%p)에 닿는지 (그때 리밸런싱으로 QLD 매도가 생길 수 있음).
   * 반환: 0 = 이미 넘음, Infinity = 닿지 않음(목표+band ≥ 100% 또는 적립 0), null = 계산 불가
   */
  function daysToUpperBand(p) {
    const band = p.band != null ? p.band : BAND_OVER;
    if (!(p.total > 0)) return null;
    const upper = p.w + band;
    if (upper >= 1 - EPS) return Infinity;
    if (p.qldVal / p.total >= upper - EPS) return 0;
    if (!(p.daily > 0)) return Infinity;
    // (q + x) / (T + x) = upper  →  x = (upper·T − q) / (1 − upper)
    const x = (upper * p.total - p.qldVal) / (1 - upper);
    return Math.ceil(x / p.daily - EPS);
  }

  return { plan, contribution, wholeShares, daysToUpperBand, BAND, BAND_OVER, BAND_UNDER };
});
