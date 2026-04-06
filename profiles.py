"""
커스텀 프로필 관리

사용자가 모든 트레이딩 파라미터를 개별 조정 가능.
프로필은 JSON 파일로 저장되며, 웹 대시보드에서 생성/수정/삭제/적용.
"""

import json
import logging
from pathlib import Path
from copy import deepcopy

import config

logger = logging.getLogger(__name__)

PROFILES_FILE = Path(__file__).parent / "custom_profiles.json"

# ── 커스터마이즈 가능한 파라미터 정의 ──
# 카테고리별로 정리 + 설명 + 범위 + 기본값
PARAM_SCHEMA = {
    "buy": {
        "label": {"en": "Buy Conditions", "ko": "매수 조건"},
        "params": {
            "buy_score_threshold": {
                "label": {"en": "Buy Score Threshold", "ko": "매수 기준 점수"},
                "desc": {"en": "Minimum score to trigger buy signal", "ko": "이 점수 이상이면 매수 시그널 발생"},
                "type": "number", "min": 50, "max": 95, "step": 1,
            },
            "confirm_wait_sec": {
                "label": {"en": "Confirmation Wait (sec)", "ko": "확인 대기 시간 (초)"},
                "desc": {"en": "How long to watch before buying", "ko": "매수 전 관찰 시간"},
                "type": "number", "min": 0, "max": 3600, "step": 30,
            },
            "fomo_block_pct": {
                "label": {"en": "FOMO Block (24h %)", "ko": "FOMO 차단 (24시간 상승률 %)"},
                "desc": {"en": "Block buy if coin pumped more than this in 24h", "ko": "24시간 이 이상 급등한 코인 매수 차단"},
                "type": "number", "min": 5, "max": 50, "step": 1,
            },
            "reentry_discount_pct": {
                "label": {"en": "Re-entry Discount (%)", "ko": "재진입 할인율 (%)"},
                "desc": {"en": "Must drop this much from sell price to re-buy", "ko": "매도가 대비 이만큼 하락해야 재매수"},
                "type": "number", "min": 1, "max": 20, "step": 0.5,
            },
            "add_buy_drop_pct": {
                "label": {"en": "Add Buy Drop (%)", "ko": "추가매수 하락 조건 (%)"},
                "desc": {"en": "Must drop this much from avg price to add more", "ko": "평균가 대비 이만큼 하락해야 추가매수"},
                "type": "number", "min": 1, "max": 15, "step": 0.5,
            },
            "cooldown_same_coin_sec": {
                "label": {"en": "Same Coin Cooldown (sec)", "ko": "같은 코인 쿨다운 (초)"},
                "desc": {"en": "Minimum time between buys of same coin", "ko": "같은 코인 재매수 최소 간격"},
                "type": "number", "min": 60, "max": 86400, "step": 60,
            },
        },
    },
    "sell": {
        "label": {"en": "Sell Conditions", "ko": "매도 조건"},
        "params": {
            "sell_score_threshold": {
                "label": {"en": "Sell Score Threshold", "ko": "매도 기준 점수"},
                "desc": {"en": "Score below this triggers sell signal", "ko": "이 점수 이하이면 매도 시그널"},
                "type": "number", "min": 15, "max": 50, "step": 1,
            },
            "stop_loss_pct": {
                "label": {"en": "Stop Loss (%)", "ko": "손절선 (%)"},
                "desc": {"en": "Cut loss at this percentage", "ko": "이 수익률 이하면 손절"},
                "type": "number", "min": 1, "max": 20, "step": 0.5,
            },
            "take_profit_pct": {
                "label": {"en": "Take Profit (%)", "ko": "익절선 (%)"},
                "desc": {"en": "Take profit at this percentage", "ko": "이 수익률 이상이면 익절"},
                "type": "number", "min": 3, "max": 50, "step": 0.5,
            },
            "trailing_stop_pct": {
                "label": {"en": "Trailing Stop (%)", "ko": "트레일링 스탑 (%)"},
                "desc": {"en": "Sell if price drops this much from peak", "ko": "고점 대비 이만큼 하락 시 매도"},
                "type": "number", "min": 1, "max": 15, "step": 0.5,
            },
            "stale_hours": {
                "label": {"en": "Stale Exit (hours)", "ko": "장기 횡보 탈출 (시간)"},
                "desc": {"en": "Exit if holding this long with no profit", "ko": "이 시간 보유 + 수익 없으면 매도"},
                "type": "number", "min": 6, "max": 168, "step": 1,
            },
        },
    },
    "money": {
        "label": {"en": "Money Management", "ko": "자금 관리"},
        "params": {
            "max_invest_ratio": {
                "label": {"en": "Max Investment Ratio (%)", "ko": "최대 투자 비율 (%)"},
                "desc": {"en": "Max % of balance to invest", "ko": "잔고의 최대 투자 비율"},
                "type": "number", "min": 20, "max": 95, "step": 5,
            },
            "per_coin_max_ratio": {
                "label": {"en": "Per Coin Max (%)", "ko": "코인당 최대 비율 (%)"},
                "desc": {"en": "Max % of balance per single coin", "ko": "코인 1개당 최대 투자 비율"},
                "type": "number", "min": 5, "max": 60, "step": 5,
            },
            "cash_reserve_pct": {
                "label": {"en": "Cash Reserve (%)", "ko": "최소 현금 보유 (%)"},
                "desc": {"en": "Always keep this % in cash", "ko": "항상 이 비율은 현금으로 보유"},
                "type": "number", "min": 5, "max": 50, "step": 5,
            },
            "split_buy_count": {
                "label": {"en": "Split Buy Count", "ko": "분할 매수 횟수"},
                "desc": {"en": "Number of times to split buys", "ko": "같은 코인 최대 분할 매수 횟수"},
                "type": "number", "min": 1, "max": 10, "step": 1,
            },
            "split_sell_count": {
                "label": {"en": "Split Sell Count", "ko": "분할 매도 횟수"},
                "desc": {"en": "Number of times to split sells", "ko": "분할 매도 단계"},
                "type": "number", "min": 1, "max": 5, "step": 1,
            },
        },
    },
    "analysis": {
        "label": {"en": "Analysis Settings", "ko": "분석 설정"},
        "params": {
            "check_interval_sec": {
                "label": {"en": "Analysis Interval (sec)", "ko": "분석 주기 (초)"},
                "desc": {"en": "How often to analyze market", "ko": "시장 분석 주기"},
                "type": "number", "min": 10, "max": 600, "step": 10,
            },
            "max_coins": {
                "label": {"en": "Max Coins to Analyze", "ko": "분석 코인 수"},
                "desc": {"en": "How many coins to scan each cycle", "ko": "매 사이클 분석할 코인 수"},
                "type": "number", "min": 5, "max": 100, "step": 5,
            },
            "min_daily_volume_krw": {
                "label": {"en": "Min Daily Volume (억)", "ko": "최소 거래대금 (억원)"},
                "desc": {"en": "Minimum 24h trading volume in 억 KRW", "ko": "이 이상 거래대금인 코인만 분석"},
                "type": "number", "min": 1, "max": 500, "step": 1,
            },
            "use_chart_analyzer": {
                "label": {"en": "Chart-Only Mode", "ko": "차트 전용 모드"},
                "desc": {"en": "Use only chart data (no news)", "ko": "뉴스 제외, 차트 데이터만 사용"},
                "type": "boolean",
            },
        },
    },
    "safety": {
        "label": {"en": "Safety", "ko": "안전 장치"},
        "params": {
            "max_trades_per_hour": {
                "label": {"en": "Max Trades/Hour", "ko": "시간당 최대 매수"},
                "desc": {"en": "Maximum buy trades per hour", "ko": "시간당 매수 횟수 제한"},
                "type": "number", "min": 1, "max": 20, "step": 1,
            },
            "consecutive_loss_cooldown_hours": {
                "label": {"en": "Loss Cooldown (hours)", "ko": "연속 손실 쿨다운 (시간)"},
                "desc": {"en": "Cooldown after 3 consecutive losses", "ko": "3연속 손실 시 쿨다운 시간"},
                "type": "number", "min": 1, "max": 72, "step": 1,
            },
        },
    },
}


