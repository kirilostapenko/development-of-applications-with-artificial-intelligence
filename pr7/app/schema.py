"""Контракт відповіді моделі: які поля вона має повернути й як це
перевіряється.

Окремий модуль, як у ПР4 і ПР6: схема — домовленість між моделлю та
рештою застосунку, і від провайдера вона не залежить. `app/rules.py` і
`app/extraction.py` працюють лише з тим, що пройшло перевірку тут.

Набір полів задано (розділ 2 практичної роботи):

* тип документа — рахунок на оплату чи інший документ;
* номер рахунку, дата, строк дії (якщо є);
* постачальник: назва, код (ЄДРПОУ або РНОКПП), IBAN;
* покупець: назва, код;
* позиції: найменування, одиниця, кількість, ціна, сума;
* разом без ПДВ, ПДВ, усього до сплати.

Рішення — ваші:

* як назвати поля й що з них обовʼязкове в схемі;
* у якому вигляді повертати дату, суму, IBAN — як надруковано чи
  нормалізовано, і хто нормалізує: модель чи ваш код;
* як модель позначає значення, якого в документі немає, і значення,
  яке є, але не читається, — і чи це одне й те саме;
* чи просити від моделі щось понад задані поля (упевненість, фрагмент
  тексту, з якого взято значення) — і чи буде кому цим скористатися.

Описати схему можна JSON Schema вручну або pydantic-моделлю.
"""





import json
from jsonschema import validate as js_validate

def output_schema():
    s={'type':['string','null']}
    def obj(p): return {'type':'object','properties':p,'required':list(p),'additionalProperties':False}
    return obj({'document_type':{'enum':['рахунок','інший',None]},'number':s,'date':s,'valid_until':s,'supplier':obj({k:s for k in ('name','code','iban')}),'buyer':obj({k:s for k in ('name','code')}),'items':{'type':'array','items':obj({k:s for k in ('name','unit','quantity','price','amount')})},**{k:s for k in ('total_without_vat','vat','total')}})

def validate(raw):
    raw=raw.strip().lstrip('\ufeff')
    if raw.startswith('```') and raw.endswith('```'): raw=raw.split('\n',1)[1][:-3].strip()
    d=json.loads(raw); js_validate(d,output_schema()); return d
