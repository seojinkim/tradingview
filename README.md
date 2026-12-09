# QLD 비중 대시보드 (QQQ 변동성 타깃)

QQQ 20일 변동성으로 2배 레버리지 ETF(QLD) 목표 비중을 매일 계산해 보여주는 개인용 정적 사이트.
GitHub Actions가 매일(한국 시간 화~토 08:10) 데이터를 받아 `data/*.json`을 갱신·커밋하고 GitHub Pages에 배포한다.

## 전략
| 항목 | 계산 |
|---|---|
| 일간 수익률 | r = ln(오늘 QQQ 수정종가 / 어제 수정종가) — 로그 수익률 (TradingView HV와 동일) |
| hv | 최근 20개 r의 모집단 표준편차 × √252 |
| TradingView HV(20) | hv × √(365/252) × 100 |
| 목표 QLD 비중 | **w = min(100%, 18 ÷ TV HV)** (`strategy.TARGET_TV`; √252 기준 목표 변동성 ≈ 15%) |
| 250일선 필터 | 신호일 QQQ 종가가 250일 단순이동평균 **아래면 w × ½** (`strategy.SMA_BELOW_FACTOR`), 위면 그대로 |
| 신호 | 매주 마지막 거래일(보통 금) 종가로 확정 → 다음 거래일 매매 |
| 리밸런싱 | 실제가 w보다 **15%p 이상 많거나 20%p 이상 적을 때만** 정확히 w로 (비대칭, 매일 QLD 적립과 함께) |

## 구조
```
.github/workflows/update.yml  매일 실행: 테스트 → 수집 → 커밋 → gh-pages 브랜치 배포
scripts/strategy.py           지표·주간 신호 계산 (표준 라이브러리만)
scripts/fetch_data.py         Yahoo → Stooq 폴백, 둘 다 실패 시 기존 데이터 유지 + stale
rebalance.js                  리밸런싱/적립 계산 (브라우저·Node 테스트 공용)
index.html, app.js            대시보드 (빌드 도구 없음)
data/latest.json, history.json
scripts/build_history.py      장기 가격 기록 생성 (1999~, QLD·TQQQ·SSO·VOO 상장 전은 복원)
data/prices/*.csv, meta.json  총수익 지수(tr) + 출처(actual/synthetic), 복원 검증 결과
tests/                        파이썬 unittest + node:test
```

## 장기 가격 기록 (data/prices)
| 파일 | 내용 |
|---|---|
| QQQ.csv, SPY.csv | 실제 (1999-03-10~) |
| QLD.csv | 2006-06-21 전 복원, 이후 실제 |
| TQQQ.csv | 2010-02-11 전 복원, 이후 실제 |
| SSO.csv | 2006-06-21 전 SPY로 복원(2배), 이후 실제 |
| VOO.csv | 2010-09-09 전 SPY로 복원(보수 차이 보정), 이후 실제 |
| CASH.csv | SGOV(2020-06~) → BIL(2007-05~) → 13주 국채금리(^IRX) 일할 이자 |

- 열: `date, close(실제 종가, 복원 구간은 빈칸), tr(배당 재투자 총수익 지수), source`
- 복원식: `r = k·r_기준 − (k−1)·(전일 13주 금리 + s)/252 − 보수/252` (기준: QLD·TQQQ는 QQQ, SSO·VOO는 SPY / VOO는 `r_SPY − (s)/252`)
- 스프레드 s는 상장일 ~ 2026-10-30(고정) 누적수익이 실제와 같아지도록 추정 (QLD 0.63%, TQQQ 0.53%, SSO 0.68% / VOO는 SPY 대비 연 +0.03%), 구간별 오차는 meta.json
- tr은 `(종가 + 배당락 배당금) / 전일 종가`로 직접 계산 (Yahoo 수정종가는 과거 값 재조정·요청별 미세 잡음이 있어 사용 안 함). 같은 데이터면 실행할 때마다 파일이 동일
- 수집 실패 시 기존 파일 유지, 과거 값이 바뀌면 meta.json `warnings`에 기록

## 백테스트 스냅샷 (data/snapshots)
- `backtest_2026-12-04.csv`: 1999-03-10 ~ 2026-12-04, 7개 티커(QQQ·SPY·QLD·TQQQ·SSO·VOO·CASH)의 종가·총수익 지수(tr)·출처를 한 파일에 고정 저장
- `backtest_2026-12-04.json`: 행 수, 티커별 실제/복원 일수, 복원 파라미터
- `data/prices/`는 매일 갱신되지만 스냅샷은 바뀌지 않으므로 같은 데이터로 결과를 재현할 수 있음

## 로컬 실행
```bash
python3 -m unittest discover -s tests -v
node --test tests/rebalance.test.js
python3 scripts/fetch_data.py         # data/ 갱신
python3 -m http.server 8000           # http://localhost:8000
```

보유 수량은 브라우저 localStorage에만 저장되며 저장소에는 어떤 개인정보·API 키도 없다.

참고용 계산이며 투자 판단은 본인 책임.
