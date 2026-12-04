"""Шлюз до моделі: єдиний шлях, яким застосунок звертається до
провайдера.

Решта застосунку не викликає провайдерів напряму. Вона каже шлюзу
«згенеруй» — і отримує або результат, або контрольовану помилку. Між
цими двома подіями шлюз робить те, що не повинен робити ані провайдер,
ані веб-рівень, ані фонова задача:

* обирає провайдера за конфігурацією (`LLM_PROVIDER`) і запасний
  варіант (`LLM_FALLBACK`);
* тримає таймаути: на спробу, на бездіяльність у streaming, на весь
  запит разом зі спробами;
* повторює спроби — лише ті збої, які має сенс повторювати, з
  наростаючою паузою й випадковою часткою, не більше `MAX_ATTEMPTS`
  і не довше за `TOTAL_TIMEOUT`;
* обмежує кількість одночасних звертань до провайдера на весь
  застосунок (`MAX_CONCURRENT`);
* перериває роботу, коли той, хто просив, передумав;
* повідомляє, що відбувається: яка спроба, який провайдер, чи це
  запасний варіант — щоб сторінка могла це показати.

Шлюз не знає, що саме генерується (чернетка відповіді чи щось інше) і
звідки прийшов запит (сторінка, тест, скрипт). Він знає лише
`providers.base`.

Функції нижче — заготовки. Рішення з розділу 2 практичної роботи:

* три таймаути — на спробу, на бездіяльність, на весь запит. Який
  ловить що, і що стається, коли спливає кожен із них посеред
  streaming, коли частину тексту вже віддано;
* які `kind` повторювати, а які ні; що робити з `retry_after` від
  провайдера, якщо він більший за ваш бюджет часу;
* чи повторювати спробу після того, як перший фрагмент уже віддано
  споживачеві. Якщо так — як сказати йому «починаємо спочатку»;
* коли вмикати запасний варіант: після всіх спроб, після першої, одразу
  на певних видах збою? Що з результату має сказати, що він запасний;
* що означає `MAX_CONCURRENT`, коли місця немає: чекати (скільки?) чи
  відмовляти одразу — і як це відрізняється від обмеження частоти для
  клієнтів у `app/limits.py`;
* як передавати фрагменти й стан назовні: зворотний виклик, генератор,
  черга? Як дізнаватися про скасування між фрагментами й між спробами;
* що потрапляє в підсумок для журналу: спроби, провайдер, модель, час
  до першого фрагмента, загальний час, токени.
"""

import os
from typing import Callable

from dotenv import load_dotenv

from .providers.base import Provider, Request, Result

load_dotenv()

PROVIDER = os.getenv("LLM_PROVIDER", "mock")
FALLBACK = os.getenv("LLM_FALLBACK", "none")

TIMEOUT = float(os.getenv("LLM_TIMEOUT", "20"))
IDLE_TIMEOUT = float(os.getenv("LLM_IDLE_TIMEOUT", "8"))
TOTAL_TIMEOUT = float(os.getenv("LLM_TOTAL_TIMEOUT", "45"))
MAX_ATTEMPTS = int(os.getenv("LLM_MAX_ATTEMPTS", "3"))
BACKOFF_BASE = float(os.getenv("LLM_BACKOFF_BASE", "0.5"))
BACKOFF_MAX = float(os.getenv("LLM_BACKOFF_MAX", "8"))
MAX_CONCURRENT = int(os.getenv("LLM_MAX_CONCURRENT", "2"))

# Параметри генерації — спільні для всіх провайдерів.
MODEL = os.getenv("LLM_MODEL")
TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.3"))
MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "600"))


def settings() -> dict:
    """Чинні налаштування шлюзу — для сторінки й журналу. Ключа тут
    немає і бути не може."""
    return {
        "provider": PROVIDER,
        "fallback": FALLBACK,
        "model": MODEL,
        "timeout": TIMEOUT,
        "idle_timeout": IDLE_TIMEOUT,
        "total_timeout": TOTAL_TIMEOUT,
        "max_attempts": MAX_ATTEMPTS,
        "max_concurrent": MAX_CONCURRENT,
    }


