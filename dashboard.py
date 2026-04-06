"""
트레이딩 봇 웹 대시보드 — FastAPI 백엔드

실행: python dashboard.py
접속: http://localhost:8000 (또는 폰에서 http://{맥IP}:8000)
"""

import threading
import time
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
import uvicorn

import config
from trader import Trader
from profiles import ProfileManager, PARAM_SCHEMA, get_default_values, profile_to_mode_config

# ── 로깅 ──
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)-7s %(name)-12s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# ── FastAPI ──
app = FastAPI(title="Crypto Trading Bot")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

# ── 프로필 매니저 ──
profile_mgr = ProfileManager()

# ── 봇 상태 ──
# ── API 캐시 (Upbit 호출 제한 방지) ──
_cache = {"data": {}, "time": {}}
CACHE_TTL = 15  # 15초 캐시

def cached_api(key, fetch_fn):
    """API 결과를 15초간 캐시"""
    now = time.time()
    if key in _cache["time"] and (now - _cache["time"][key]) < CACHE_TTL:
        return _cache["data"][key]
    result = fetch_fn()
    _cache["data"][key] = result
    _cache["time"][key] = now
    return result

bot_state = {
    "trader": None,
    "thread": None,
    "running": False,
    "mode": "CHART_ONLY",
    "dry_run": True,
    "scan_results": [],
    "last_scan_time": 0,
    "trade_history": [],
}


def get_or_create_trader(mode: str = None, dry_run: bool = None) -> Trader:
    """트레이더 인스턴스 가져오기/생성"""
    if mode is None:
        mode = bot_state["mode"]
    if dry_run is None:
        dry_run = bot_state["dry_run"]

    if bot_state["trader"] is None or bot_state["trader"].mode_name != mode:
        bot_state["trader"] = Trader(mode_name=mode, dry_run=dry_run)
    return bot_state["trader"]


def bot_loop():
    """백그라운드 봇 루프"""
    trader = bot_state["trader"]
    if trader is None:
        return

    while bot_state["running"] and trader.is_running:
        try:
            trader.run_cycle()
            # sleep을 1초 단위로 분할 — 중간에 stop 감지
            interval = trader.mode_config["check_interval_sec"]
            for _ in range(interval):
                if not bot_state["running"]:
                    break
                time.sleep(1)
        except Exception as e:
            logger.error(f"봇 루프 오류: {e}", exc_info=True)
            time.sleep(5)

    logger.info("봇 루프 종료")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  페이지
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@app.get("/")
async def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  API 엔드포인트
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@app.get("/api/status")
async def get_status():
    trader = bot_state.get("trader")
    return {
        "running": bot_state["running"],
        "mode": bot_state["mode"],
        "dry_run": bot_state["dry_run"],
        "mode_name": config.MODES.get(bot_state["mode"], {}).get("name", ""),
        "cycle_count": trader.cycle_count if trader else 0,
        "position_count": len(trader.risk.positions) if trader else 0,
        "available_modes": {k: v["name"] for k, v in config.MODES.items()},
    }


@app.get("/api/balance")
async def get_balance():
    trader = get_or_create_trader()
    return cached_api("balance", lambda: trader.get_balance())


def _fetch_portfolio():
    """실제 업비트 보유 현황 직접 조회 (내부)"""
    import pyupbit as _pyupbit
    trader = get_or_create_trader()

    holdings = []
    total_invested = 0
    total_current = 0

    try:
        upbit_api = trader.upbit
        if upbit_api is None and config.UPBIT_ACCESS_KEY and config.UPBIT_SECRET_KEY:
            upbit_api = _pyupbit.Upbit(config.UPBIT_ACCESS_KEY, config.UPBIT_SECRET_KEY)

        if upbit_api:
            balances = upbit_api.get_balances()
            # 보유 코인 티커 한번에 조회 (API 1회)
            coin_tickers = []
            coin_data = []
            for b in balances:
                if b["currency"] == "KRW":
                    continue
                qty = float(b.get("balance", 0))
                if qty <= 0:
                    continue
                ticker = f"KRW-{b['currency']}"
                coin_tickers.append(ticker)
                coin_data.append(b)

            # 현재가 한번에 조회 (API 1회)
            prices = trader.market.get_current_price(coin_tickers) if coin_tickers else {}

            for b in coin_data:
                ticker = f"KRW-{b['currency']}"
                qty = float(b.get("balance", 0))
                avg_price = float(b.get("avg_buy_price", 0))
                current_price = prices.get(ticker, avg_price)
                invested = qty * avg_price
                current_value = qty * current_price
                pnl_krw = current_value - invested
                pnl_pct = (current_price - avg_price) / avg_price if avg_price > 0 else 0

                total_invested += invested
                total_current += current_value

                holdings.append({
                    "ticker": ticker,
                    "avg_price": avg_price,
                    "current_price": current_price,
                    "quantity": qty,
                    "invested": invested,
                    "current_value": current_value,
                    "pnl_pct": pnl_pct,
                    "pnl_krw": pnl_krw,
                })

        holdings.sort(key=lambda x: abs(x["pnl_krw"]), reverse=True)
    except Exception as e:
        logger.error(f"포트폴리오 조회 실패: {e}")

    total_pnl = total_current - total_invested
    realized_pnl = trader.risk.daily_pnl
    daily_total = realized_pnl + total_pnl

    return {
        "holdings": holdings,
        "total_invested": total_invested,
        "total_current": total_current,
        "total_pnl_krw": total_pnl,
        "total_pnl_pct": total_pnl / total_invested if total_invested > 0 else 0,
        "daily_pnl": daily_total,
        "daily_realized": realized_pnl,
        "daily_unrealized": total_pnl,
        "position_count": len(holdings),
    }


