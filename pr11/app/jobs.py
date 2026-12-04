"""Фонові задачі: чернетка генерується не в HTTP-запиті, а окремо.

`POST /api/drafts` повертається одразу з номером чернетки, а робота
триває у фоні: сторінка дізнається про стан через потік подій
(`GET /api/drafts/{id}/events`) або знімок (`GET /api/drafts/{id}`) і
може скасувати її (`POST /api/drafts/{id}/cancel`). Так чернетка не
прив'язана до одного HTTP-зʼєднання: сторінку можна перезавантажити,
а потім відкрити ту саму чернетку й побачити все, що встигло статися.

Модуль не знає, як влаштований шлюз і що саме генерується; він знає
лише `Draft`, події і те, що робота виконується не в потоці запиту.

Що тут дано готовим — реєстр чернеток і події. `emit` додає подію до
журналу чернетки й будить тих, хто чекає; `subscribe` віддає події
від указаного номера і далі в міру надходження, доки чернетка не
дійде до кінцевого статусу. Веб-рівень перетворює це на
server-sent events; реалізація фонової роботи до цього не торкається.

Заготовки — `start` і `cancel`. Рішення з розділу 2 практичної роботи:

* у чому виконувати: потік на чернетку, пул потоків, asyncio-задача?
  Що обмежує кількість одночасних робіт — це чи шлюз;
* порядок дій у фоновій роботі: яку подію й який статус виставити
  спершу, що робити з фрагментами, що — з результатом і з помилкою.
  Жоден виняток не має лишити чернетку в стані `running`;
* скасування — спільне: фонова робота сама перевіряє прапорець між
  фрагментами й спробами. Хто його ставить, де він живе, що
  відбувається з текстом, який уже надіслано, і чи може скасована
  чернетка потім стати `done`, якщо потік завершився пізніше;
* `cancel` для чернетки, яка вже завершена чи не існує, — помилка якого
  роду і з яким HTTP-статусом;
* що буває зі старими чернетками: реєстр у памʼяті росте з кожною.
  Скільки тримати і коли прибирати.

Події, які розуміє сторінка (інші вона показує як є):

    status     {"status": "running", "attempt": 1, "provider": "openai",
                "fallback": false, "detail": "…"}
    delta      {"text": "…"}                      приріст тексту
    done       {"text": "…", "provider": "…", "model": "…",
                "usage": {...}, "elapsed": {...}, "attempts": 2,
                "fallback": false, "warnings": ["…"]}
    error      {"kind": "timeout", "message": "…", "retryable": true}
    cancelled  {}

Поля — відправна точка; змінюючи їх, змініть і сторінку.
"""

import datetime
import threading
import uuid
from dataclasses import dataclass, field
from typing import Iterator

# Статуси, після яких подій більше не буде.
TERMINAL = {"done", "failed", "cancelled"}


@dataclass
class Draft:
    """Стан однієї чернетки — те, що зберігається в реєстрі і йде на
    сторінку як знімок.

    `status` — `queued`, `running`, `done`, `failed`, `cancelled`.
    `text` — накопичений текст. `attempts`, `provider`, `model`,
    `fallback` — звідки взявся результат. `error` — остаточна помилка,
    якщо є: `kind`, `message`, `retryable`. `elapsed` — секунди, наприклад
    `{"first_token": 0.8, "total": 4.1}`. `warnings` — зауваження до
    чернетки з `drafting.check`. `events` — журнал подій для потоку;
    у знімок на сторінку не входить.
    """

    draft_id: str
    request_id: str
    client: str
    status: str = "queued"
    text: str = ""
    attempts: int = 0
    provider: str | None = None
    model: str | None = None
    fallback: bool = False
    error: dict | None = None
    usage: dict | None = None
    elapsed: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    cached: bool = False
    cost: float = 0.0
    cost_estimated: bool = False
    trace_id: str | None = None
    events: list[dict] = field(default_factory=list)


_drafts: dict[str, Draft] = {}
_order: list[str] = []
_lock = threading.RLock()
_changed = threading.Condition(_lock)


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def new_draft(request_id: str, client: str) -> Draft:
    """Створити чернетку зі статусом `queued` і зареєструвати її.
    Роботу не запускає — це справа `start`."""
    draft = Draft(draft_id=uuid.uuid4().hex[:8], request_id=request_id, client=client,
                  created_at=_now(), updated_at=_now())
    with _lock:
        _drafts[draft.draft_id] = draft
        _order.insert(0, draft.draft_id)
    return draft


def get(draft_id: str) -> Draft | None:
    with _lock:
        return _drafts.get(draft_id)


def list_drafts(limit: int = 50) -> list[Draft]:
    """Чернетки, нові першими."""
    with _lock:
        return [_drafts[i] for i in _order[:limit]]


