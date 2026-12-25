"""Local ten-paper pilot: python -m taxonomy.classification.deepseek_pilot --send"""
import argparse
import json
import time
from types import SimpleNamespace

from taxonomy import llm_deepseek as ds
from taxonomy.classification import task_c as tc
from taxonomy.classification.astra_pilot import LevelPilot

TAGS = {'deepseek-v4-pro': 'deepseek10', 'deepseek-flash': 'deepseek_flash10'}
FORMAT = '''Return only a JSON object of this form:
{"items":[{"item":"1","node":"current node id","chosen":[{"id":"allowed id","confidence":0.9,"evidence":"verbatim phrase"}]}]}.
Evidence must be a contiguous quotation of 1 to 20 words from that numbered item's title or text. Never explain or paraphrase. For other, quote the parent subject. Only none may use an empty string.'''


class DeepSeekPilot(LevelPilot):
    reserve = 1.4

    def __init__(self, *args):
        super().__init__(*args)
        self.ready = 0
        self.signature = None
        self.cny = 0
        if self.ledger.exists():
            saved = json.loads(self.ledger.read_text())
            self.spent = saved['estimated_usd']
            self.cny = saved['estimated_cny']
            self.api_calls = saved['requests']

    def complete(self, messages):
        return ds.chat(messages, model=self.args.model, temperature=0, json_mode=True, max_tokens=16384, max_retries=0)

    def send_level(self, level, payload, fingerprint):
        parts = payload['input']
        shared = payload['instructions'] + '\n\n' + FORMAT + '\n\n' + ''.join(
            part['content'] for part in parts[:-len(self.items)-1])
        papers = '\n\n'.join(part['content'] for part in parts[-len(self.items)-1:-1])
        signature = tc.sha256_text(shared + '\0' + papers)
        if self.signature and self.signature != signature:
            raise SystemExit('DeepSeek prefix changed')
        self.signature = signature
        messages = [{'role': 'system', 'content': shared},
                    {'role': 'user', 'content': papers + '\n\n' + parts[-1]['content']}]
        time.sleep(max(0, self.ready - time.monotonic()))
        rates = {currency: ds.prices(self.args.model, currency=currency) for currency in ('USD', 'CNY')}
        result = self.complete(messages)
        usage = result['usage']
        hit = usage['prompt_cache_hit_tokens']
        miss = usage['prompt_cache_miss_tokens']
        counts = {'input': miss, 'cache_read': hit, 'output': usage['completion_tokens']}
        self.api_calls += 1
        self.misses = self.misses + 1 if hit < .8 * (hit + miss) else 0
        cost = {c: sum(price[k] * v for k, v in counts.items()) for c, price in rates.items()}
        self.spent += cost['USD']
        self.cny += cost['CNY']
        with self.ledger.with_name('cache.jsonl').open('a') as f:
            f.write(json.dumps(dict(level=level, model=result.get("model"), prefix=signature, usage=usage, rates=rates, cost=cost)) + '\n')
        self.ledger.write_text(json.dumps(dict(requests=self.api_calls, estimated_usd=self.spent,
                                              estimated_cny=self.cny), indent=2))
        print(f'DeepSeek: {miss:,} uncached, {hit:,} cached, {counts["output"]:,} output; ${self.spent:.4f} so far', flush=True)
        if miss > 50000:
            self.ready = time.monotonic() + miss / 5000
        choice = result['choices'][0]
        if choice['finish_reason'] != 'stop':
            raise SystemExit('Incomplete DeepSeek answer')
        return json.loads(choice['message']['content'])['items'], counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', choices=TAGS, default='deepseek-v4-pro')
    parser.add_argument('--send', action='store_true')
    parser.add_argument('--resume', action='store_true')
    opts = parser.parse_args()
    args = SimpleNamespace(types=tc.TYPES_FILE, tree=tc.TREE_FILE, items=tc.ITEMS, sources=['paper'],
                           limit=10, per_source=10, model=opts.model, context='both', batch=1,
                           provider='deepseek', effort='disabled', workers=1, max_cost=5, tag=TAGS[opts.model] + '_unfiltered',
                           progress=10, retry_failed=False, dry_run=False)
    out = tc.OUT / args.tag
    if ds.BASE_URL.rstrip('/') != 'https://api.deepseek.com' or len(tc.load_items(args)) != 10:
        raise SystemExit('Expected official DeepSeek endpoint and ten papers')
    if not opts.send:
        print('Ten papers; USD rates per million:', {k: v*1e6 for k,v in ds.prices(opts.model).items()})
        return
    if out.exists() and not opts.resume:
        raise SystemExit('Existing pilot: use --resume')
    ds.api_key()
    tc.mf.PRICES[opts.model] = ds.prices(opts.model)
    rc = tc.run(args, DeepSeekPilot)
    summary = json.loads((out / 'summary.json').read_text())
    if rc or summary['unanswered_items']:
        raise SystemExit('Incomplete pilot')
    print((out / 'cost.json').read_text())


if __name__ == '__main__':
    main()
