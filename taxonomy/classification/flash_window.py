"""Local or SGE Flash run: fixed groups of ten, one shared reference prefix, UTC admission guard."""
import argparse
from collections import Counter
import json
import os
import signal
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace

from taxonomy.classification.deepseek_pilot import DeepSeekPilot, ds, tc

MODEL = 'deepseek-flash'


class GroupJournal:
    """Map local paper numbers to unique journal keys across groups."""
    def __init__(self, journal, offset):
        self.journal, self.offset = journal, offset

    def get(self, level, node, key):
        return self.journal.get(level, node, str(self.offset + int(key)))

    def add(self, entry):
        self.journal.add(dict(entry, key=str(self.offset + int(entry['key']))))

    def all(self):
        # Per-group cumulative spend is restored from its cost ledger.
        return []


class WindowClosed(Exception):
    pass


class Group(DeepSeekPilot):
    reserve = .17

    def complete(self, messages):
        owner = self.owner
        with owner.lock:
            now = time.time()
            if not self.args.start <= now < self.args.end - 90 or ds.is_peak(datetime.now(timezone.utc)) or owner.stop:
                raise WindowClosed
            # Reserve a full 1M-token off-peak input plus output for each in-flight call.
            if owner.spent + (owner.active + 1) * self.reserve > self.args.max_cost:
                owner.stop = True
                raise WindowClosed
            owner.active += 1
        try:
            response = ds.chat(messages, model=MODEL, temperature=0, json_mode=True, max_tokens=16384,
                               max_retries=0, timeout=min(300, int(self.args.end - now) - 10))
            u = response['usage']
            cost = (u['prompt_cache_miss_tokens'] * .15 + u['prompt_cache_hit_tokens'] * .003
                    + u['completion_tokens'] * .60) / 1e6
            with owner.lock:
                owner.spent += cost
                owner.api_calls += 1
                owner.cold = owner.cold + 1 if u['prompt_cache_hit_tokens'] < .8 * u['prompt_tokens'] else 0
                if owner.cold >= 4:
                    print('Four consecutive cache misses; stopping.')
                    owner.stop = True
            return response
        finally:
            with owner.lock:
                owner.active -= 1