def emit(draft: Draft, event: str, data: dict | None = None) -> None:
    """Додати подію до журналу чернетки й розбудити підписників.

    Статус і текст чернетки ця функція не змінює — це робить фонова
    робота разом із подією, під тим самим замком, якщо їй потрібна
    узгодженість між знімком і потоком.
    """
    with _changed:
        draft.events.append({"id": len(draft.events) + 1, "event": event, "data": data or {}})
        draft.updated_at = _now()
        _changed.notify_all()


def subscribe(draft_id: str, since: int = 0, heartbeat: float = 15.0) -> Iterator[dict | None]:
    """Віддавати події чернетки, починаючи з номера `since + 1`.

    Спершу — ті, що вже є, потім — нові в міру надходження. Завершується,
    коли чернетка в кінцевому статусі й усі події віддано, або коли
    чернетки немає. Якщо подій немає довше за `heartbeat` секунд, віддає
    `None`: веб-рівень надсилає порожній коментар, щоб зʼєднання не
    закрив проксі і щоб помітити, що клієнт відключився.
    """
    while True:
        with _changed:
            draft = _drafts.get(draft_id)
            if draft is None:
                return
            pending = draft.events[since:]
            if not pending:
                if draft.status in TERMINAL:
                    return
                _changed.wait(timeout=heartbeat)
                pending = draft.events[since:]
        if not pending:
            yield None
            continue
        for event in pending:
            yield event
        since += len(pending)


import time, logging, contextvars
from . import telemetry
log=logging.getLogger("app.jobs")
from . import drafting,gateway
from .providers.base import ProviderError
from concurrent.futures import ThreadPoolExecutor
_pool=ThreadPoolExecutor(max_workers=16)
_cancel={}
def start(sample,client,fresh=False):
    with _lock:
        for key in _order[200:]:
            if _drafts[key].status in TERMINAL: _drafts.pop(key); _order.remove(key); _cancel.pop(key,None)
        d=new_draft(sample['id'],client); flag=threading.Event(); _cancel[d.draft_id]=flag
        d.trace_id=telemetry.request_id_var.get()
        log.info('draft.created',extra={'draft_id':d.draft_id,'client':client,'sample_id':sample['id']})
        emit(d,'status',{'status':'queued'})
    begin=time.monotonic(); d._started=begin
    def status(data):
        with _lock:
            if flag.is_set(): return
            for k in ('status','provider','fallback'):
                if k in data: setattr(d,k,data[k])
            if data.get('status')=='running': d.attempts+=1
            emit(d,'status',data)
    def delta(text):
        with _lock:
            if flag.is_set(): return
            if not d.text: d.elapsed['first_token']=time.monotonic()-begin
            d.text+=text; emit(d,'delta',{'text':text})
    def run():
        try:
            req=drafting.build_request(sample); req.metadata.update(draft_id=d.draft_id,client=client,sample_id=sample["id"],fresh=fresh)
            result=gateway.generate(req,delta,status,flag.is_set)
            with _lock:
                if flag.is_set(): return
                d.warnings=drafting.check(d.text,sample); d.status='done'; d.model=result.model; d.usage=result.usage; d.elapsed['total']=time.monotonic()-begin
                d.cached=result.cached; d.cost=result.cost; d.cost_estimated=result.cost_estimated; d.provider=result.provider
                log.info('draft.done',extra={'draft_id':d.draft_id,'cached':d.cached,'cost':d.cost,'attempts':d.attempts,'duration_ms':d.elapsed['total']*1000})
                if result.finish_reason=='length': d.warnings.append('Генерацію обрізано за лімітом токенів')
                emit(d,'done',{k:getattr(d,k) for k in ('text','provider','model','usage','elapsed','attempts','fallback','warnings','cached','cost','cost_estimated')})
        except Exception as e:
            with _lock:
                if flag.is_set(): return
                if not isinstance(e,ProviderError): logging.getLogger('uvicorn.error').error('draft=%s unexpected=%s',d.draft_id,type(e).__name__); e=ProviderError('unknown','Неочікуваний збій')
                d.status='failed'; d.elapsed['total']=time.monotonic()-begin; d.error={'kind':e.kind,'message':e.message,'retryable':e.retryable,'request_id':d.trace_id}; d.cost=getattr(e,'cost',0); d.cost_estimated=getattr(e,'cost_estimated',False); d.usage=getattr(e,'usage',None); log.warning('draft.failed',extra={'draft_id':d.draft_id,'kind':e.kind,'cost':d.cost}); emit(d,'error',d.error)
    _pool.submit(contextvars.copy_context().run,run); return d

def cancel(draft_id):
    with _lock:
        d=get(draft_id)
        if d is None: raise KeyError(draft_id)
        if d.status in TERMINAL: raise ValueError('Чернетка вже завершена')
        _cancel[draft_id].set(); d.elapsed['total']=time.monotonic()-d._started; d.status='cancelled'; log.info('draft.cancelled',extra={'draft_id':d.draft_id,'request_id':d.trace_id}); emit(d,'cancelled',{}); return d
