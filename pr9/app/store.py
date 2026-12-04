import os,json,uuid
from pathlib import Path
from dataclasses import asdict
from dotenv import load_dotenv
from .state import Run,Step
load_dotenv()
RUNS_DIR=Path(os.getenv('RUNS_DIR','runs'))
def save(run):
    RUNS_DIR.mkdir(parents=True,exist_ok=True)
    p=RUNS_DIR/(run.run_id+'.json'); tmp=p.with_suffix('.'+uuid.uuid4().hex+'.tmp')
    with tmp.open('w',encoding='utf-8') as f:
        json.dump(asdict(run),f,ensure_ascii=False); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,p)
def load(run_id):
    if not isinstance(run_id,str) or not run_id.isalnum(): return None
    p=RUNS_DIR/(run_id+'.json')
    if not p.exists(): return None
    d=json.loads(p.read_text(encoding='utf-8')); d['steps']=[Step(**s) for s in d['steps']]; return Run(**d)
def list_runs(status=None):
    return sorted([r for p in RUNS_DIR.glob('*.json') if (r:=load(p.stem)) and (status is None or r.status==status)],key=lambda r:r.created_at or '',reverse=True)
