"""
순수 차트 분석 엔진 — CHART_ONLY 모드 전용

모든 판단은 오직 차트(가격, 거래량) 데이터만 사용.
뉴스/공시/외부 정보 일체 배제.

분석 레퍼런스:
  - Thomas Bulkowski의 차트 패턴 연구 (승률 데이터)
  - Elder의 3-Screen 멀티 타임프레임 분석
  - 피보나치 되돌림/확장 (0.382, 0.5, 0.618)
  - 캔들스틱 패턴 신뢰도 연구 (Tier1: 63-66%, Tier2: 50-60%)
  - 거래량-가격 분석 (OBV 다이버전스, 거래량 확인)

스코어 구성 (100점 만점):
  - 멀티 타임프레임 추세 정렬 (20점)
  - 기술 지표 조합       (25점)
  - 캔들스틱 패턴         (15점)
  - 지지/저항 + 피보나치   (20점)
  - 거래량-가격 관계      (20점)
"""

import logging
import numpy as np
import pandas as pd
import ta

import config
from collector import MarketDataCollector

logger = logging.getLogger(__name__)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  캔들스틱 패턴 감지
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def detect_candle_patterns(df: pd.DataFrame) -> list[dict]:
    """
    캔들스틱 패턴 감지 (최근 3개 봉 기준)

    Tier 1 (신뢰도 63-66%): Engulfing, Morning/Evening Star, Three Soldiers/Crows
    Tier 2 (신뢰도 55-60%): Hammer, Shooting Star, Piercing Line, Dark Cloud

    Returns: [{"name": str, "type": "bullish"|"bearish", "tier": 1|2, "reliability": float}]
    """
    if len(df) < 5:
        return []

    patterns = []
    o = df["open"].values
    c = df["close"].values
    h = df["high"].values
    l = df["low"].values

    # 최근 봉들
    i = len(df) - 1

    body = lambda idx: abs(c[idx] - o[idx])
    is_bull = lambda idx: c[idx] > o[idx]
    is_bear = lambda idx: c[idx] < o[idx]
    upper_wick = lambda idx: h[idx] - max(o[idx], c[idx])
    lower_wick = lambda idx: min(o[idx], c[idx]) - l[idx]

    # ── Tier 1 패턴 ──

    # Bullish Engulfing (63%)
    if i >= 1 and is_bear(i - 1) and is_bull(i):
        if o[i] <= c[i - 1] and c[i] >= o[i - 1] and body(i) > body(i - 1):
            patterns.append({"name": "Bullish Engulfing", "type": "bullish", "tier": 1, "reliability": 0.63})

    # Bearish Engulfing (63%)
    if i >= 1 and is_bull(i - 1) and is_bear(i):
        if o[i] >= c[i - 1] and c[i] <= o[i - 1] and body(i) > body(i - 1):
            patterns.append({"name": "Bearish Engulfing", "type": "bearish", "tier": 1, "reliability": 0.63})

    # Morning Star (65%) - 3캔들
    if i >= 2 and is_bear(i - 2) and body(i - 2) > 0:
        small_body = body(i - 1) < body(i - 2) * 0.3
        if small_body and is_bull(i) and c[i] > (o[i - 2] + c[i - 2]) / 2:
            patterns.append({"name": "Morning Star", "type": "bullish", "tier": 1, "reliability": 0.65})

    # Evening Star (65%) - 3캔들
    if i >= 2 and is_bull(i - 2) and body(i - 2) > 0:
        small_body = body(i - 1) < body(i - 2) * 0.3
        if small_body and is_bear(i) and c[i] < (o[i - 2] + c[i - 2]) / 2:
            patterns.append({"name": "Evening Star", "type": "bearish", "tier": 1, "reliability": 0.65})

    # Three White Soldiers (66%)
    if i >= 2:
        if (is_bull(i) and is_bull(i - 1) and is_bull(i - 2) and
                c[i] > c[i - 1] > c[i - 2] and
                o[i] > o[i - 1] > o[i - 2]):
            patterns.append({"name": "Three White Soldiers", "type": "bullish", "tier": 1, "reliability": 0.66})

    # Three Black Crows (65%)
    if i >= 2:
        if (is_bear(i) and is_bear(i - 1) and is_bear(i - 2) and
                c[i] < c[i - 1] < c[i - 2] and
                o[i] < o[i - 1] < o[i - 2]):
            patterns.append({"name": "Three Black Crows", "type": "bearish", "tier": 1, "reliability": 0.65})

    # ── Tier 2 패턴 ──

    # Hammer (55-60%) - 하락 후 긴 아래꼬리
    if body(i) > 0:
        lw = lower_wick(i)
        uw = upper_wick(i)
        bd = body(i)
        if lw >= bd * 2 and uw < bd * 0.5:
            patterns.append({"name": "Hammer", "type": "bullish", "tier": 2, "reliability": 0.58})

    # Shooting Star (55-59%) - 상승 후 긴 윗꼬리
    if body(i) > 0:
        lw = lower_wick(i)
        uw = upper_wick(i)
        bd = body(i)
        if uw >= bd * 2 and lw < bd * 0.5:
            patterns.append({"name": "Shooting Star", "type": "bearish", "tier": 2, "reliability": 0.57})

    # Piercing Line (55%)
    if i >= 1 and is_bear(i - 1) and is_bull(i):
        mid_prev = (o[i - 1] + c[i - 1]) / 2
        if o[i] < c[i - 1] and c[i] > mid_prev and c[i] < o[i - 1]:
            patterns.append({"name": "Piercing Line", "type": "bullish", "tier": 2, "reliability": 0.55})

    # Dark Cloud Cover (55%)
    if i >= 1 and is_bull(i - 1) and is_bear(i):
        mid_prev = (o[i - 1] + c[i - 1]) / 2
        if o[i] > c[i - 1] and c[i] < mid_prev and c[i] > o[i - 1]:
            patterns.append({"name": "Dark Cloud Cover", "type": "bearish", "tier": 2, "reliability": 0.55})

    # Doji (의미 있는 경우만 — 키 레벨에서)
    if body(i) > 0 and body(i) < (h[i] - l[i]) * 0.1:
        patterns.append({"name": "Doji", "type": "neutral", "tier": 2, "reliability": 0.51})

    return patterns


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  지지/저항 감지
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def find_swing_points(df: pd.DataFrame, window: int = 5) -> tuple[list[float], list[float]]:
    """스윙 고점/저점 감지"""
    highs = []
    lows = []
    h = df["high"].values
    l = df["low"].values

    for i in range(window, len(df) - window):
        if h[i] == max(h[i - window:i + window + 1]):
            highs.append(h[i])
        if l[i] == min(l[i - window:i + window + 1]):
            lows.append(l[i])

    return highs, lows


