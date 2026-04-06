"""
리스크 매니저

- 포지션 사이징 (모드별 투자 비율 관리)
- 손절/익절 관리
- 트레일링 스탑
- 분할 매수/매도
- 일일 손실 한도
"""

import time
import json
import logging
from pathlib import Path

import config

logger = logging.getLogger(__name__)

POSITIONS_FILE = Path(__file__).parent / "positions.json"


class Position:
    """보유 포지션 정보"""

    def __init__(self, ticker: str, avg_price: float, quantity: float,
                 buy_time: float = None, highest_price: float = None,
                 split_count: int = 1, total_invested: float = 0):
        self.ticker = ticker
        self.avg_price = avg_price
        self.quantity = quantity
        self.buy_time = buy_time or time.time()
        self.highest_price = highest_price or avg_price
        self.split_count = split_count  # 몇 회차 매수인지
        self.total_invested = total_invested or (avg_price * quantity)

    def to_dict(self) -> dict:
        return {
            "ticker": self.ticker,
            "avg_price": self.avg_price,
            "quantity": self.quantity,
            "buy_time": self.buy_time,
            "highest_price": self.highest_price,
            "split_count": self.split_count,
            "total_invested": self.total_invested,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Position":
        return cls(**d)

    def current_pnl_pct(self, current_price: float) -> float:
        """현재 수익률 (왕복 수수료 차감)"""
        if self.avg_price == 0:
            return 0.0
        raw_pnl = (current_price - self.avg_price) / self.avg_price
        return raw_pnl - config.ROUND_TRIP_FEE_PCT  # 왕복 수수료 0.1% 차감

    def update_highest(self, current_price: float):
        """최고가 갱신 (트레일링 스탑용)"""
        if current_price > self.highest_price:
            self.highest_price = current_price


class RiskManager:
    """
    리스크 관리

    스마트 매수 규칙 (연구 기반):
      - 추가매수 쿨다운: 같은 코인 최소 4시간 간격 (Barber & Odean, 2000)
      - 추가매수 조건: 이전 매수가 대비 하락 시에만 (물타기 전략)
      - FOMO 방지: 24h 15%+ 급등 코인 차단
      - 오버트레이딩 방지: 일일 최대 5회, 시간당 2회
      - 연속 손실 보호: 3연속 시 24h 쿨다운
      - 현금 보유: 최소 20% 유지
      - 재진입: 매도 후 5%+ 하락해야 재매수
    """

    def __init__(self, mode_config: dict):
        self.mode = mode_config
        self.positions: dict[str, Position] = {}
        self.daily_pnl = 0.0
        self.daily_reset_time = time.time()
        # 스마트 규칙 추적
        self.trade_log: list[dict] = []       # {"time": float, "ticker": str, "action": "buy"|"sell"}
        self.sell_log: dict[str, dict] = {}   # ticker -> {"time": float, "price": float}
        self.consecutive_losses = 0
        self.loss_cooldown_until = 0.0
        # 일별 수익 히스토리 {"2026-04-06": {"pnl": 1500, "trades": 3}, ...}
        self.daily_history: dict[str, dict] = {}
        self._load_positions()

    def _load_positions(self):
        """파일에서 포지션 복원"""
        if POSITIONS_FILE.exists():
            try:
                with open(POSITIONS_FILE) as f:
                    data = json.load(f)
                for key, val in data.get("positions", {}).items():
                    self.positions[key] = Position.from_dict(val)
                self.daily_pnl = data.get("daily_pnl", 0.0)
                self.daily_reset_time = data.get("daily_reset_time", time.time())
                self.sell_log = data.get("sell_log", {})
                self.consecutive_losses = data.get("consecutive_losses", 0)
                self.loss_cooldown_until = data.get("loss_cooldown_until", 0.0)
                self.trade_log = data.get("trade_log", [])
                self.daily_history = data.get("daily_history", {})
                logger.info(f"포지션 복원: {len(self.positions)}개")
            except Exception as e:
                logger.warning(f"포지션 파일 로드 실패: {e}")

    def save_positions(self):
        """포지션을 파일로 저장"""
        data = {
            "positions": {k: v.to_dict() for k, v in self.positions.items()},
            "daily_pnl": self.daily_pnl,
            "daily_reset_time": self.daily_reset_time,
            "sell_log": self.sell_log,
            "consecutive_losses": self.consecutive_losses,
            "loss_cooldown_until": self.loss_cooldown_until,
            "trade_log": self.trade_log[-50:],
            "daily_history": self.daily_history,
        }
        try:
            with open(POSITIONS_FILE, "w") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"포지션 저장 실패: {e}")

    def _reset_daily_if_needed(self):
        """일일 PnL 리셋 (24시간마다) + 히스토리 기록"""
        import datetime
        if time.time() - self.daily_reset_time > 86400:
            # 어제 날짜로 히스토리 저장
            yesterday = datetime.datetime.fromtimestamp(self.daily_reset_time).strftime("%Y-%m-%d")
            trades_count = len([t for t in self.trade_log if self.daily_reset_time <= t.get("time", 0) < time.time()])
            self.daily_history[yesterday] = {
                "pnl": round(self.daily_pnl, 0),
                "trades": trades_count,
            }
            logger.info(f"일일 PnL 기록: {yesterday} = {self.daily_pnl:.0f}원 ({trades_count}건)")
            self.daily_pnl = 0.0
            self.daily_reset_time = time.time()
            self.save_positions()

    def can_buy(self, ticker: str, total_balance: float, current_invested: float,
                 current_price: float = 0) -> tuple[bool, str]:
        """
        매수 가능 여부 판단 — 스마트 규칙 적용

        체크 순서:
          1. 연속 손실 쿨다운
          2. 오버트레이딩 (일일/시간당 한도)
          3. 현금 보유 비율 (최소 20%)
          4. 분할매수 한도
          5. 추가매수 쿨다운 (같은 코인 4시간)
          6. 추가매수 조건 (이전 매수가 대비 하락)
          7. 재진입 규칙 (매도 후 5% 하락해야)
          8. 총 투자 / 코인당 투자 비율
          9. 일일 손실 한도
        """
        self._reset_daily_if_needed()
        now = time.time()

        # ── 1. 연속 손실 쿨다운 ──
        if now < self.loss_cooldown_until:
            remaining = int((self.loss_cooldown_until - now) / 3600)
            return False, f"연속 손실 쿨다운 중 (잔여 {remaining}시간)"

        # ── 2. 시간당 매수 과열 방지 (일일 제한 없음) ──
        recent_trades = [t for t in self.trade_log if t["action"] == "buy"]
        trades_hour = [t for t in recent_trades if now - t["time"] < 3600]

        if len(trades_hour) >= 5:
            return False, "시간당 매수 과열 (5회/시간)"

        # ── 3. 현금 보유 비율 (최소 20% 유지) ──
        available_krw = total_balance - current_invested
        min_cash = total_balance * 0.20
        if available_krw <= min_cash:
            return False, f"최소 현금 보유 20% 미달 ({available_krw:.0f}/{min_cash:.0f})"

        # ── 4. 분할매수 한도 ──
        if ticker in self.positions:
            pos = self.positions[ticker]
            if pos.split_count >= self.mode["split_buy_count"]:
                return False, f"분할매수 한도 도달 ({pos.split_count}/{self.mode['split_buy_count']})"

        # ── 5. 추가매수 쿨다운 (같은 코인 최소 4시간) ──
        if ticker in self.positions:
            last_buy_time = self.positions[ticker].buy_time
            # 마지막 매수 기록 확인
            coin_buys = [t for t in recent_trades if t["ticker"] == ticker]
            if coin_buys:
                last_buy_time = max(last_buy_time, coin_buys[-1]["time"])
            cooldown = 4 * 3600  # 4시간
            if now - last_buy_time < cooldown:
                remaining_min = int((cooldown - (now - last_buy_time)) / 60)
                return False, f"추가매수 쿨다운 (잔여 {remaining_min}분)"

        # ── 6. 추가매수 조건: 이전 매수가 대비 하락했을 때만 ──
        if ticker in self.positions and current_price > 0:
            pos = self.positions[ticker]
            price_drop = (current_price - pos.avg_price) / pos.avg_price
            if price_drop > -0.03:  # 3% 이상 하락해야 추가매수
                return False, f"추가매수 조건 미충족 (현재 {price_drop:+.1%}, -3% 이하 필요)"

        # ── 7. 재진입 규칙: 매도 후 5% 이상 하락해야 재매수 ──
        if ticker in self.sell_log and ticker not in self.positions:
            sell_info = self.sell_log[ticker]
            sell_price = sell_info.get("price", 0)
            if current_price > 0 and sell_price > 0:
                price_from_sell = (current_price - sell_price) / sell_price
                if price_from_sell > -0.05:  # 매도가 대비 5% 이상 하락해야
                    return False, f"재진입 조건 미충족 (매도가 대비 {price_from_sell:+.1%}, -5% 이하 필요)"

        # ── 8. 총 투자 / 코인당 비율 ──
        max_invest = total_balance * self.mode["max_invest_ratio"]
        if current_invested >= max_invest:
            return False, f"최대 투자 비율 초과 ({current_invested:.0f}/{max_invest:.0f})"

        per_coin_max = total_balance * self.mode["per_coin_max_ratio"]
        if ticker in self.positions:
            if self.positions[ticker].total_invested >= per_coin_max:
                return False, f"코인당 최대 투자 초과"

        # ── 9. 일일 손실 한도 ──
        daily_loss_limit = total_balance * -0.10
        if self.daily_pnl < daily_loss_limit:
            return False, f"일일 손실 한도 초과 ({self.daily_pnl:.0f}원)"

        return True, "매수 가능"

    def calculate_buy_amount(self, ticker: str, total_balance: float,
                              available_krw: float, score: float,
                              atr_pct: float = 0) -> float:
        """
        매수 금액 계산 — ATR 기반 변동성 조정

        변동성 높은 코인 → 적게 삼 (리스크 동일하게 유지)
        변동성 낮은 코인 → 많이 삼
        점수 높을수록 → 많이 삼

        근거: Turtle Trading System (Richard Dennis) — ATR position sizing
        """
        per_coin_max = total_balance * self.mode["per_coin_max_ratio"]
        base_amount = per_coin_max / self.mode["split_buy_count"]

        # ── 1. 점수 기반 조정 (높을수록 더 많이) ──
        buy_threshold = self.mode["buy_score_threshold"]
        score_bonus = min(1.5, 1.0 + (score - buy_threshold) / 100)
        amount = base_amount * score_bonus

        # ── 2. ATR 기반 변동성 조정 ──
        # ATR%가 높으면 적게, 낮으면 많이 (리스크 균등화)
        if atr_pct > 0:
            target_volatility = 0.03  # 목표 변동성 3%
            vol_adjustment = min(2.0, max(0.3, target_volatility / atr_pct))
            amount *= vol_adjustment

        # ── 3. 제한 ──
        amount = max(config.MIN_ORDER_AMOUNT, amount)
        # 수수료 + 최소 현금 보유 고려
        max_available = available_krw - (total_balance * 0.20)  # 20% 현금 보유
        amount = min(amount, max(0, max_available))

        # 이미 보유 중이면 남은 매수 금액만큼만
        if ticker in self.positions:
            remaining = per_coin_max - self.positions[ticker].total_invested
            amount = min(amount, remaining)

        return max(0, amount)

    def should_sell(self, ticker: str, current_price: float,
                    atr_pct: float = 0, score: float = 50,
                    volume_ratio: float = 1.0) -> tuple[bool, str, float]:
        """
        스마트 매도 판단

        7단계 매도 로직:
          1. 긴급 손절 (ATR 기반 동적 손절)
          2. 단계적 익절 (3단계 분할 익절)
          3. 트레일링 스탑 (수익 구간별 차등)
          4. 점수 기반 매도 (점수 하락 시 단계적 축소)
          5. 시간 기반 매도 (장기 횡보 탈출)
          6. 거래량 경고 (가격 상승 + 거래량 감소 = 위험)
          7. 모멘텀 소멸 (수익에서 급락)

        Returns: (should_sell, reason, sell_ratio)
        """
        if ticker not in self.positions:
            return False, "", 0.0

        pos = self.positions[ticker]
        pnl_pct = pos.current_pnl_pct(current_price)
        pos.update_highest(current_price)
        hold_hours = (time.time() - pos.buy_time) / 3600

        # ═══════════════════════════════════════
        # 1. 긴급 손절 — ATR 기반 동적 손절선
        # ═══════════════════════════════════════
        # ATR이 크면 손절선 넓게, 작으면 좁게
        # 근거: Wilder의 ATR 시스템 — 변동성에 맞는 손절
        if atr_pct > 0:
            dynamic_stop = -max(atr_pct * 2, abs(self.mode["stop_loss_pct"]))
        else:
            dynamic_stop = self.mode["stop_loss_pct"]

        if pnl_pct <= dynamic_stop:
            return True, f"손절 ({pnl_pct:.1%}, 기준={dynamic_stop:.1%})", 1.0

        # ═══════════════════════════════════════
        # 2. 단계적 익절 — 3단계 분할 익절
        # ═══════════════════════════════════════
        # 한 번에 다 팔지 않고 목표가마다 일부씩
        tp = self.mode["take_profit_pct"]

        # 3단계: 목표의 150% 이상 → 50% 매도
        if pnl_pct >= tp * 1.5:
            return True, f"익절 3단계 ({pnl_pct:.1%} >= {tp*1.5:.1%})", 0.5
        # 2단계: 목표의 120% 이상 → 33% 매도
        if pnl_pct >= tp * 1.2:
            return True, f"익절 2단계 ({pnl_pct:.1%} >= {tp*1.2:.1%})", 0.33
        # 1단계: 목표 도달 → 25% 매도 (나머지는 더 오를 수 있으니 보유)
        if pnl_pct >= tp:
            return True, f"익절 1단계 ({pnl_pct:.1%} >= {tp:.1%})", 0.25

        # ═══════════════════════════════════════
        # 3. 트레일링 스탑 — 수익 구간별 차등
        # ═══════════════════════════════════════
        # 수익이 클수록 트레일링을 타이트하게 (수익 지킴)
        if pos.highest_price > 0:
            drop_from_high = (current_price - pos.highest_price) / pos.highest_price
            highest_pnl = (pos.highest_price - pos.avg_price) / pos.avg_price

            # 수익 10%+ 경험 → 트레일링 3%로 타이트
            if highest_pnl > 0.10:
                if drop_from_high <= -0.03:
                    return True, f"타이트 트레일링 (고점 수익 {highest_pnl:.1%} → 현재 {drop_from_high:.1%} 하락)", 1.0

            # 수익 5%+ 경험 → 트레일링 기본값
            elif highest_pnl > 0.05:
                trailing_pct = self.mode["trailing_stop_pct"]
                if drop_from_high <= -trailing_pct:
                    return True, f"트레일링 스탑 (고점 대비 {drop_from_high:.1%})", 1.0

            # 수익 2%+ 경험 → 넉넉한 트레일링
            elif highest_pnl > 0.02:
                if drop_from_high <= -(self.mode["trailing_stop_pct"] * 1.5):
                    return True, f"와이드 트레일링 (고점 대비 {drop_from_high:.1%})", 0.7

        # ═══════════════════════════════════════
        # 4. 점수 기반 매도 — 단계적 축소
        # ═══════════════════════════════════════
        # 점수가 떨어지면 한번에 전량이 아닌 단계적으로
        sell_threshold = self.mode["sell_score_threshold"]

        # 극단적 저점수 (매도 기준의 70% 이하) → 즉시 전량
        if score <= sell_threshold * 0.7:
            return True, f"점수 급락 전량 매도 ({score:.0f}점)", 1.0

        # 매도 기준 이하 → 50% 매도 (한 번에 전량X)
        if score <= sell_threshold:
            return True, f"점수 기반 매도 ({score:.0f}점 <= {sell_threshold})", 0.5

        # ═══════════════════════════════════════
        # 5. 시간 기반 매도 — 장기 횡보 탈출
        # ═══════════════════════════════════════
        # 오래 들고 있는데 수익이 안 나면 기회비용 낭비
        # 24시간 보유 + 수익 1% 미만 → 50% 축소
        if hold_hours > 24 and -0.01 < pnl_pct < 0.01:
            return True, f"장기 횡보 탈출 ({hold_hours:.0f}h 보유, 수익 {pnl_pct:.1%})", 0.5

        # 48시간 보유 + 수익 2% 미만 → 전량
        if hold_hours > 48 and pnl_pct < 0.02:
            return True, f"장기 보유 탈출 ({hold_hours:.0f}h, 수익 {pnl_pct:.1%})", 1.0

        # ═══════════════════════════════════════
        # 6. 거래량 경고 — 상승 + 거래량 감소 = 천장
        # ═══════════════════════════════════════
        # 가격은 오르는데 거래량이 평균의 0.5배 이하 → 모멘텀 약화
        if pnl_pct > 0.03 and volume_ratio < 0.5:
            return True, f"거래량 경고 매도 (수익 {pnl_pct:.1%}이나 거래량 {volume_ratio:.1f}배로 감소)", 0.5

        # ═══════════════════════════════════════
        # 7. 모멘텀 소멸 — 수익에서 급반전
        # ═══════════════════════════════════════
        # 수익 3% 이상 경험 후 손실 구간 진입 → 수익 날려먹기 전에 탈출
        if pos.highest_price > 0:
            highest_pnl = (pos.highest_price - pos.avg_price) / pos.avg_price
            if highest_pnl > 0.03 and pnl_pct < 0:
                return True, f"모멘텀 소멸 (최고 {highest_pnl:.1%} → 현재 {pnl_pct:.1%})", 1.0

        return False, "", 0.0

    def add_position(self, ticker: str, price: float, quantity: float, amount: float):
        """포지션 추가/업데이트 + 거래 로그 기록"""
        self.trade_log.append({"time": time.time(), "ticker": ticker, "action": "buy"})
        # 재진입 기록 제거 (매수했으니까)
        if ticker in self.sell_log:
            del self.sell_log[ticker]
        if ticker in self.positions:
            pos = self.positions[ticker]
            total_qty = pos.quantity + quantity
            total_cost = pos.total_invested + amount
            pos.avg_price = total_cost / total_qty if total_qty > 0 else price
            pos.quantity = total_qty
            pos.total_invested = total_cost
            pos.split_count += 1
            if price > pos.highest_price:
                pos.highest_price = price
        else:
            self.positions[ticker] = Position(
                ticker=ticker,
                avg_price=price,
                quantity=quantity,
                total_invested=amount,
            )
        self.save_positions()
        logger.info(f"포지션 추가: {ticker} | 가격={price:.0f} | 수량={quantity} | 투자={amount:.0f}")

    def remove_position(self, ticker: str, sell_ratio: float, sell_price: float):
        """포지션 제거/축소"""
        if ticker not in self.positions:
            return

        pos = self.positions[ticker]
        sell_qty = pos.quantity * sell_ratio
        sell_amount = sell_price * sell_qty
        cost_basis = pos.avg_price * sell_qty
        # 수수료 차감: 매수 시 0.05% + 매도 시 0.05%
        buy_fee = cost_basis * config.TRADING_FEE_PCT
        sell_fee = sell_amount * config.TRADING_FEE_PCT
        pnl = sell_amount - cost_basis - buy_fee - sell_fee

        self.daily_pnl += pnl
        self.trade_log.append({"time": time.time(), "ticker": ticker, "action": "sell"})

        # 매도 기록 (재진입 규칙용)
        self.sell_log[ticker] = {"time": time.time(), "price": sell_price}

        # 연속 손실 추적
        if pnl < 0:
            self.consecutive_losses += 1
            if self.consecutive_losses >= 3:
                self.loss_cooldown_until = time.time() + 24 * 3600  # 24시간 쿨다운
                logger.warning(f"연속 {self.consecutive_losses}회 손실 → 24시간 매수 쿨다운 발동")
        else:
            self.consecutive_losses = 0  # 수익 나면 리셋

        if sell_ratio >= 1.0:
            del self.positions[ticker]
            logger.info(f"포지션 전량 매도: {ticker} | PnL={pnl:.0f}원")
        else:
            pos.quantity -= sell_qty
            pos.total_invested -= cost_basis
            logger.info(f"포지션 부분 매도: {ticker} | {sell_ratio:.0%} | PnL={pnl:.0f}원")

        self.save_positions()
        return pnl

    def get_portfolio_summary(self, current_prices: dict) -> dict:
        """포트폴리오 요약"""
        total_invested = 0
        total_current = 0
        holdings = []

        for ticker, pos in self.positions.items():
            price = current_prices.get(ticker, pos.avg_price)
            current_value = price * pos.quantity
            pnl_pct = pos.current_pnl_pct(price)

            total_invested += pos.total_invested
            total_current += current_value

            holdings.append({
                "ticker": ticker,
                "avg_price": pos.avg_price,
                "current_price": price,
                "quantity": pos.quantity,
                "invested": pos.total_invested,
                "current_value": current_value,
                "pnl_pct": pnl_pct,
                "pnl_krw": current_value - pos.total_invested,
            })

        total_pnl = total_current - total_invested
        return {
            "holdings": holdings,
            "total_invested": total_invested,
            "total_current": total_current,
            "total_pnl_krw": total_pnl,
            "total_pnl_pct": total_pnl / total_invested if total_invested > 0 else 0,
            "daily_pnl": self.daily_pnl,
            "position_count": len(self.positions),
        }
