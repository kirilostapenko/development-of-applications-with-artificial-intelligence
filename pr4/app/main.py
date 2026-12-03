from pathlib import Path
from typing import Literal
from uuid import uuid4
from threading import Lock
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from . import llm
app=FastAPI(title='Помічник служби підтримки — ПР4')
ROOT=Path(__file__).resolve().parents[1]
sessions={}
lock=Lock()
class ChatRequest(BaseModel):
    message:str=Field(min_length=1,max_length=4000)
    mode:Literal['vague','structured','context']='context'
    session_id:str|None=None
@app.get('/',response_class=HTMLResponse)
def index(): return (ROOT/'app/templates/index.html').read_text(encoding='utf-8')
@app.post('/api/chat')
def chat(payload:ChatRequest):
    text=payload.message.strip()
    if not text: raise HTTPException(400,'Введіть повідомлення.')
    with lock:
        sid=payload.session_id
        if sid not in sessions or sessions[sid][0]!=payload.mode:
            sid=uuid4().hex
            if len(sessions)>=100: sessions.pop(next(iter(sessions)))
            sessions[sid]=(payload.mode,[])
        history=sessions[sid][1]
        try: data=llm.ask(text,history,(ROOT/'context.md').read_text(encoding='utf-8'),payload.mode)
        except llm.LLMError as e: raise HTTPException(e.status,str(e))
        if payload.mode=='context':
            history.extend([{'role':'user','content':text},{'role':'assistant','content':data['result']['reply']}])
            del history[:-100]
        data['session_id']=sid
        return data
