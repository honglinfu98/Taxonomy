"""DeepSeek chat-completions client, used where token log probabilities are needed (Task B).

    from taxonomy.llm_deepseek import chat, system_text

    resp = chat([{"role": "system", "content": system_text(instructions, [catalogue])},
                 {"role": "user", "content": prompt}],
                logprobs=True, top_logprobs=20, json_mode=True)
    resp["choices"][0]["logprobs"]["content"]   # one entry per output token, with its top alternatives

Calls the OpenAI-compatible endpoint (https://api.deepseek.com/chat/completions): DeepSeek's
Anthropic-compatible endpoint returns no log probabilities. Thinking is disabled on every
call, because thinking mode is DeepSeek's default and the answer must be scored without a
reasoning trace in front of it. Prompt caching is automatic: the system message (instructions,
corpus, catalogue) is identical across calls, so after the first request it is billed at the
cache-hit rate and reported as usage.prompt_cache_hit_tokens. Every model takes a 1M-token
context, so the whole corpus fits.

Facts from the API documentation as read on 2026-12-21 (api-docs.deepseek.com):
- Models: deepseek-flash and deepseek-v4-pro, both with a 1M-token context and max_tokens up to
  384K (the default is 8K with thinking disabled).
- Caching needs no parameter. A request hits when its beginning fully matches a stored prefix
  unit; units are stored at the end of the user input, at fixed token intervals of a long input,
  and for a prefix that several requests share. Building takes seconds and an unused entry is
  cleared within hours to days. So: keep the system message byte-identical and first, send one
  request, wait, then send the rest. The 465 Task B calls of 2026-11-06 did this with a 5-second
  wait and missed 642K of 74.8M prompt tokens, which is the first call plus each call's own
  question. That prompt was 160K tokens. The wait has to grow with the prompt: on 2026-12-21 a
  497K-token prompt repeated 10 seconds after its first request read 120K tokens from the cache,
  and repeated four minutes later read 496,896. Allow a second per 5,000 uncached tokens and
  check prompt_cache_hit_tokens of the next call before sending many.
- Peak prices apply 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday; all other hours cost half
  (off_peak_wait). deepseek-v4-pro at peak: $1.32 per MTok input, $0.044 cached, $3.96 output.
- A request is closed only if inference has not started after 10 minutes; no limit on its total
  length is stated. A long answer is still read as a stream (chat_stream), because a socket that
  stays silent while a non-streaming answer is generated can time out.

DEEPSEEK_API_KEY is read from the repo-root .env (gitignored; see .env.example). Only the
standard library is used, so no SDK has to be installed.
"""
from __future__ import annotations

import http.client
import json
import os
import random
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from taxonomy.llm_context import load_corpus   # also loads the repo-root .env

BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEFAULT_MODEL = "deepseek-flash"
RETRY_STATUS = {429, 500, 502, 503, 504}
CONTEXT_TOKENS = 1_000_000          # context length of both models (prompt plus answer)
MAX_OUTPUT_TOKENS = 384_000         # largest max_tokens the API accepts
PEAK_HOURS_UTC = ((1, 4), (6, 10))  # Monday to Friday; every other hour is off-peak at half price


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    """Verified TLS context. Python.org builds of Python on macOS ship without a CA bundle (the SDKs
    bring certifi's), so: $SSL_CERT_FILE if set, else certifi if installed, else the system bundle."""
    if os.environ.get("SSL_CERT_FILE"):
        return ssl.create_default_context()
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    for f in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(f):
            return ssl.create_default_context(cafile=f)
    return ssl.create_default_context()


def api_key() -> str:
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise SystemExit("DEEPSEEK_API_KEY not set: add it to .env (see .env.example)")
    return key


def system_text(instructions: str, extra_system: list[str] | None = None, corpus: bool = True) -> str:
    """The system message: instructions, then the corpus, then any extra blocks, in the same
    order as llm_context.build_request, so the shared prefix is cached across calls."""
    return "\n\n".join([instructions, *([load_corpus()] if corpus else []), *(extra_system or [])])


