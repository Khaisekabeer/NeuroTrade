"""Central configuration for the trading core."""
import os
import logging
from dataclasses import dataclass, field
from dotenv import load_dotenv

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(_BACKEND_DIR, ".env"))
load_dotenv()

log = logging.getLogger("config")


def _resolve_model_dir() -> str:
    raw = os.getenv("MODEL_DIR", "./models/saved")
    if os.path.isabs(raw):
        return raw
    return os.path.normpath(os.path.join(_BACKEND_DIR, raw))


SUPPORTED_TIMEFRAMES = ["1m", "5m", "15m", "1h", "4h", "1d"]

# Adaptive execution profile per timeframe so switching interval synchronizes the entire system
TIMEFRAME_PROFILES: dict[str, dict] = {
    "1m":  {"cycle_seconds": 25,  "min_hold_seconds": 90,    "min_stop_pct": 0.0020, "tv_interval": "1",   "style": "Scalping (1m)"},
    "5m":  {"cycle_seconds": 45,  "min_hold_seconds": 300,   "min_stop_pct": 0.0040, "tv_interval": "5",   "style": "Intraday (5m)"},
    "15m": {"cycle_seconds": 60,  "min_hold_seconds": 900,   "min_stop_pct": 0.0060, "tv_interval": "15",  "style": "Intraday Swing (15m)"},
    "1h":  {"cycle_seconds": 120, "min_hold_seconds": 3600,  "min_stop_pct": 0.0080, "tv_interval": "60",  "style": "Swing (1h)"},
    "4h":  {"cycle_seconds": 180, "min_hold_seconds": 14400, "min_stop_pct": 0.0100, "tv_interval": "240", "style": "Positional (4h)"},
    "1d":  {"cycle_seconds": 300, "min_hold_seconds": 86400, "min_stop_pct": 0.0150, "tv_interval": "D",   "style": "Daily Portfolio (1d)"},
}


