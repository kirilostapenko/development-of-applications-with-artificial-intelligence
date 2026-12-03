import re,time
from dataclasses import dataclass,field
from . import retrieval,llm
from .index import Hit
from .retrieval import Source
MISSING='У базі знань немає достатньої інформації для відповіді. Зверніться до служби підтримки.'
@dataclass
class Answer:
    text:str
    found:bool
    sources:list[Source]=field(default_factory=list)
    retrieved:list[Hit]=field(default_factory=list)
    model:str|None=None
    elapsed:dict=field(default_factory=dict)
    usage:dict|None=None
    diagnostic:str|None=None


def answer(question,index,keyword_index=None,filters=None,limit=None):
    if not question.strip(): raise ValueError('Введіть питання')
    retrieval.safe_filters(filters)
    t=time.perf_counter()
    hits=retrieval.retrieve(question,index,keyword_index,filters)
    context,sources=retrieval.build_context(hits,limit=limit)
    result=Answer(MISSING,False,elapsed={'retrieval':time.perf_counter()-t,'generation':0},model=llm.MODEL)
    if not sources:
        result.diagnostic='Після відбору контекст порожній; модель не викликалась'
        return result
    result.retrieved=[Hit(s.chunk,s.score) for s in sources]
    response=llm.ask(question,context)
    result.elapsed['generation']=response['elapsed']; result.usage=response['usage']
    data=response['data']
    if data is None:
        result.diagnostic=response['error']; return result
    refs=data['sources']; by_ref={s.ref:s for s in sources}
    inline={int(x) for x in re.findall(r'\[(\d+)\]',data['answer'])}
    if not set(refs)<=by_ref.keys() or inline!=set(refs) or (data['found'] != bool(refs)):
        result.diagnostic='Посилання не пройшли перевірку'; return result
    if not data['found']:
        result.diagnostic='Модель повідомила про відсутність інформації'; return result
    result.text=data['answer']; result.found=True; result.sources=[by_ref[n] for n in refs]
    return result