class Window(tc.Descent):
    def __init__(self, *args):
        super().__init__(*args)
        self.active = self.cold = 0
        self.warmed = False
        self.groups = []
        self.spent = 0
        self.out = tc.OUT / self.args.tag
        self.group_size = self.args.group_size
        for start in range(0, len(self.items), self.group_size):
            a = SimpleNamespace(**vars(self.args))
            a.tag = f'{a.tag}/groups/{start // self.group_size:03d}'
            (tc.OUT / a.tag).mkdir(parents=True, exist_ok=True)
            g = Group(a, self.tax, self.items[start:start + self.group_size], GroupJournal(self.journal, start), self.system)
            g.owner = self
            if self.groups:
                g.prefix = self.groups[0].prefix
            self.groups.append(g)
            self.spent += g.spent
            self.api_calls += g.api_calls

    def run_level(self, level, frontier):
        tasks = defaultdict(lambda: defaultdict(list))
        for node, ids in frontier.items():
            for i in ids:
                tasks[self.position[i] // self.group_size][node].append(i)
        decisions = {}
        failed = set()

        def work(k):
            group = self.groups[k]
            for attempt in range(2):
                try:
                    result = group.run_level(level, tasks[k])
                    if result is not None:
                        return k, result
                    if self.stop or group.misses >= 2:
                        break
                except WindowClosed:
                    self.stop = True
                    break
                except (RuntimeError, OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                    print(f'Group {k}, level {level}: {type(exc).__name__}: {str(exc)[:200]}')
                    if '401:' in str(exc) or '402:' in str(exc):
                        self.stop = True
                        break
                    time.sleep(3)
            return k, None

        keys = sorted(tasks)
        first = next((k for k in keys if not self.warmed and any(
            self.journal.get(level, n, str(self.position[i])) is None
            for n, ids in tasks[k].items() for i in ids)), None)
        if first is not None:
            keys.remove(first)
            k, result = work(first)
            self.warmed = True
            if result is None:
                return None
            decisions.update(result)
            delay = max(0, self.groups[k].ready - time.monotonic())
            print(f'Waiting {delay:.0f}s for shared cache before fan-out')
            time.sleep(delay)
        with ThreadPoolExecutor(max_workers=self.args.workers) as pool:
            for k, result in pool.map(work, keys):
                if result is None:
                    failed.add(k)
                else:
                    decisions.update(result)
        print(f'Level {level}: {len(decisions)} decisions; {len(failed)} incomplete groups; ${self.spent:.4f}')
        (self.out / 'cost.json').write_text(json.dumps({'estimated_usd': self.spent, 'requests': self.api_calls,
            'last_level': level, 'failed_groups': sorted(failed)}, indent=2))
        if self.stop:
            return None
        for k in failed:
            for node, ids in tasks[k].items():
                for i in ids:
                    saved = self.journal.get(level, node, str(self.position[i]))
                    decisions[node, i] = self.normalize(saved or {}, node, [i])[i]
        return decisions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    tc.add_text_mode(parser)
    parser.add_argument('--date', required=True)
    parser.add_argument('--local', action='store_true')
    parser.add_argument('--window', choices=['midnight', 'morning', 'evening'], default='morning')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--count', type=int, default=1500, help='Number of scientific papers')
    source.add_argument('--tweets', type=int, help='Classify this many sampled tweets only')
    parser.add_argument('--patents', type=int, default=0, help='Additional patents in the same run')
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--exclude-run', action='append', default=[], help='skip IDs from this prior run before sampling; repeatable')
    parser.add_argument('--check', action='store_true', help='Verify inputs without sending any requests')
    opt = parser.parse_args()
    if opt.offset < 0 or opt.count <= 0:
        parser.error('Expected positive count and non-negative offset')
    if opt.patents < 0 or (opt.patents and opt.offset):
        parser.error('Use a nonnegative patent count and no offset for mixed runs')
    quotas = {'paper': opt.count}
    if opt.patents:
        quotas['patent'] = opt.patents
    if opt.tweets is not None:
        if opt.tweets <= 0 or opt.patents:
            parser.error('Use a positive tweet count without patents')
        quotas = {'tweet': opt.tweets}
    day = datetime.strptime(opt.date, '%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp()
    first, last = {'midnight': (0, 1), 'morning': (4, 6), 'evening': (10, 24)}[opt.window]
    start, end = day + first * 3600, day + last * 3600
    tag = f'flash{opt.count}_{opt.text_mode}' + (f'_offset{opt.offset}' if opt.offset else '')
    if opt.patents:
        tag = f'flash{opt.count}_papers_{opt.patents}_patents_{opt.text_mode}'
    if opt.tweets:
        tag = f'flash{opt.tweets}_tweets_{opt.text_mode}' + (f'_offset{opt.offset}' if opt.offset else '')
    if not opt.local and not os.getenv('JOB_ID'):
        raise SystemExit('Use --local outside SGE')
    if time.time() >= end - 90:
        raise SystemExit('UTC window closed')
    args = SimpleNamespace(types=tc.TYPES_FILE, tree=tc.TREE_FILE, items=tc.items_dir(opt.text_mode), text_mode=opt.text_mode, sources=list(quotas),
        source_limits=quotas if opt.patents else {}, limit=sum(quotas.values()), offset=opt.offset, exclude_run=opt.exclude_run, per_source=0 if opt.offset else sum(quotas.values()), model=MODEL, context='both', batch=1,
        provider='deepseek', effort='disabled', workers=5, max_cost=7 if opt.tweets else 20, tag=tag, group_size=25 if opt.tweets else 10,
        progress=10, retry_failed=False, dry_run=False, start=start, end=end)
    items = tc.load_items(args)
    ids = {x['id'] for x in items}
    counts = Counter(x['source'] for x in items)
    if ds.BASE_URL.rstrip('/') != 'https://api.deepseek.com' or len(ids) != sum(quotas.values()) or counts != quotas:
        raise SystemExit('Unexpected endpoint or unexpected source counts')
    print(f'{len(ids)} distinct items {dict(counts)}; model {MODEL}; output {tag}; {first:02}:00 to {last:02}:00 UTC', flush=True)
    if opt.check:
        return
    ds.api_key()
    if opt.local:
        print(f'Local PID {os.getpid()}: {opt.date} UTC window enforced.', flush=True)
        while time.time() < start:
            time.sleep(max(0, min(30, start - time.time())))
        if time.time() >= args.end - 90:
            raise SystemExit('UTC window closed')
        signal.setitimer(signal.ITIMER_REAL, args.end - time.time())
    tc.mf.PRICES[MODEL] = ds.prices(MODEL, off_peak=True)
    rc = tc.run(args, Window)
    out = tc.OUT / args.tag
    rows = [json.loads(l) for l in (out / 'labels.jsonl').read_text().splitlines()]
    nodes = json.loads((out / 'classified_dag.json').read_text())['nodes']
    if rc or {r['id'] for r in rows} != ids or any(r['unanswered'] or not (r['labels'] or r['off_topic']) for r in rows):
        raise SystemExit('Incomplete; journal retained')
    if {(r['id'], l['id']) for r in rows for l in r['labels']} != {(i,n['id']) for n in nodes for i in n['item_ids']}:
        raise SystemExit('DAG membership mismatch')
    print(f'Verified {len(rows)} records and direct DAG memberships')


if __name__ == '__main__':
    main()
