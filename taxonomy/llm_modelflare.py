"""Modelflare client: the Anthropic-compatible gateway that serves Task C.

    from taxonomy.llm_modelflare import ask, client, cost

    out = ask(client(), system=[...], user="...", schema={...})    # one streamed request
    out["text"]     # the answer, JSON constrained by the API to `schema`
    out["usage"]    # input, output, cache read and cache write tokens (5-minute and 1-hour entries)
    cost(out["usage"])

Modelflare (https://modelflare.dev) serves the Claude models on the Anthropic Messages API. Measured
on 2026-12-23 with claude-sonnet-5-6:
- the key of MODELFLARE_API_KEY is accepted as x-api-key and as Authorization: Bearer; the client
  sends it as both, which also keeps an ANTHROPIC_AUTH_TOKEN of the calling shell out of the request;
- prompt caching works, 1-hour entries included, and the usage block reports cache reads, cache
  writes and the split of the writes between the 5-minute and the 1-hour entries;
- every request reads its cached prefix and writes about 2.5% of it again as a 5-minute entry
  (36K tokens with the 1.47M-token corpus): a fixed overhead of the gateway, not of the request;
- structured outputs (output_config.format with a json_schema and enums) and the server-side refusal
  fallback (betas=["server-side-fallback-2026-07-01"], fallbacks="default") are accepted;
- count_tokens is not served (404), so token counts are estimates from characters.

MODELFLARE_API_KEY and MODELFLARE_BASE_URL are read from the repo-root .env (gitignored).
"""
from __future__ import annotations

import os
import time

from dotenv import load_dotenv

from taxonomy.settings import ROOT

BASE_URL = os.environ.get("MODELFLARE_BASE_URL", "https://modelflare.dev")
DEFAULT_MODEL = "claude-sonnet-5-6"
FALLBACK_BETA = "server-side-fallback-2026-07-01"

load_dotenv(ROOT / ".env")

# Anthropic list prices, USD per token. The gateway reports its usage in the same fields; what
# Modelflare bills may differ, so a cost printed here is an estimate at list price.
PRICES = {
    "claude-sonnet-5-6": {"input": 2.0e-6, "output": 10.0e-6, "cache_read": 0.10e-6,
                          "cache_write_5m": 2.5e-6, "cache_write_1h": 4.0e-6},
    "claude-sonnet-5-5": {"input": 2.0e-6, "output": 10.0e-6, "cache_read": 0.20e-6,
                          "cache_write_5m": 2.5e-6, "cache_write_1h": 4.0e-6},
    "claude-opus-5-6": {"input": 4.0e-6, "output": 20.0e-6, "cache_read": 0.20e-6,
                        "cache_write_5m": 5.0e-6, "cache_write_1h": 8.0e-6},
    "claude-haiku-5-5": {"input": 0.10e-6, "output": 0.50e-6, "cache_read": 0.01e-6,
                         "cache_write_5m": 0.125e-6, "cache_write_1h": 0.20e-6},
}
USAGE_KEYS = ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h")   # the keys of PRICES


def client():
    """anthropic.Anthropic() pointed at the gateway with the key of .env; fails early if it is missing."""
    import anthropic  # imported lazily so the enumerator does not need the SDK

    key = os.environ.get("MODELFLARE_API_KEY")
    if not key:
        raise SystemExit("MODELFLARE_API_KEY not set: add it to .env (see .env.example)")
    return anthropic.Anthropic(api_key=key, auth_token=key, base_url=BASE_URL, max_retries=6)


def usage_row(u) -> dict:
    """The usage block of a response under the keys of PRICES: input, output, cache_read, and the
    cache writes of the 5-minute and the 1-hour entries."""
    creation = getattr(u, "cache_creation", None)
    creation = creation.model_dump() if creation is not None else {}
    return {"input": u.input_tokens or 0, "output": u.output_tokens or 0,
            "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
            "cache_write_5m": creation.get("ephemeral_5m_input_tokens", 0) or 0,
            "cache_write_1h": creation.get("ephemeral_1h_input_tokens", 0) or 0}


def cost(usage: dict, model: str = DEFAULT_MODEL) -> float:
    """USD at list price for one usage row (see PRICES). A usage row without the keys of
    USAGE_KEYS would be priced at zero, so a row that holds none of them is an error."""
    p = PRICES.get(model, PRICES[DEFAULT_MODEL])
    if not any(k in usage for k in USAGE_KEYS):
        raise ValueError(f"usage row without any of the keys {USAGE_KEYS}: {sorted(usage)}")
    return sum(usage.get(k, 0) * p[k] for k in p)


class BadAnswer(RuntimeError):
    """The request returned, but not with a usable answer (a stop reason other than end_turn).

    Carries the usage and the seconds of the request, so the caller can still account for them."""

    def __init__(self, reason: str, usage: dict, seconds: float, served_model: str | None = None):
        super().__init__(reason)
        self.usage, self.seconds, self.served_model = usage, seconds, served_model


def ask(cl, *, system: list[dict], user: str | list[dict], schema: dict, model: str = DEFAULT_MODEL, effort: str = "low",
        max_tokens: int = 16000, fallback: bool = True) -> dict:
    """One request, streamed, with the answer constrained to `schema`; returns its text.

    `system` is the list of system blocks (text, with cache_control where wanted). Thinking is
    adaptive on Sonnet 5.6 and cannot be switched off, so `effort` is the only depth control and
    max_tokens has to leave room for it. With `fallback`, a request the safety classifiers decline
    is re-run by the API on a fallback model inside the same call. The caller parses `text` as
    JSON, so that a malformed answer still comes back with its usage.
    """
    kwargs = {"model": model, "max_tokens": max_tokens, "system": system,
              "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": schema}},
              "messages": [{"role": "user", "content": user}]}
    t0 = time.perf_counter()
    if fallback:
        with cl.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **kwargs) as stream:
            msg = stream.get_final_message()
    else:
        with cl.messages.stream(**kwargs) as stream:
            msg = stream.get_final_message()
    seconds = round(time.perf_counter() - t0, 2)
    usage = usage_row(msg.usage)
    if msg.stop_reason != "end_turn":      # max_tokens, refusal, schema_enforcement_failed, pause_turn
        raise BadAnswer(f"stop_reason={msg.stop_reason}", usage, seconds, msg.model)
    return {"text": next((b.text for b in reversed(msg.content) if b.type == "text"), ""),
            "stop_reason": msg.stop_reason, "served_model": msg.model, "usage": usage, "seconds": seconds}
