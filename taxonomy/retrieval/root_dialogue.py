"""Replay and score blind, root-first paper retrieval dialogues against Task C postings."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import random

from sklearn.feature_extraction.text import TfidfVectorizer

from taxonomy.classification import task_c as tc

RUNS = ('flash1500', 'flash3000_offset1500', 'flash500_papers_5000_patents_unfiltered')


def corpus():
    rows = {}
    for tag in RUNS:
        with (tc.OUT/tag/'labels.jsonl').open() as f:
            for r in map(json.loads, f):
                if r['source'] == 'paper':
                    if r['id'] in rows:
                        raise ValueError('Overlapping source runs')
                    rows[r['id']] = r
    with (tc.LEGACY_ITEMS/'paper.jsonl').open() as f:
        docs = {r['id']:r for r in map(json.loads,f) if r['id'] in rows}
    if docs.keys() != rows.keys():
        raise ValueError('Missing indexed papers')
    return rows, docs


def sample(rows, seed=7, count=5):
    eligible = sorted((r for r in rows.values() if not r['unanswered'] and not r['off_topic'] and r['labels']
                       and all(l['kind']=='leaf' for l in r['labels'])), key=lambda r:r['id'])
    random.Random(seed).shuffle(eligible)
    targets, seen = {}, set()
    for r in eligible:
        labels = {l['id'] for l in r['labels']}
        if labels & seen:
            continue
        seen.update(labels)
        targets[chr(65+len(targets))] = r['id']
        if len(targets)==count:
            break
    return targets, len(eligible)


def all_targets(rows, tax):
    ids = sorted(i for i, row in rows.items() if row['labels'] and not row['off_topic']
                 and not row['unanswered'] and all(label['kind'] == 'leaf'
                 and label['id'] in tax.types and not tax.children.get(label['id'])
                 and not label['id'].startswith('other__') for label in row['labels']))
    random.Random(7).shuffle(ids)
    return {f'P{j:04d}':i for j,i in enumerate(ids,1)}


def score(folder):
    targets = json.loads((folder/'targets.json').read_text())
    dialogue = json.loads((folder/'dialogue.json').read_text())
    rows, docs = corpus()
    selected, eligible = sample(rows)
    tax = tc.Taxonomy(tc.TYPES_FILE, tc.TREE_FILE)
    expanded = targets == all_targets(rows, tax)
    if (not expanded and targets != selected) or targets.keys()!=dialogue.keys():
        raise ValueError('Unexpected target sample or missing dialogue')
    ids = sorted(rows)
    postings = defaultdict(int)
    for j,i in enumerate(ids):
        for label in rows[i]['labels']:
            for node in label['path']:
                postings[node] |= 1 << j
    vectorizer = TfidfVectorizer(stop_words='english', sublinear_tf=True, ngram_range=(1,2))
    matrix = vectorizer.fit_transform(docs[i]['title']+' '+docs[i]['text'] for i in ids)
    cases = {}
    for case,i in targets.items():
        node = tc.ROOT_ID
        pool = (1 << len(ids))-1
        bonus = [0.0]*len(ids)
        turns, query = [], []
        for turn_index,(question, answer, child) in enumerate(dialogue[case]):
            # A blind route may have no supported next child. Keep it in the denominator.
            abstain = child == 'abstain' and turn_index == len(dialogue[case])-1 and turn_index > 0
            if not abstain and child not in tax.describe(node)['child_ids']:
                raise ValueError(f'{case}: not an immediate established child of {node}: {child}')
            query.append(answer)
            scores = (matrix @ vectorizer.transform([' '.join(query)]).T).toarray().ravel()
            mask = 0 if abstain else postings[child]
            pool &= mask
            strict = []
            for j in range(len(ids)):
                if (mask >> j) & 1:
                    bonus[j] += .05
                if (pool >> j) & 1:
                    strict.append(j)
            methods = {'text':(range(len(ids)), scores), 'hybrid':(range(len(ids)), scores+bonus), 'strict':(strict,scores)}
            ranks, first = {}, {}
            for method,(candidates,values) in methods.items():
                order = sorted(candidates, key=lambda j:(-values[j],ids[j]))
                ranked = [ids[j] for j in order]
                ranks[method] = ranked.index(i)+1 if i in ranked else None
                first[method] = ranked[0] if ranked else None
            turns.append(dict(parent=node, question=question, answer=answer, child=child, candidates=len(strict), ranks=ranks, first=first))
            node = child
        if tax.children.get(node) or not turns:
            raise ValueError(f'{case}: did not reach a leaf')
        cases[case] = dict(title=docs[i]['title'], id=i, indexed_paths=[l['path'] for l in rows[i]['labels']], turns=turns)
    metrics = {}
    for stage, idx in [('root',0),('leaf',-1)]:
        for method in methods:
            ranks = [v['turns'][idx]['ranks'][method] for v in cases.values()]
            metrics[stage+'_'+method] = dict(top1=ranks.count(1), top5=sum(bool(r and r<=5) for r in ranks),
                retained=sum(r is not None for r in ranks), mrr=sum(1/r for r in ranks if r)/len(ranks))
    if expanded:
        for stage, idx in [('root',0),('leaf',-1)]:
            for method in methods:
                metrics[stage+'_'+method]['top10'] = sum((v['turns'][idx]['ranks'][method] or len(ids)+1) <= 10 for v in cases.values())
    result = dict(candidates=len(ids), eligible=eligible, metrics=metrics, cases=cases)
    (folder/'results.json').write_text(json.dumps(result,indent=2,ensure_ascii=False))
    report = ['# Root-first retrieval with a full-paper expert', '',
              f'{len(ids):,} indexed papers; {eligible} eligible targets. Seed 7, sorted IDs then shuffle, skipping previously sampled leaf labels. Every target has established leaves only. The index retains all distractors, including off-topic papers.', '',
              'Two agent contexts handled all five cases, one per role. The facet agent asked first, using the root menu, then adapted questions to the answers and current child menu. The expert read complete available paper texts. Neither received indexed assignments or ranks. One path per case, with no backtracking. The root has no stored question. Questions are generated, not necessarily verbatim stored facets.', '',
              'Rank by cumulative expert answers only against titles and excerpts (TF-IDF cosine, unigrams and bigrams, English stop words, sublinear TF). Hybrid adds 0.05 per matched path node. Strict intersects bitsets, then ranks by cosine. Ties by ID. Exclusion contributes zero reciprocal rank.', '',
              '|Stage and method|Top 1|Top 5|Retained|MRR|','|---|---:|---:|---:|---:|']
    if expanded:
        report[2] = f'{len(ids):,} indexed papers, all {len(targets)} eligible targets, including repeated leaf types. No target carries an other label. All papers remain in the candidate index.'
        report[4] = 'Two separate max-effort agent contexts per group of up to five targets. The facet agent asks first at the root, then follows one branch without backtracking. The expert receives complete paper texts with searchable taxonomy and corpus references. Neither receives indexed labels or rankings.'
    if any(v['turns'][-1]['child']=='abstain' for v in cases.values()):
        report[5:5] = ['Leaf metrics include terminal abstentions. An abstention yields no strict result, adds no hybrid bonus and retains the last expert answer for text scoring.', '']
    if (folder/'context.md').is_file():
        report[5:5] = [(folder/'context.md').read_text().strip(), '']
    for key,m in metrics.items():
        report.append(f"|{key}|{m['top1']}|{m['top5']}|{m['retained']}|{m['mrr']:.3f}|")
    for case,v in cases.items():
        report.extend(['', f"## {case}. {v['title']}", '', 'Indexed: '+ '; '.join(' → '.join(p) for p in v['indexed_paths'])])
        for t in v['turns']:
            report.extend(['',f"**{t['parent']}**: {t['question']}", '', t['answer'], '',
                           f"Selected `{t['child']}`. Strict candidates: {t['candidates']}. Ranks: " + ', '.join(f'{k} {r or "excluded"}' for k,r in t['ranks'].items())])
    (folder/'report.md').write_text('\n'.join(report)+'\n')
    print(json.dumps(metrics,indent=1))
    if expanded:
        return
    for case,v in cases.items():
        print(case,v['title'],v['indexed_paths'],[(t['child'],t['candidates'],t['ranks']) for t in v['turns']])


def compare(baseline, folder):
    """Compare rankings only when the two runs have the same targets and index paths."""
    old, new = [json.loads((p/'results.json').read_text()) for p in (baseline, folder)]
    if old['candidates'] != new['candidates'] or old['cases'].keys() != new['cases'].keys():
        raise ValueError('Different candidate counts or case sets')
    lines = ['# Root-first expert context comparison', '',
             f'Baseline: `{baseline.name}`. Rerun: `{folder.name}`. Ranks are measured after the final question. '
             'Excluded targets receive zero reciprocal rank. Follow-up questions and answers can vary across runs.', '',
             '|Method|Top 1 before|Top 1 after|Top 5 before|Top 5 after|MRR before|MRR after|',
             '|---|---:|---:|---:|---:|---:|---:|']
    for key, b in new['metrics'].items():
        a = old['metrics'][key]
        lines.append(f"|{key}|{a['top1']}|{b['top1']}|{a['top5']}|{b['top5']}|{a['mrr']:.3f}|{b['mrr']:.3f}|")
    lines += ['', '|Case|Paper|Leaf before|Leaf after|Text rank|Hybrid rank|Strict rank|',
              '|---|---|---|---|---:|---:|---:|']
    for case, record in new['cases'].items():
        prior = old['cases'][case]
        if (any(record[k] != prior[k] for k in ('id', 'indexed_paths')) or
                record['turns'][0]['question'] != prior['turns'][0]['question']):
            raise ValueError(f'Changed target, labels or opening question: {case}')
        a, b = prior['turns'][-1], record['turns'][-1]
        cells = [case, record['title'], a['child'], b['child']]
        for method in ('text','hybrid','strict'):
            cells.append(f"{a['ranks'][method] or 'excluded'} → {b['ranks'][method] or 'excluded'}")
        lines.append('|'+'|'.join(cells)+'|')
    (folder/'comparison.md').write_text('\n'.join(lines)+'\n')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--folder',type=Path,default=tc.OUTPUT/'retrieval'/'root_to_leaf_01')
    ap.add_argument('--compare', type=Path, help='Previous experiment folder with results.json')
    args = ap.parse_args()
    score(args.folder)
    if args.compare:
        compare(args.compare, args.folder)


if __name__=='__main__':
    main()
