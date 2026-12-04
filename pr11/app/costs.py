"""Вартість виклику: токени → гроші.

Провайдер тарифікує токени окремо на вході й на виході; кешовані ним
вхідні токени — дешевше. Ціни — з `.env`, за мільйон токенів; значення
зі зразка орієнтовні, чинні — на сторінці цін провайдера. Безкоштовний
рівень не скасовує розрахунку: рахуємо так, ніби платимо, інакше нема
чого обмежувати й порівнювати.

Модуль знає лише ціни та `usage`; про провайдерів, чернетки й журнал
він не знає. Шлюз викликає `estimate` після кожного звертання і кладе
результат у `Result.cost` та в журнал; ліміт (`budget.py`) додає його
до витрат дня.

Функція нижче — заготовка. Рішення з розділу 2 практичної роботи:

* назви полів `usage`: OpenAI-сумісний API віддає `prompt_tokens`,
  `completion_tokens`, іноді `prompt_tokens_details.cached_tokens`;
  підставний провайдер — те, що ви в ньому напишете. Що робити з
  полями, яких немає;
* `usage` не прийшов (потік обірвано, провайдер не підтримує
  `stream_options`): повернути `None`, нуль чи оцінку за довжиною
  тексту (приблизно 4 символи на токен для англійської, для
  української помітно менше)? Якщо оцінку — вона має бути позначена
  як оцінка, а не факт, у `Result` і в журналі;
* чия ціна: модель запасного варіанту може коштувати інакше, ніж
  основна; підставний провайдер за замовчуванням рахується за цінами
  справжнього (`MOCK_BILLABLE=1`), щоб бюджет можна було перевірити
  без ключа — чи лишати так;
* одиниці й округлення: долари з шістьма знаками, центи, мікродолари?
  Суми за день складаються з тисяч дрібних чисел.
"""

import os

from dotenv import load_dotenv

load_dotenv()

# Ціни за мільйон токенів, у доларах.
PRICE_INPUT = float(os.getenv("LLM_PRICE_INPUT_PER_1M", "0.30"))
PRICE_OUTPUT = float(os.getenv("LLM_PRICE_OUTPUT_PER_1M", "2.50"))
_cached = os.getenv("LLM_PRICE_CACHED_INPUT_PER_1M", "")
PRICE_CACHED_INPUT = float(_cached) if _cached else PRICE_INPUT * 0.25
MOCK_BILLABLE = os.getenv("MOCK_BILLABLE", "1") == "1"


def settings() -> dict:
    """Чинні ціни — для сторінки й журналу."""
    return {
        "input_per_1m": PRICE_INPUT,
        "output_per_1m": PRICE_OUTPUT,
        "cached_input_per_1m": PRICE_CACHED_INPUT,
        "mock_billable": MOCK_BILLABLE,
        "currency": "USD",
    }


def normalize(usage, messages, text):
    u = dict(usage or {})
    estimated = bool(u.get('estimated')) or 'prompt_tokens' not in u or 'completion_tokens' not in u
    u.setdefault('prompt_tokens', sum(len(m['content'].encode('utf-8')) for m in messages)//4+1)
    u.setdefault('completion_tokens', len((text or '').encode('utf-8'))//4)
    u['total_tokens'] = u['prompt_tokens'] + u['completion_tokens']
    u['estimated'] = estimated
    return u

def estimate(usage, *, provider=None, model=None, text=None):
    u=normalize(usage, [], text)
    i,o=u['prompt_tokens'],u['completion_tokens']
    c=min(i,(u.get('prompt_tokens_details') or {}).get('cached_tokens',0) or 0)
    return (0 if provider=='mock' and not MOCK_BILLABLE else ((i-c)*PRICE_INPUT+c*PRICE_CACHED_INPUT+o*PRICE_OUTPUT)/1e6),u['estimated']

def reserve_amount(request, provider):
    if provider=='mock' and not MOCK_BILLABLE: return 0
    return ((sum(len(m['content'].encode('utf-8'))+32 for m in request.messages)+128)*max(PRICE_INPUT,PRICE_CACHED_INPUT)+request.max_tokens*PRICE_OUTPUT)/1e6
