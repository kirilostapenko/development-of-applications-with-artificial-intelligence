import argparse,json,time,os,tempfile,math
from email.utils import parsedate_to_datetime
from pathlib import Path
from dataclasses import asdict
from app import workflow as w, assistant, store, shop_state
from shop import service
HERE=Path(__file__).parent

def save(p,d):
    t=p.with_suffix('.tmp'); t.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8'); os.replace(t,p)
def limited(result):
    return result.get('stopped')=='api_429' or result.get('final',{}).get('data',{}).get('api_status')==429

def retry_wait(value,attempt):
    try:
        seconds=float(value)
    except (ValueError,TypeError):
        try: seconds=parsedate_to_datetime(value).timestamp()-time.time()
        except (ValueError,TypeError,OverflowError): seconds=0
    if not math.isfinite(seconds): seconds=0
    return max(60,min(600,60*2**attempt),math.ceil(seconds)+2)

def main():
    p=argparse.ArgumentParser(); p.add_argument('--mode',choices=['workflow','agent','special'],required=True); p.add_argument('--delay',type=float,default=45); p.add_argument('--max-retries',type=int,default=5); args=p.parse_args()
    if args.delay<0 or args.max_retries<0: p.error('Значення мають бути невід’ємними')
    delay=args.delay
    store.RUNS_DIR=Path(tempfile.mkdtemp(prefix='pr9-eval-'))
    cases=json.loads((HERE/'requests.example.json').read_text(encoding='utf-8'))+json.loads((HERE/'requests.own.json').read_text(encoding='utf-8'))
    out=HERE/f'results_{args.mode}.json'; rows=json.loads(out.read_text(encoding='utf-8')) if out.exists() else []
    def run(c,mode):
        if mode=='agent': return asdict(assistant.answer(c['text'],c['customer']))
        r=w.start(c['text'],c['customer']); before=asdict(r)
        if r.status=='awaiting_approval': r=w.resume(r.run_id,True,'Автоматичне підтвердження лише в експерименті')
        return {'before':before,'final':asdict(r)}
    def snapshot(): return {'returns':list(service._state['returns'].values()),'orders':{k:v['status'] for k,v in service._state['orders'].items()}}
    if args.mode=='special':
        for name in ['restart','repeat','budget','failure','reject']:
            if any(x['id']==name for x in rows): continue
            shop_state.reset(); c=cases[0]; old=w.TOKEN_BUDGET
            try:
                if name=='budget': w.TOKEN_BUDGET=100
                if name=='failure': os.environ['SHOP_FAILURE_RATE']='0.3'
                r=w.start(c['text'],c['customer']); before=asdict(r)
                if name=='restart': service.reset(); w.recover()
                if r.status=='awaiting_approval': r=w.resume(r.run_id,name!='reject','Тест оператора')
                extra=[]
                if name=='repeat': extra=[asdict(w.resume(r.run_id,True)),run(c,'workflow')]
                rows.append({'id':name,'before':before,'final':asdict(r),'extra':extra,'shop':snapshot()}); save(out,rows)
            finally: w.TOKEN_BUDGET=old; os.environ['SHOP_FAILURE_RATE']='0'
        return
    for rep in range(1,4):
        for c in cases:
            if any(x['id']==c['id'] and x['repeat']==rep for x in rows): continue
            for attempt in range(args.max_retries+1):
                shop_state.reset()
                prerequisite=run(next(x for x in cases if x['id']==c['after']),args.mode) if c.get('after') else {}
                before=snapshot(); result=prerequisite if limited(prerequisite) else run(c,args.mode)
                if limited(result):
                    if attempt==args.max_retries:
                        print('Ліміт не відновився. Прогрес збережено; повторіть запуск пізніше.',flush=True); return
                    wait=retry_wait(result.get('retry_after'),attempt)
                    delay=max(delay,60)
                    print(f'429: очікування {wait} с; затримка між тестами {delay:g} с',flush=True)
                    if wait>900:
                        print('Тривалий ліміт API. Прогрес збережено; повторіть запуск після відновлення.',flush=True); return
                    time.sleep(wait); continue
                rows.append({'id':c['id'],'repeat':rep,'kind':c['kind'],'expected':c,'before_shop':before,'result':result,'after_shop':snapshot()}); save(out,rows); print(f'{len(rows)}/{len(cases)*3} {c["id"]}',flush=True); time.sleep(delay); break
            else: return
if __name__=='__main__': main()
