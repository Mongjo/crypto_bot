"""
알림 모듈 — 텔레그램 (선택사항, 무료)
설정하지 않으면 콘솔 로그만 출력
"""

import logging
import requests
import config

logger = logging.getLogger(__name__)


class Notifier:
    """텔레그램 알림 (선택)"""

    def __init__(self):
        self.enabled = bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)
        if self.enabled:
            logger.info("텔레그램 알림 활성화")
        else:
            logger.info("텔레그램 미설정 — 콘솔 로그만 출력")

    def send(self, message: str):
        """메시지 전송"""
        if not self.enabled:
            return

        try:
            url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
            data = {
                "chat_id": config.TELEGRAM_CHAT_ID,
                "text": message,
                "parse_mode": "Markdown",
            }
            resp = requests.post(url, data=data, timeout=10)
            if resp.status_code != 200:
                logger.warning(f"텔레그램 전송 실패: {resp.text}")
        except Exception as e:
            logger.warning(f"텔레그램 오류: {e}")

    def notify_buy(self, ticker: str, amount: float, price: float, score: float,
                   reasons: list, balance: dict = None):
        """매수 알림"""
        msg = (
            f"🟢 *매수 체결*\n"
            f"코인: `{ticker}`\n"
            f"금액: {amount:,.0f}원\n"
            f"가격: {price:,.0f}원\n"
            f"점수: {score:.1f}/100\n"
            f"근거: {', '.join(reasons[:3])}"
        )
        if balance:
            msg += (
                f"\n\n💰 *잔고*\n"
                f"KRW: {balance['krw']:,.0f}원\n"
                f"총 자산: {balance['total']:,.0f}원"
            )
        self.send(msg)

    def notify_sell(self, ticker: str, pnl: float, pnl_pct: float, reason: str,
                    balance: dict = None):
        """매도 알림"""
        emoji = "🔴" if pnl < 0 else "🟡"
        msg = (
            f"{emoji} *매도 체결*\n"
            f"코인: `{ticker}`\n"
            f"수익: {pnl:,.0f}원 ({pnl_pct:.1%})\n"
            f"사유: {reason}"
        )
        if balance:
            msg += (
                f"\n\n💰 *잔고*\n"
                f"KRW: {balance['krw']:,.0f}원\n"
                f"총 자산: {balance['total']:,.0f}원"
            )
        self.send(msg)

    def notify_daily_summary(self, summary: dict, balance: dict = None):
        """일일 요약"""
        msg = (
            f"📊 *일일 리포트*\n"
            f"보유: {summary['position_count']}종\n"
            f"투자: {summary['total_invested']:,.0f}원\n"
            f"평가: {summary['total_current']:,.0f}원\n"
            f"수익: {summary['total_pnl_krw']:,.0f}원 ({summary['total_pnl_pct']:.1%})\n"
            f"일일PnL: {summary['daily_pnl']:,.0f}원"
        )
        if balance:
            msg += f"\n\n💰 KRW 잔고: {balance['krw']:,.0f}원\n총 자산: {balance['total']:,.0f}원"
        self.send(msg)