def chat(messages: list[dict], *, model: str = DEFAULT_MODEL, max_tokens: int = 4000, temperature: float = 1.0,
         logprobs: bool = False, top_logprobs: int | None = None, json_mode: bool = False,
         assistant_prefix: str | None = None, timeout: float = 900, max_retries: int = 6) -> dict:
    """POST one non-streaming chat completion with thinking disabled and return the parsed JSON
    response. Retries 429 and 5xx responses and network errors with jittered exponential backoff.

    `assistant_prefix` makes the answer start with that text (DeepSeek's chat prefix completion,
    served on the /beta endpoint): the returned content and logprobs cover only what follows it.
    Do not combine it with json_mode, whose check would see only the continuation."""
    if assistant_prefix is not None:
        messages = [*messages, {"role": "assistant", "content": assistant_prefix, "prefix": True}]
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature,
            "thinking": {"type": "disabled"}, "stream": False}
    if logprobs:
        body["logprobs"] = True
        if top_logprobs is not None:
            body["top_logprobs"] = top_logprobs
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    url = BASE_URL.rstrip("/") + ("/beta" if assistant_prefix is not None else "") + "/chat/completions"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 method="POST", headers={"Content-Type": "application/json",
                                                         "Authorization": f"Bearer {api_key()}"})
    for attempt in range(max_retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
                return json.loads(r.read().decode("utf-8"))   # leading keep-alive blank lines are valid JSON whitespace
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            if e.code not in RETRY_STATUS or attempt == max_retries:
                raise RuntimeError(f"DeepSeek API error {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == max_retries or isinstance(getattr(e, "reason", None), ssl.SSLError):
                raise                                             # certificate errors are not transient
        time.sleep(min(60.0, 2.0 ** attempt) * (0.5 + random.random()))
    raise AssertionError("unreachable")


def usage_row(u: dict) -> dict:
    """DeepSeek usage under the key names every runner records: uncached prompt tokens as
    input_tokens, cache hits as cache_read_input_tokens. DeepSeek bills no cache write."""
    hit = u.get("prompt_cache_hit_tokens") or 0
    return {"input_tokens": u.get("prompt_cache_miss_tokens", (u.get("prompt_tokens") or 0) - hit),
            "output_tokens": u.get("completion_tokens") or 0,
            "cache_creation_input_tokens": 0, "cache_read_input_tokens": hit}


def chat_stream(messages: list[dict], *, model: str = DEFAULT_MODEL, max_tokens: int = 8000, temperature: float = 1.0,
                on_text=None, assistant_prefix: str | None = None, timeout: float = 900, max_retries: int = 6) -> dict:
    """POST one streaming chat completion with thinking disabled, for answers too long to wait for
    in one piece (Task A). Returns {"content", "finish_reason", "usage", "model", "error"}.

    `on_text(piece)` is called with each piece of the answer as it arrives. Errors before any text
    has arrived are retried like in chat(). Once text has arrived a broken connection is not
    retried, since a retry would generate and bill the whole answer again: the text received so
    far is returned with finish_reason "stream_error", the cause in "error" and no usage.

    `assistant_prefix` makes the answer continue that text (chat prefix completion, /beta endpoint):
    the returned content is only what follows it. A caller uses this to go on with an answer whose
    connection broke, paying for the text already received as input instead of generating it again."""
    if assistant_prefix:
        messages = [*messages, {"role": "assistant", "content": assistant_prefix, "prefix": True}]
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature,
            "thinking": {"type": "disabled"}, "stream": True, "stream_options": {"include_usage": True}}
    data = json.dumps(body).encode("utf-8")
    url = BASE_URL.rstrip("/") + ("/beta" if assistant_prefix else "") + "/chat/completions"
    for attempt in range(max_retries + 1):
        parts, usage, finish, served, odd = [], {}, None, None, None
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key()}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        if line and not line.startswith(":"):
                            odd = line[:300]                  # neither data nor keep-alive: kept for the error text
                        continue                              # blank lines and ": keep-alive" comments
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except ValueError:
                        continue
                    served = chunk.get("model") or served
                    if chunk.get("usage"):
                        usage = chunk["usage"]                # the last chunk carries the totals
                    for ch in chunk.get("choices") or []:
                        piece = (ch.get("delta") or {}).get("content")
                        if piece:
                            parts.append(piece)
                            if on_text:
                                on_text(piece)
                        finish = ch.get("finish_reason") or finish
            return {"content": "".join(parts), "finish_reason": finish or "stream_ended", "usage": usage, "model": served,
                    "error": None if finish else "the stream ended without a finish_reason" + (f"; last line: {odd}" if odd else "")}
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            if e.code not in RETRY_STATUS or attempt == max_retries:
                raise RuntimeError(f"DeepSeek API error {e.code}: {detail}") from None
        except (urllib.error.URLError, http.client.HTTPException, OSError) as e:   # TimeoutError and ConnectionError are OSErrors
            if parts:
                return {"content": "".join(parts), "finish_reason": "stream_error", "usage": usage, "model": served,
                        "error": f"{type(e).__name__}: {e}"}
            if attempt == max_retries or isinstance(getattr(e, "reason", None), ssl.SSLError):
                raise
        time.sleep(min(60.0, 2.0 ** attempt) * (0.5 + random.random()))
    raise AssertionError("unreachable")


def is_peak(t: datetime) -> bool:
    """True inside DeepSeek's peak-price hours. Chinese public holidays, which are off-peak all
    day, are not known here and count as ordinary days."""
    t = t.astimezone(timezone.utc)
    return t.weekday() < 5 and any(a <= t.hour < b for a, b in PEAK_HOURS_UTC)


