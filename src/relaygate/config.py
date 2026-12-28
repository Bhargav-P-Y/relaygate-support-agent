"""Runtime configuration, paths, budgets, and model pricing."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DOCS_DIR = PROJECT_ROOT / "docs"
SKILLS_DIR = PROJECT_ROOT / "skills"
DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_DB_PATH = DATA_DIR / "relaygate.db"
EVALS_DIR = PROJECT_ROOT / "evals"
EVAL_RESULTS_DIR = EVALS_DIR / "results"
DEFAULT_AUTO_CREDIT_CAP_USD = 500.0

# Standard Anthropic API per-1M-token pricing (USD) for cost telemetry.
MODEL_PRICING_PER_MTOK: dict[str, dict[str, float]] = {
    "claude-haiku-4-5": {
        "input": 1.00,
        "output": 5.00,
        "cache_write": 1.25,
        "cache_read": 0.10,
    },
    "claude-sonnet-4-6": {
        "input": 3.00,
        "output": 15.00,
        "cache_write": 3.75,
        "cache_read": 0.30,
    },
}


def load_env_files() -> None:
    """Load local repo .env without overriding already-exported env vars."""
    local_env = PROJECT_ROOT / ".env"
    if local_env.exists():
        load_dotenv(local_env, override=False)


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_creation_input_tokens: int = 0,
    cache_read_input_tokens: int = 0,
) -> float:
    """Estimate USD cost for a single Messages API response."""
    pricing = MODEL_PRICING_PER_MTOK.get(model)
    if pricing is None:
        for prefix, p in MODEL_PRICING_PER_MTOK.items():
            if model.startswith(prefix):
                pricing = p
                break
    if pricing is None:
        pricing = MODEL_PRICING_PER_MTOK["claude-sonnet-4-6"]

    cost = (
        max(0, input_tokens) * pricing["input"]
        + max(0, output_tokens) * pricing["output"]
        + max(0, cache_creation_input_tokens) * pricing["cache_write"]
        + max(0, cache_read_input_tokens) * pricing["cache_read"]
    ) / 1_000_000
    return round(cost, 6)


@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str | None = field(repr=False)
    default_model: str
    complex_model: str
    judge_model: str
    forced_model: str | None
    max_turns: int
    max_tool_calls: int
    max_run_cost_usd: float
    auto_credit_cap_usd: float
    db_path: Path
    docs_dir: Path
    skills_dir: Path

    @classmethod
    def from_env(cls, db_path: Path | None = None) -> Settings:
        load_env_files()
        raw_forced = os.getenv("CLAUDE_MODEL", "").strip() or None
        raw_key = os.getenv("ANTHROPIC_API_KEY", "").strip() or None
        raw_db_path = os.getenv("RELAYGATE_DB_PATH", "").strip()

        max_turns = int(os.getenv("MAX_TURNS", "8"))
        max_tool_calls = int(os.getenv("MAX_TOOL_CALLS", "12"))
        max_run_cost_usd = float(os.getenv("MAX_RUN_COST_USD", "0.25"))
        auto_credit_cap_usd = float(
            os.getenv("AUTO_CREDIT_CAP_USD", str(DEFAULT_AUTO_CREDIT_CAP_USD))
        )

        if max_turns < 1 or max_tool_calls < 1:
            raise ValueError("MAX_TURNS and MAX_TOOL_CALLS must be >= 1.")
        if not math.isfinite(max_run_cost_usd) or max_run_cost_usd <= 0:
            raise ValueError("MAX_RUN_COST_USD must be a finite positive number.")
        if not math.isfinite(auto_credit_cap_usd) or auto_credit_cap_usd < 0:
            raise ValueError("AUTO_CREDIT_CAP_USD must be a finite non-negative number.")

        return cls(
            anthropic_api_key=raw_key,
            default_model=os.getenv("CLAUDE_DEFAULT_MODEL", "claude-haiku-4-5").strip(),
            complex_model=os.getenv("CLAUDE_COMPLEX_MODEL", "claude-sonnet-4-6").strip(),
            judge_model=os.getenv("CLAUDE_JUDGE_MODEL", "claude-haiku-4-5").strip(),
            forced_model=raw_forced,
            max_turns=max_turns,
            max_tool_calls=max_tool_calls,
            max_run_cost_usd=max_run_cost_usd,
            auto_credit_cap_usd=auto_credit_cap_usd,
            db_path=db_path or (Path(raw_db_path) if raw_db_path else DEFAULT_DB_PATH),
            docs_dir=DOCS_DIR,
            skills_dir=SKILLS_DIR,
        )