def get_default_values(mode_name: str) -> dict:
    """기본 모드에서 커스텀 파라미터 기본값 추출"""
    mode = config.MODES.get(mode_name, config.MODES["MODERATE"])
    return {
        # 매수
        "buy_score_threshold": mode.get("buy_score_threshold", 72),
        "confirm_wait_sec": mode.get("confirm_wait_sec", 300),
        "fomo_block_pct": 15,
        "reentry_discount_pct": 5,
        "add_buy_drop_pct": 3,
        "cooldown_same_coin_sec": 14400,  # 4시간
        # 매도
        "sell_score_threshold": mode.get("sell_score_threshold", 38),
        "stop_loss_pct": abs(mode.get("stop_loss_pct", -0.05)) * 100,
        "take_profit_pct": mode.get("take_profit_pct", 0.10) * 100,
        "trailing_stop_pct": mode.get("trailing_stop_pct", 0.04) * 100,
        "stale_hours": 24,
        # 자금
        "max_invest_ratio": mode.get("max_invest_ratio", 0.60) * 100,
        "per_coin_max_ratio": mode.get("per_coin_max_ratio", 0.35) * 100,
        "cash_reserve_pct": 20,
        "split_buy_count": mode.get("split_buy_count", 3),
        "split_sell_count": mode.get("split_sell_count", 2),
        # 분석
        "check_interval_sec": mode.get("check_interval_sec", 60),
        "max_coins": mode.get("max_coins", 30),
        "min_daily_volume_krw": mode.get("min_daily_volume_krw", 2_000_000_000) / 100_000_000,  # 억 단위
        "use_chart_analyzer": mode.get("use_chart_analyzer", False),
        # 안전
        "max_trades_per_hour": 5,
        "consecutive_loss_cooldown_hours": 24,
    }


