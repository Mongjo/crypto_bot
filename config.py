"""
트레이딩 봇 설정 및 모드 정의

3가지 모드:
  AGGRESSIVE  — 하이리스크 하이리턴
  MODERATE    — 중간
  CONSERVATIVE — 로우리스크 로우리턴
"""

import os
from dotenv import load_dotenv

load_dotenv()

# ── Upbit API ──
UPBIT_ACCESS_KEY = os.getenv("UPBIT_ACCESS_KEY", "")
UPBIT_SECRET_KEY = os.getenv("UPBIT_SECRET_KEY", "")

# ── 텔레그램 (선택) ──
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# ── 공통 설정 ──
BASE_CURRENCY = "KRW"
MIN_ORDER_AMOUNT = 5000          # 업비트 최소 주문 금액 (원)
MAX_COINS_TO_MONITOR = 30        # 모니터링할 최대 코인 수
ANALYSIS_INTERVAL_SEC = 60       # 분석 주기 (초)
TRADING_FEE_PCT = 0.0005         # 업비트 수수료 0.05% (매수/매도 각각)
ROUND_TRIP_FEE_PCT = 0.001       # 왕복 수수료 0.1%

# ── 기술 지표 파라미터 ──
RSI_PERIOD = 14
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
BB_PERIOD = 20
BB_STD = 2
STOCH_PERIOD = 14
EMA_SHORT = 9
EMA_LONG = 21
SMA_50 = 50
SMA_200 = 200
VOLUME_AVG_PERIOD = 20
ADX_PERIOD = 14

# ── 모드별 설정 ──
MODES = {
    "AGGRESSIVE": {
        "name": "공격형 (하이리스크 하이리턴)",
        "description": "높은 수익을 추구하며 변동성 큰 코인도 포함",
        # 매매 임계값
        "buy_score_threshold": 70,       # 이 점수 이상이면 매수
        "sell_score_threshold": 35,      # 이 점수 이하이면 매도
        # 리스크 관리
        "max_invest_ratio": 0.80,        # 총 잔고 대비 최대 투자 비율
        "per_coin_max_ratio": 0.50,      # 코인당 최대 투자 비율
        "stop_loss_pct": -0.07,          # 손절선 -7%
        "take_profit_pct": 0.15,         # 익절선 +15%
        "trailing_stop_pct": 0.05,       # 트레일링 스탑 5%
        # 분할 매수/매도
        "split_buy_count": 2,            # 2회 분할 매수
        "split_sell_count": 2,           # 2회 분할 매도
        # 대상 코인 필터
        "min_daily_volume_krw": 500_000_000,     # 일 거래대금 5억 이상
        "max_coins": 50,                          # 최대 50개 분석
        "include_volatile": True,                 # 변동성 큰 코인 포함
        # 분석 주기
        "check_interval_sec": 30,
        "confirm_wait_sec": 300,         # 5분 확인 대기
        # 캔들 기준
        "primary_candle": "minute60",    # 1시간봉 기준
        "secondary_candle": "minute15",  # 15분봉 보조
    },
    "MODERATE": {
        "name": "균형형 (중간)",
        "description": "수익과 안정성의 균형",
        "buy_score_threshold": 78,
        "sell_score_threshold": 38,
        "max_invest_ratio": 0.60,
        "per_coin_max_ratio": 0.35,
        "stop_loss_pct": -0.05,
        "take_profit_pct": 0.10,
        "trailing_stop_pct": 0.04,
        "split_buy_count": 3,
        "split_sell_count": 3,
        "min_daily_volume_krw": 2_000_000_000,   # 일 거래대금 20억 이상
        "max_coins": 30,                          # 최대 30개 분석
        "include_volatile": False,
        "check_interval_sec": 60,
        "confirm_wait_sec": 600,         # 10분 확인 대기
        "primary_candle": "minute60",
        "secondary_candle": "minute30",
    },
    "CONSERVATIVE": {
        "name": "안정형 (로우리스크 로우리턴)",
        "description": "안정적인 수익을 추구, 검증된 코인만 거래",
        "buy_score_threshold": 85,
        "sell_score_threshold": 42,
        "max_invest_ratio": 0.40,
        "per_coin_max_ratio": 0.25,
        "stop_loss_pct": -0.03,
        "take_profit_pct": 0.07,
        "trailing_stop_pct": 0.03,
        "split_buy_count": 4,
        "split_sell_count": 3,
        "min_daily_volume_krw": 10_000_000_000,  # 일 거래대금 100억 이상
        "max_coins": 15,                          # 최대 15개 (대형 코인만)
        "include_volatile": False,
        "check_interval_sec": 120,
        "confirm_wait_sec": 900,         # 15분 확인 대기
        "primary_candle": "day",
        "secondary_candle": "minute60",
    },
    "CHART_ONLY": {
        "name": "차트 전용 (순수 기술적 분석)",
        "description": "오직 차트 데이터만으로 판단. 1시간봉 + 15분봉 + 5분봉 멀티 타임프레임",
        "buy_score_threshold": 72,       # 차트 점수 72점 이상 매수
        "sell_score_threshold": 35,      # 35점 이하 매도
        "max_invest_ratio": 0.70,
        "per_coin_max_ratio": 0.40,
        "stop_loss_pct": -0.05,
        "take_profit_pct": 0.12,
        "trailing_stop_pct": 0.04,
        "split_buy_count": 3,
        "split_sell_count": 2,
        "min_daily_volume_krw": 2_000_000_000,
        "max_coins": 30,
        "include_volatile": True,
        "check_interval_sec": 20,        # 20초마다 분석 (단타 대응)
        "confirm_wait_sec": 300,         # 5분 확인 대기
        "primary_candle": "minute15",    # 15분봉 기준
        "secondary_candle": "minute5",
        "use_chart_analyzer": True,      # 차트 전용 엔진 사용 플래그
    },
}

# ── 안정적 코인 목록 (CONSERVATIVE 모드 우선 대상) ──
STABLE_COINS = [
    "KRW-BTC", "KRW-ETH", "KRW-XRP", "KRW-SOL", "KRW-ADA",
    "KRW-DOGE", "KRW-AVAX", "KRW-DOT", "KRW-MATIC", "KRW-LINK",
]

# ── 뉴스 키워드 (점수 가중치) ──
BULLISH_KEYWORDS = {
    "상장": 20, "신규 마켓": 20, "에어드롭": 15, "메인넷": 15,
    "파트너십": 12, "협업": 10, "업그레이드": 10, "호재": 8,
    "반감기": 10, "ETF": 12, "승인": 10, "채택": 10,
}
BEARISH_KEYWORDS = {
    "상장폐지": -25, "거래지원 종료": -25, "해킹": -20, "소송": -15,
    "규제": -10, "금지": -15, "유의종목": -20, "투자유의": -15,
    "하락": -5, "매도": -5,
}