def off_peak_wait(min_window: float = 3600, now: datetime | None = None) -> float:
    """Seconds until the start of the next off-peak period that lasts at least `min_window`
    seconds; 0 when such a period is running now."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    need = max(1, int(-(-min_window // 60)))
    t0 = now.replace(second=0, microsecond=0)
    start, run = None, 0
    for i in range(8 * 24 * 60):
        cur = t0 + timedelta(minutes=i)
        if is_peak(cur):
            start, run = None, 0
            continue
        start = start or cur
        run += 1
        if run >= need:
            return max(0.0, (start - now).total_seconds())
    return 0.0


# USD per token in peak hours (api-docs.deepseek.com/quick_start/pricing, read 2026-12-21); off-peak
# rates are half. taxonomy/evaluation/common.py prices recorded usage at these peak rates.
PEAK_PRICES = {"deepseek-flash": {"input": 0.30e-6, "cache_read": 0.006e-6, "output": 1.20e-6},
               "deepseek-v4-pro": {"input": 1.32e-6, "cache_read": 0.044e-6, "output": 3.96e-6}}


# Yuan per token in peak hours (api-docs.deepseek.com/zh-cn/quick_start/pricing, read 2026-12-22). An
# account can hold a CNY balance beside its USD balance (GET /user/balance lists one entry per
# currency), and the yuan price list is the dollar one times a constant per model (cny_per_usd).
# The documentation does not say which of two balances is charged first.
PEAK_PRICES_CNY = {"deepseek-flash": {"input": 2.0e-6, "cache_read": 0.04e-6, "output": 8.0e-6},
                   "deepseek-v4-pro": {"input": 9.0e-6, "cache_read": 0.30e-6, "output": 27.0e-6}}


def prices(model: str, off_peak: bool | None = None, currency: str = "USD") -> dict:
    """USD (or CNY) per token for `model`: at the rate in force now, or at the off-peak / peak rate
    when `off_peak` is True / False. A model missing from the table is priced as deepseek-v4-pro."""
    if off_peak is None:
        off_peak = not is_peak(datetime.now(timezone.utc))
    table = PEAK_PRICES_CNY if currency == "CNY" else PEAK_PRICES
    p = table.get(model, table["deepseek-v4-pro"])
    return {k: v / 2 for k, v in p.items()} if off_peak else dict(p)


def cny_per_usd(model: str | None = None) -> float:
    """Yuan charged for what costs one dollar on `model`: the ratio of the two price lists, which
    is the same for every kind of token of a model. Without a model, the largest ratio."""
    ratio = {m: PEAK_PRICES_CNY[m]["cache_read"] / PEAK_PRICES[m]["cache_read"] for m in PEAK_PRICES}
    return ratio.get(model, max(ratio.values()))


def balances() -> dict[str, float] | None:
    """Total balance of the account per currency, {"USD": ..., "CNY": ...} with the currencies it
    holds (GET /user/balance), or None when the request failed. A caller treats None as unknown."""
    req = urllib.request.Request(BASE_URL.rstrip("/") + "/user/balance", headers={"Authorization": f"Bearer {api_key()}"})
    try:
        with urllib.request.urlopen(req, timeout=60, context=ssl_context()) as r:
            info = json.loads(r.read().decode("utf-8"))
        return {b["currency"]: float(b["total_balance"]) for b in info.get("balance_infos", [])}
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError, KeyError, TypeError):
        return None


def balance_usd() -> float | None:
    """Total USD balance of the account, or None when it cannot be told: the request failed or the
    account holds no USD balance."""
    return (balances() or {}).get("USD")


def wait_for_balance(need: float, hours: float, what: str, every: float = 300, model: str | None = None) -> None:
    """Return once the account covers `need`, a cost in USD. The USD balance alone or the CNY balance
    alone has to cover it (the latter at `cny_per_usd(model)` yuan per dollar): which of two
    balances DeepSeek charges first is not documented, so their sum is not relied on. While both
    are short, check again every `every` seconds for at most `hours` hours, then exit with
    status 4. An unreadable balance does not block."""
    deadline = time.time() + hours * 3600
    rate = cny_per_usd(model)
    told = False
    while True:
        have = balances()
        if not have:
            print(f"balance check: the balance could not be read; going on ({what} is estimated at ${need:.2f})", flush=True)
            return
        usd, cny = have.get("USD", 0.0), have.get("CNY", 0.0)
        held = " and ".join(([f"${usd:.2f}"] if "USD" in have else []) + ([f"CNY {cny:.2f}"] if "CNY" in have else []))
        cost = f"${need:.2f}" + (f" (CNY {need * rate:.2f})" if "CNY" in have else "")
        if usd >= need or cny >= need * rate:
            print(f"balance check: {held} available, {what} is estimated at {cost}", flush=True)
            return
        short = f"${need - usd:.2f}" + (f" or CNY {need * rate - cny:.2f}" if "CNY" in have else "")
        if time.time() >= deadline:
            print(f"balance check: {held} available but {what} is estimated at {cost}; top up at least {short} and run again", flush=True)
            raise SystemExit(4)
        if not told:
            print(f"balance check: {held} available but {what} is estimated at {cost}; waiting up to "
                  f"{hours:g} h for a top-up of at least {short}", flush=True)
            told = True
        time.sleep(min(every, max(1.0, deadline - time.time())))
