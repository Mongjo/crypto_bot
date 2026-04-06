"""
데이터 수집 모듈
- Upbit API: 시세, 캔들, 호가, 거래량
- 뉴스/공시: 업비트 공지사항 크롤링
"""

import time
import logging
import requests
import pyupbit
import pandas as pd
from bs4 import BeautifulSoup
from typing import Optional

import config

logger = logging.getLogger(__name__)


class MarketDataCollector:
    """Upbit 시장 데이터 수집"""

    def __init__(self):
        self._cache = {}
        self._cache_ttl = {}
        self._cache_duration = 15  # 캐시 유효시간 (15초 — API 제한 방지)

    def _is_cache_valid(self, key: str) -> bool:
        return key in self._cache_ttl and (time.time() - self._cache_ttl[key]) < self._cache_duration

    def get_all_krw_tickers(self) -> list[str]:
        """KRW 마켓 전체 티커 목록"""
        cache_key = "krw_tickers"
        if self._is_cache_valid(cache_key):
            return self._cache[cache_key]
        try:
            tickers = pyupbit.get_tickers(fiat="KRW")
            self._cache[cache_key] = tickers
            self._cache_ttl[cache_key] = time.time()
            return tickers
        except Exception as e:
            logger.error(f"티커 목록 조회 실패: {e}")
            return self._cache.get(cache_key, [])

    def get_ohlcv(self, ticker: str, interval: str = "minute60", count: int = 200) -> Optional[pd.DataFrame]:
        """OHLCV 캔들 데이터 조회"""
        cache_key = f"ohlcv_{ticker}_{interval}_{count}"
        if self._is_cache_valid(cache_key):
            return self._cache[cache_key]
        try:
            df = pyupbit.get_ohlcv(ticker, interval=interval, count=count)
            if df is not None and not df.empty:
                self._cache[cache_key] = df
                self._cache_ttl[cache_key] = time.time()
                return df
        except Exception as e:
            logger.error(f"OHLCV 조회 실패 [{ticker}]: {e}")
        return self._cache.get(cache_key)

    def get_current_price(self, tickers: list[str]) -> dict:
        """현재가 조회 (여러 코인 한번에) — 캐시 + 에러 방어"""
        if not tickers:
            return {}

        cache_key = "prices_" + ",".join(sorted(tickers))
        if self._is_cache_valid(cache_key):
            return self._cache[cache_key]

        try:
            prices = pyupbit.get_current_price(tickers)
            if isinstance(prices, dict):
                self._cache[cache_key] = prices
                self._cache_ttl[cache_key] = time.time()
                return prices
            # 단일 티커인 경우
            if isinstance(prices, (int, float)) and prices is not None:
                result = {tickers[0]: prices}
                self._cache[cache_key] = result
                self._cache_ttl[cache_key] = time.time()
                return result
        except Exception as e:
            logger.warning(f"현재가 조회 실패 (캐시 사용): {e}")

        # 실패 시 캐시된 값 반환
        return self._cache.get(cache_key, {})

    def get_orderbook(self, ticker: str) -> Optional[dict]:
        """호가 정보 조회"""
        try:
            orderbook = pyupbit.get_orderbook(ticker)
            if orderbook and len(orderbook) > 0:
                return orderbook[0] if isinstance(orderbook, list) else orderbook
        except Exception as e:
            logger.error(f"호가 조회 실패 [{ticker}]: {e}")
        return None

    def get_daily_volume_krw(self, ticker: str) -> float:
        """24시간 거래대금 (KRW)"""
        try:
            df = pyupbit.get_ohlcv(ticker, interval="day", count=1)
            if df is not None and not df.empty:
                return float(df.iloc[-1]["value"])
        except Exception as e:
            logger.error(f"거래대금 조회 실패 [{ticker}]: {e}")
        return 0.0

    def get_top_volume_tickers(self, mode_config: dict, max_count: int = None) -> list[str]:
        """거래대금 상위 코인 필터링"""
        if max_count is None:
            max_count = mode_config.get("max_coins", config.MAX_COINS_TO_MONITOR)

        tickers = self.get_all_krw_tickers()
        if not tickers:
            return []

        # CONSERVATIVE 모드면 안정적 코인만
        if mode_config.get("min_daily_volume_krw", 0) >= 10_000_000_000:
            candidates = [t for t in config.STABLE_COINS if t in tickers]
            if len(candidates) >= 5:
                return candidates[:max_count]

        # 거래대금 기준 필터링
        volume_data = []
        for ticker in tickers:
            vol = self.get_daily_volume_krw(ticker)
            if vol >= mode_config.get("min_daily_volume_krw", 0):
                volume_data.append((ticker, vol))
            time.sleep(0.05)  # API 호출 제한 방지

        volume_data.sort(key=lambda x: x[1], reverse=True)
        return [t for t, _ in volume_data[:max_count]]

    def get_buy_sell_ratio(self, ticker: str) -> float:
        """호가 기반 매수/매도 비율 (0~1, 0.5 이상이면 매수세 우위)"""
        ob = self.get_orderbook(ticker)
        if not ob:
            return 0.5

        try:
            units = ob.get("orderbook_units", [])
            if not units:
                return 0.5

            total_bid = sum(u.get("bid_size", 0) for u in units)
            total_ask = sum(u.get("ask_size", 0) for u in units)
            total = total_bid + total_ask
            if total == 0:
                return 0.5
            return total_bid / total
        except Exception as e:
            logger.error(f"매수/매도 비율 계산 실패 [{ticker}]: {e}")
            return 0.5


