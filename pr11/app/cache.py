"""Кеш відповідей: однакове питання — одна оплата.

Повтори беруться звідусіль: «Повторити» без правок, пʼять натискань
поспіль, двоє операторів над одним зверненням. Кеш повертає готовий
результат, не звертаючись до провайдера, — і це видно операторові,
журналу й бюджету.

Модуль знає `Request` і `Result` з контракту провайдера і більше
нічого: ані хто питає, ані навіщо. Шлюз (`app/gateway.py`) перед
першою спробою питає `get(make_key(...))`, після вдалої генерації
кладе `put`; прапорець `fresh` у `Request.metadata` каже кеш оминути.

Функції нижче — заготовки. Рішення з розділу 2 практичної роботи:

* що входить у ключ: усе, що впливає на відповідь (провайдер, модель,
  версія prompt, повідомлення, температура, `max_tokens`), і нічого з
  того, що не впливає (клієнт, номер чернетки, час). Канонічне подання
  — `json.dumps(..., sort_keys=True)` → `hashlib.sha256`;
* термін життя: факти звернення змінюються; що таке «застаріло» для
  чернетки — година, день? Коли видаляти прострочене — при читанні чи
  окремо;
* сховище: словник у памʼяті (зникає з перезапуском) чи файл JSON у
  `state/` (переживає, але потребує обмеження розміру й атомарного
  запису). Що робити, коли записів більше за `MAX_ENTRIES`;
* що кешувати: результат запасного варіанту? підставного провайдера?
  відповідь, у якій `finish_reason` не `stop`;
* `fresh` оминає читання — а запис? Нова чернетка після «Повторити»
  має замінити стару в кеші чи ні;
* пʼять однакових запитів одночасно промахнуться всі — чи має другий
  чекати на перший (обʼєднання запитів у польоті) і скільки;
* лічильники для `stats`: влучання, промахи, обходи, записів зараз;
  чи скидати їх із перезапуском.
"""

import os

from dotenv import load_dotenv

from .providers.base import Request, Result

load_dotenv()

ENABLED = os.getenv("CACHE_ENABLED", "1") == "1"
TTL_SECONDS = float(os.getenv("CACHE_TTL_SECONDS", "3600"))
MAX_ENTRIES = int(os.getenv("CACHE_MAX_ENTRIES", "500"))
# Порожнє значення — кеш лише в памʼяті процесу.
CACHE_FILE = os.getenv("CACHE_FILE", "state/cache.json")


def settings() -> dict:
    """Чинні налаштування — для сторінки й журналу."""
    return {
        "enabled": ENABLED,
        "ttl_seconds": TTL_SECONDS,
        "max_entries": MAX_ENTRIES,
        "file": CACHE_FILE or None,
    }


import hashlib, json, time, threading
from dataclasses import asdict
_lock=threading.RLock()
_data={}
_counts={'hits':0,'misses':0,'bypassed':0}
def make_key(request, prompt_version):
    from . import gateway
    return hashlib.sha256(json.dumps([gateway.PROVIDER,gateway.FALLBACK,request.model,prompt_version,request.messages,request.temperature,request.max_tokens],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def get(key):
    with _lock:
        item=_data.get(key) if ENABLED else None
        if item and item[0]>time.time():
            _counts['hits']+=1; return Result(**item[1])
        _data.pop(key,None); _counts['misses']+=1
        return None
def bypass():
    with _lock: _counts['bypassed']+=1
def put(key,result):
    if not ENABLED: return
    with _lock:
        _data[key]=(time.time()+TTL_SECONDS,asdict(result))
        while len(_data)>MAX_ENTRIES: _data.pop(next(iter(_data)))
def stats():
    with _lock:
        for k in list(_data):
            if _data[k][0]<=time.time(): _data.pop(k)
        return {**_counts,'entries':len(_data)}
