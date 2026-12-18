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

DEEPSEEK_API_KEY is read from the repo-root .env (gitignored; see .env.example). Only the
standard library is used, so no SDK has to be installed.
"""
from __future__ import annotations

import json
import os
import random
import ssl
import time
import urllib.error
import urllib.request
from functools import lru_cache

from taxonomy.llm_context import load_corpus   # also loads the repo-root .env

BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEFAULT_MODEL = "deepseek-flash"
RETRY_STATUS = {429, 500, 502, 503, 504}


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
