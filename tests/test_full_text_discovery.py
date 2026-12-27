"""Offline tests for full-text Task C and residual-only Task D."""
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from taxonomy.classification import task_c as tc, task_c_items as index, task_d as td
from taxonomy.classification.astra_pilot import LevelPilot


class FullText(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tax = tc.Taxonomy(tc.TYPES_FILE, tc.TREE_FILE)

    def test_text_sources(self):
        full = 'paragraph\n' * 1100 + 'last claim Ω'
        for source, reader, cols in [('patent',index.patent_items,{'Title':['Patent'],'Patent Number':['7']}),
                                      ('paper',index.paper_items,{'title':['Paper'],'paperId':['9'],'abstract':['short ' * 80]})]:
            path = self.root / (source + '.parquet')
            pq.write_table(pa.table(dict(cols, text=[full])), path)
            row = index.write_index(reader(path), source, self.root, random.Random(1))[0]
            item = index.FullItem(row, self.root)
            self.assertEqual(item['text'], full)
            self.assertIn(full, tc.item_block([item])['text'])
            with self.assertRaises(ValueError):
                index.FullItem(dict(row, text='legacy excerpt'), self.root)
        paths = [self.root / f'twt-{i:05d}.parquet' for i in (0,1)]
        for path in paths:
            pq.write_table(pa.table({'tweet':[full]}), path)
        tweets, _ = index.tweet_items(paths, 2, random.Random(7))
        self.assertEqual({t['id'] for t in tweets}, {'tweet:0:0','tweet:1:1'})
        self.assertTrue(all(t['meta']['vector_row']==0 and t['text']==full for t in tweets))

    def test_matched_input_modes(self):
        full = self.root / 'full'
        short = self.root / 'short'
        full.mkdir()
        short.mkdir()
        path = self.root / 'sci-00000.parquet'
        body = 'body ' * 600 + 'final finding'
        pq.write_table(pa.table({'paperId':['a','b'], 'title':['First','Second'],
                                 'abstract':['abstract ' * 500, 'short'], 'text':[body,body]}), path)
        index.write_index(index.paper_items(path), 'paper', full, random.Random(7))
        index.write_excerpts(index.paper_items(path, 'excerpt'), 'paper', short, random.Random(7))
        args = SimpleNamespace(sources=['paper'], per_source=0, limit=0, items=short, text_mode='excerpt')
        previous = tc.load_items(args)
        self.assertEqual([p['words'] for p in previous], [450, 450])
        self.assertEqual({p['id']:p['text'].split()[0] for p in previous}, {'paper:a':'abstract','paper:b':'body'})
        args.items = full
        with self.assertRaises(ValueError):
            tc.load_items(args)
        args.text_mode = 'full'
        updated = tc.load_items(args)
        self.assertEqual([p['id'] for p in previous], [p['id'] for p in updated])
        self.assertTrue(all(p['text'] == body for p in updated))
        args.items = short
        with self.assertRaises(ValueError):
            tc.load_items(args)
        patent = self.root / 'pat-00000.parquet'
        pq.write_table(pa.table({'Patent Number':['1'], 'Title':['Test patent'],
                                 'text':['### Abstract\n' + 'invention ' * 50 + '\n### Claims\nlate claim']}), patent)
        self.assertEqual(next(index.patent_items(patent, 'excerpt'))['text'], ('invention ' * 50).strip())
        self.assertIn('late claim', next(index.patent_items(patent, 'full'))['text'])

    def test_all_parts(self):
        text = 'x' * tc.PART_CHARS + ' final evidence'
        items = [dict(id='p', source='paper', text=text)]
        self.assertEqual(''.join(p[0]['text'] for p in tc.document_parts(items)), text)
        args = SimpleNamespace(tag=str(self.root), model=tc.mf.DEFAULT_MODEL, batch=1, retry_failed=False, max_cost=10)
        for incomplete in [True, False]:
            journal = tc.Journal(self.root / str(incomplete))
            self.addCleanup(journal.file.close)
            runner = LevelPilot(args, self.tax, items, journal, tc.system_blocks('none',''))
            def send(level, payload, fingerprint):
                last = 'final evidence' in payload['input'][-2]['content']
                chosen = dict(id='digital_asset' if last else 'none',confidence=1,evidence='final evidence' if last else '')
                return ([] if incomplete and last else [dict(node=tc.ROOT_ID,item='1',chosen=[chosen])]), {'input':1}
            with patch.object(runner, 'send_level', send, create=True):
                result = runner.run_level(0, {tc.ROOT_ID:['p']})
            if incomplete:
                self.assertIsNone(result)
                self.assertFalse(journal.all())
            else:
                chosen = result[tc.ROOT_ID,'p']['chosen'][0]
                self.assertEqual(chosen['id'], 'digital_asset')
                self.assertTrue(chosen['evidence_found'])

    def test_residual_discovery(self):
        records = {str(i):dict(id=str(i), title='Test', text=f'full text {i}', source='paper') for i in range(4)}
        vectors = {str(i):np.eye(384)[i//3] for i in range(4)}
        leaves = {'smart_contract':set(records), 'blockchain':{'0'}}
        groups = list(td.clusters(leaves,vectors,.1,2))
        self.assertEqual({g['status'] for g in groups},{'candidate','noise','too_small'})
        group = next(g for g in groups if g['status']=='candidate')
        self.assertEqual(group['ids'],['0','1','2'])
        proposal = dict(name='Test concept', aliases=[], definition='Test only', facet='Which function?',
                        evidence=[dict(id=str(i),quote=f'full text {i}') for i in range(2)])
        answer = dict(decision='new_type', reason='Test', candidates=[proposal])
        def fake(messages, **kwargs):
            self.assertIn('liquidity_pool',messages[0]['content'])
            self.assertIn('full text 2', messages[1]['content'])
            self.assertNotIn('full text 3', messages[1]['content'])
            return dict(usage={},choices=[dict(finish_reason='stop',message={'content':json.dumps(answer)})])
        with patch.object(td.ds, 'chat', fake):
            result = td.discover(group,records,self.tax,'deepseek-flash')
        self.assertEqual(result['parent'],'smart_contract')
        with self.assertRaises(ValueError):
            td.validate(answer,group['ids'],records,{'test concept'})
        proposal['evidence'][0]['quote'] = 'fabrication'
        with self.assertRaises(ValueError):
            td.validate(answer,group['ids'],records,set())


if __name__ == '__main__':
    unittest.main()
