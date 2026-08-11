"""Central configuration for the trading core."""
import os
import logging
from dataclasses import dataclass, field
from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger("config")


@dataclass
class Config:
    # Exchange
    bitget_api_key: str = os.getenv("BITGET_API_KEY", "")
    bitget_api_secret: str = os.getenv("BITGET_API_SECRET", "")
    bitget_passphrase: str = os.getenv("BITGET_API_PASSPHRASE", "")
    demo: bool = os.getenv("BITGET_DEMO", "true").lower() == "true"

    # Symbols + timeframe
    symbols: list = field(default_factory=lambda: ["BTC/USDT", "ETH/USDT", "SOL/USDT"])
    timeframe: str = "1m"
    lookback_bars: int = 300

    # Risk
    starting_capital: float = 100_000.0
    max_risk_per_trade: float = 0.02      # 2% of equity
    max_total_exposure: float = 0.60      # 60% deployed
    max_drawdown: float = 0.15            # halt at 15% DD
    leverage_cap: float = 5.0
    atr_stop_mult: float = 1.5
    atr_target_mult: float = 2.2

    # Agent cycle
    cycle_seconds: int = 45
    exit_check_seconds: int = 4
    min_confidence: float = 0.40          # reject trades below this confidence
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

    # Cloud LLMs
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    deepseek_api_key: str = os.getenv("DEEPSEEK_API_KEY", "")
    deepseek_model: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

    # Modes
    paper: bool = os.getenv("PAPER_MODE", "true").lower() == "true"
    model_dir: str = os.getenv("MODEL_DIR", "./models/saved")

    # News scraping
    news_cache_ttl: int = int(os.getenv("NEWS_CACHE_TTL", "120"))  # seconds
    news_max_headlines: int = int(os.getenv("NEWS_MAX_HEADLINES", "10"))
    news_refresh_interval: int = 120      # background refresh interval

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
    elif cfg.llm_provider == "deepseek":
        llm_info = f"DeepSeek ({cfg.deepseek_model})"
    elif cfg.llm_provider == "openai":
        llm_info = f"OpenAI ({cfg.llm_model})"
    elif cfg.llm_provider == "none":
        llm_info = "None (smart lexicon only)"
    print(f"  LLM provider  : {llm_info}")
    print(f"  Symbols       : {', '.join(cfg.symbols)}")
    print(f"  Timeframe     : {cfg.timeframe}")
    print(f"  Starting cap  : ${cfg.starting_capital:,.0f}")
    print(f"  Max risk/trade: {cfg.max_risk_per_trade*100:.0f}%")
    print(f"  Max drawdown  : {cfg.max_drawdown*100:.0f}%")
    print("=" * 60)
