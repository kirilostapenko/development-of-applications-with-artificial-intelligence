"""Автоматичні API-перевірки без мережі; real — п'ять звернень Groq."""
import argparse, os, time, json, uuid, importlib, random
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()
from fastapi.testclient import TestClient
from app import gateway, jobs, limits
from app.main import app

BASE={'LLM_PROVIDER':'mock','LLM_FALLBACK':'none','LLM_TIMEOUT':'2','LLM_IDLE_TIMEOUT':'1','LLM_TOTAL_TIMEOUT':'5','LLM_MAX_ATTEMPTS':'3','LLM_BACKOFF_BASE':'.05','LLM_MAX_CONCURRENT':'2','RATE_LIMIT_PER_MINUTE':'10','MOCK_FIRST_DELAY_MS':'30','MOCK_DELAY_MS':'10','MOCK_FAILURE_RATE':'0','MOCK_FAILURE_KIND':'unavailable','MOCK_RETRY_AFTER':'.2'}
def main():
    p=argparse.ArgumentParser();p.add_argument('--mode',choices=['mock','real'],default='mock'); mode=p.parse_args().mode
    out=Path(__file__).parent/f'results_{mode}.json'; results=[]
    c=TestClient(app)
    def config(**kw):
        os.environ.update(BASE|{k:str(v) for k,v in kw.items()}); importlib.reload(gateway); limits.PER_MINUTE=int(os.environ["RATE_LIMIT_PER_MINUTE"]); limits._history.clear()
    def create(id='d01',client=None): return c.post('/api/drafts',json={'request_id':id,'client':client or uuid.uuid4().hex})
    def collect(r,cancel=False):
        assert r.status_code==202,r.text
        d=r.json(); id=d['draft_id']; start=time.monotonic()
        if cancel:
            time.sleep(.12); c.post(f'/api/drafts/{id}/cancel')
        while True:
            d=c.get(f'/api/drafts/{id}').json()
            if d['status'] in jobs.TERMINAL: break
            if time.monotonic()-start>gateway.TOTAL_TIMEOUT+5: raise RuntimeError('Зависла чернетка')
            time.sleep(.03)
        d['events']=list(jobs.get(id).events); return d
    def save(n,label,data,passed,settings):
        results.append({'scenario':n,'name':label,'passed':passed,'settings':settings,'result':data});out.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8'); print(n,label,passed,flush=True)
    if mode=='real':
        if not os.getenv('LLM_API_KEY'): raise SystemExit('Вкажіть LLM_API_KEY у .env')
        os.environ['LLM_PROVIDER']='openai'; os.environ['LLM_FALLBACK']='none'; importlib.reload(gateway)
        for i in range(1,6):
            d=collect(create(f'd{i:02}')); save(16,f'd{i:02}',d,d['status']=='done',gateway.settings());time.sleep(2)
        return
    cases=[(1,'Звичайна',{},'done'),(2,'Таймаут спроби',{'LLM_TIMEOUT':.2,'MOCK_FIRST_DELAY_MS':500},'failed'),(3,'Бездіяльність',{'LLM_IDLE_TIMEOUT':.15,'MOCK_DELAY_MS':400},'failed'),(5,'Постійний збій',{'MOCK_FAILURE_RATE':1},'failed'),(6,'Fallback',{'MOCK_FAILURE_RATE':1,'LLM_FALLBACK':'mock'},'done'),(7,'Auth',{'MOCK_FAILURE_RATE':1,'MOCK_FAILURE_KIND':'auth'},'failed'),(8,'429',{'MOCK_FAILURE_RATE':1,'MOCK_FAILURE_KIND':'rate_limit'},'failed'),(9,'Обрив',{'MOCK_FAILURE_RATE':1,'MOCK_FAILURE_KIND':'mid_stream'},'failed'),(10,'Бюджет',{'LLM_TOTAL_TIMEOUT':.35,'LLM_TIMEOUT':.2,'MOCK_FIRST_DELAY_MS':500},'failed'),(11,'Скасування',{'MOCK_DELAY_MS':100},'cancelled'),(17,'Без ключа',{'LLM_API_KEY':''},'done')]
    for n,label,kw,expected in cases:
        config(**kw);d=collect(create(),n==11);ok=d['status']==expected
        if n==5: ok &= d['attempts']==3
        if n==6: ok &= d['fallback']
        if n in (7,9): ok &= d['attempts']==1
        if n==9: ok &= bool(d['text'])
        if n==11: ok &= c.post(f"/api/drafts/{d['draft_id']}/cancel").status_code==409
        save(n,label,d,ok,BASE|kw)
    config(MOCK_FAILURE_RATE=.5); random.seed(42); ds=[collect(create()) for _ in range(8)];save(4,'Тимчасовий збій',ds,any(d['status']=='done' and d['attempts']>1 for d in ds),BASE|{'MOCK_FAILURE_RATE':.5})
    config(MOCK_FAILURE_RATE=1,MOCK_FAILURE_KIND='rate_limit',MOCK_RETRY_AFTER=90);d=collect(create());save('8b','Retry-After поза бюджетом',d,d['attempts']==1 and d['status']=='failed',BASE|{'MOCK_RETRY_AFTER':90})
    config();d=collect(create());r=c.post(f"/api/drafts/{d['draft_id']}/cancel");save(12,'Скасування завершеної',r.json(),r.status_code==409,BASE)
    config(MOCK_DELAY_MS=30);r=create();id=r.json()['draft_id'];d=collect(r); replay=c.get(f'/api/drafts/{id}/events');save(13,'Відтворення SSE',d,'event: done' in replay.text and 'event: delta' in replay.text,BASE)
    config(MOCK_DELAY_MS=30);rs=[create() for _ in range(5)];ds=[collect(r) for r in rs];save(14,'П’ять замовлень',ds,all(d['status']=='done' for d in ds),BASE|{'MOCK_DELAY_MS':30})
    config(RATE_LIMIT_PER_MINUTE=2);rs=[create(client='same') for _ in range(3)];ds=[collect(r) for r in rs[:2]];save(15,'Ліміт клієнта',{'statuses':[r.status_code for r in rs],'retry_after':rs[2].headers.get('Retry-After'),'drafts':ds},rs[2].status_code==429,BASE|{'RATE_LIMIT_PER_MINUTE':2})
if __name__=='__main__': main()
