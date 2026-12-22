# Payload for `submit_run.sh --script scripts/_api_check.sh`: one minimal request to each LLM API
# from a compute node, with the keys in the cluster .env. Prints the model and token counts only.
# Each API is tested on its own; the payload fails if either request fails.
bad=0
python3 - <<'PY' || bad=1
from taxonomy.llm_context import DEFAULT_MODEL, client
try:
    msg = client().messages.create(model=DEFAULT_MODEL, max_tokens=5, messages=[{"role": "user", "content": "Reply with the word ok."}])
    print("anthropic ok:", msg.model, "input", msg.usage.input_tokens, "output", msg.usage.output_tokens)
except Exception as e:
    raise SystemExit(f"anthropic FAILED: {type(e).__name__}: {str(e)[:160]}")
PY
python3 - <<'PY' || bad=1
from taxonomy import llm_deepseek as ds
try:
    r = ds.chat([{"role": "user", "content": "Reply with the word ok."}], max_tokens=5, logprobs=True, top_logprobs=3, max_retries=2, timeout=60)
    c = r["choices"][0]
    print("deepseek ok:", r.get("model"), "usage", {k: v for k, v in r.get("usage", {}).items() if isinstance(v, int)},
          "logprobs returned:", bool((c.get("logprobs") or {}).get("content")))
except BaseException as e:
    raise SystemExit(f"deepseek FAILED: {type(e).__name__}: {str(e)[:160]}")
PY
echo "api check finished (failures: $bad)"
exit "$bad"
