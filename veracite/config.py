"""Central configuration. Every tunable lives here and can be overridden by environment variables or a .env file."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # dotenv is optional at runtime
    pass

ROOT = Path(__file__).resolve().parent.parent


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _i(name: str, default: int) -> int:
    return int(os.getenv(name, default))


@dataclass
class Settings:
    # --- paths
    corpus_dir: Path = ROOT / "corpus"
    prompts_dir: Path = ROOT / "prompts"
    cassette_dir: Path = ROOT / "cassettes"
    reports_dir: Path = ROOT / "reports"
    log_path: Path = ROOT / "logs" / "audit.jsonl"
    review_db_path: Path = Path(os.getenv("VERACITE_REVIEW_DB_PATH", str(ROOT / "veracite_reviews.sqlite3")))

    # --- LLM provider
    provider: str = os.getenv("VERACITE_PROVIDER", "gemini")          # gemini | openai_compat | scripted
    model: str = os.getenv("VERACITE_MODEL", "gemini-3.5-flash-lite")  # low-latency extraction and review
    gemini_api_version: str = os.getenv("VERACITE_GEMINI_API_VERSION", "v1beta")
    thinking_level: str = os.getenv("VERACITE_THINKING_LEVEL", "LOW").strip().upper()   # LOW keeps latency demo-grade
    env: str = os.getenv("VERACITE_ENV", "production")                 # demo enables fault injection; anything else disables it
    gemini_api_key: str | None = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    openai_base_url: str | None = os.getenv("OPENAI_BASE_URL")         # e.g. https://api.groq.com/openai/v1
    openai_api_key: str | None = os.getenv("OPENAI_API_KEY")
    temperature: float = _f("VERACITE_TEMPERATURE", 0.0)
    llm_timeout_s: float = _f("VERACITE_LLM_TIMEOUT_S", 60)
    llm_connect_timeout_s: float = _f("VERACITE_LLM_CONNECT_TIMEOUT_S", 5)
    llm_read_timeout_s: float = _f("VERACITE_LLM_READ_TIMEOUT_S", 20)
    llm_budget_s: float = _f("VERACITE_LLM_BUDGET_S", 40)
    llm_max_retries: int = _i("VERACITE_LLM_MAX_RETRIES", 1)  # one retry after the initial request
    llm_max_output_tokens: int = _i("VERACITE_LLM_MAX_OUTPUT_TOKENS", 1600)
    llm_max_calls: int = _i("VERACITE_LLM_MAX_CALLS", 4)
    max_tool_rounds: int = _i("VERACITE_MAX_TOOL_ROUNDS", 1)
    prompt_version: str = os.getenv("VERACITE_PROMPT_VERSION", "v2")
    cache_mode: str = os.getenv("VERACITE_CACHE", "off")               # off | demo | auto | record | replay

    # --- pricing (USD per 1M tokens). Free tier costs $0; these let you estimate a paid tier.
    #     Set them from the provider's current pricing page; defaults are placeholders, not quotes.
    price_in_per_m: float = _f("VERACITE_PRICE_IN_PER_M", 0.30)
    price_out_per_m: float = _f("VERACITE_PRICE_OUT_PER_M", 2.50)

    # --- chunking
    chunk_max_tokens: int = _i("VERACITE_CHUNK_MAX_TOKENS", 220)
    chunk_overlap_sentences: int = _i("VERACITE_CHUNK_OVERLAP_SENTENCES", 1)

    # --- retrieval
    retriever: str = os.getenv("VERACITE_RETRIEVER", "hybrid")         # bm25 | dense | hybrid
    top_k: int = _i("VERACITE_TOP_K", 6)
    top_k_chart: int = _i("VERACITE_TOP_K_CHART", 5)     # patient-scoped queries: chart sections
    top_k_policy: int = _i("VERACITE_TOP_K_POLICY", 3)   # patient-scoped queries: policy sections
    rrf_k: int = _i("VERACITE_RRF_K", 60)
    context_token_budget: int = _i("VERACITE_CONTEXT_TOKEN_BUDGET", 1800)
    # evidence gate: abstain before calling the LLM when the evidence is too weak
    gate_min_coverage: float = _f("VERACITE_GATE_MIN_COVERAGE", 0.34)
    gate_min_dense: float = _f("VERACITE_GATE_MIN_DENSE", 0.12)

    # --- tools
    tool_timeout_s: float = _f("VERACITE_TOOL_TIMEOUT_S", 2.0)

    # --- failure injection (comma-separated): malformed_json, schema_violation, rate_limit,
    #     provider_timeout, tool_timeout, tool_error. Off by default. Never enable in production.
    chaos: set[str] = field(default_factory=lambda: {c.strip() for c in os.getenv("VERACITE_CHAOS", "").split(",") if c.strip()})


settings = Settings()
