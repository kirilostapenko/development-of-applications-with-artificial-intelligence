"""Денний ліміт витрат: скільки застосунок може витратити за добу.

Обмеження частоти з ПР10 рахує запити за хвилину і не завадить
витратити місячний бюджет рівномірним потоком. Тут рахуються гроші за
день на весь застосунок. Ліній дві: мʼяка — попередження на частці
`WARN_AT` (оператор бачить, журнал отримує `WARNING`), жорстка —
відмова після вичерпання.

Модуль знає лише суму, ліміт і день. Шлюз (`app/gateway.py`) викликає
`check()` перед платним звертанням до провайдера і `record(cost)`
після нього; веб-рівень показує `status()` на сторінці.

Функції нижче — заготовки. Рішення з розділу 2 практичної роботи:

* де перевіряти: перед кожним платним викликом у шлюзі — обовʼязково
  (влучання в кеш безкоштовне й перевірки не потребує); чи ще й до
  запуску фонової роботи, щоб оператор дізнався одразу, а не подією
  через секунду;
* що з двома одночасними викликами на залишок бюджету: обидва пройдуть
  перевірку. Резервувати очікувану вартість наперед і уточнювати після
  — чи змиритися з невеликим перевищенням;
* стан на диску: лічильник у памʼяті обнулюється з перезапуском — і
  перезапуск «поповнює» бюджет. Файл у `state/` з датою і сумою,
  атомарний запис, як у ПР9;
* межа доби: за яким часом — локальним чи UTC; коли саме відновлюється
  ліміт і як це сказати операторові (`resets_at`);
* чернетка, яка вже генерується, коли бюджет вичерпався посеред неї:
  дати завершити чи перервати;
* вартість `None` (не визначено): рахувати як нуль, як оцінку, чи
  відмовляти, бо не знаємо, скільки витратили.
"""

import os

from dotenv import load_dotenv

load_dotenv()

DAILY_USD = float(os.getenv("BUDGET_DAILY_USD", "1.00"))
WARN_AT = float(os.getenv("BUDGET_WARN_AT", "0.8"))
BUDGET_FILE = os.getenv("BUDGET_FILE", "state/budget.json")


class BudgetExceeded(Exception):
    """Денний ліміт вичерпано. `spent`, `limit` — у доларах; `resets_at` —
    коли ліміт відновиться, у форматі ISO."""

    def __init__(self, spent: float, limit: float, resets_at: str) -> None:
        super().__init__(f"денний ліміт витрат {limit:.2f} $ вичерпано (витрачено {spent:.4f} $); "
                         f"відновиться {resets_at}")
        self.spent = spent
        self.limit = limit
        self.resets_at = resets_at


def settings() -> dict:
    """Чинні налаштування — для сторінки."""
    return {"daily_usd": DAILY_USD, "warn_at": WARN_AT, "file": BUDGET_FILE}


import json, threading, datetime, logging
from pathlib import Path
_lock=threading.RLock()
log=logging.getLogger('app.budget')
def _day(): return datetime.datetime.now().astimezone().date().isoformat()
def _reset(): return (datetime.datetime.now().astimezone()+datetime.timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0).isoformat()
def _read():
    p=Path(BUDGET_FILE)
    if p.exists():
        d=json.loads(p.read_text());
        if d['day']==_day(): return d
    return {'day':_day(),'spent':0.0}
def _write(d):
    p=Path(BUDGET_FILE); p.parent.mkdir(parents=True,exist_ok=True); t=p.with_suffix('.tmp'); t.write_text(json.dumps(d)); t.replace(p)
def check(expected_cost=None):
    with _lock:
        d=_read(); amount=expected_cost or 0
        if amount and (d['spent']>=DAILY_USD or d['spent']+amount>DAILY_USD):
            log.warning('budget.denied',extra={'spent':d['spent'],'limit':DAILY_USD})
            raise BudgetExceeded(d['spent'],DAILY_USD,_reset())
        d['spent']+=amount; _write(d); return d['day']
def record(cost, reserved=0, day=None):
    with _lock:
        d=_read()
        if day is not None and day!=d['day']: return
        d['spent']=max(0,d['spent']-reserved+(cost or 0)); _write(d)
        if d['spent']>=DAILY_USD*WARN_AT: log.warning('budget.warning',extra={'spent':d['spent'],'limit':DAILY_USD})
def status():
    with _lock:
        d=_read(); s=d['spent']; return {**d,'limit':DAILY_USD,'remaining':max(0,DAILY_USD-s),'warning':s>=DAILY_USD*WARN_AT,'exceeded':s>=DAILY_USD,'resets_at':_reset()}