import time, threading, queue, random, dataclasses, logging
from .providers.base import ProviderError
_slots=threading.BoundedSemaphore(MAX_CONCURRENT)
log=logging.getLogger('uvicorn.error')
def make_provider(name):
    if name=='mock':
        from .providers.mock import MockProvider
        return MockProvider()
    from .providers.openai_compat import OpenAICompatProvider
    return OpenAICompatProvider(os.getenv('LLM_BASE_URL'),os.getenv('LLM_API_KEY'),MODEL if name=='openai' else name,min(TIMEOUT,IDLE_TIMEOUT))

def generate(request,on_delta,on_status,is_cancelled):
    start=time.monotonic(); deadline=start+TOTAL_TIMEOUT
    def guard():
        if is_cancelled(): raise ProviderError('cancelled','Скасовано')
        if time.monotonic()>=deadline: raise ProviderError('timeout','Вичерпано загальний бюджет часу',retryable=True)
    def attempt(provider, n, fallback):
        stop=threading.Event(); q=queue.Queue(); req=dataclasses.replace(request,metadata={**request.metadata,'_stop':stop})
        slots=_slots
        while not slots.acquire(timeout=.05): guard()
        on_status({"status":"running","attempt":n,"provider":provider.name,"fallback":fallback,"detail":"Генерація"})
        def worker():
            try:
                for chunk in provider.stream(req):
                    if stop.is_set(): break
                    q.put(('chunk',chunk))
                q.put(('end',None))
            except Exception as e: q.put(('error',e))
            finally: slots.release()
        threading.Thread(target=worker,daemon=True).start()
        begin=last=time.monotonic(); text=''; usage=None; finish=None
        try:
            while True:
                guard(); now=time.monotonic()
                if now-begin>=TIMEOUT: raise ProviderError('timeout','Таймаут спроби',retryable=True)
                if text and now-last>=IDLE_TIMEOUT: raise ProviderError('timeout','Таймаут бездіяльності',retryable=True)
                try: kind,value=q.get(timeout=.03)
                except queue.Empty: continue
                if kind=='error':
                    if isinstance(value,ProviderError): raise value
                    raise ProviderError('unknown','Неочікуваний збій')
                if kind=='end':
                    if not text: raise ProviderError('unavailable','Порожня відповідь',retryable=True)
                    return Result(text,provider.name,provider.model,usage,finish,time.monotonic()-start)
                last=time.monotonic(); usage=value.usage or usage; finish=value.finish_reason or finish
                if value.text: text+=value.text; on_delta(value.text)
        except ProviderError as e:
            e.partial=bool(text); raise
        finally: stop.set()
    error=None
    for fallback,name,count in [(False,PROVIDER,MAX_ATTEMPTS),(True,FALLBACK,1)]:
        if name=='none': break
        if fallback and error and getattr(error,'partial',False): break
        provider=make_provider(name)
        if fallback and name=='mock':
            from .providers.mock import MockProvider
            provider=MockProvider(healthy=True)
        for n in range(1,count+1):
            guard(); on_status({'status':'queued','attempt':n,'provider':provider.name,'fallback':fallback,'detail':'Очікування місця у шлюзі'})
            try:
                return attempt(provider,n,fallback)
            except ProviderError as e:
                error=e; log.info('provider=%s attempt=%s kind=%s',provider.name,n,e.kind)
                on_status({'detail':e.message,'kind':e.kind})
                if e.kind=='cancelled': raise
                if getattr(e,'partial',False) or not e.retryable or n==count: break
                delay=max(e.retry_after or 0,min(BACKOFF_MAX,BACKOFF_BASE*2**(n-1))*random.uniform(.5,1.5))
                if time.monotonic()+delay>=deadline:
                    on_status({'detail':'Retry-After / пауза не вміщується в бюджет','retry_after':delay}); break
                on_status({'detail':f'Повтор через {delay:.2f} с','delay':delay})
                until=time.monotonic()+delay
                while time.monotonic()<until: guard(); time.sleep(min(.05,max(0,until-time.monotonic())))
    raise error or ProviderError('unknown','Генерація недоступна')
