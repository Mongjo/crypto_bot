"""
트레이더 — 주문 실행 및 메인 트레이딩 루프

모든 매수/매도는 분석 점수 기반으로만 실행.
주관적 판단 없이 데이터가 결정한다.
"""

import time
import logging
import pyupbit

import config
from collector import MarketDataCollector, NewsCollector
from analyzer import SignalScorer
from chart_analyzer import ChartScorer
from risk_manager import RiskManager
from notifier import Notifier

logger = logging.getLogger(__name__)


class Trader:
    """자동매매 트레이더"""

    def __init__(self, mode_name: str = "MODERATE", dry_run: bool = False):
        if mode_name not in config.MODES:
            raise ValueError(f"알 수 없는 모드: {mode_name}. 사용 가능: {list(config.MODES.keys())}")

        self.mode_name = mode_name
        self.mode_config = config.MODES[mode_name]
        self.dry_run = dry_run

        # Upbit API 연결
        if not dry_run:
            if not config.UPBIT_ACCESS_KEY or not config.UPBIT_SECRET_KEY:
                raise ValueError("UPBIT_ACCESS_KEY, UPBIT_SECRET_KEY가 .env에 설정되지 않았습니다.")
            self.upbit = pyupbit.Upbit(config.UPBIT_ACCESS_KEY, config.UPBIT_SECRET_KEY)
        else:
            self.upbit = None

        # 모듈 초기화
        self.market = MarketDataCollector()
        self.news = NewsCollector()
        self.scorer = SignalScorer(self.market, self.news)
        self.chart_scorer = ChartScorer(self.market)
        self.use_chart = self.mode_config.get("use_chart_analyzer", False)
        self.risk = RiskManager(self.mode_config)
        self.notifier = Notifier()

        self.is_running = False
        self.cycle_count = 0

        # 워치리스트 — 확인 대기 시스템
        # {ticker: {"first_seen": timestamp, "first_score": float, "checks": int}}
        self.watchlist: dict[str, dict] = {}
        self.confirm_wait = self.mode_config.get("confirm_wait_sec", 300)
        # 최근 스캔 결과 저장 (대시보드에서 조회)
        self.last_scan_results: list[dict] = []

        logger.info(f"트레이더 초기화 완료 | 모드: {self.mode_config['name']} | 드라이런: {dry_run}")

    def get_balance(self) -> dict:
        """잔고 조회 — dry_run이어도 실제 업비트 잔고 조회"""
        try:
            upbit_api = self.upbit
            # dry_run이면 조회 전용 Upbit 인스턴스 생성
            if upbit_api is None and config.UPBIT_ACCESS_KEY and config.UPBIT_SECRET_KEY:
                upbit_api = pyupbit.Upbit(config.UPBIT_ACCESS_KEY, config.UPBIT_SECRET_KEY)

            if upbit_api is None:
                return {"krw": 0, "total": 0, "invested": 0, "evaluated": 0}

            krw = float(upbit_api.get_balance("KRW") or 0)
            balances = upbit_api.get_balances()
            invested = 0    # 총 매수금액
            evaluated = 0   # 평가금액 (현재가 기준)

            for b in balances:
                if b["currency"] == "KRW":
                    continue
                ticker = f"KRW-{b['currency']}"
                qty = float(b.get("balance", 0))
                avg = float(b.get("avg_buy_price", 0))
                invested += qty * avg
                # 현재가로 평가
                current = self.market.get_current_price([ticker]).get(ticker, avg)
                evaluated += qty * current

            return {
                "krw": krw,
                "invested": invested,
                "evaluated": evaluated,
                "total": krw + evaluated,
            }
        except Exception as e:
            logger.error(f"잔고 조회 실패: {e}")
            return {"krw": 0, "total": 0, "invested": 0, "evaluated": 0}

    def sync_positions_with_upbit(self):
        """업비트 실제 보유량과 포지션 동기화"""
        if self.dry_run:
            return

        try:
            balances = self.upbit.get_balances()
            for b in balances:
                if b["currency"] == "KRW":
                    continue
                ticker = f"KRW-{b['currency']}"
                qty = float(b.get("balance", 0))
                avg_price = float(b.get("avg_buy_price", 0))

                if qty > 0 and ticker not in self.risk.positions:
                    self.risk.add_position(ticker, avg_price, qty, avg_price * qty)
                    logger.info(f"기존 보유 코인 동기화: {ticker}")
        except Exception as e:
            logger.error(f"포지션 동기화 실패: {e}")

    def execute_buy(self, ticker: str, amount: float, score_result: dict) -> bool:
        """매수 실행"""
        if amount < config.MIN_ORDER_AMOUNT:
            logger.debug(f"최소 주문금액 미달: {ticker} ({amount:.0f}원)")
            return False

        logger.info(
            f"{'[DRY] ' if self.dry_run else ''}매수 시도: {ticker} | "
            f"금액={amount:.0f}원 | 점수={score_result['total_score']:.1f} | "
            f"시그널: {', '.join(score_result['reasons'][:3])}"
        )

        if self.dry_run:
            price = self.market.get_current_price([ticker]).get(ticker, 0)
            if price > 0:
                qty = amount / price
                self.risk.add_position(ticker, price, qty, amount)
            return True

        try:
            result = self.upbit.buy_market_order(ticker, amount)
            if result and "error" not in result:
                # 체결 확인
                time.sleep(1)
                price = self.market.get_current_price([ticker]).get(ticker, 0)
                qty = amount / price if price > 0 else 0
                self.risk.add_position(ticker, price, qty, amount)
                logger.info(f"매수 체결: {ticker} | {amount:.0f}원 | 가격={price:.0f}")
                self.notifier.notify_buy(
                    ticker, amount, price,
                    score_result["total_score"],
                    score_result.get("reasons", []),
                    self.get_balance(),
                )
                return True
            else:
                logger.error(f"매수 실패: {ticker} | {result}")
                return False
        except Exception as e:
            logger.error(f"매수 주문 오류: {ticker} | {e}")
            return False

    def execute_sell(self, ticker: str, sell_ratio: float, reason: str) -> bool:
        """매도 실행"""
        if ticker not in self.risk.positions:
            return False

        pos = self.risk.positions[ticker]
        sell_qty = pos.quantity * sell_ratio

        logger.info(
            f"{'[DRY] ' if self.dry_run else ''}매도 시도: {ticker} | "
            f"비율={sell_ratio:.0%} | 수량={sell_qty} | 사유={reason}"
        )

        if self.dry_run:
            price = self.market.get_current_price([ticker]).get(ticker, 0)
            pnl = self.risk.remove_position(ticker, sell_ratio, price)
            logger.info(f"[DRY] 매도 완료: {ticker} | PnL={pnl:.0f}원")
            return True

        try:
            if sell_ratio >= 1.0:
                result = self.upbit.sell_market_order(ticker, sell_qty)
            else:
                result = self.upbit.sell_market_order(ticker, sell_qty)

            if result and "error" not in result:
                time.sleep(1)
                price = self.market.get_current_price([ticker]).get(ticker, 0)
                pnl = self.risk.remove_position(ticker, sell_ratio, price)
                pnl_pct = pnl / (pos.total_invested * sell_ratio) if pos.total_invested > 0 else 0
                logger.info(f"매도 체결: {ticker} | PnL={pnl:.0f}원 | 사유={reason}")
                self.notifier.notify_sell(ticker, pnl, pnl_pct, reason, self.get_balance())
                return True
            else:
                logger.error(f"매도 실패: {ticker} | {result}")
                return False
        except Exception as e:
            logger.error(f"매도 주문 오류: {ticker} | {e}")
            return False

    def check_and_sell_positions(self):
        """보유 포지션 점검 → 매도 판단"""
        if not self.risk.positions:
            return

        tickers = list(self.risk.positions.keys())
        prices = self.market.get_current_price(tickers)

        for ticker in tickers:
            price = prices.get(ticker, 0)
            if price == 0:
                continue

            # 보조 데이터 수집 (ATR, 거래량, 분석 점수)
            atr_pct = 0
            volume_ratio = 1.0
            score = 50.0

            df = self.market.get_ohlcv(ticker, interval="minute60", count=30)
            if df is not None and len(df) >= 15:
                import ta as ta_lib
                atr = ta_lib.volatility.AverageTrueRange(
                    df["high"], df["low"], df["close"], window=14
                ).average_true_range().iloc[-1]
                atr_pct = atr / price if price > 0 else 0
                vol_avg = df["volume"].rolling(20).mean().iloc[-1]
                volume_ratio = df["volume"].iloc[-1] / vol_avg if vol_avg > 0 else 1.0

            time.sleep(0.3)  # API 호출 제한 방지

            # 분석 점수 계산
            if self.use_chart:
                score_result = self.chart_scorer.calculate_score(ticker, self.mode_config)
            else:
                score_result = self.scorer.calculate_total_score(ticker, self.mode_config)
            score = score_result["total_score"]

            if not self.is_running: return

            # 스마트 매도 판단 (7단계)
            should_sell, reason, ratio = self.risk.should_sell(
                ticker, price,
                atr_pct=atr_pct,
                score=score,
                volume_ratio=volume_ratio,
            )
            if should_sell:
                self.execute_sell(ticker, ratio, reason)

    def scan_and_buy(self):
        """
        코인 스캔 → 워치리스트 → 확인 → 매수

        흐름:
          1. 전체 코인 분석 → BUY 시그널 감지
          2. 처음 본 코인 → 워치리스트 등록 (바로 안 삼)
          3. 이미 워치리스트에 있는 코인 → 대기 시간 경과 확인
             - 점수가 여전히 매수 기준 이상 → 확인 완료 → 매수 실행
             - 점수가 매수 기준 아래로 떨어짐 → 워치리스트에서 제거
          4. BUY 시그널이 사라진 워치리스트 코인 → 제거
        """
        balance = self.get_balance()
        available_krw = balance["krw"]

        if available_krw < config.MIN_ORDER_AMOUNT:
            logger.debug("매수 가능 잔고 부족")
            return

        # 대상 코인 조회
        tickers = self.market.get_top_volume_tickers(self.mode_config)
        if not tickers:
            logger.warning("모니터링 대상 코인 없음")
            return

        logger.info(f"스캔 대상: {len(tickers)}개 코인 | 워치리스트: {len(self.watchlist)}개")

        now = time.time()
        buy_threshold = self.mode_config["buy_score_threshold"]
        confirmed_buys = []
        current_buy_tickers = set()
        all_scan_results = []

        def _stopped():
            return not self.is_running

        # ── 각 코인 분석 ──
        for ticker in tickers:
            current_price = self.market.get_current_price([ticker]).get(ticker, 0)

            # FOMO 방지
            if ticker not in self.risk.positions:
                df_day = self.market.get_ohlcv(ticker, interval="day", count=2)
                if df_day is not None and len(df_day) >= 2:
                    change_24h = (df_day["close"].iloc[-1] - df_day["close"].iloc[-2]) / df_day["close"].iloc[-2]
                    if change_24h > 0.15:
                        logger.debug(f"FOMO 차단: {ticker} 24h +{change_24h:.1%}")
                        continue

            # 스마트 매수 규칙
            can_buy, msg = self.risk.can_buy(
                ticker, balance["total"], balance["invested"], current_price
            )
            if not can_buy:
                continue

            # 분석
            if self.use_chart:
                score_result = self.chart_scorer.calculate_score(ticker, self.mode_config)
            else:
                score_result = self.scorer.calculate_total_score(ticker, self.mode_config)

            # 스캔 결과 저장 (대시보드에서 조회)
            all_scan_results.append(score_result)

            score = score_result["total_score"]

            if score >= buy_threshold:
                current_buy_tickers.add(ticker)

                if ticker not in self.watchlist:
                    # ── 신규 발견: 워치리스트 등록 ──
                    self.watchlist[ticker] = {
                        "first_seen": now,
                        "first_score": score,
                        "last_score": score,
                        "checks": 1,
                        "score_result": score_result,
                    }
                    logger.info(
                        f"👀 워치리스트 등록: {ticker} | 점수={score:.1f} | "
                        f"확인까지 {self.confirm_wait}초 대기"
                    )
                else:
                    # ── 기존 워치리스트: 점수 업데이트 ──
                    entry = self.watchlist[ticker]
                    entry["last_score"] = score
                    entry["checks"] += 1
                    entry["score_result"] = score_result

                    elapsed = now - entry["first_seen"]

                    if elapsed >= self.confirm_wait:
                        # ── 대기 시간 경과 + 점수 유지 → 확인 완료! ──
                        logger.info(
                            f"✅ 확인 완료: {ticker} | 초기={entry['first_score']:.1f} → "
                            f"현재={score:.1f} | {elapsed:.0f}초 관찰 | {entry['checks']}회 체크"
                        )
                        confirmed_buys.append(score_result)
                    else:
                        remaining = int(self.confirm_wait - elapsed)
                        logger.debug(
                            f"⏳ 확인 대기: {ticker} | 점수={score:.1f} | 잔여 {remaining}초"
                        )

            time.sleep(0.3)  # API 호출 제한 방지 (분당 600회)
            if _stopped(): return

        # ── 워치리스트 정리: BUY 시그널이 사라진 코인 제거 ──
        expired = []
        for ticker in list(self.watchlist.keys()):
            if ticker not in current_buy_tickers:
                entry = self.watchlist[ticker]
                logger.info(
                    f"❌ 워치리스트 제거: {ticker} | 점수가 매수 기준({buy_threshold}) 아래로 하락"
                )
                expired.append(ticker)
        for ticker in expired:
            del self.watchlist[ticker]

        # ── 스캔 결과 저장 (대시보드용) ──
        all_scan_results.sort(key=lambda x: x["total_score"], reverse=True)
        self.last_scan_results = all_scan_results

        # ── 확인된 코인 매수 실행 ──
        confirmed_buys.sort(key=lambda x: x["total_score"], reverse=True)

        for candidate in confirmed_buys:
            balance = self.get_balance()
            if balance["krw"] < config.MIN_ORDER_AMOUNT:
                break

            ticker = candidate["ticker"]

            # ATR 조회
            atr_pct = 0
            ind = candidate.get("raw_indicators", candidate.get("indicators", {}))
            if isinstance(ind, dict):
                atr_pct = ind.get("atr_pct", 0)

            amount = self.risk.calculate_buy_amount(
                ticker,
                balance["total"],
                balance["krw"],
                candidate["total_score"],
                atr_pct=atr_pct,
            )

            if amount >= config.MIN_ORDER_AMOUNT:
                self.execute_buy(ticker, amount, candidate)
                # 매수 후 워치리스트에서 제거
                if ticker in self.watchlist:
                    del self.watchlist[ticker]
                time.sleep(0.5)

    def run_cycle(self):
        """1회 분석/매매 사이클"""
        self.cycle_count += 1
        logger.info(f"═══ 사이클 #{self.cycle_count} 시작 ═══")

        try:
            # 1) 보유 포지션 점검 (매도 판단)
            self.check_and_sell_positions()

            # 2) 신규 매수 스캔
            self.scan_and_buy()

            # 3) 포트폴리오 현황 로깅
            balance = self.get_balance()
            if self.risk.positions:
                prices = self.market.get_current_price(list(self.risk.positions.keys()))
                summary = self.risk.get_portfolio_summary(prices)
                logger.info(
                    f"포트폴리오 | 보유={summary['position_count']}종 | "
                    f"투자={summary['total_invested']:.0f}원 | "
                    f"평가={summary['total_current']:.0f}원 | "
                    f"수익={summary['total_pnl_krw']:.0f}원 ({summary['total_pnl_pct']:.1%}) | "
                    f"일일PnL={summary['daily_pnl']:.0f}원"
                )

                # 매 100사이클마다 텔레그램 일일 요약
                if self.cycle_count % 100 == 0:
                    self.notifier.notify_daily_summary(summary, balance)

            logger.info(
                f"═══ 사이클 #{self.cycle_count} 완료 | "
                f"잔고={balance['krw']:.0f}원 ═══\n"
            )

        except Exception as e:
            logger.error(f"사이클 오류: {e}", exc_info=True)

    def run(self):
        """메인 트레이딩 루프"""
        self.is_running = True
        interval = self.mode_config["check_interval_sec"]

        logger.info(
            f"{'='*50}\n"
            f"  자동매매 봇 시작\n"
            f"  모드: {self.mode_config['name']}\n"
            f"  분석 주기: {interval}초\n"
            f"  드라이런: {self.dry_run}\n"
            f"{'='*50}"
        )

        # 초기 포지션 동기화
        self.sync_positions_with_upbit()

        while self.is_running:
            try:
                self.run_cycle()
                time.sleep(interval)
            except KeyboardInterrupt:
                logger.info("사용자에 의해 중단됨")
                self.is_running = False
            except Exception as e:
                logger.error(f"메인 루프 오류: {e}", exc_info=True)
                time.sleep(30)  # 오류 시 30초 대기 후 재시도

        logger.info("봇 종료")

    def stop(self):
        """봇 중지"""
        self.is_running = False
        self.risk.save_positions()
        logger.info("봇 중지 요청됨")
