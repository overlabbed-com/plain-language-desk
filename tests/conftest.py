import os
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

CLEAR_ENV = [
    "RULESET_PATH", "BAR", "AUTH_TOKEN", "AUTH_TOKENS", "ALLOW_ANONYMOUS",
    "ENABLE_UI",
    "INFERENCE_BASE_URL", "INFERENCE_MODEL", "INFERENCE_API_KEY",
    "INFERENCE_TIMEOUT", "INFERENCE_MAX_RETRIES", "INFERENCE_EXTRA_JSON",
    "INFERENCE_MAX_TOKENS", "ALLOW_INSECURE_INFERENCE", "MAX_ROUNDS",
    "IMPROVE_DEADLINE", "IMPROVE_CACHE_ENABLED", "IMPROVE_CACHE_TTL",
    "IMPROVE_CACHE_SIZE", "SCORER_TIMEOUT", "ALLOW_UNSIGNED_BUNDLES",
    "BUNDLE_TRUSTED_KEYS", "ALLOW_SCORE_ONLY", "RATE_LIMIT_PER_MINUTE",
    "MAX_CONCURRENT_SCORES", "MAX_CONCURRENT_MODEL_CALLS",
    "CONCURRENCY_QUEUE_TIMEOUT", "BATCH_MAX_DOCUMENTS",
    "PROFILES_DIR", "IMPROVE_MAX_CANDIDATES", "IMPROVE_MAX_MODEL_CALLS",
    "IMPROVE_COST_CEILING_USD", "RANKING_BASE_URL", "RANKING_MODEL",
    "RANKING_API_KEY", "RANKING_REVISION", "RANKING_TIMEOUT",
    "SEMANTIC_CHECK_ENABLED", "SEMANTIC_ENDPOINT", "SEMANTIC_BASE_URL",
    "SEMANTIC_MODEL", "SEMANTIC_REVISION", "SEMANTIC_WEIGHT_HASH",
    "SEMANTIC_WEIGHT_LICENSE", "SEMANTIC_OWNER", "SEMANTIC_APPROVAL",
    "SEMANTIC_NO_RETENTION", "SEMANTIC_TIMEOUT", "SEMANTIC_MAX_PAIRS",
    "SEMANTIC_MAX_CHARS", "SEMANTIC_MAX_PAIR_TOKENS", "SEMANTIC_MIN_COVERAGE",
    "SEMANTIC_LANGUAGE", "SEMANTIC_API_KEY",
    "GRAMMAR_CHECK_ENABLED", "GRAMMAR_AUTOFIX_ENABLED", "GRAMMAR_TIMEOUT",
    "GRAMMAR_MAX_CHARS", "GRAMMAR_LANGUAGETOOL_URL", "GRAMMAR_LANGUAGE",
    "GRAMMAR_EXPECTED_VERSION", "GRAMMAR_EXPECTED_DIGEST",
]


@pytest.fixture(autouse=True)
def clean_runtime(monkeypatch):
    for key in CLEAR_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ALLOW_ANONYMOUS", "1")
    from plain_language_desk.ruleset import clear_cache
    from plain_language_desk.runtime import reset_runtime_state
    from plain_language_desk.service import clear_improve_cache
    clear_cache()
    reset_runtime_state()
    clear_improve_cache()
    yield
    clear_cache()
    reset_runtime_state()
    clear_improve_cache()
