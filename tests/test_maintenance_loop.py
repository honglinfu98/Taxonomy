"""Offline integration test of the opt-in D → B → C → D pipeline."""
import json
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from taxonomy.classification import maintenance_loop as loop, task_c as tc, task_c_items as index


class MaintenanceTest(unittest.TestCase):
    def test_budget(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(loop.ds, 'chat') as chat:
            b = loop.Budget(Path(tmp), 0.05)
            with self.assertRaises(SystemExit):
                b([], model='deepseek-flash', max_tokens=50)
            chat.assert_not_called()

    def test_review_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            run = base/'original'
            run.mkdir()
            items = index.write_index([dict(id=f'paper:{i}', source='paper', title='Sample', text=f'example {i}')
                                       for i in range(4)], 'paper', base, random.Random(7))
            tax = tc.Taxonomy(tc.TYPES_FILE, tc.TREE_FILE)
            parent = 'non_fungible_token'
            chain = [tc.ROOT_ID] + tax.path(parent)
            out = base/'updates'
            opts = SimpleNamespace(run=str(run), types=tc.TYPES_FILE, tree=tc.TREE_FILE, items=base,
                                   model='deepseek-flash', eps=.25, min_samples=2, parent=None, vectors=base,
                                   max_updates=1, max_usd=10, send=True, out=out)
            config = dict(model=opts.model, batch=1, group_size=4, text_mode='full', sources=['paper'],
                          effort='disabled', context='both', items=4, per_source=4, limit=4,
                          items_sha256=tc.sha256_text('\n'.join(json.dumps(i, sort_keys=True) for i in items)), **tax.files)
            loop.save(run/'config.json',config)
            loop.save(run/'summary.json',{'complete':True})
            journal = tc.Journal(run/'journal.jsonl')
            with (run/'labels.jsonl').open('w') as f, (base/'items.jsonl').open('w') as v:
                for j, item in enumerate(items):
                    i = item['id']
                    leaf = [tc.other_id(parent),tc.other_id(parent),'mass_minted_nft_series','none'][j]
                    labels = [] if j==3 else [dict(id=leaf,kind='other' if j<2 else 'leaf',parent=parent)]
                    f.write(json.dumps(dict(id=i, labels=labels, unanswered=[], off_topic=j==3))+'\n')
                    v.write(json.dumps(dict(id=i,row=j))+'\n')
                    route = chain if j!=3 else [tc.ROOT_ID]
                    for level,node in enumerate(route):
                        child = (route+[leaf])[level+1]
                        journal.add(dict(level=level,node=node,key=str(j),items=[i],answer=[dict(item='1',
                            chosen=[dict(id=child,confidence=1,evidence='example')])]))
            journal.file.close()
            np.save(base/'vectors.npy',np.ones((4,384)))
            events=[]
            def chat(messages, **kwargs):
                if 'Discover missing types' in messages[0]['content']:
                    events.append('D')
                    result = dict(decision='new_type',reason='fixture',candidates=[dict(name='Test NFT', aliases=[],
                        definition='A non-fungible token used in a test.',facet='Is it a test?',
                        evidence=[dict(id=i['id'],quote=tc.FullItem(i,base)['text']) for i in items[:2]])])
                else:
                    events.append('C')
                    tasks=json.loads(messages[1]['content'].splitlines()[-1])
                    self.assertEqual({r['item'] for r in tasks},{'1','2','3'})
                    self.assertEqual({r['node'] for r in tasks},{parent})
                    result=dict(items=[dict(node=parent,item=t['item'],chosen=[dict(id='test_nft',confidence=1,
                                        evidence='example')]) for t in tasks])
                return dict(usage=dict(prompt_tokens=200,prompt_cache_hit_tokens=200,prompt_cache_miss_tokens=0,
                                       completion_tokens=10),choices=[dict(finish_reason='stop',message=dict(content=json.dumps(result)))])
            def ask(system,y,ids,*args,**kwargs):
                events.append('B')
                self.assertEqual(y['id'],parent)
                self.assertEqual(set(ids),set(tax.children[parent])|{'test_nft'})
                return dict(usage=dict(input_tokens=0,cache_read_input_tokens=100),
                            choice=dict(p={i:1 for i in ids},sampled=ids[0],p_other=0,p_unseen=0))
            with patch.object(loop.ds,'chat',chat),patch.object(loop.edges,'ask',ask),patch.object(loop.ds,'BASE_URL','https://api.deepseek.com'):
                loop.run_loop(opts)
                self.assertEqual(events,['D'])
                first=out/'round_000'
                key=next(iter(loop.read(first/'review.json')))
                loop.save(first/'approved.json',{key:'test_nft'})
                loop.run_loop(opts)
                self.assertEqual(events,['D']+['B']*5+['C'])
                self.assertEqual(loop.read(out/'round_001'/'clusters.json')['groups'],[])
                self.assertEqual(loop.read(first/'classification'/'summary.json')['off_topic'],1)
                self.assertNotIn('test_nft',tax.types)
                loop.run_loop(opts)
                self.assertEqual(len(events),7)


if __name__ == '__main__':
    unittest.main()
