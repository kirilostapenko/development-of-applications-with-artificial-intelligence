import json,os
from pathlib import Path
from shop import service
from . import store

def path(): return store.RUNS_DIR/'shop-state.snapshot'
def save():
    p=path(); p.parent.mkdir(parents=True,exist_ok=True); t=p.with_suffix('.tmp')
    with t.open('w',encoding='utf-8') as f:
        json.dump(service._state,f,ensure_ascii=False); f.flush(); os.fsync(f.fileno())
    os.replace(t,p)
def restore():
    if path().exists(): service._state.clear(); service._state.update(json.loads(path().read_text(encoding='utf-8')))
def reset(): service.reset(); save()
