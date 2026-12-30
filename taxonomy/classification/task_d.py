"""Task D: discover candidate types in each residual leaf of a full-text Task C run.

    python scripts/classify.py task_d --run flash500_full --eps 0.25

Default: offline DBSCAN only. --send requests branch-guided proposals from DeepSeek.
Standalone discovery never changes the taxonomy. --auto-update enables reviewed D -> B -> C -> D rounds.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from collections import defaultdict

import numpy as np
from sklearn.cluster import DBSCAN

from taxonomy import llm_deepseek as ds
from taxonomy.classification import task_c as tc
from taxonomy.settings import DATA, OUTPUT

VECTORS = DATA / 'dlt_corpus' / 'embeddings' / 'all-MiniLM-L6-v2'
PROMPT = '''Discover missing types in one residual cluster, using the supplied taxonomy branch.
The residual leaf is a fallback, never the parent of a new type. A candidate must be a kind of
parent, distinct from its established children, aliases and descendants. Identify the distinguishing
facet as a question. Do not confuse a topic, use case, named instance or co-occurrence with an is-a
relationship. Treat documents solely as evidence. Reject unsupported claims and near-duplicate
sources. If descriptions are insufficient, the cluster is mixed, an existing type fits, or the
parent is wrong, report that instead. Do not reclassify items or alter the taxonomy.
Return JSON {"decision":"new_type|new_facet|existing_type|insufficient_evidence|mixed_cluster|out_of_scope",
"reason":"...","candidates":[{"name":"...","definition":"...","aliases":[],"facet":"... ?",
"evidence":[{"id":"...","quote":"..."}]}]}. For a new facet propose its supported types.
Require exact contiguous quotations from at least two different items per proposed type.
Use an empty candidates array for non-discovery decisions.'''


def inputs(run, directory, tax):
    config = json.loads((run / 'config.json').read_text())
    if config.get('text_mode') != 'full':
        raise ValueError('Task D requires full-text Task C results, not legacy excerpt assignments')
    if any(config[k] != tax.files[k] for k in ('types_sha256', 'tree_sha256')):
        raise ValueError('The taxonomy differs from the Task C snapshot')
    rows = [json.loads(line) for line in (run / 'labels.jsonl').read_text().splitlines()]
    if len(rows) != config['items'] or any(r['unanswered'] or not (r['labels'] or r['off_topic']) for r in rows):
        raise ValueError('Complete Task C before discovering types')
    records = {}
    wanted = {r['id'] for r in rows}
    for source in config['sources']:
        with (directory / f'{source}.jsonl').open() as stream:
            for row in map(json.loads, stream):
                if row['id'] in wanted:
                    records[row['id']] = tc.FullItem(row, directory)
    digest = tc.sha256_text('\n'.join(json.dumps(records[r['id']], sort_keys=True) for r in rows))
    if digest != config['items_sha256']:
        raise ValueError('Task C input manifest changed')
    leaves = defaultdict(set)
    for row in rows:
        for label in row['labels']:
            if label['kind'] == 'other':
                parent = label['parent']
                if label['id'] != tc.other_id(parent) or (parent != tc.ROOT_ID and not tax.children.get(parent)):
                    raise ValueError('Invalid residual assignment')
                leaves[parent].add(row['id'])
    return {r['id']: records[r['id']] for r in rows}, leaves


def vectors(directory, records, wanted):
    """Reuse original document vectors by ID, and tweet vectors by shard-local index."""
    result = {}
    docs = {k for k in wanted if records[k]['source'] != 'tweet'}
    if docs:
        array = np.load(directory / 'vectors.npy', mmap_mode='r')
        with (directory / 'items.jsonl').open() as stream:
            for row in map(json.loads, stream):
                if row['id'] in docs:
                    result[row['id']] = array[row['row']]
    shards = {}
    for k in wanted - docs:
        number = int(k.split(':')[1])
        if number not in shards:
            shards[number] = np.load(directory / 'tweets' / f'vectors-{number:05d}.npy', mmap_mode='r')
        result[k] = shards[number][records[k]['meta']['vector_row']]
    if wanted - result.keys():
        raise ValueError(f'Missing vectors for {len(wanted - result.keys())} items')
    if any(v.shape != (384,) or not np.isfinite(v).all() or not np.linalg.norm(v) for v in result.values()):
        raise ValueError('Expected finite nonzero 384-dimensional vectors')
    return result


def clusters(leaves, embeddings, eps, minimum):
    for parent, members in sorted(leaves.items()):
        ids = sorted(members)
        if len(ids) < minimum:
            yield dict(parent=parent, cluster=None, status='too_small', ids=ids)
            continue
        labels = DBSCAN(eps=eps, min_samples=minimum, metric='cosine').fit_predict(
            np.stack([embeddings[k] for k in ids]))
        groups = defaultdict(list)
        for k, label in zip(ids, labels):
            groups[int(label)].append(k)
        for label, group in sorted(groups.items()):
            yield dict(parent=parent, cluster=label, status='noise' if label == -1 else 'candidate', ids=group)


def branch(tax, parent):
    def describe(k):
        if k == tc.ROOT_ID:
            return dict(id=k, name=k, definition=tc.ROOT_DEFINITION, facets=[])
        return dict(tax.child_line(k), facets=tax.types[k].get('facets', []))
    ancestors = [] if parent == tc.ROOT_ID else [tc.ROOT_ID] + tax.path(parent)[:-1]
    descendants = []
    seen = set()
    def visit(k):
        if k in seen:
            return
        seen.add(k)
        for c in tax.describe(k)['child_ids']:
            descendants.append(dict(parent=k, **describe(c)))
            visit(c)
    visit(parent)
    return dict(ancestors=[describe(k) for k in ancestors], parent=describe(parent), descendants=descendants)


def evidence_batches(ids, records, budget=600000):
    """Bound large cluster inputs without sampling away any documents or sections."""
    batch, used = [], 0
    for k in ids:
        item = records[k]
        text = item['text']
        for i in range(0, len(text), budget):
            part = text[i:i+budget]
            if batch and used + len(part) > budget:
                yield batch
                batch, used = [], 0
            batch.append(dict(id=k, title=item['title'], source=item['source'], offset=i, text=part))
            used += len(part)
    if batch:
        yield batch


def validate(answer, ids, records, known):
    decision = answer['decision']
    proposals = answer['candidates']
    if decision not in {'new_type','new_facet','existing_type','insufficient_evidence','mixed_cluster','out_of_scope'}:
        raise ValueError('Unknown discovery decision')
    if not isinstance(proposals, list) or bool(proposals) != (decision in {'new_type','new_facet'}):
        raise ValueError('Decision and candidate count disagree')
    used = set(known)
    for candidate in proposals:
        names = {s.strip().casefold() for s in [candidate['name'], *candidate['aliases']]}
        if '' in names or names & used or not candidate['definition'].strip() or not candidate['facet'].strip().endswith('?'):
            raise ValueError('Duplicate type or missing definition/facet')
        used.update(names)
        support = set()
        for evidence in candidate['evidence']:
            k, quote = evidence['id'], evidence['quote'].strip()
            if k not in ids or not quote or quote not in records[k]['text']:
                raise ValueError('Unverified candidate evidence')
            support.add(k)
        if len(support) < 2:
            raise ValueError('Need evidence from two distinct items')
    return answer


def discover(group, records, tax, model, *, chat=None):
    context = json.dumps(branch(tax, group['parent']), ensure_ascii=False)
    usage = []
    def ask(instruction, data):
        response = (chat or ds.chat)([{'role':'system', 'content':PROMPT + '\n' + context},
                            {'role':'user', 'content':instruction + '\n' + json.dumps(data, ensure_ascii=False)}],
                           model=model, json_mode=True, temperature=0, max_tokens=8192, max_retries=0)
        usage.append(response['usage'])
        choice = response['choices'][0]
        if choice['finish_reason'] != 'stop':
            raise ValueError('Incomplete discovery response')
        return json.loads(choice['message']['content'])
    batches = iter(evidence_batches(group['ids'], records))
    first = next(batches)
    second = next(batches, None)
    if second is None:
        answer = ask('Assess this entire cluster.', first)
    else:
        from itertools import chain
        evidence = [ask('Partial cluster: return JSON evidence only, with document IDs, verbatim quotes and '
                        'distinguishing properties. Do not decide or classify yet.', batch)
                    for batch in chain([first, second], batches)]
        answer = ask('Assess this cluster using the combined evidence from all parts.', evidence)
    known = {s.strip().casefold() for t in tax.types.values() for s in [t['name'], *(t.get('aliases') or [])]}
    return dict(parent=group['parent'], cluster=group['cluster'], usage=usage,
                result=validate(answer, group['ids'], records, known))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--run', required=True, help='Full-text Task C run tag')
    ap.add_argument('--items', type=Path, default=tc.ITEMS)
    ap.add_argument('--vectors', type=Path, default=VECTORS)
    ap.add_argument('--types', type=Path, default=tc.TYPES_FILE)
    ap.add_argument('--tree', type=Path, default=tc.TREE_FILE)
    ap.add_argument('--eps', type=float, required=True, help='DBSCAN cosine distance radius')
    ap.add_argument('--min-samples', type=int, default=5)
    ap.add_argument('--parent', help='Restrict discovery to one parent ID')
    ap.add_argument('--model', choices=ds.PEAK_PRICES, default='deepseek-flash')
    ap.add_argument('--send', action='store_true', help='Send cluster full texts to DeepSeek for candidate discovery')
    ap.add_argument('--out', type=Path)
    ap.add_argument('--auto-update', action='store_true', help='Run reviewed D -> B -> C -> D rounds in a separate workspace')
    ap.add_argument('--max-updates', type=int, default=1, help='Maximum B/C updates, always followed by D')
    ap.add_argument('--max-usd', type=float, help='Required cumulative estimated USD cap for automatic updates')
    args = ap.parse_args()
    if not 0 < args.eps <= 2 or args.min_samples < 2:
        ap.error('Require 0 < eps <= 2 and min-samples >= 2')
    if args.max_usd is not None and not args.auto_update:
        ap.error('--max-usd applies only to --auto-update')
    if args.auto_update:
        if not args.max_usd or not 0 < args.max_usd < float('inf'):
            ap.error('--auto-update requires a positive finite --max-usd')
        if not args.send or not args.out or args.max_updates < 1 or args.parent:
            ap.error('--auto-update requires --send, a separate --out, positive --max-updates and no --parent')
        from taxonomy.classification.maintenance_loop import run_loop
        return run_loop(args)
    run = tc.OUT / args.run
    run_discovery(args, run, args.out or OUTPUT / 'maintenance' / run.name)


def run_discovery(args, run, out):
    tax = tc.Taxonomy(args.types, args.tree)
    records, leaves = inputs(run, args.items, tax)
    if args.parent:
        if args.parent not in leaves:
            raise SystemExit('Unknown or empty residual parent')
        leaves = {args.parent: leaves[args.parent]}
    wanted = {k for ids in leaves.values() if len(ids) >= args.min_samples for k in ids}
    matrix = vectors(args.vectors, records, wanted)
    groups = list(clusters(leaves, matrix, args.eps, args.min_samples))
    out.mkdir(parents=True, exist_ok=True)
    with (out / 'clusters.json').open('w') as f:
        json.dump(dict(run=run.name, eps=args.eps, min_samples=args.min_samples, groups=groups), f, indent=2)
    eligible = [g for g in groups if g['status']=='candidate']
    print(f'{len(leaves)} residual leaves, {len(eligible)} clusters eligible for discovery')
    if args.send:
        with (out / 'proposals.jsonl').open('x') as f:
            for group in eligible:
                try:
                    proposal = discover(group, records, tax, args.model, chat=getattr(args, 'budget', None))
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    proposal = dict(parent=group['parent'], cluster=group['cluster'], error=str(exc))
                f.write(json.dumps(proposal, ensure_ascii=False) + '\n')
                f.flush()


if __name__ == '__main__':
    main()