class NewsCollector:
    """뉴스/공시 수집"""

    UPBIT_NOTICE_URL = "https://api-manager.upbit.com/api/v1/notices"

    def __init__(self):
        self._news_cache = []
        self._last_fetch = 0
        self._fetch_interval = 300  # 5분마다 갱신

    def fetch_upbit_notices(self, count: int = 20) -> list[dict]:
        """업비트 공지사항 조회"""
        now = time.time()
        if now - self._last_fetch < self._fetch_interval and self._news_cache:
            return self._news_cache

        notices = []
        try:
            # 공지사항 API
            params = {"page": 1, "per_page": count, "thread_name": "general"}
            headers = {"User-Agent": "Mozilla/5.0"}
            resp = requests.get(self.UPBIT_NOTICE_URL, params=params, headers=headers, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                for item in data.get("data", {}).get("list", []):
                    notices.append({
                        "title": item.get("title", ""),
                        "created_at": item.get("created_at", ""),
                        "id": item.get("id", ""),
                    })
        except Exception as e:
            logger.warning(f"업비트 공지사항 조회 실패: {e}")

        if notices:
            self._news_cache = notices
            self._last_fetch = now

        return notices

    def get_news_score_for_ticker(self, ticker: str) -> int:
        """특정 코인에 대한 뉴스 기반 점수"""
        coin_name = ticker.replace("KRW-", "")
        notices = self.fetch_upbit_notices()
        score = 0

        for notice in notices:
            title = notice.get("title", "")
            # 해당 코인과 관련된 공지인지 확인
            if coin_name not in title.upper():
                continue

            # 호재 키워드 체크
            for keyword, points in config.BULLISH_KEYWORDS.items():
                if keyword in title:
                    score += points

            # 악재 키워드 체크
            for keyword, points in config.BEARISH_KEYWORDS.items():
                if keyword in title:
                    score += points  # points는 이미 음수

        # 점수를 0~20 범위로 정규화
        return max(-20, min(20, score))

    def get_market_news_score(self) -> int:
        """전체 시장 뉴스 점수 (-10 ~ +10)"""
        notices = self.fetch_upbit_notices()
        score = 0

        for notice in notices:
            title = notice.get("title", "")
            for keyword, points in config.BULLISH_KEYWORDS.items():
                if keyword in title:
                    score += points * 0.3  # 시장 전체에는 약하게 반영

            for keyword, points in config.BEARISH_KEYWORDS.items():
                if keyword in title:
                    score += points * 0.3

        return max(-10, min(10, int(score)))