def find_support_resistance(df: pd.DataFrame, current_price: float) -> dict:
    """
    지지/저항 레벨 계산 (피봇 포인트 + 스윙 포인트)

    Returns: {"supports": [float], "resistances": [float],
              "nearest_support": float, "nearest_resistance": float,
              "distance_to_support_pct": float, "distance_to_resistance_pct": float}
    """
    # 피봇 포인트 (일봉 기준)
    h_val = df["high"].iloc[-1]
    l_val = df["low"].iloc[-1]
    c_val = df["close"].iloc[-1]

    pp = (h_val + l_val + c_val) / 3
    r1 = 2 * pp - l_val
    s1 = 2 * pp - h_val
    r2 = pp + (h_val - l_val)
    s2 = pp - (h_val - l_val)

    # 스윙 포인트
    swing_highs, swing_lows = find_swing_points(df, window=5)

    # 클러스터링: 1% 범위 내 레벨 그룹화
    all_supports = sorted(set([s1, s2] + [s for s in swing_lows if s < current_price]))
    all_resistances = sorted(set([r1, r2] + [r for r in swing_highs if r > current_price]))

    # 가장 가까운 지지/저항
    nearest_sup = max(all_supports) if all_supports else current_price * 0.95
    nearest_res = min(all_resistances) if all_resistances else current_price * 1.05

    dist_sup = (current_price - nearest_sup) / current_price if nearest_sup else 0.05
    dist_res = (nearest_res - current_price) / current_price if nearest_res else 0.05

    return {
        "supports": all_supports[-3:],
        "resistances": all_resistances[:3],
        "nearest_support": nearest_sup,
        "nearest_resistance": nearest_res,
        "distance_to_support_pct": dist_sup,
        "distance_to_resistance_pct": dist_res,
        "pivot": pp,
    }


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  피보나치 되돌림
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def calculate_fibonacci(df: pd.DataFrame, lookback: int = 60) -> dict:
    """
    피보나치 되돌림 레벨 계산

    최근 lookback 봉에서 스윙 고/저를 찾아 피보나치 레벨 산출.
    가격이 0.618 근처(±1.5%)에 있으면 강한 매수 신호.
    """
    subset = df.tail(lookback)
    swing_high = subset["high"].max()
    swing_low = subset["low"].min()
    current = df["close"].iloc[-1]

    diff = swing_high - swing_low
    if diff == 0:
        return {"levels": {}, "nearest_level": None, "distance_pct": 1.0}

    levels = {
        0.236: swing_high - diff * 0.236,
        0.382: swing_high - diff * 0.382,
        0.500: swing_high - diff * 0.500,
        0.618: swing_high - diff * 0.618,
        0.786: swing_high - diff * 0.786,
    }

    # 가장 가까운 피보나치 레벨
    nearest = None
    min_dist = float("inf")
    for ratio, price in levels.items():
        dist = abs(current - price) / current
        if dist < min_dist:
            min_dist = dist
            nearest = ratio

    return {
        "levels": levels,
        "nearest_level": nearest,
        "distance_pct": min_dist,
        "swing_high": swing_high,
        "swing_low": swing_low,
        "retracement_pct": (swing_high - current) / diff if diff > 0 else 0,
    }


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  다이버전스 감지
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def detect_divergence(price_series: pd.Series, indicator_series: pd.Series,
                      window: int = 5, lookback: int = 30) -> str:
    """
    가격-지표 다이버전스 감지

    Returns: "bullish_divergence" | "bearish_divergence" | "none"
    """
    if len(price_series) < lookback or len(indicator_series) < lookback:
        return "none"

    prices = price_series.values[-lookback:]
    indicators = indicator_series.values[-lookback:]

    # 최근 두 저점 비교 (Bullish Divergence)
    price_lows = []
    ind_lows = []
    for i in range(window, len(prices) - window):
        if prices[i] == min(prices[i - window:i + window + 1]):
            price_lows.append((i, prices[i]))
            ind_lows.append((i, indicators[i]))

    if len(price_lows) >= 2:
        # 가격은 더 낮은 저점, 지표는 더 높은 저점 = Bullish Divergence
        if price_lows[-1][1] < price_lows[-2][1] and ind_lows[-1][1] > ind_lows[-2][1]:
            return "bullish_divergence"

    # 최근 두 고점 비교 (Bearish Divergence)
    price_highs = []
    ind_highs = []
    for i in range(window, len(prices) - window):
        if prices[i] == max(prices[i - window:i + window + 1]):
            price_highs.append((i, prices[i]))
            ind_highs.append((i, indicators[i]))

    if len(price_highs) >= 2:
        # 가격은 더 높은 고점, 지표는 더 낮은 고점 = Bearish Divergence
        if price_highs[-1][1] > price_highs[-2][1] and ind_highs[-1][1] < ind_highs[-2][1]:
            return "bearish_divergence"

    return "none"


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  멀티 타임프레임 추세 분석
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def analyze_trend(df: pd.DataFrame) -> dict:
    """
    단일 타임프레임 추세 분석

    Returns: {"direction": "up"|"down"|"sideways",
              "strength": float (0~1),
              "ema_aligned": bool}
    """
    close = df["close"]

    if len(close) < 50:
        # 데이터 부족 시 단순 판단
        if len(close) >= 10:
            change = (close.iloc[-1] - close.iloc[-10]) / close.iloc[-10]
            if change > 0.02:
                return {"direction": "up", "strength": min(abs(change) * 5, 1.0), "ema_aligned": False}
            elif change < -0.02:
                return {"direction": "down", "strength": min(abs(change) * 5, 1.0), "ema_aligned": False}
        return {"direction": "sideways", "strength": 0.0, "ema_aligned": False}

    ema_9 = ta.trend.EMAIndicator(close, window=9).ema_indicator()
    ema_21 = ta.trend.EMAIndicator(close, window=21).ema_indicator()
    ema_50 = ta.trend.EMAIndicator(close, window=50).ema_indicator()

    current = close.iloc[-1]
    e9 = ema_9.iloc[-1]
    e21 = ema_21.iloc[-1]
    e50 = ema_50.iloc[-1]

    # EMA 정배열: 가격 > EMA9 > EMA21 > EMA50
    ema_aligned_up = current > e9 > e21 > e50
    ema_aligned_down = current < e9 < e21 < e50

    # ADX
    adx_val = 0
    if len(df) >= 20:
        adx = ta.trend.ADXIndicator(df["high"], df["low"], close, window=14)
        adx_val = adx.adx().iloc[-1]
        adx_pos = adx.adx_pos().iloc[-1]
        adx_neg = adx.adx_neg().iloc[-1]

    if ema_aligned_up and adx_val > 20:
        return {"direction": "up", "strength": min(adx_val / 50, 1.0), "ema_aligned": True}
    elif ema_aligned_down and adx_val > 20:
        return {"direction": "down", "strength": min(adx_val / 50, 1.0), "ema_aligned": True}
    elif e9 > e21:
        return {"direction": "up", "strength": 0.4, "ema_aligned": False}
    elif e9 < e21:
        return {"direction": "down", "strength": 0.4, "ema_aligned": False}
    else:
        return {"direction": "sideways", "strength": 0.2, "ema_aligned": False}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  차트 전용 스코어러
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class ChartScorer:
    """
    순수 차트 기반 스코어링 시스템

    Elder의 3-Screen 방식:
      Screen 1 (1시간봉/200개): 추세 방향
      Screen 2 (15분봉/200개):  진입 구간 탐색
      Screen 3 (5분봉/100개):   정밀 진입 타이밍

    스코어 구성 (100점 만점):
      1) 멀티 타임프레임 추세 정렬  (20점)
      2) 기술 지표 조합             (25점)
      3) 캔들스틱 패턴              (15점)
      4) 지지/저항 + 피보나치        (20점)
      5) 거래량-가격 관계           (20점)
    """

    def __init__(self, market: MarketDataCollector):
        self.market = market

    def _get_indicators(self, df: pd.DataFrame) -> dict:
        """기술 지표 계산"""
        if df is None or len(df) < 20:
            return {}

        close = df["close"]
        high = df["high"]
        low = df["low"]
        volume = df["volume"]
        ind = {}

        # RSI
        rsi = ta.momentum.RSIIndicator(close, window=14)
        ind["rsi"] = rsi.rsi().iloc[-1]
        ind["rsi_series"] = rsi.rsi()

        # MACD
        macd = ta.trend.MACD(close, window_slow=26, window_fast=12, window_sign=9)
        ind["macd_diff"] = macd.macd_diff().iloc[-1]
        ind["macd_diff_prev"] = macd.macd_diff().iloc[-2] if len(macd.macd_diff()) >= 2 else 0

        # 볼린저밴드
        bb = ta.volatility.BollingerBands(close, window=20, window_dev=2)
        ind["bb_pband"] = bb.bollinger_pband().iloc[-1]

        # 스토캐스틱 RSI
        stoch = ta.momentum.StochasticOscillator(high, low, close, window=14)
        ind["stoch_k"] = stoch.stoch().iloc[-1]
        ind["stoch_d"] = stoch.stoch_signal().iloc[-1]
        if len(stoch.stoch()) >= 2:
            ind["stoch_k_prev"] = stoch.stoch().iloc[-2]
            ind["stoch_d_prev"] = stoch.stoch_signal().iloc[-2]

        # EMA
        ema9 = ta.trend.EMAIndicator(close, window=9).ema_indicator()
        ema21 = ta.trend.EMAIndicator(close, window=21).ema_indicator()
        ind["ema9"] = ema9.iloc[-1]
        ind["ema21"] = ema21.iloc[-1]
        ind["ema9_prev"] = ema9.iloc[-2] if len(ema9) >= 2 else ema9.iloc[-1]
        ind["ema21_prev"] = ema21.iloc[-2] if len(ema21) >= 2 else ema21.iloc[-1]

        # OBV
        obv = ta.volume.OnBalanceVolumeIndicator(close, volume)
        ind["obv_series"] = obv.on_balance_volume()

        # ATR (변동성)
        atr = ta.volatility.AverageTrueRange(high, low, close, window=14)
        ind["atr"] = atr.average_true_range().iloc[-1]
        ind["atr_pct"] = ind["atr"] / close.iloc[-1] if close.iloc[-1] > 0 else 0

        # 거래량
        vol_avg = volume.rolling(20).mean().iloc[-1]
        ind["volume_ratio"] = volume.iloc[-1] / vol_avg if vol_avg > 0 else 1.0
        ind["current_price"] = close.iloc[-1]

        return ind

    def score_multi_timeframe(self, trend_long: dict, trend_mid: dict, trend_short: dict) -> tuple[float, list[str]]:
        """
        멀티 타임프레임 추세 정렬 점수 (20점 만점)

        3개 타임프레임이 같은 방향 = 최고점
        연구 근거: 타임프레임 정렬 시 승률 10-15%p 향상
        """
        score = 10.0  # 기본 10점 (중립)
        reasons = []

        directions = [trend_long["direction"], trend_mid["direction"], trend_short["direction"]]
        up_count = directions.count("up")
        down_count = directions.count("down")

        if up_count == 3:
            score = 20
            reasons.append(f"3개 타임프레임 상승 정렬 → +20")
        elif up_count == 2 and down_count == 0:
            score = 16
            reasons.append(f"2개 타임프레임 상승 → +16")
        elif down_count == 3:
            score = 0
            reasons.append(f"3개 타임프레임 하락 정렬 → 0")
        elif down_count == 2 and up_count == 0:
            score = 4
            reasons.append(f"2개 타임프레임 하락 → 4")

        # 장기 추세 EMA 정배열 보너스
        if trend_long.get("ema_aligned") and trend_long["direction"] == "up":
            score = min(20, score + 2)
            reasons.append("장기 EMA 정배열 보너스 +2")

        return score, reasons

    def score_indicators(self, ind: dict) -> tuple[float, list[str]]:
        """
        기술 지표 조합 점수 (25점 만점)

        Combo A (연구 기반): EMA 크로스 + RSI + MACD + 거래량
        4시간봉 BTC 기준 백테스트 승률 55-62%
        """
        if not ind:
            return 12.5, ["지표 데이터 부족"]

        score = 12.5  # 기본 (중립)
        reasons = []
        rsi = ind.get("rsi", 50)
        macd_diff = ind.get("macd_diff", 0)
        macd_diff_prev = ind.get("macd_diff_prev", 0)
        bb_pband = ind.get("bb_pband", 0.5)
        stoch_k = ind.get("stoch_k", 50)
        stoch_d = ind.get("stoch_d", 50)
        ema9 = ind.get("ema9", 0)
        ema21 = ind.get("ema21", 0)
        ema9_prev = ind.get("ema9_prev", 0)
        ema21_prev = ind.get("ema21_prev", 0)

        # ── RSI (±4점) ──
        if rsi < 30:
            score += 4
            reasons.append(f"RSI {rsi:.1f} 과매도 → +4")
        elif rsi < 40:
            score += 2.5
            reasons.append(f"RSI {rsi:.1f} 매수 유리 → +2.5")
        elif rsi < 55:
            score += 1
        elif rsi > 75:
            score -= 4
            reasons.append(f"RSI {rsi:.1f} 과매수 → -4")
        elif rsi > 65:
            score -= 2

        # ── MACD (±4점) ──
        if macd_diff_prev < 0 and macd_diff > 0:
            score += 4
            reasons.append("MACD 골든크로스 → +4")
        elif macd_diff > 0 and macd_diff > macd_diff_prev:
            score += 2.5
        elif macd_diff > 0:
            score += 1
        elif macd_diff_prev > 0 and macd_diff < 0:
            score -= 4
            reasons.append("MACD 데드크로스 → -4")
        elif macd_diff < 0:
            score -= 1.5

        # ── 볼린저밴드 (±3점) ──
        if bb_pband < 0.05:
            score += 3
            reasons.append(f"BB 하단 이탈 → +3")
        elif bb_pband < 0.2:
            score += 2
        elif bb_pband > 0.95:
            score -= 3
            reasons.append(f"BB 상단 이탈 → -3")
        elif bb_pband > 0.8:
            score -= 1.5

        # ── 스토캐스틱 (±2점) ──
        stoch_k_prev = ind.get("stoch_k_prev", 50)
        stoch_d_prev = ind.get("stoch_d_prev", 50)
        if stoch_k < 20 and stoch_k_prev <= stoch_d_prev and stoch_k > stoch_d:
            score += 2
            reasons.append("스토캐스틱 과매도 골든크로스 → +2")
        elif stoch_k < 25:
            score += 1
        elif stoch_k > 80:
            score -= 2

        # ── EMA 크로스 (±2점) ──
        if ema9_prev <= ema21_prev and ema9 > ema21:
            score += 2
            reasons.append("EMA 9/21 골든크로스 → +2")
        elif ema9 > ema21:
            score += 1
        elif ema9_prev >= ema21_prev and ema9 < ema21:
            score -= 2
            reasons.append("EMA 9/21 데드크로스 → -2")
        elif ema9 < ema21:
            score -= 1

        return max(0, min(25, score)), reasons

    def score_candle_patterns(self, df: pd.DataFrame, sr_data: dict) -> tuple[float, list[str]]:
        """
        캔들스틱 패턴 점수 (15점 만점)

        핵심: 패턴 단독은 약함. 지지/저항 레벨에서 발생 시 +10% 신뢰도
        """
        score = 7.5  # 기본 (중립)
        reasons = []

        patterns = detect_candle_patterns(df)
        if not patterns:
            return score, reasons

        current_price = df["close"].iloc[-1]
        near_support = sr_data.get("distance_to_support_pct", 1.0) < 0.02
        near_resistance = sr_data.get("distance_to_resistance_pct", 1.0) < 0.02

        for p in patterns:
            if p["type"] == "bullish":
                pts = 5 if p["tier"] == 1 else 3
                # 지지선 근처에서 강세 패턴 = 보너스
                if near_support:
                    pts += 2
                    reasons.append(f"{p['name']} + 지지선 근접 → +{pts} (신뢰도 {p['reliability']:.0%}+10%)")
                else:
                    reasons.append(f"{p['name']} → +{pts} (신뢰도 {p['reliability']:.0%})")
                score += pts

            elif p["type"] == "bearish":
                pts = 5 if p["tier"] == 1 else 3
                if near_resistance:
                    pts += 2
                score -= pts
                reasons.append(f"{p['name']} → -{pts}")

        return max(0, min(15, score)), reasons

    def score_support_resistance_fib(self, df: pd.DataFrame, ind: dict) -> tuple[float, list[str]]:
        """
        지지/저항 + 피보나치 점수 (20점 만점)

        핵심: 가격이 강한 지지선 근처 + 피보나치 0.618 = 최고의 매수 위치
        """
        score = 10.0  # 기본
        reasons = []
        current = ind.get("current_price", 0)

        if current == 0 or len(df) < 20:
            return score, reasons

        sr = find_support_resistance(df, current)
        fib = calculate_fibonacci(df, lookback=min(60, len(df)))

        # ── 지지/저항 위치 (±5점) ──
        dist_sup = sr["distance_to_support_pct"]
        dist_res = sr["distance_to_resistance_pct"]

        if dist_sup < 0.01:
            score += 5
            reasons.append(f"지지선 바로 위 ({dist_sup:.1%}) → +5")
        elif dist_sup < 0.02:
            score += 3
            reasons.append(f"지지선 근접 ({dist_sup:.1%}) → +3")
        elif dist_sup < 0.03:
            score += 1.5

        if dist_res < 0.01:
            score -= 4
            reasons.append(f"저항선 바로 아래 ({dist_res:.1%}) → -4")
        elif dist_res < 0.02:
            score -= 2

        # R:R 비율 (저항까지 거리 / 지지까지 거리)
        if dist_sup > 0:
            rr_ratio = dist_res / dist_sup
            if rr_ratio > 3:
                score += 2
                reasons.append(f"R:R 비율 우수 ({rr_ratio:.1f}:1) → +2")
            elif rr_ratio < 1:
                score -= 2

        # ── 피보나치 (±5점) ──
        fib_dist = fib["distance_pct"]
        fib_level = fib["nearest_level"]
        retracement = fib.get("retracement_pct", 0.5)

        if fib_level and fib_dist < 0.015:  # 피보나치 레벨 1.5% 이내
            if fib_level == 0.618:
                score += 5
                reasons.append(f"피보나치 0.618 근접 (황금비) → +5")
            elif fib_level == 0.5:
                score += 4
                reasons.append(f"피보나치 0.5 근접 → +4")
            elif fib_level == 0.382:
                score += 3
                reasons.append(f"피보나치 0.382 근접 → +3")
            else:
                score += 2

        # 되돌림 비율로 추세 내 위치 판단
        if 0.3 < retracement < 0.7:
            score += 1  # 건강한 되돌림 구간

        return max(0, min(20, score)), reasons

    def score_volume_price(self, df: pd.DataFrame, ind: dict) -> tuple[float, list[str]]:
        """
        거래량-가격 관계 점수 (20점 만점)

        핵심 원칙:
          상승 + 거래량 증가 = 건강한 상승 (매수)
          하락 + 거래량 감소 = 매도 소진 (매수 준비)
          상승 + 거래량 감소 = 모멘텀 약화 (주의)
          브레이크아웃 + 거래량 1.5배 이상 = 진짜 돌파
        """
        score = 10.0  # 기본
        reasons = []

        if not ind:
            return score, reasons

        vol_ratio = ind.get("volume_ratio", 1.0)
        close = df["close"]
        price_change = (close.iloc[-1] - close.iloc[-2]) / close.iloc[-2] if len(close) >= 2 else 0

        # ── 거래량-가격 방향 일치 (±4점) ──
        if price_change > 0.005 and vol_ratio > 1.5:
            score += 4
            reasons.append(f"상승 + 거래량 증가 ({vol_ratio:.1f}배) → +4")
        elif price_change > 0.005 and vol_ratio < 0.7:
            score -= 2
            reasons.append(f"상승이나 거래량 부족 → -2 (모멘텀 약화)")
        elif price_change < -0.005 and vol_ratio < 0.7:
            score += 2
            reasons.append(f"하락 + 거래량 감소 → +2 (매도 소진)")
        elif price_change < -0.005 and vol_ratio > 1.5:
            score -= 3
            reasons.append(f"하락 + 거래량 증가 → -3 (매도 압력)")

        # ── 거래량 절대 수준 (±3점) ──
        if vol_ratio > 3.0:
            score += 3
            reasons.append(f"거래량 폭증 ({vol_ratio:.1f}배) → +3")
        elif vol_ratio > 2.0:
            score += 2
        elif vol_ratio > 1.2:
            score += 1

        # ── OBV 다이버전스 (±4점) ──
        obv_series = ind.get("obv_series")
        if obv_series is not None and len(obv_series) >= 30:
            divergence = detect_divergence(close, obv_series, window=3, lookback=20)
            if divergence == "bullish_divergence":
                score += 4
                reasons.append("OBV 상승 다이버전스 → +4 (바닥 신호)")
            elif divergence == "bearish_divergence":
                score -= 4
                reasons.append("OBV 하락 다이버전스 → -4 (천장 신호)")

        # ── RSI 다이버전스 (±3점) ──
        rsi_series = ind.get("rsi_series")
        if rsi_series is not None and len(rsi_series) >= 30:
            divergence = detect_divergence(close, rsi_series, window=3, lookback=20)
            if divergence == "bullish_divergence":
                score += 3
                reasons.append("RSI 상승 다이버전스 → +3")
            elif divergence == "bearish_divergence":
                score -= 3
                reasons.append("RSI 하락 다이버전스 → -3")

        return max(0, min(20, score)), reasons

    def calculate_score(self, ticker: str, mode_config: dict) -> dict:
        """
        순수 차트 기반 종합 점수 계산

        3개 타임프레임 데이터 조회:
          - 장기: 일봉 365일 (과거 흐름 분석)
          - 중기: 4시간봉 200개 (진입 구간)
          - 단기: 1시간봉 100개 (타이밍)
        """
        # 데이터 수집 (단타용 짧은 타임프레임)
        df_long = self.market.get_ohlcv(ticker, interval="minute60", count=200)    # 1시간봉 200개
        df_mid = self.market.get_ohlcv(ticker, interval="minute15", count=200)     # 15분봉 200개
        df_short = self.market.get_ohlcv(ticker, interval="minute5", count=100)    # 5분봉 100개

        # 1시간봉 없으면 일봉으로 폴백
        if df_long is None or len(df_long) < 20:
            df_long = self.market.get_ohlcv(ticker, interval="day", count=90)
        # 15분봉 없으면 1시간봉으로 폴백
        if df_mid is None or len(df_mid) < 20:
            df_mid = self.market.get_ohlcv(ticker, interval="minute60", count=200)
            if df_mid is None or len(df_mid) < 20:
                df_mid = df_long
        # 5분봉 없으면 15분봉으로 폴백
        if df_short is None or len(df_short) < 20:
            df_short = self.market.get_ohlcv(ticker, interval="minute15", count=100)
            if df_short is None or len(df_short) < 20:
                df_short = df_mid

        # 최소 데이터 체크
        if df_mid is None or len(df_mid) < 20:
            return {
                "ticker": ticker, "total_score": 0,
                "mtf": 0, "indicators": 0, "candles": 0, "sr_fib": 0, "vol_price": 0,
                "signal": "HOLD", "reasons": ["차트 데이터 부족"],
                "raw_indicators": {},
            }

        # 분석용 기본 데이터 = 15분봉
        ind = self._get_indicators(df_mid)
        all_reasons = []

        # 1) 멀티 타임프레임 추세 정렬
        trend_long = analyze_trend(df_long) if df_long is not None and len(df_long) >= 20 else {"direction": "sideways", "strength": 0, "ema_aligned": False}
        trend_mid = analyze_trend(df_mid)
        trend_short = analyze_trend(df_short) if df_short is not None and len(df_short) >= 20 else {"direction": "sideways", "strength": 0, "ema_aligned": False}

        mtf_score, mtf_reasons = self.score_multi_timeframe(trend_long, trend_mid, trend_short)
        all_reasons.extend(mtf_reasons)

        # 2) 기술 지표 조합
        ind_score, ind_reasons = self.score_indicators(ind)
        all_reasons.extend(ind_reasons)

        # 3) 지지/저항 + 피보나치 (1시간봉 기반 — 더 넓은 범위로 정확도 확보)
        sr_df = df_long if df_long is not None and len(df_long) >= 30 else df_mid
        sr_data = find_support_resistance(sr_df, ind.get("current_price", 0)) if ind.get("current_price") else {}
        sr_score, sr_reasons = self.score_support_resistance_fib(sr_df, ind)
        all_reasons.extend(sr_reasons)

        # 4) 캔들스틱 패턴 (15분봉)
        candle_score, candle_reasons = self.score_candle_patterns(df_mid, sr_data)
        all_reasons.extend(candle_reasons)

        # 5) 거래량-가격 관계
        vol_score, vol_reasons = self.score_volume_price(df_mid, ind)
        all_reasons.extend(vol_reasons)

        total = mtf_score + ind_score + candle_score + sr_score + vol_score

        # 시그널 결정
        buy_threshold = mode_config.get("buy_score_threshold", 68)
        sell_threshold = mode_config.get("sell_score_threshold", 35)

        if total >= buy_threshold:
            signal = "BUY"
        elif total <= sell_threshold:
            signal = "SELL"
        else:
            signal = "HOLD"

        return {
            "ticker": ticker,
            "total_score": round(total, 1),
            "mtf": round(mtf_score, 1),
            "indicators": round(ind_score, 1),
            "candles": round(candle_score, 1),
            "sr_fib": round(sr_score, 1),
            "vol_price": round(vol_score, 1),
            "signal": signal,
            "reasons": all_reasons,
            "trends": {
                "long": trend_long["direction"],
                "mid": trend_mid["direction"],
                "short": trend_short["direction"],
            },
            "raw_indicators": {k: v for k, v in ind.items() if not isinstance(v, pd.Series)},
        }
