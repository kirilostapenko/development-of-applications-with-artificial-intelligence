"""Автоматизовані прогони через окремий локальний сервер; .env не змінюється."""
import argparse, os, sys, subprocess, time, json, urllib.request, socket
from pathlib import Path
from dotenv import load_dotenv
from .replay import order, make_sequence, summarize

def run(label, settings, ids, fresh=False, concurrency=1):
    from concurrent.futures import ThreadPoolExecutor
    root=Path('eval/runs')/label; root.mkdir(parents=True,exist_ok=True)
    for name in ('app.jsonl','budget.json'):
        (root/name).unlink(missing_ok=True)
    env={**os.environ,'LOG_FILE':str(root/'app.jsonl'),'BUDGET_FILE':str(root/'budget.json'),'RATE_LIMIT_PER_MINUTE':'100',**settings}
    with socket.socket() as s: s.bind(('127.0.0.1',0)); port=s.getsockname()[1]
    base=f'http://127.0.0.1:{port}'
    with (root/'server.txt').open('w',encoding='utf-8') as log:
        proc=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--port',str(port)],env=env,stdout=log,stderr=log)
        try:
            for _ in range(100):
                try:
                    with urllib.request.urlopen(base+'/api/health',timeout=1): break
                except OSError: time.sleep(.1)
            else: raise RuntimeError('Сервер не запустився: '+str(root/'server.txt'))
            def one(item):
                i,rid=item; r=order(base,rid,'eval',fresh,120); print(label,i+1,rid,r.get('status'),flush=True); return r
            with ThreadPoolExecutor(max_workers=concurrency) as pool: rows=list(pool.map(one,enumerate(ids)))
            with urllib.request.urlopen(base+'/api/usage') as response: usage=json.load(response)
            data={'settings':settings,'rows':rows,'summary':summarize(rows),'usage':usage}; (root/'results.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
        finally:
            proc.terminate(); proc.wait(timeout=15)
    with (root/'analysis.txt').open('w',encoding='utf-8') as f: subprocess.run([sys.executable,'-m','eval.analyze',str(root/'app.jsonl')],stdout=f,check=True,env={**os.environ,'PYTHONIOENCODING':'utf-8'})
    return data

def main():
    load_dotenv(); p=argparse.ArgumentParser(); p.add_argument('--mode',choices=['mock','real'],required=True); a=p.parse_args()
    ids=[f'd{i:02}' for i in range(1,9)]
    if a.mode=='real':
        if not os.getenv('LLM_API_KEY'): raise SystemExit('Додайте LLM_API_KEY до .env')
        run('real',{'LLM_PROVIDER':'openai','CACHE_ENABLED':'0','BUDGET_DAILY_USD':'1'},ids+ids[:2]); return
    common={'LLM_PROVIDER':'mock','MOCK_FIRST_DELAY_MS':'30','MOCK_DELAY_MS':'10','MOCK_FAILURE_RATE':'0','LLM_FALLBACK':'none','BUDGET_DAILY_USD':'1'}
    seq=make_sequence(ids,20,1,.5)
    for label,settings,items,fresh,n in [('no_cache',{'CACHE_ENABLED':'0'},seq,False,1),('cache',{'CACHE_ENABLED':'1'},seq,False,1),('parallel',{'CACHE_ENABLED':'1'},['d01']*5,False,5),('fresh',{'CACHE_ENABLED':'1'},['d01']*2,True,1),('failure',{'CACHE_ENABLED':'0','MOCK_FAILURE_RATE':'1','LLM_BACKOFF_BASE':'.05'},['d01'],False,1),('slow',{'CACHE_ENABLED':'0','MOCK_FIRST_DELAY_MS':'900'},['d01','d02'],False,1),('budget',{'CACHE_ENABLED':'0','BUDGET_DAILY_USD':'.0013','BUDGET_WARN_AT':'.1'},['d01']*5,False,1)]:
        run(label,{**common,**settings},items,fresh,n)
if __name__=='__main__': main()
