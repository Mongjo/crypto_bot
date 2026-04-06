#!/usr/bin/env python3
"""
업비트 자동매매 봇

사용법:
  python main.py                        # 기본 (MODERATE 모드)
  python main.py --mode AGGRESSIVE      # 공격형
  python main.py --mode CONSERVATIVE    # 안정형
  python main.py --mode MODERATE        # 균형형
  python main.py --dry-run              # 모의 매매 (실제 주문 X)
  python main.py --status               # 현재 상태 확인
  python main.py --scan                 # 1회 스캔만 실행
"""

import sys
import argparse
import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

import config
from trader import Trader


def setup_logging():
    """로깅 설정"""
    log_dir = Path(__file__).parent / "logs"
    log_dir.mkdir(exist_ok=True)

    formatter = logging.Formatter(
        "[%(asctime)s] %(levelname)-7s %(name)-12s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    # 콘솔 핸들러
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    console.setFormatter(formatter)

    # 파일 핸들러 (날짜별 자동 분리, 30일 보관)
    file_handler = TimedRotatingFileHandler(
        log_dir / "trading.log", when="midnight", backupCount=30,
        encoding="utf-8"
    )
    file_handler.suffix = "%Y-%m-%d"
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(console)
    root.addHandler(file_handler)


def show_status(mode: str):
    """현재 상태 출력"""
    trader = Trader(mode_name=mode, dry_run=True)
    balance = trader.get_balance()

    print(f"\n{'='*50}")
    print(f"  모드: {trader.mode_config['name']}")
    print(f"  KRW 잔고: {balance['krw']:,.0f}원")
    print(f"  총 자산: {balance['total']:,.0f}원")
    print(f"  투자 중: {balance['invested']:,.0f}원")
    print(f"{'='*50}")

    if trader.risk.positions:
        prices = trader.market.get_current_price(list(trader.risk.positions.keys()))
        summary = trader.risk.get_portfolio_summary(prices)
        print(f"\n  보유 코인: {summary['position_count']}종")
        print(f"  총 수익: {summary['total_pnl_krw']:,.0f}원 ({summary['total_pnl_pct']:.1%})")
        print()
        for h in summary["holdings"]:
            emoji = "+" if h["pnl_pct"] >= 0 else ""
            print(
                f"  {h['ticker']:12s} | "
                f"평균={h['avg_price']:>12,.0f} | "
                f"현재={h['current_price']:>12,.0f} | "
                f"수익={emoji}{h['pnl_pct']:.1%} ({h['pnl_krw']:+,.0f}원)"
            )
    else:
        print("\n  보유 코인 없음")
    print()


def scan_once(mode: str, dry_run: bool = True):
    """1회 스캔 실행"""
    trader = Trader(mode_name=mode, dry_run=dry_run)
    use_chart = trader.mode_config.get("use_chart_analyzer", False)
    print(f"\n스캔 시작 (모드: {trader.mode_config['name']})\n")

    tickers = trader.market.get_top_volume_tickers(trader.mode_config)
    print(f"분석 대상: {len(tickers)}개 코인\n")

    results = []
    for ticker in tickers:
        if use_chart:
            score = trader.chart_scorer.calculate_score(ticker, trader.mode_config)
        else:
            score = trader.scorer.calculate_total_score(ticker, trader.mode_config)
        results.append(score)

    results.sort(key=lambda x: x["total_score"], reverse=True)

    signal_mark = {"BUY": "▲ BUY ", "SELL": "▼ SELL", "HOLD": "- HOLD"}

    if use_chart:
        print(f"{'코인':>12} | {'총점':>5} | {'추세':>4} | {'지표':>4} | {'캔들':>4} | {'지지저항':>4} | {'거래량':>4} | 시그널 | 주요 근거")
        print("-" * 120)
        for r in results:
            reasons = ", ".join(r["reasons"][:2]) if r["reasons"] else "-"
            trends = r.get("trends", {})
            trend_str = f"[{trends.get('long','?')}/{trends.get('mid','?')}/{trends.get('short','?')}]"
            print(
                f"{r['ticker']:>12} | "
                f"{r['total_score']:>5.1f} | "
                f"{r['mtf']:>4.1f} | "
                f"{r['indicators']:>4.1f} | "
                f"{r['candles']:>4.1f} | "
                f"{r['sr_fib']:>8.1f} | "
                f"{r['vol_price']:>6.1f} | "
                f"{signal_mark.get(r['signal'], r['signal'])} | "
                f"{trend_str} {reasons}"
            )
    else:
        print(f"{'코인':>12} | {'총점':>5} | {'기술':>4} | {'거래량':>4} | {'뉴스':>4} | {'추세':>4} | 시그널 | 주요 근거")
        print("-" * 100)
        for r in results:
            reasons = ", ".join(r["reasons"][:2]) if r["reasons"] else "-"
            print(
                f"{r['ticker']:>12} | "
                f"{r['total_score']:>5.1f} | "
                f"{r['technical']:>4.1f} | "
                f"{r['volume']:>6.1f} | "
                f"{r['news']:>4.1f} | "
                f"{r['trend']:>4.1f} | "
                f"{signal_mark.get(r['signal'], r['signal'])} | "
                f"{reasons}"
            )
    print()


def main():
    parser = argparse.ArgumentParser(description="업비트 자동매매 봇")
    parser.add_argument(
        "--mode", choices=["AGGRESSIVE", "MODERATE", "CONSERVATIVE", "CHART_ONLY"],
        default="MODERATE", help="트레이딩 모드 (기본: MODERATE)"
    )
    parser.add_argument("--dry-run", action="store_true", help="모의 매매 (실제 주문 없음)")
    parser.add_argument("--status", action="store_true", help="현재 상태 확인")
    parser.add_argument("--scan", action="store_true", help="1회 스캔만 실행")
    args = parser.parse_args()

    setup_logging()
    logger = logging.getLogger(__name__)

    if args.status:
        show_status(args.mode)
        return

    if args.scan:
        scan_once(args.mode, dry_run=True)
        return

    # 메인 트레이딩 루프
    print(f"""
╔══════════════════════════════════════════╗
║       업비트 자동매매 봇 v1.0           ║
╠══════════════════════════════════════════╣
║  모드: {config.MODES[args.mode]['name']:>30s}   ║
║  드라이런: {'예' if args.dry_run else '아니오':>28s}   ║
║  분석주기: {config.MODES[args.mode]['check_interval_sec']:>26d}초   ║
║                                          ║
║  Ctrl+C 로 종료                          ║
╚══════════════════════════════════════════╝
""")

    trader = Trader(mode_name=args.mode, dry_run=args.dry_run)
    try:
        trader.run()
    except KeyboardInterrupt:
        trader.stop()
        logger.info("프로그램 종료")


if __name__ == "__main__":
    main()
