"""Paired excerpt-based Task C rerun at the NFT parent, with a provisional utility NFT child."""
import argparse
import json
from collections import Counter
from types import SimpleNamespace

from taxonomy.classification.deepseek_pilot import DeepSeekPilot, ds, tc
from taxonomy.classification.flash_window import GroupJournal

PARENT = 'non_fungible_token'
NEW = 'utility_nft'
OTHER = tc.other_id(PARENT)
DISCOVERY = tc.OUTPUT / 'maintenance' / 'nft_trading_excerpt_pilot'
RUNS = ('flash1500', 'flash3000_offset1500', 'flash500_papers_5000_patents_unfiltered', 'flash5000_tweets_unfiltered')
MODEL = 'deepseek-flash'


def prepare():
    tax = tc.Taxonomy(tc.TYPES_FILE, tc.TREE_FILE)
    proposals = json.loads((DISCOVERY / 'verified_proposals.json').read_text())
    result = next(p for p in proposals if p['parent'] == PARENT and p['cluster'] == 0)['result']
    candidate = next(c for c in result['candidates'] if 'utility NFT' in c['aliases'])
    discovery = {i for g in json.loads((DISCOVERY / 'clusters.json').read_text())['groups']
                 if g['parent'] == PARENT and g['status'] == 'candidate' for i in g['ids']}
    if NEW in tax.types or any(tax.children.get(c) for c in tax.children[PARENT]):
        raise ValueError('Expected the pre-discovery NFT branch with terminal children')
    tax.types[NEW] = dict(id=NEW, **{k: candidate[k] for k in ('name', 'definition', 'aliases')})
    tax.types[PARENT]['facets'].append(candidate['facet'])
    tax.children[PARENT].append(NEW)
    tax.parents[NEW] = [PARENT]
    before = {}
    for tag in RUNS:
        folder = tc.OUT / tag
        config = json.loads((folder / 'config.json').read_text())
        if any(config[k] != tax.files[k] for k in ('types_sha256', 'tree_sha256')):
            raise ValueError('Task A/B snapshot mismatch')
        for row in map(json.loads, (folder / 'labels.jsonl').read_text().splitlines()):
            labels = [l['id'] for l in row['labels'] if l['parent'] == PARENT]
            if labels:
                if row['unanswered'] or row['id'] in before:
                    raise ValueError('Incomplete or duplicate item')
                before[row['id']] = labels
    items = []
    for source in ('paper', 'patent', 'tweet'):
        with (tc.LEGACY_ITEMS / f'{source}.jsonl').open() as stream:
            for item in map(json.loads, stream):
                if item['id'] in before:
                    items.append(item)
    if len(items) != len(before) or {i['id'] for i in items} != set(before):
        raise ValueError('Missing or duplicated excerpts')
    return tax, items, before, discovery


class Trial(DeepSeekPilot):
    reserve = .32  # One 1M-token input plus 16,384 output tokens at peak Flash rates.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--send', action='store_true')
    parser.add_argument('--resume', action='store_true')
    opt = parser.parse_args()
    tax, items, before, discovery = prepare()
    tax.files['types'] = tc.TYPES_FILE.name
    system = tc.system_blocks('both', tax.catalogue_block())
    print(len(items), 'NFT items:', Counter(i['source'] for i in items), flush=True)
    print('Previous labels:', Counter(k for labels in before.values() for k in labels))
    print('Candidate:', tax.child_line(NEW))
    if not opt.send:
        return
    if ds.BASE_URL.rstrip('/') != 'https://api.deepseek.com':
        raise SystemExit('Expected official DeepSeek endpoint')
    ds.api_key()
    tag = 'utility_nft_excerpt_trial'
    out = tc.OUT / tag
    if opt.resume:
        if json.loads((out/'branch.json').read_text()) != tax.describe(PARENT) or (out/'summary.json').exists():
            raise SystemExit('Branch changed or trial already complete')
    else:
        out.mkdir(exist_ok=False, parents=True)
        (out / 'branch.json').write_text(json.dumps(tax.describe(PARENT), indent=2))
    args = SimpleNamespace(model=MODEL, tag=tag, batch=1, retry_failed=False, max_cost=1.0)
    tc.mf.PRICES[MODEL] = ds.prices(MODEL)
    journal = tc.Journal(out / 'journal.jsonl')
    rows = []
    if opt.resume:
        rows = list(map(json.loads, (out/'comparison.jsonl').read_text().splitlines()))
        if [r['id'] for r in rows] != [i['id'] for i in items[:len(rows)]] or len(rows)%10:
            raise SystemExit('Unexpected checkpoint')
        args.max_cost -= Trial.reserve
    ready = 0
    with (out / 'comparison.jsonl').open('a' if opt.resume else 'x') as f:
        for start in range(len(rows),len(items),10):
            group = items[start:start+10]
            runner = Trial(args, tax, group, GroupJournal(journal,start), system)
            runner.ready = ready
            decisions = runner.run_level(tax.depth(PARENT)+1, {PARENT:[i['id'] for i in group]})
            if decisions is None:
                raise SystemExit('Stopped before completion; partial outputs retained')
            ready = runner.ready
            for item in group:
                i = item['id']
                decision = decisions[PARENT,i]
                after = [OTHER] if decision['stop'] else [c['id'] for c in decision['chosen']]
                if not after:
                    raise SystemExit('Unanswered decision')
                row = dict(id=i, source=item['source'], before=before[i], after=after,
                           discovery_item=i in discovery, decision=decision)
                rows.append(row)
                f.write(json.dumps(row,ensure_ascii=False)+'\n')
            f.flush()
    summary = dict(items=len(rows), model=MODEL, text_mode='excerpt', parent=PARENT,
                   before=Counter(k for r in rows for k in r['before']), after=Counter(k for r in rows for k in r['after']),
                   utility_from_other=sum(NEW in r['after'] and OTHER in r['before'] for r in rows),
                   utility_outside_discovery=sum(NEW in r['after'] and not r['discovery_item'] for r in rows),
                   cost=json.loads((out/'cost.json').read_text()))
    (out/'summary.json').write_text(json.dumps(summary,indent=2))
    print(summary)


if __name__ == '__main__':
    main()
