"""Build a self-contained, read-only Task C explorer from the most recent journal."""
import argparse
import json
from pathlib import Path

from taxonomy.classification import task_c as tc


def dataset(folder):
    config = json.loads((folder / 'config.json').read_text())
    tax = tc.Taxonomy(tc.TYPES_FILE, tc.TREE_FILE)
    # Reconstruct the exact historical input order, independent of current sampling rules.
    with (folder / 'labels.jsonl').open() as f:
        ids = [json.loads(line)['id'] for line in f]
    wanted = set(ids)
    records = {}
    directory = Path(config.get('items_dir', ''))
    if not config.get('items_dir') or not directory.is_dir():
        directory = tc.items_dir(config['text_mode']) if 'text_mode' in config else tc.LEGACY_ITEMS
    for source in config['sources']:
        with (directory / f'{source}.jsonl').open() as f:
            for line in f:
                row = json.loads(line)
                if row['id'] in wanted:
                    if config.get('selection') == 'unfiltered':
                        row.pop('on_topic', None)
                    elif config.get('all_items') is False:
                        row.setdefault('on_topic', True)  # Reproduce the original input hash after re-enumeration.
                    records[row['id']] = row
    papers = [records[i] for i in ids]
    if config.get('text_mode') == 'full':
        papers = [tc.FullItem(row, directory) for row in papers]
    digest = tc.sha256_text('\n'.join(json.dumps(p, sort_keys=True) for p in papers))
    if digest != config['items_sha256'] or any(config[k] != tax.files[k] for k in ('types_sha256', 'tree_sha256')):
        raise ValueError('Run inputs have changed')
    entries = {(e['level'], e['node'], e['items'][0]): e for e in map(json.loads, (folder / 'journal.jsonl').read_text().splitlines())}
    nodes = {k: dict(name=v['name'], definition=v['definition'], parent=None, weight=None) for k,v in tax.types.items()}
    root = tc.ROOT_ID
    nodes[root] = dict(name=root, definition=tc.ROOT_DEFINITION, parent=None, weight=None)
    for k in tax.types:
        parents = tax.parents.get(k, [])
        if len(parents) > 1:
            raise ValueError('This view requires the single-parent Task B graph')
        parent = parents[0] if parents else root
        nodes[k].update(parent=parent, weight=tax.weight.get((parent, k)))
    results = []
    for p in papers:
        labels, missing, off = {}, [], False
        frontier = [(0, root)]
        while frontier:
            depth, node = frontier.pop()
            e = entries.get((depth, node, p['id']))
            if not e or not e.get('answer'):
                missing.append(node)
                continue
            options = e['answer'][0]['chosen']
            chosen = [c for c in options if c['id'] in tax.describe(node)['child_ids']]
            if not chosen:
                other = tc.other_id(node)
                if node == root and any(c['id']=='none' for c in options) and not any(c['id']==other for c in options):
                    off = True
                    continue
                nodes.setdefault(other, dict(name='Other', parent=node, weight=None, definition=tax.other_node(node)['definition']))
                chosen = [next((c for c in options if c['id']==other), {'id':other})]
            for c in chosen:
                k = c['id']
                if tax.children.get(k):
                    frontier.append((depth+1,k))
                else:
                    quote = c.get('evidence','')
                    labels[k] = dict(score=c.get('confidence'), evidence=quote, verified=bool(quote) and tc.quote_found(quote, p['title']+' '+p['text']))
        status = 'Incomplete' if missing else 'Off-topic' if off else 'Classified'
        results.append(dict(id=p['id'], title=p['title'] or p['id'], year=p.get('year'), labels=labels, missing=missing, status=status))
    return dict(nodes=nodes, papers=results, root=root, model=config['model'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag', default='flash1500')
    parser.add_argument('--radial', action='store_true')
    args = parser.parse_args()
    folder = tc.OUT / args.tag
    data = dataset(folder)
    template = 'paper_radial.html' if args.radial else 'paper_dag.html'
    if args.radial:
        graph = json.loads((folder / 'classified_dag.json').read_text())
        expected = {(i,n['id']) for n in graph['nodes'] for i in n['item_ids']}
        if expected != {(p['id'], k) for p in data['papers'] for k in p['labels']}:
            raise ValueError('Journal and exported DAG disagree on membership')
    page = Path(__file__).with_name(template).read_text()
    output = folder / template
    output.write_text(page.replace('__DATA__', json.dumps(data, ensure_ascii=False).replace('<', r'\u003c')), encoding='utf-8')
    from collections import Counter
    print(output, Counter(p['status'] for p in data['papers']), sum(len(p['labels']) for p in data['papers']))