def profile_to_mode_config(profile: dict, base_mode: str = "MODERATE") -> dict:
    """커스텀 프로필을 mode_config 형태로 변환"""
    base = deepcopy(config.MODES.get(base_mode, config.MODES["MODERATE"]))
    p = profile.get("params", profile)

    base["buy_score_threshold"] = p.get("buy_score_threshold", base["buy_score_threshold"])
    base["sell_score_threshold"] = p.get("sell_score_threshold", base["sell_score_threshold"])
    base["confirm_wait_sec"] = p.get("confirm_wait_sec", base.get("confirm_wait_sec", 300))
    base["stop_loss_pct"] = -abs(p.get("stop_loss_pct", 5)) / 100
    base["take_profit_pct"] = p.get("take_profit_pct", 10) / 100
    base["trailing_stop_pct"] = p.get("trailing_stop_pct", 4) / 100
    base["max_invest_ratio"] = p.get("max_invest_ratio", 60) / 100
    base["per_coin_max_ratio"] = p.get("per_coin_max_ratio", 35) / 100
    base["split_buy_count"] = p.get("split_buy_count", 3)
    base["split_sell_count"] = p.get("split_sell_count", 2)
    base["check_interval_sec"] = p.get("check_interval_sec", 60)
    base["max_coins"] = p.get("max_coins", 30)
    base["min_daily_volume_krw"] = p.get("min_daily_volume_krw", 20) * 100_000_000
    base["use_chart_analyzer"] = p.get("use_chart_analyzer", False)
    base["name"] = profile.get("name", "Custom")

    # 커스텀 전용 파라미터 (risk_manager에서 사용)
    base["fomo_block_pct"] = p.get("fomo_block_pct", 15) / 100
    base["reentry_discount_pct"] = p.get("reentry_discount_pct", 5) / 100
    base["add_buy_drop_pct"] = p.get("add_buy_drop_pct", 3) / 100
    base["cooldown_same_coin_sec"] = p.get("cooldown_same_coin_sec", 14400)
    base["cash_reserve_pct"] = p.get("cash_reserve_pct", 20) / 100
    base["max_trades_per_hour"] = p.get("max_trades_per_hour", 5)
    base["consecutive_loss_cooldown_hours"] = p.get("consecutive_loss_cooldown_hours", 24)
    base["stale_hours"] = p.get("stale_hours", 24)

    return base


class ProfileManager:
    """커스텀 프로필 CRUD"""

    def __init__(self):
        self.profiles: dict[str, dict] = {}
        self._load()

    def _load(self):
        if PROFILES_FILE.exists():
            try:
                with open(PROFILES_FILE) as f:
                    self.profiles = json.load(f)
                logger.info(f"프로필 로드: {len(self.profiles)}개")
            except Exception as e:
                logger.warning(f"프로필 로드 실패: {e}")

    def _save(self):
        try:
            with open(PROFILES_FILE, "w") as f:
                json.dump(self.profiles, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"프로필 저장 실패: {e}")

    def list_profiles(self) -> list[dict]:
        return [
            {"id": k, "name": v.get("name", k), "base_mode": v.get("base_mode", "MODERATE")}
            for k, v in self.profiles.items()
        ]

    def get_profile(self, profile_id: str) -> dict | None:
        return self.profiles.get(profile_id)

    def save_profile(self, profile_id: str, data: dict):
        self.profiles[profile_id] = data
        self._save()
        logger.info(f"프로필 저장: {profile_id} ({data.get('name', '')})")

    def delete_profile(self, profile_id: str) -> bool:
        if profile_id in self.profiles:
            del self.profiles[profile_id]
            self._save()
            return True
        return False

    def get_mode_config(self, profile_id: str) -> dict | None:
        profile = self.get_profile(profile_id)
        if not profile:
            return None
        return profile_to_mode_config(profile, profile.get("base_mode", "MODERATE"))
