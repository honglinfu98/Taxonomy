"""Isolated Task A experiment using the Claude Code terminal and the complete v2 corpus."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from taxonomy.establishment import type_nodes as task

MODEL = 'gpt-6.3-astra'
EFFORT = {'CLAUDE_CODE_EFFORT_LEVEL': 'max', 'CLAUDE_EFFORT': 'max'}
OUT = task.OUT_DIR / 'astra_max'


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def save(path, data):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)


def terminal(_client, request, raw, label):
    instructions, corpus = (b['text'] for b in request['system'])
    prompt = corpus + '\n\n' + request['messages'][0]['content']
    fingerprint = digest(instructions + '\0' + prompt)
    audit = raw.with_suffix('.audit.json')
    if audit.exists():
        result = json.loads(audit.read_text())
        if result['prompt_sha256'] != fingerprint or result['output_sha256'] != digest(raw.read_text()):
            raise ValueError('Incompatible checkpoint')
        return dict(result, text=raw.read_text())
    if raw.exists():
        raise ValueError('Unverified raw response already present')
    print(f'{label}: sending {len(prompt):,} characters, {MODEL} max', flush=True)
    command = ['claude','-p','--model',MODEL,'--effort','max','--settings',json.dumps({'env':EFFORT}),
               '--tools','','--strict-mcp-config','--output-format','json','--system-prompt',instructions]
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='tax_a_') as cwd:
        proc = subprocess.run(command, cwd=cwd, input=prompt, text=True, capture_output=True,
                              env=dict(os.environ, **EFFORT), timeout=2700)
    if not proc.stdout.strip():
        raise RuntimeError(f'CLI exited {proc.returncode}: {proc.stderr[:180]}')
    answer = json.loads(proc.stdout)
    if answer.get('is_error') or proc.returncode:
        raise RuntimeError(f"CLI failed: {answer.get('subtype')} {str(answer.get('result'))[:230]}")
    transcript = next((Path.home()/'.claude/projects').glob('*/'+answer['session_id']+'.jsonl'))
    with transcript.open() as f:
        events = [json.loads(line) for line in f]
    rows = [x for x in events if x['type']=='assistant']
    if not rows or any((r.get('effort'), r.get('requestedModel'), r['message']['model']) != ('max',MODEL,MODEL) for r in rows):
        raise RuntimeError('Model or effort mismatch')
    if not any(x['type']=='user' and x['message']['content']==prompt for x in events):
        raise RuntimeError('Full prompt not confirmed in transcript')
    text = answer['result']
    parsed = task.records(text,'root_types' if label.startswith('step 1') else 'types')
    stop = 'max_tokens' if parsed['truncated'] else answer.get('stop_reason','end_turn')
    result = dict(prompt_sha256=fingerprint,output_sha256=digest(text),served_model=MODEL,effort='max',
                  seconds=round(time.monotonic()-start,2), stop_reason=stop,usage=answer['usage'],
                  requests=sorted({r['requestId'] for r in rows}),session=answer['session_id'])
    raw.write_text(text,encoding='utf-8')
    save(audit,result)
    print(f'{label}: {stop}, output tokens {answer["usage"]["output_tokens"]:,}',flush=True)
    if label.startswith('step 1') and (parsed['truncated'] or parsed['skipped']):
        raise ValueError('Incomplete root inventory; inspect before continuing')
    return dict(result,text=text)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--resume',action='store_true')
    args=parser.parse_args()
    corpus=task.load_corpus()
    docs=task.parse_corpus(corpus)
    config=dict(model=MODEL,effort='max',provider='claude-code',corpus_sha256=digest(corpus),
                documents=len(docs),corpus_chars=len(corpus),workers=1,rounds=5)
    print(config,flush=True)
    if config['corpus_sha256'] != 'b39f6cdaf722323937aed9ca1bbdd7444562b38c71e0510ef73190c6823eb2af':
        raise SystemExit('Not the v2 reference corpus')
    if not args.run:return
    if args.resume:
        if json.loads((OUT/'config.json').read_text())!=config or (OUT/'types.json').exists():
            raise SystemExit('Completed or incompatible run')
    else:
        OUT.mkdir(exist_ok=False)
        save(OUT/'config.json',config)
    result,meta=task.run(MODEL,'max','max',32000,1,5,output_dir=OUT,transport=terminal)
    meta.update(provider='claude-code',thinking='max requested',corpus_sha256=config['corpus_sha256'])
    report=task.verify(result['types'],docs)
    save(OUT/'types.verification.json',report)
    incomplete = meta['truncated_roots'] or any(c.get('skipped') for c in meta['per_call'])
    save(OUT/('types.partial.json' if incomplete else 'types.json'),dict(run=meta,**result))
    print(len(result['roots']),'roots,',len(result['types']),'types,',report['verified'],'verified citations')
    if incomplete:raise SystemExit('Incomplete output; see types.partial.json')


if __name__=='__main__':
    main()
