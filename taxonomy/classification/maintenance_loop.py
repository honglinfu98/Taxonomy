"""Opt-in versioned D -> B -> C -> D automation. No changes to the original run."""
from __future__ import annotations

import json
import math
import re
import threading
from pathlib import Path
from types import SimpleNamespace

from taxonomy.classification import task_c as tc, task_d as td
from taxonomy.classification.deepseek_pilot import DeepSeekPilot, ds
from taxonomy.classification.flash_window import GroupJournal
from taxonomy.establishment import type_edges as edges


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(path, data):
    with path.open('x', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


class Budget:
    """Charge peak-rate reservations before sending. Keep them if usage is unavailable."""
    def __init__(self, root, limit):
        self.path = root/'usage.jsonl'
        self.limit = limit
        self.lock = threading.Lock()
        self.spent = 0
        if self.path.exists():
            with self.path.open() as f:
                self.spent = sum(e['delta_usd'] for e in map(json.loads, f))

    def record(self, model, delta, usage=None):
        with self.path.open('a') as f:
            f.write(json.dumps(dict(model=model, delta_usd=delta, usage=usage)) + '\n')
        self.spent += delta

    def __call__(self, messages, *, model, max_tokens, **kwargs):
        peak = ds.PEAK_PRICES[model]
        reserve = ds.CONTEXT_TOKENS * peak['input'] + max_tokens * peak['output']
        with self.lock:
            if self.spent + reserve > self.limit:
                raise SystemExit('Maintenance budget reserve reached; stopped before sending')
            self.record(model, reserve)
        rates = ds.prices(model)
        kwargs['max_retries'] = 0
        result = ds.chat(messages, model=model, max_tokens=max_tokens, **kwargs)
        u = result['usage']
        hits = u.get('prompt_cache_hit_tokens', 0)
        cost = ((u['prompt_tokens'] - hits) * rates['input'] + hits * rates['cache_read']
                + u['completion_tokens'] * rates['output'])
        with self.lock:
            self.record(model, cost - reserve, u)
        return result


def reviewed_types(folder, tax, records):
    """Bind review to exact proposal content. Unapproved proposals never reach B."""
    available = {}
    clusters = {(g['parent'], g['cluster']): g['ids'] for g in read(folder/'clusters.json')['groups']
                if g['status'] == 'candidate'}
    known = {s.strip().casefold() for t in tax.types.values() for s in [t['name'], *(t.get('aliases') or [])]}
    with (folder/'proposals.jsonl').open() as f:
        rows = list(map(json.loads, f))
    if len(rows) != len(clusters) or {(r['parent'], r['cluster']) for r in rows} != set(clusters):
        raise ValueError('Incomplete discovery; do not update')
    for row in rows:
        parent = row['parent']
        if 'error' in row:
            raise ValueError(f'Unvalidated discovery result under {parent}')
        ids = clusters[parent, row['cluster']]
        result = td.validate(row['result'], ids, records, known)
        for candidate in result['candidates']:
            entry = dict(parent=parent, cluster=row['cluster'], candidate=candidate)
            key = tc.sha256_text(json.dumps(entry, sort_keys=True))
            available[key] = entry
    if not available:
        return []
    if not (folder/'review.json').exists():
        save(folder/'review.json', available)
    if not (folder/'approved.json').exists():
        print(f'Paused for review: {folder}/review.json. Supply approved.json and rerun.')
        return None
    approved = read(folder/'approved.json')
    if not isinstance(approved, dict) or not set(approved) <= available.keys():
        raise ValueError('Approvals must map exact proposal hashes to new type IDs')
    additions = []
    reserved = set(tax.types) | {'none'}
    for key, new_id in approved.items():
        entry = available[key]
        candidate, parent = entry['candidate'], entry['parent']
        if parent == tc.ROOT_ID or parent not in tax.types:
            raise ValueError('New root types require separate Task A review')
        if not re.fullmatch('[a-z][a-z0-9_]*', new_id) or new_id.startswith('other__') or new_id in reserved:
            raise ValueError('Invalid or duplicate type ID')
        names = {s.strip().casefold() for s in [candidate['name'], *candidate['aliases']]}
        if known & names:
            raise ValueError('Duplicate name or alias in approved types')
        known.update(names)
        reserved.add(new_id)
        additions.append(dict(entry, id=new_id, proposal_hash=key))
    return additions


def reweight(types_file, tree_file, additions, dest, budget):
    """Add reviewed leaves, replacing only the affected sibling distributions."""
    data, graph = read(types_file), read(tree_file)
    by_id = {t['id']: t for t in data['types']}
    parents = {e['child']: e['parent'] for e in graph['edges']}
    if len(parents) != len(graph['edges']) or set(parents) != set(by_id) - set(data['roots']):
        raise ValueError('Maintenance requires the single-parent Task B graph')
    changed = {a['parent'] for a in additions}
    for a in additions:
        parent, c = by_id[a['parent']], a['candidate']
        if c['facet'] not in parent.setdefault('facets', []):
            parent['facets'].append(c['facet'])
        data['types'].append(dict(id=a['id'], name=c['name'], definition=c['definition'],
                                  aliases=c['aliases'], root=parent['root'], is_root=False, facets=[],
                                  citations=[], discovery=a))
        parents[a['id']] = a['parent']
    groups = [g for g in edges.parents_in_order(data, parents) if g['parent'] in changed]
    results, usage = edges.run_task_b(data, model='deepseek-v4-pro', mode='choice', orders=5,
                                      per_question=18, seed=0, reviewed_groups=groups, chat=budget)
    save(dest/'edge_scores.json', dict(results=results, usage=usage))
    if usage.get('failed_calls') or {r['parent'] for r in results} != changed:
        raise ValueError('Incomplete Task B update')
    for r in results:
        scores = r['children']
        if (any(c['orders'] != 5 or not 0 <= c['weight'] <= 1 for c in scores)
                or not math.isclose(sum(c['weight'] for c in scores), 1, abs_tol=1e-4)):
            raise ValueError('Incomplete or unnormalised sibling weights')
    updated = edges.taxonomy(data, results, parent_map=parents)
    old = {e['child']: e for e in graph['edges']}
    updated['edges'] = [e if e['parent'] in changed else old[e['child']] for e in updated['edges']]
    updated['parents'] += [r for r in graph['parents'] if r['parent'] not in changed]
    if any(e['weight'] is None for e in updated['edges']):
        raise ValueError('Missing Task B weights')
    updated['not_weighed'] = 0
    save(dest/'types.json', data)
    save(dest/'tree.json', updated)


class UpdateGroup(DeepSeekPilot):
    reserve = .32  # Flash peak upper estimate; the workspace budget checks every call.

    def complete(self, messages):
        return self.args.budget(messages, model=self.args.model, temperature=0, json_mode=True, max_tokens=16384)


class Refresh(tc.Descent):
    """Replay unaffected decisions; ask Flash only for the changed subtrees."""
    def __init__(self, *args):
        super().__init__(*args)
        self.groups = []
        size = self.args.group_size
        for start in range(0, len(self.items), size):
            a = SimpleNamespace(**vars(self.args))
            a.tag = str(Path(a.tag)/'groups'/str(start))
            Path(a.tag).mkdir(parents=True, exist_ok=True)
            self.groups.append(UpdateGroup(a, self.tax, self.items[start:start+size],
                                             GroupJournal(self.journal, start), self.system))

    def run_level(self, level, frontier):
        groups = [{} for _ in self.groups]
        for node, ids in frontier.items():
            for i in ids:
                groups[self.position[i] // self.args.group_size].setdefault(node, []).append(i)
        decisions = {}
        for worker, group in zip(self.groups, groups):
            if not group:
                continue
            result = worker.run_level(level, group)
            if result is None:
                return None
            decisions.update(result)
        self.spent = sum(w.spent for w in self.groups)
        return decisions


def refresh(run, dest, args, records, changed):
    config = read(run/'config.json')
    tax = tc.Taxonomy(dest/'types.json', dest/'tree.json')
    out = dest/'classification'
    out.mkdir()
    # Every prior decision outside an affected subtree is still valid. Its usage
    # belongs to the previous version, not to the cost of this update.
    journal = tc.Journal(out/'journal.jsonl')
    with (run/'journal.jsonl').open() as stream:
        for e in map(json.loads, stream):
            if e['node'] == tc.ROOT_ID or not changed.intersection(tax.path(e['node'])):
                journal.add(dict(e, usage={}, api_calls=0, inherited=True))
    journal.file.close()
    a = SimpleNamespace(**config)
    a.types, a.tree, a.tag, a.items = dest/'types.json', dest/'tree.json', str(out), args.items
    a.group_size = config.get('group_size', 10)
    a.retry_failed, a.dry_run, a.max_cost = False, False, args.max_usd
    a.budget = args.budget
    a.workers, a.progress, a.provider = 1, 10, 'deepseek'
    tc.mf.PRICES[a.model] = ds.prices(a.model)
    if tc.run(a, Refresh, selected_items=list(records.values())):
        raise RuntimeError('Task C paused; no subsequent discovery')
    rows = [json.loads(l) for l in (out/'labels.jsonl').read_text().splitlines()]
    graph = read(out/'classified_dag.json')
    if (not graph['complete'] or len(rows) != len(records) or {r['id'] for r in rows} != set(records)
            or any(r['unanswered'] or not (r['labels'] or r['off_topic']) for r in rows)
            or {(i,n['id']) for n in graph['nodes'] for i in n['item_ids']}
            != {(r['id'],l['id']) for r in rows for l in r['labels']}):
        raise ValueError('Incomplete Task C results or DAG mismatch')


def run_loop(args):
    args = SimpleNamespace(**vars(args))
    root = args.out.resolve()
    args.budget = Budget(root, args.max_usd)
    run = (tc.OUT / args.run).resolve()
    if args.model != 'deepseek-flash' or ds.BASE_URL.rstrip('/') != 'https://api.deepseek.com':
        raise ValueError('Use the baseline DeepSeek Flash endpoint for maintenance')
    for iteration in range(args.max_updates + 1):
        config = read(run/'config.json')
        if (config['model'] != args.model or config['batch'] != 1 or config['context'] != 'both'
                or not read(run/'summary.json')['complete']):
            raise ValueError('Start from a complete Flash run with one decision per journal record')
        tax = tc.Taxonomy(args.types, args.tree)
        records, _ = td.inputs(run, args.items, tax)
        folder = root/f'round_{iteration:03d}'
        folder.mkdir(parents=True, exist_ok=True)
        signature = dict(run=str(run), types=tax.files['types_sha256'], tree=tax.files['tree_sha256'],
                         items=config['items_sha256'], labels=tc.sha256_text((run/'labels.jsonl').read_text()),
                         eps=args.eps, min_samples=args.min_samples, vectors=str(args.vectors.resolve()))
        if not (folder/'discovered.json').exists():
            if (folder/'approved.json').exists():
                raise ValueError('Review current proposals before approving changes')
            if (folder/'proposals.jsonl').exists():
                raise ValueError('Interrupted discovery: inspect the partial results before restarting')
            td.run_discovery(args, run, folder)
            save(folder/'discovered.json', signature)
        elif read(folder/'discovered.json') != signature:
            raise ValueError('Maintenance inputs changed; use a new workspace')
        additions = reviewed_types(folder, tax, records)
        if iteration == args.max_updates:
            print('Final D completed. Update limit reached.')
            return
        if additions is None:
            return
        if not additions:
            print('No approved changes; stopping.')
            return
        if (folder/'updated.json').exists():
            if read(folder/'updated.json') != additions:
                raise ValueError('Prior approvals changed; use a new workspace')
        else:
            if (folder/'edge_scores.json').exists():
                raise ValueError('Incomplete update: inspect this version before restarting')
            reweight(args.types, args.tree, additions, folder, args.budget)
            refresh(run, folder, args, records, {a['parent'] for a in additions})
            save(folder/'updated.json', additions)
        args.types, args.tree = folder/'types.json', folder/'tree.json'
        run = folder/'classification'
