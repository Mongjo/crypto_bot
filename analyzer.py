"""
분석 엔진 — 멀티 시그널 스코어링 시스템

모든 매매 판단은 수치화된 지표와 데이터 기반.
주관적 판단 없이 규칙 기반으로만 점수를 산출한다.

스코어 구성:
  - 기술적 분석 (40점)  : RSI, MACD, 볼린저밴드, 스토캐스틱, EMA 크로스
  - 거래량 분석 (25점)  : 거래량 급등, 매수/매도 비율
  - 뉴스/공시  (20점)  : 업비트 공지사항 키워드 분석
  - 추세 분석  (15점)  : SMA, ADX, 추세 방향
"""

import logging
import numpy as np
import pandas as pd
import ta

import config
from collector import MarketDataCollector, NewsCollector

logger = logging.getLogger(__name__)


class TechnicalAnalyzer:
    """기술적 분석 지표 계산"""

    @staticmethod
    def calculate_indicators(df: pd.DataFrame) -> dict:
        """모든 기술 지표를 계산하여 딕셔너리로 반환"""
        if df is None or len(df) < 20:
            return {}

        indicators = {}
        close = df["close"]
        high = df["high"]
        low = df["low"]
        volume = df["volume"]

        # ── RSI ──
        rsi = ta.momentum.RSIIndicator(close, window=config.RSI_PERIOD)
        indicators["rsi"] = rsi.rsi().iloc[-1]

        # ── MACD ──
        macd = ta.trend.MACD(close, window_slow=config.MACD_SLOW,
                              window_fast=config.MACD_FAST,
                              window_sign=config.MACD_SIGNAL)
        indicators["macd"] = macd.macd().iloc[-1]
        indicators["macd_signal"] = macd.macd_signal().iloc[-1]
        indicators["macd_diff"] = macd.macd_diff().iloc[-1]
        # MACD 이전 값 (크로스 감지용)
        if len(macd.macd_diff()) >= 2:
            indicators["macd_diff_prev"] = macd.macd_diff().iloc[-2]
        else:
            indicators["macd_diff_prev"] = indicators["macd_diff"]

        # ── 볼린저밴드 ──
        bb = ta.volatility.BollingerBands(close, window=config.BB_PERIOD, window_dev=config.BB_STD)
        indicators["bb_upper"] = bb.bollinger_hband().iloc[-1]
        indicators["bb_middle"] = bb.bollinger_mavg().iloc[-1]
        indicators["bb_lower"] = bb.bollinger_lband().iloc[-1]
        indicators["bb_pband"] = bb.bollinger_pband().iloc[-1]  # 0~1 범위 (밴드 내 위치)

        # ── 스토캐스틱 ──
        stoch = ta.momentum.StochasticOscillator(high, low, close, window=config.STOCH_PERIOD)
        indicators["stoch_k"] = stoch.stoch().iloc[-1]
        indicators["stoch_d"] = stoch.stoch_signal().iloc[-1]
        if len(stoch.stoch()) >= 2:
            indicators["stoch_k_prev"] = stoch.stoch().iloc[-2]
            indicators["stoch_d_prev"] = stoch.stoch_signal().iloc[-2]
        else:
            indicators["stoch_k_prev"] = indicators["stoch_k"]
            indicators["stoch_d_prev"] = indicators["stoch_d"]

        # ── EMA ──
        ema_short = ta.trend.EMAIndicator(close, window=config.EMA_SHORT)
        ema_long = ta.trend.EMAIndicator(close, window=config.EMA_LONG)
        indicators["ema_short"] = ema_short.ema_indicator().iloc[-1]
        indicators["ema_long"] = ema_long.ema_indicator().iloc[-1]
        if len(ema_short.ema_indicator()) >= 2:
            indicators["ema_short_prev"] = ema_short.ema_indicator().iloc[-2]
            indicators["ema_long_prev"] = ema_long.ema_indicator().iloc[-2]

        # ── SMA 50/200 ──
        if len(close) >= config.SMA_50:
            indicators["sma_50"] = ta.trend.SMAIndicator(close, window=config.SMA_50).sma_indicator().iloc[-1]
        if len(close) >= config.SMA_200:
            indicators["sma_200"] = ta.trend.SMAIndicator(close, window=config.SMA_200).sma_indicator().iloc[-1]

        # ── ADX ──
        if len(close) >= config.ADX_PERIOD + 10:
            adx = ta.trend.ADXIndicator(high, low, close, window=config.ADX_PERIOD)
            indicators["adx"] = adx.adx().iloc[-1]
            indicators["adx_pos"] = adx.adx_pos().iloc[-1]
            indicators["adx_neg"] = adx.adx_neg().iloc[-1]

        # ── 거래량 ──
        avg_vol = volume.rolling(window=config.VOLUME_AVG_PERIOD).mean().iloc[-1]
        indicators["volume_current"] = volume.iloc[-1]
        indicators["volume_avg"] = avg_vol
        indicators["volume_ratio"] = volume.iloc[-1] / avg_vol if avg_vol > 0 else 1.0

        # ── OBV (On Balance Volume) ──
        obv = ta.volume.OnBalanceVolumeIndicator(close, volume)
        obv_series = obv.on_balance_volume()
        indicators["obv"] = obv_series.iloc[-1]
        if len(obv_series) >= 6:
            indicators["obv_trend"] = obv_series.iloc[-1] - obv_series.iloc[-5]

        # ── 현재가 ──
        indicators["current_price"] = close.iloc[-1]

        # ── 최근 변동률 ──
        if len(close) >= 2:
            indicators["price_change_1"] = (close.iloc[-1] - close.iloc[-2]) / close.iloc[-2]
        if len(close) >= 5:
            indicators["price_change_5"] = (close.iloc[-1] - close.iloc[-5]) / close.iloc[-5]
        if len(close) >= 20:
            indicators["price_change_20"] = (close.iloc[-1] - close.iloc[-20]) / close.iloc[-20]

        return indicators