@dataclass
class Config:
    # Exchange
    bitget_api_key: str = os.getenv("BITGET_API_KEY", "")
    bitget_api_secret: str = os.getenv("BITGET_API_SECRET", "")
    bitget_passphrase: str = os.getenv("BITGET_API_PASSPHRASE", "")
    demo: bool = os.getenv("BITGET_DEMO", "true").lower() == "true"

    # Symbols + timeframe (default 5m to match trained 5m models!)
    symbols: list = field(default_factory=lambda: ["BTC/USDT", "ETH/USDT", "SOL/USDT"])
    timeframe: str = os.getenv("TIMEFRAME", "5m")
    lookback_bars: int = 300

    # Risk & Fail-Closed Safeguards
    starting_capital: float = 100_000.0
    max_risk_per_trade: float = 0.02      # 2% of equity
    max_total_exposure: float = 0.60      # 60% deployed
    max_drawdown: float = 0.15            # halt at 15% peak-to-trough DD
    max_daily_loss_pct: float = float(os.getenv("MAX_DAILY_LOSS_PCT", "0.05"))  # halt new opens at -5% daily loss
    max_data_staleness_mult: float = float(os.getenv("MAX_DATA_STALENESS_MULT", "3.0"))  # fail-closed if candle age > 3x TF
    max_consecutive_feed_errors: int = int(os.getenv("MAX_CONSECUTIVE_FEED_ERRORS", "3"))
    reconcile_interval_seconds: int = int(os.getenv("RECONCILE_INTERVAL_SECONDS", "60"))
    leverage_cap: float = 5.0
    atr_stop_mult: float = 1.5
    atr_target_mult: float = 2.2

    # Position exit protection (prevents winners near TP from reversing into losses)
    breakeven_trigger_r: float = float(os.getenv("BREAKEVEN_TRIGGER_R", "0.85"))
    breakeven_fee_buffer_pct: float = float(os.getenv("BREAKEVEN_FEE_BUFFER_PCT", "0.0018"))
    trailing_trigger_r: float = float(os.getenv("TRAILING_TRIGGER_R", "1.25"))
    trailing_stop_r: float = float(os.getenv("TRAILING_STOP_R", "0.55"))
    min_flip_confidence: float = float(os.getenv("MIN_FLIP_CONFIDENCE", "0.62"))

    # Agent cycle
    cycle_seconds: int = 45
    exit_check_seconds: int = 4
    min_confidence: float = 0.35          # reject trades below this confidence
    min_hold_seconds: int = 300           # minimum hold time before FLAT close

    # LLM Provider
    # Options:
    #   'ollama'   — local Llama 3 / any Ollama model (FREE, offline, default)
    #   'deepseek' — DeepSeek cloud API (FREE $0.50 credit)
    #   'openai'   — OpenAI API (paid, most reliable)
    #   'none'     — smart lexicon only, no LLM calls
    llm_provider: str = os.getenv("LLM_PROVIDER", "ollama")
    llm_model: str = os.getenv("LLM_MODEL", "gpt-4o-mini")

    # Ollama (local LLM — runs on your machine, no API cost)
    ollama_url: str = os.getenv("OLLAMA_URL", "http://localhost:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "llama3.2")

    # Cloud LLMs (Gemini also acts as automatic fallback whenever GEMINI_API_KEY is set)
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    deepseek_api_key: str = os.getenv("DEEPSEEK_API_KEY", "")
    deepseek_model: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

    # LLM Cost & Token Guard
    #   'eco'        — DEFAULT: local zero-token sentiment + LLM on real trade setups (Ollama primary -> Gemini fallback)
    #   'local_only' — 100% FREE ($0): never calls cloud LLMs; uses local Ollama + quant consensus
    #   'full'       — calls LLM on changed headlines + orchestrator
    #   0 = unlimited (no daily call/token cap)
    llm_cost_mode: str = os.getenv("LLM_COST_MODE", "eco").lower().strip()
    llm_daily_call_budget: int = int(os.getenv("LLM_DAILY_CALL_BUDGET", "0"))
    llm_daily_token_budget: int = int(os.getenv("LLM_DAILY_TOKEN_BUDGET", "0"))
    llm_min_interval_seconds: int = int(os.getenv("LLM_MIN_INTERVAL_SECONDS", "180"))
    sentiment_cache_ttl: int = int(os.getenv("SENTIMENT_CACHE_TTL", "600"))

    # Optional self-hosted open-source SearXNG metasearch engine (e.g. http://localhost:8888)
    searxng_url: str = os.getenv("SEARXNG_URL", "").strip().rstrip("/")

    # Operational Alerting (Telegram Bot API + Optional Discord/Slack Webhook)
    telegram_bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    alert_webhook_url: str = os.getenv("ALERT_WEBHOOK_URL", "").strip()

    # Modes
    paper: bool = os.getenv("PAPER_MODE", "true").lower() == "true"
    model_dir: str = field(default_factory=_resolve_model_dir)

    # News scraping
    news_cache_ttl: int = int(os.getenv("NEWS_CACHE_TTL", "300"))  # seconds
    news_max_headlines: int = int(os.getenv("NEWS_MAX_HEADLINES", "15"))
    news_refresh_interval: int = 300      # background refresh interval

    # Ensemble weights (orchestrator fallback)
    weights: dict = field(default_factory=lambda: {
        "sentiment": 0.20,
        "technical": 0.30,
        "ml": 0.35,
        "risk": 0.15,
    })


cfg = Config()


def log_startup():
    """Print startup banner with active configuration."""
    has_keys = bool(cfg.bitget_api_key and cfg.bitget_api_secret)
    print("=" * 60)
    print("  NeuroTrade Python Core — Configuration")
    print("=" * 60)
    print(f"  Mode          : {'PAPER (no real money)' if cfg.paper else '🔴 LIVE TRADING'}")
    print(f"  Data source   : {'Bitget REST' if has_keys else 'Yahoo Finance (fallback)'}")
    llm_info = cfg.llm_provider.upper()
    if cfg.llm_provider == "ollama":
        llm_info = f"Ollama ({cfg.ollama_model} @ {cfg.ollama_url})"
    elif cfg.llm_provider == "gemini":
        llm_info = f"Gemini ({cfg.gemini_model})"
    elif cfg.llm_provider == "deepseek":
        llm_info = f"DeepSeek ({cfg.deepseek_model})"
    elif cfg.llm_provider == "openai":
        llm_info = f"OpenAI ({cfg.llm_model})"
    elif cfg.llm_provider == "none":
        llm_info = "None (smart lexicon / weighted vote only)"
    if cfg.gemini_api_key and cfg.llm_provider not in ("gemini", "none"):
        llm_info += f" -> fallback: Gemini ({cfg.gemini_model})"
    print(f"  LLM provider  : {llm_info}")
    call_cap = f"{cfg.llm_daily_call_budget} calls" if cfg.llm_daily_call_budget > 0 else "unlimited calls"
    tok_cap = f"{cfg.llm_daily_token_budget:,} tok/day" if cfg.llm_daily_token_budget > 0 else "unlimited tok/day"
    print(f"  LLM cost mode : {cfg.llm_cost_mode.upper()} (budget: {call_cap} / {tok_cap})")
    if cfg.searxng_url:
        print(f"  SearXNG       : {cfg.searxng_url}")
    print(f"  Symbols       : {', '.join(cfg.symbols)}")
    print(f"  Timeframe     : {cfg.timeframe}")
    print(f"  Starting cap  : ${cfg.starting_capital:,.0f}")
    print(f"  Max risk/trade: {cfg.max_risk_per_trade*100:.0f}%")
    print(f"  Max drawdown  : {cfg.max_drawdown*100:.0f}%")
    print("=" * 60)
