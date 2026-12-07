"""Програмні правила: перевірка змісту вилучених даних.

Схема (`app/schema.py`) каже, що IBAN — рядок, а сума — число. Чи це
справжній IBAN і чи сходиться сума з позиціями, схема не знає. Це знає
документ: у рахунку багато надлишковості — контрольні розряди в кодах,
підсумки, що мають дорівнювати сумі рядків, ПДВ, що має дорівнювати
п'ятій частині. Модель, яка прочитала 8 замість 3, цю надлишковість
порушує, і код це бачить. Правила тут не знають ні про модель, ні про
веб-рівень: на вході — перевірений за схемою словник, на виході — перелік
знайдених проблем.

Набір правил задано (розділ 2 практичної роботи):

* IBAN: формат і контрольне число за ISO 13616 (залишок mod 97);
* код постачальника й покупця: 8 цифр ЄДРПОУ з контрольним розрядом
  або 10 цифр РНОКПП;
* арифметика: кількість × ціна = сума в кожному рядку; сума рядків =
  разом без ПДВ; ПДВ = 20 % (або нуль для неплатника); разом + ПДВ =
  до сплати — з допуском на округлення, який ви оберете й обґрунтуєте;
* дати: існують, не з майбутнього, строк дії не раніше дати рахунку;
* покупець — ваша компанія (`reference/company.json`);
* постачальник відомий, і IBAN збігається з довідником
  (`reference/suppliers.json`);
* обовʼязкові поля присутні.

Рішення — ваші: які правила дають помилку, а які — попередження; чи
перевіряти правило, якщо потрібного поля немає; як рахувати гроші, щоб
0,1 + 0,2 не дало 0,30000000000000004.
"""

import json
from dataclasses import dataclass
from pathlib import Path

REFERENCE_DIR = Path(__file__).resolve().parent.parent / "reference"


@dataclass
class Issue:
    """Проблема, знайдена правилом.

    `field` — шлях до поля, наприклад `supplier.iban` чи `items.1.amount`
    (другий рядок: індекс — з нуля); сторінка підсвічує поле з таким
    шляхом. `rule` — коротка назва
    правила. `message` — пояснення для людини, яка перевірятиме документ.
    `severity` — `error` або `warning`; що з цього випливає для рішення,
    вирішує `app/extraction.py`.
    """

    field: str
    rule: str
    message: str
    severity: str = "error"


def load_reference() -> tuple[dict, list[dict]]:
    """Прочитати реквізити своєї компанії й довідник постачальників."""
    company = json.loads((REFERENCE_DIR / "company.json").read_text(encoding="utf-8"))
    suppliers = json.loads((REFERENCE_DIR / "suppliers.json").read_text(encoding="utf-8"))
    return company, suppliers



import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import date

def norm(s): return ' '.join(str(s or '').lower().replace('’',"'").replace('ʼ',"'").replace('«','').replace('»','').split())
def iban(s): return re.sub(r'\s+','',s or '').upper()
def code_ok(s):
    if not s or not re.fullmatch(r'[0-9]{8}|[0-9]{10}',s): return False
    a=list(map(int,s))
    if len(a)==10: return sum(x*y for x,y in zip(a,[-1,5,7,9,4,6,10,5,7]))%11%10==a[-1]
    w=[7,1,2,3,4,5,6] if 30000000<=int(s)<60000000 else [1,2,3,4,5,6,7]
    n=sum(x*y for x,y in zip(a,w))%11
    if n==10: n=sum(x*(y+2) for x,y in zip(a,w))%11
    return n%10==a[-1]
def money(x):
    try:
        v=Decimal(str(x).replace(' ','').replace('\u00a0','').replace(',','.'))
        return v if v.is_finite() and v>=0 and v<=Decimal('1e15') else None
    except InvalidOperation: return None

def check(d):
    issues=[]
    def add(f,r,m): issues.append(Issue(f,r,m))
    def required(f,v):
        if v is None or v=='': add(f,'missing_required','Обов’язкове поле відсутнє'); return False
        return True
    if d['document_type']!='рахунок': add('document_type','document_type','Це не підтверджений рахунок'); return issues
    company,suppliers=load_reference(); s=d['supplier']; b=d['buyer']
    for k in ('number','date','total_without_vat','vat','total'): required(k,d[k])
    for group in ('supplier','buyer'):
        for k,v in d[group].items(): required(group+'.'+k,v)
        if d[group]['code'] and not code_ok(d[group]['code']): add(group+'.code','code_checksum','Некоректний контрольний розряд коду')
    i=iban(s['iban'])
    if i:
        if not re.fullmatch(r'UA[0-9]{27}',i): add('supplier.iban','iban_format','Некоректний формат IBAN')
        elif int(i[4:]+'3010'+i[2:4])%97!=1: add('supplier.iban','iban_checksum','Некоректна контрольна сума IBAN')
    if b['code']!=company['code'] or norm(b['name'])!=norm(company['name']): add('buyer.code','buyer','Покупець не відповідає реквізитам компанії')
    ref=next((x for x in suppliers if x['code']==s['code']),None)
    if not ref or norm(s['name'])!=norm(ref['name']): add('supplier.name','supplier_registry','Постачальник не відповідає довіднику')
    if ref and i!=ref['iban']: add('supplier.iban','iban_registry','IBAN не збігається з довідником')
    dates={}
    for k in ('date','valid_until'):
        if d[k]:
            try: dates[k]=date.fromisoformat(d[k])
            except ValueError: add(k,'date','Некоректна дата')
    if dates.get('date',date.min)>date.today(): add('date','date','Дата в майбутньому')
    if 'date' in dates and 'valid_until' in dates and dates['valid_until']<dates['date']: add('valid_until','date','Строк дії раніше дати рахунку')
    def num(f,v):
        n=money(v)
        if v is not None and n is None: add(f,'number','Некоректне число')
        return n
    def eq(f,r,a,b):
        if a is not None and b is not None and abs(a-b)>Decimal('.01'): add(f,r,'Арифметична рівність не виконується')
    amounts=[]
    if not d['items']: add('items','missing_required','Немає позицій')
    for j,row in enumerate(d['items']):
        p=f'items.{j}.'
        for k,v in row.items(): required(p+k,v)
        q,c,a=[num(p+k,row[k]) for k in ('quantity','price','amount')]; amounts.append(a)
        eq(p+'amount','arithmetic_line',a,q*c if q is not None and c is not None else None)
    sub,vat,total=[num(k,d[k]) for k in ('total_without_vat','vat','total')]
    eq('total_without_vat','arithmetic_subtotal',sub,sum(amounts) if amounts and all(a is not None for a in amounts) else None)
    if ref and sub is not None: eq('vat','arithmetic_vat',vat,(sub*(Decimal('.2') if ref['vat_payer'] else 0)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
    eq('total','arithmetic_total',total,sub+vat if sub is not None and vat is not None else None)
    return issues