class SignalScorer:
    """
    멀티 시그널 스코어링

    각 분석 영역별 점수를 산출하고 합산한다.
    모든 점수는 정량적 기준에 의해 결정되며 주관이 개입하지 않는다.
    """

    def __init__(self, market_collector: MarketDataCollector, news_collector: NewsCollector):
        self.market = market_collector
        self.news = news_collector
        self.tech = TechnicalAnalyzer()

    def score_technical(self, ind: dict) -> tuple[float, list[str]]:
        """
        기술적 분석 점수 (최대 40점)
        RSI(10) + MACD(10) + BB(10) + Stochastic(5) + EMA Cross(5)
        """
        score = 0.0
        reasons = []

        if not ind:
            return 0, ["데이터 부족"]

        # ── RSI (0~10점) ──
        rsi = ind.get("rsi", 50)
        if rsi < 25:
            s = 10
            reasons.append(f"RSI {rsi:.1f} 극단적 과매도 → +{s}")
        elif rsi < 30:
            s = 8
            reasons.append(f"RSI {rsi:.1f} 과매도 → +{s}")
        elif rsi < 40:
            s = 6
            reasons.append(f"RSI {rsi:.1f} 매수 유리 → +{s}")
        elif rsi < 50:
            s = 3
            reasons.append(f"RSI {rsi:.1f} 중립 하단 → +{s}")
        elif rsi < 60:
            s = 1
        elif rsi < 70:
            s = 0
        elif rsi < 80:
            s = -3
            reasons.append(f"RSI {rsi:.1f} 과매수 주의 → {s}")
        else:
            s = -5
            reasons.append(f"RSI {rsi:.1f} 극단적 과매수 → {s}")
        score += s

        # ── MACD (0~10점) ──
        macd_diff = ind.get("macd_diff", 0)
        macd_diff_prev = ind.get("macd_diff_prev", 0)

        if macd_diff_prev < 0 and macd_diff > 0:
            s = 10
            reasons.append(f"MACD 골든크로스 → +{s}")
        elif macd_diff > 0 and macd_diff > macd_diff_prev:
            s = 7
            reasons.append(f"MACD 양수 상승중 → +{s}")
        elif macd_diff > 0:
            s = 4
            reasons.append(f"MACD 양수 → +{s}")
        elif macd_diff < 0 and macd_diff > macd_diff_prev:
            s = 2
            reasons.append(f"MACD 음수이나 수렴중 → +{s}")
        elif macd_diff_prev > 0 and macd_diff < 0:
            s = -5
            reasons.append(f"MACD 데드크로스 → {s}")
        else:
            s = -2
        score += s

        # ── 볼린저밴드 (0~10점) ──
        bb_pband = ind.get("bb_pband", 0.5)
        if bb_pband < 0:
            s = 10
            reasons.append(f"BB 하단 이탈 (pband={bb_pband:.2f}) → +{s}")
        elif bb_pband < 0.15:
            s = 8
            reasons.append(f"BB 하단 근접 → +{s}")
        elif bb_pband < 0.3:
            s = 5
        elif bb_pband < 0.5:
            s = 2
        elif bb_pband < 0.7:
            s = 0
        elif bb_pband < 0.85:
            s = -2
        elif bb_pband < 1.0:
            s = -4
            reasons.append(f"BB 상단 근접 → {s}")
        else:
            s = -5
            reasons.append(f"BB 상단 이탈 → {s}")
        score += s

        # ── 스토캐스틱 (0~5점) ──
        stoch_k = ind.get("stoch_k", 50)
        stoch_d = ind.get("stoch_d", 50)
        stoch_k_prev = ind.get("stoch_k_prev", 50)
        stoch_d_prev = ind.get("stoch_d_prev", 50)

        if stoch_k < 20 and stoch_k_prev <= stoch_d_prev and stoch_k > stoch_d:
            s = 5
            reasons.append(f"스토캐스틱 과매도 골든크로스 → +{s}")
        elif stoch_k < 25:
            s = 3
        elif stoch_k > 80:
            s = -3
            reasons.append(f"스토캐스틱 과매수 ({stoch_k:.0f}) → {s}")
        else:
            s = 0
        score += s

        # ── EMA 크로스 (0~5점) ──
        ema_s = ind.get("ema_short", 0)
        ema_l = ind.get("ema_long", 0)
        ema_s_prev = ind.get("ema_short_prev", 0)
        ema_l_prev = ind.get("ema_long_prev", 0)

        if ema_s_prev and ema_l_prev:
            if ema_s_prev <= ema_l_prev and ema_s > ema_l:
                s = 5
                reasons.append(f"EMA {config.EMA_SHORT}/{config.EMA_LONG} 골든크로스 → +{s}")
            elif ema_s > ema_l:
                s = 3
            elif ema_s_prev >= ema_l_prev and ema_s < ema_l:
                s = -3
                reasons.append(f"EMA 데드크로스 → {s}")
            else:
                s = -1
            score += s

        return max(0, min(40, score + 18)), reasons  # 기본 18점 + 조정 (중립 상태 ≈ 20점)

    def score_volume(self, ind: dict, ticker: str) -> tuple[float, list[str]]:
        """
        거래량 분석 점수 (최대 25점)
        거래량 비율(15) + 매수/매도 비율(10)
        """
        score = 0.0
        reasons = []

        # ── 거래량 비율 (0~15점) ──
        vol_ratio = ind.get("volume_ratio", 1.0)
        if vol_ratio > 5.0:
            s = 15
            reasons.append(f"거래량 폭증 (평균의 {vol_ratio:.1f}배) → +{s}")
        elif vol_ratio > 3.0:
            s = 12
            reasons.append(f"거래량 급증 ({vol_ratio:.1f}배) → +{s}")
        elif vol_ratio > 2.0:
            s = 9
            reasons.append(f"거래량 증가 ({vol_ratio:.1f}배) → +{s}")
        elif vol_ratio > 1.5:
            s = 7
        elif vol_ratio > 1.0:
            s = 5
        elif vol_ratio > 0.5:
            s = 3  # 평균 이하라도 기본점 부여 (시간대별 편차)
        else:
            s = 1  # 극히 적어도 감점하지 않음 (0점으로 끝나지 않게)
        score += s

        # OBV 추세 확인 (거래량이 가격과 같은 방향인지)
        obv_trend = ind.get("obv_trend", 0)
        price_change = ind.get("price_change_5", 0)
        if obv_trend > 0 and price_change > 0:
            score += 2  # OBV와 가격 동반 상승 = 건강한 상승
        elif obv_trend > 0 and price_change < 0:
            score += 1  # OBV 상승 + 가격 하락 = 바닥 가능성
            reasons.append("OBV 상승 (잠재적 바닥 신호)")

        # ── 매수/매도 비율 (0~10점) ──
        buy_ratio = self.market.get_buy_sell_ratio(ticker)
        if buy_ratio > 0.7:
            s = 10
            reasons.append(f"매수세 압도적 ({buy_ratio:.0%}) → +{s}")
        elif buy_ratio > 0.6:
            s = 7
            reasons.append(f"매수세 우위 ({buy_ratio:.0%}) → +{s}")
        elif buy_ratio > 0.55:
            s = 4
        elif buy_ratio > 0.45:
            s = 1
        elif buy_ratio > 0.35:
            s = -2
        else:
            s = -5
            reasons.append(f"매도세 우위 ({buy_ratio:.0%}) → {s}")
        score += s

        return max(0, min(25, score + 3)), reasons  # 기본 3점 + 조정

    def score_news(self, ticker: str) -> tuple[float, list[str]]:
        """
        뉴스/공시 점수 (최대 20점)
        코인 관련 뉴스(15) + 시장 전체(5)
        """
        reasons = []

        coin_score = self.news.get_news_score_for_ticker(ticker)
        market_score = self.news.get_market_news_score()

        if coin_score > 0:
            reasons.append(f"호재 뉴스 감지 → +{coin_score}")
        elif coin_score < 0:
            reasons.append(f"악재 뉴스 감지 → {coin_score}")

        # 코인 뉴스 (최대 15점) — 뉴스 없으면 기본 10점 (중립=감점 아님)
        coin_normalized = max(0, min(15, coin_score * 0.75 + 10))
        # 시장 뉴스 (최대 5점)
        market_normalized = max(0, min(5, market_score * 0.25 + 3))

        total = coin_normalized + market_normalized
        return max(0, min(20, total)), reasons

    def score_trend(self, ind: dict) -> tuple[float, list[str]]:
        """
        추세 분석 점수 (최대 15점)
        SMA 배열(7) + ADX(5) + 가격 모멘텀(3)
        """
        score = 0.0
        reasons = []

        current = ind.get("current_price", 0)

        # ── SMA 배열 (0~7점) ──
        sma_50 = ind.get("sma_50")
        sma_200 = ind.get("sma_200")

        if sma_50 and sma_200:
            if current > sma_50 > sma_200:
                s = 7
                reasons.append(f"정배열 (가격 > SMA50 > SMA200) → +{s}")
            elif current > sma_50:
                s = 5
                reasons.append(f"SMA50 위 → +{s}")
            elif current > sma_200:
                s = 3
            elif sma_50 > sma_200:
                s = 1
            else:
                s = -2
                reasons.append(f"역배열 → {s}")
            score += s
        elif sma_50:
            if current > sma_50:
                score += 4
            else:
                score += -1

        # ── ADX (0~5점) ──
        adx = ind.get("adx", 0)
        adx_pos = ind.get("adx_pos", 0)
        adx_neg = ind.get("adx_neg", 0)

        if adx > 25 and adx_pos > adx_neg:
            s = 5
            reasons.append(f"강한 상승 추세 (ADX={adx:.0f}) → +{s}")
        elif adx > 25 and adx_neg > adx_pos:
            s = -3
            reasons.append(f"강한 하락 추세 (ADX={adx:.0f}) → {s}")
        elif adx > 20:
            s = 2
        else:
            s = 0  # 추세 약함/횡보
        score += s

        # ── 가격 모멘텀 (0~3점) ──
        pc5 = ind.get("price_change_5", 0)
        pc20 = ind.get("price_change_20", 0)

        if 0 < pc5 < 0.05 and pc20 > 0:
            s = 3  # 완만한 상승 (과열 아님)
            reasons.append(f"안정적 상승 모멘텀 → +{s}")
        elif pc5 > 0.10:
            s = -1  # 급등 후 조정 가능성
            reasons.append(f"급등 주의 ({pc5:.1%}) → {s}")
        elif pc5 > 0:
            s = 2
        elif pc5 > -0.03:
            s = 0
        else:
            s = -2
        score += s

        return max(0, min(15, score + 6)), reasons  # 기본 6점 + 조정

    def calculate_total_score(self, ticker: str, mode_config: dict) -> dict:
        """
        종합 점수 계산

        Returns:
            {
                "ticker": str,
                "total_score": float (0~100),
                "technical": float,
                "volume": float,
                "news": float,
                "trend": float,
                "signal": "BUY" | "SELL" | "HOLD",
                "reasons": list[str],
                "indicators": dict
            }
        """
        candle = mode_config.get("primary_candle", "minute60")
        count = 200 if "day" not in candle else 250

        df = self.market.get_ohlcv(ticker, interval=candle, count=count)
        if df is None or len(df) < 20:
            return {
                "ticker": ticker,
                "total_score": 0,
                "technical": 0, "volume": 0, "news": 0, "trend": 0,
                "signal": "HOLD",
                "reasons": ["데이터 부족으로 분석 불가"],
                "indicators": {},
            }

        ind = TechnicalAnalyzer.calculate_indicators(df)
        all_reasons = []

        tech_score, tech_reasons = self.score_technical(ind)
        vol_score, vol_reasons = self.score_volume(ind, ticker)
        news_score, news_reasons = self.score_news(ticker)
        trend_score, trend_reasons = self.score_trend(ind)

        all_reasons.extend(tech_reasons)
        all_reasons.extend(vol_reasons)
        all_reasons.extend(news_reasons)
        all_reasons.extend(trend_reasons)

        total = tech_score + vol_score + news_score + trend_score

        # 시그널 결정
        buy_threshold = mode_config.get("buy_score_threshold", 72)
        sell_threshold = mode_config.get("sell_score_threshold", 38)

        if total >= buy_threshold:
            signal = "BUY"
        elif total <= sell_threshold:
            signal = "SELL"
        else:
            signal = "HOLD"

        return {
            "ticker": ticker,
            "total_score": round(total, 1),
            "technical": round(tech_score, 1),
            "volume": round(vol_score, 1),
            "news": round(news_score, 1),
            "trend": round(trend_score, 1),
            "signal": signal,
            "reasons": all_reasons,
            "indicators": ind,
        }