@app.get("/api/portfolio")
async def get_portfolio():
    return cached_api("portfolio", _fetch_portfolio)


def _clean_scan_results(results: list) -> list:
    """스캔 결과에서 JSON 직렬화 불가 객체 제거"""
    clean = []
    for r in results:
        item = {k: v for k, v in r.items() if k not in ("raw_indicators", "indicators", "score_result")}
        if "indicators" in r and isinstance(r["indicators"], dict):
            item["indicators"] = {
                k: float(v) if hasattr(v, '__float__') else v
                for k, v in r["indicators"].items()
                if not hasattr(v, 'iloc')
            }
        clean.append(item)
    return clean


@app.get("/api/scan")
async def get_scan(force: bool = False):
    """
    스캔 결과 조회.
    봇이 돌아가면 봇의 최근 스캔 결과 반환 (API 호출 없음).
    봇이 안 돌아가거나 force=true면 직접 스캔.
    """
    trader = get_or_create_trader()

    # 봇이 돌아가고 있고, 스캔 결과가 있으면 그걸 반환 (API 절약)
    if bot_state["running"] and trader.last_scan_results and not force:
        clean = _clean_scan_results(trader.last_scan_results)
        return {"results": clean, "count": len(clean), "source": "bot_cycle"}

    # 직접 스캔
    mode_config = trader.mode_config
    use_chart = mode_config.get("use_chart_analyzer", False)
    tickers = trader.market.get_top_volume_tickers(mode_config, max_count=20)
    results = []

    for ticker in tickers:
        try:
            if use_chart:
                score = trader.chart_scorer.calculate_score(ticker, mode_config)
            else:
                score = trader.scorer.calculate_total_score(ticker, mode_config)
            results.append(score)
            time.sleep(0.3)
        except Exception as e:
            logger.warning(f"스캔 오류 [{ticker}]: {e}")

    results.sort(key=lambda x: x["total_score"], reverse=True)
    clean = _clean_scan_results(results)
    return {"results": clean, "count": len(clean), "source": "manual"}


@app.get("/api/trades")
async def get_trades():
    trader = get_or_create_trader()
    return {
        "trade_log": trader.risk.trade_log[-30:],
        "sell_log": trader.risk.sell_log,
        "consecutive_losses": trader.risk.consecutive_losses,
        "daily_pnl": trader.risk.daily_pnl,
    }


@app.get("/api/daily-history")
async def get_daily_history():
    import datetime
    trader = get_or_create_trader()
    history = dict(trader.risk.daily_history)
    # 오늘 데이터 추가
    today = datetime.datetime.now().strftime("%Y-%m-%d")
    today_trades = len([t for t in trader.risk.trade_log
                        if time.time() - t.get("time", 0) < 86400])
    history[today] = {
        "pnl": round(trader.risk.daily_pnl, 0),
        "trades": today_trades,
    }
    # 날짜순 정렬
    sorted_history = dict(sorted(history.items(), reverse=True))
    return {"history": sorted_history}


@app.get("/api/smart-rules")
async def get_smart_rules():
    trader = get_or_create_trader()
    rm = trader.risk
    now = time.time()

    cooldown_active = now < rm.loss_cooldown_until
    cooldown_remaining = max(0, int((rm.loss_cooldown_until - now) / 60)) if cooldown_active else 0

    trades_today = len([t for t in rm.trade_log if t["action"] == "buy" and now - t["time"] < 86400])
    trades_hour = len([t for t in rm.trade_log if t["action"] == "buy" and now - t["time"] < 3600])

    return {
        "consecutive_losses": rm.consecutive_losses,
        "loss_cooldown_active": cooldown_active,
        "loss_cooldown_remaining_min": cooldown_remaining,
        "trades_today": trades_today,
        "trades_today_limit": "unlimited",
        "trades_hour": trades_hour,
        "trades_hour_limit": 5,
        "sell_log_count": len(rm.sell_log),
    }


