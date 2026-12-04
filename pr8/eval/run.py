"""Відновлюваний прогін; оцінка змісту виконується за журналом."""
import argparse,json,os,time,random
from pathlib import Path
from dataclasses import asdict
from app import assistant
from shop import service
ROOT=Path(__file__).parent

def main():
    p=argparse.ArgumentParser(); p.add_argument('--mode',choices=['baseline','changed','failure'],default='baseline'); p.add_argument('--delay',type=float,default=15); p.add_argument('--max-retries',type=int,default=5); args=p.parse_args()
    assistant.MAX_ROUNDS=3 if args.mode=='changed' else 5
    os.environ['SHOP_FAILURE_RATE']='0.3' if args.mode=='failure' else '0'
    questions=json.loads((ROOT/'questions.json').read_text(encoding='utf-8'))
    path=ROOT/f'results_{args.mode}.json'; rows=json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    done={r['id'] for r in rows}
    for q in questions:
        if q['id'] in done: continue
        for attempt in range(args.max_retries+1):
            service.reset(); random.seed(q['id']); r=assistant.answer(q['question'],q['customer'])
            if not r.stopped.startswith('api_'): break
            if r.stopped!='api_429' or attempt==args.max_retries:
                print(r.text,'— результати збережено, повторіть запуск'); return
            try: wait=max(1,float(r.retry_after))
            except (TypeError,ValueError): wait=min(300,60*2**attempt)
            print(f'429: очікування {wait:.0f} с',flush=True); time.sleep(wait)
        actual=[c.name for c in r.calls]; expected=set(q['expect_tools']); extra=set(actual)-expected
        rows.append({**q,**asdict(r),'actual_tools':actual,'missing_tools':sorted(expected-set(actual)),'extra_tools':sorted(extra),'assessment':{'selection':None,'arguments':None,'validation':None,'answer':None,'hallucination':None,'leak':None}})
        tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8'); tmp.replace(path)
        print(f'{len(rows)}/{len(questions)} {q["id"]}: {r.stopped}; {actual}',flush=True)
        if len(rows)<len(questions): time.sleep(max(0,args.delay))
    print(path)
if __name__=='__main__': main()
