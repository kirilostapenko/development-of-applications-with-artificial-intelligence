import argparse,json,os,time,math
from pathlib import Path
from collections import Counter,defaultdict
from dataclasses import asdict
from app import images,extraction,rules

def flatten(x,p=''):
    if isinstance(x,dict):
        for k,v in x.items(): yield from flatten(v,f'{p}.{k}' if p else k)
    elif isinstance(x,list):
        for i,v in enumerate(x): yield from flatten(v,f'{p}.{i}')
    else: yield p,x

def normalize(k,v):
    if v is None:return None
    if k.split('.')[-1] in ('quantity','price','amount','total','vat','total_without_vat'): return rules.money(v)
    if k.endswith('iban'):return rules.iban(v)
    return rules.norm(v)

def compare(expected,actual,issues,decision):
    a,b=dict(flatten(expected)),dict(flatten(actual)); out=[]
    for k in sorted(a.keys()|b.keys()):
        x,y=a.get(k),b.get(k)
        status='правильно' if normalize(k,x)==normalize(k,y) else 'вигадка' if x is None else 'пропуск' if y is None else 'помилка'
        caught=any(i.field==k or k.startswith(i.field+'.') for i in issues)
        out.append(dict(field=k,expected=x,actual=y,status=status,caught=caught,critical=k in ('supplier.iban','supplier.code','total'),silent=decision=='auto' and status in ('помилка','вигадка')))
    return out

def main():
    p=argparse.ArgumentParser();p.add_argument('--side',type=int,choices=[800,1600],required=True);p.add_argument('--limit',type=int);p.add_argument('--delay',type=float,default=0,help='Seconds between API calls');p.add_argument("--retry-wait",type=float,default=60);p.add_argument("--max-retries",type=int,default=10);args=p.parse_args();images.IMAGE_MAX_SIDE=args.side
    if not math.isfinite(args.retry_wait) or args.retry_wait<=0 or args.max_retries<0:p.error("Invalid retry settings")
    if not math.isfinite(args.delay) or args.delay<0:p.error('--delay must be finite and nonnegative')
    root=Path('samples'); expected=json.loads((root/'expected.json').read_text(encoding='utf-8')); own=root/'own/expected.json'
    if own.exists():expected.update(json.loads(own.read_text(encoding='utf-8')))
    path=Path(f'eval/results_{args.side}.json'); results=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    attempted=False
    for k,v in list(expected.items())[:args.limit]:
        if k in results and 'error' not in results[k]:continue
        if attempted and args.delay:
            print(f'Waiting {args.delay:g} s...',flush=True);time.sleep(args.delay)
        attempted=True
        failed=False
        for attempt in range(args.max_retries+1):
            try:
                r=extraction.process((root/k).read_bytes()); data=asdict(r);data.update(raw=r.raw,variant=v['variant'],expected_decision=v['expected_decision'],expected_checks=v['expected_checks'],comparison=compare(v['fields'],r.document,r.issues,r.decision));results[k]=data
                break
            except (images.ImageError,extraction.llm.LLMError,OSError) as e:
                results[k]={'error':str(e)}
                path.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
                if isinstance(e,extraction.llm.LLMError) and '429' in str(e) and attempt<args.max_retries:
                    wait=min(300,max(args.retry_wait, args.retry_wait*2**min(attempt,4)))
                    print(f'{k}: API 429; retry {attempt+1}/{args.max_retries} in {wait:g} s',flush=True);time.sleep(wait)
                    continue
                print(k,str(e),flush=True);failed=True;break
        if failed:break
        path.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
        completed=sum('error' not in x for x in results.values())
        print(f'{completed}/{len(expected)} {k} {r.decision}',flush=True)
    groups=defaultdict(Counter);critical=Counter();matrix=Counter()
    for r in results.values():
        if 'error' in r:continue
        g=groups[r['variant']];g['files']+=1;g['decision_match']+=r['decision']==r['expected_decision'];g['prompt_tokens']+=(r['usage'] or {}).get('prompt_tokens',0) or 0;matrix[r['expected_decision']+' -> '+r['decision']]+=1
        for f in r['comparison']:
            g[f['status']]+=1;g['caught']+=f['caught'] and f['status'] in ('помилка','вигадка');g['silent']+=f['silent']
            if f['critical']:critical[f['status']]+=1
    Path(f'eval/summary_{args.side}.json').write_text(json.dumps(dict(groups=groups,critical=critical,decisions=matrix,completed=sum(g['files'] for g in groups.values()),expected=len(expected)),ensure_ascii=False,indent=2),encoding='utf-8')
if __name__=='__main__':main()