@app.get("/api/watchlist")
async def get_watchlist():
    trader = get_or_create_trader()
    now = time.time()
    confirm_wait = trader.confirm_wait

    items = []
    for ticker, info in trader.watchlist.items():
        elapsed = now - info["first_seen"]
        remaining = max(0, confirm_wait - elapsed)
        progress = min(100, (elapsed / confirm_wait) * 100)
        items.append({
            "ticker": ticker,
            "first_score": round(info["first_score"], 1),
            "current_score": round(info["last_score"], 1),
            "checks": info["checks"],
            "elapsed_sec": int(elapsed),
            "remaining_sec": int(remaining),
            "progress_pct": round(progress, 1),
            "confirmed": remaining <= 0,
        })

    items.sort(key=lambda x: x["progress_pct"], reverse=True)
    return {"watchlist": items, "confirm_wait_sec": confirm_wait}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  프로필 API
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@app.get("/api/profiles")
async def list_profiles():
    return {
        "profiles": profile_mgr.list_profiles(),
        "builtin_modes": list(config.MODES.keys()),
    }


@app.get("/api/profiles/schema")
async def get_profile_schema():
    return {"schema": PARAM_SCHEMA}


@app.get("/api/profiles/defaults/{mode}")
async def get_defaults(mode: str):
    if mode not in config.MODES:
        return JSONResponse(status_code=400, content={"error": f"Unknown mode: {mode}"})
    return {"mode": mode, "params": get_default_values(mode)}


@app.get("/api/profiles/{profile_id}")
async def get_profile(profile_id: str):
    profile = profile_mgr.get_profile(profile_id)
    if not profile:
        return JSONResponse(status_code=404, content={"error": "Profile not found"})
    return profile


@app.post("/api/profiles/{profile_id}")
async def save_profile(profile_id: str, data: dict):
    profile_mgr.save_profile(profile_id, data)
    return {"status": "saved", "id": profile_id}


@app.delete("/api/profiles/{profile_id}")
async def delete_profile(profile_id: str):
    if profile_mgr.delete_profile(profile_id):
        return {"status": "deleted"}
    return JSONResponse(status_code=404, content={"error": "Profile not found"})


@app.post("/api/profiles/{profile_id}/apply")
async def apply_profile(profile_id: str):
    """커스텀 프로필을 현재 봇에 적용"""
    mode_config = profile_mgr.get_mode_config(profile_id)
    if not mode_config:
        return JSONResponse(status_code=404, content={"error": "Profile not found"})

    was_running = bot_state["running"]
    if was_running:
        bot_state["running"] = False
        time.sleep(2)

    # 커스텀 모드 config를 MODES에 임시 등록
    config.MODES["CUSTOM"] = mode_config
    bot_state["mode"] = "CUSTOM"
    bot_state["trader"] = Trader(mode_name="CUSTOM", dry_run=bot_state["dry_run"])

    if was_running:
        bot_state["running"] = True
        thread = threading.Thread(target=bot_loop, daemon=True)
        thread.start()
        bot_state["thread"] = thread

    return {"status": "applied", "profile": profile_id, "name": mode_config.get("name", "Custom")}


@app.post("/api/start")
async def start_bot(mode: str = None, dry_run: bool = True):
    if bot_state["running"]:
        return {"status": "already_running"}

    if mode:
        bot_state["mode"] = mode
    bot_state["dry_run"] = dry_run
    bot_state["trader"] = Trader(mode_name=bot_state["mode"], dry_run=dry_run)
    bot_state["trader"].sync_positions_with_upbit()
    bot_state["running"] = True

    thread = threading.Thread(target=bot_loop, daemon=True)
    thread.start()
    bot_state["thread"] = thread

    logger.info(f"봇 시작: {bot_state['mode']} | dry_run={dry_run}")
    return {"status": "started", "mode": bot_state["mode"], "dry_run": dry_run}


@app.post("/api/stop")
async def stop_bot():
    if not bot_state["running"]:
        return {"status": "not_running"}

    bot_state["running"] = False
    if bot_state["trader"]:
        bot_state["trader"].is_running = False
        bot_state["trader"].stop()
    logger.info("봇 중지 요청됨")
    return {"status": "stopped"}


@app.post("/api/mode")
async def change_mode(mode: str):
    if mode not in config.MODES:
        return JSONResponse(status_code=400, content={"error": f"유효하지 않은 모드: {mode}"})

    was_running = bot_state["running"]
    if was_running:
        bot_state["running"] = False
        time.sleep(2)

    bot_state["mode"] = mode
    bot_state["trader"] = Trader(mode_name=mode, dry_run=bot_state["dry_run"])

    if was_running:
        bot_state["running"] = True
        thread = threading.Thread(target=bot_loop, daemon=True)
        thread.start()
        bot_state["thread"] = thread

    return {"status": "mode_changed", "mode": mode, "name": config.MODES[mode]["name"]}


if __name__ == "__main__":
    print(f"""
╔══════════════════════════════════════════╗
║     Crypto Trading Bot Dashboard         ║
╠══════════════════════════════════════════╣
║  http://localhost:8080                   ║
║  같은 WiFi에서 폰 접속:                   ║
║  http://$(curl -s ifconfig.me):8000      ║
╚══════════════════════════════════════════╝
""")
    uvicorn.run(app, host="0.0.0.0", port=5555)
