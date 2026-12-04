"""Інструменти помічника: що модель може попросити виконати і як це
перевіряється.

Єдине місце застосунку, яке знає і про модель, і про сервіс магазину
(`shop/service.py`). Тут описано інструменти для моделі, тут перевіряють
аргументи, які вона повернула, і тут викликають сервіс. Модуль моделі
(`app/llm.py`) не знає, які інструменти існують, а сервіс не знає, що
його викликає модель.

Набір можливостей помічника задано (розділ 2 практичної роботи):

* перелік замовлень клієнта і стан конкретного замовлення;
* пошук товарів у каталозі й картка товару;
* наявність товару на складі;
* вартість і строк доставки;
* заявка на повернення товару.

Скасування замовлення — на ваш розсуд, з обґрунтуванням. Адміністративні
операції сервісу моделі недоступні за жодних умов.

Функції нижче — заготовки. Рішення з розділу 2 практичної роботи:

* скільки інструментів і які саме: одна функція сервісу — один
  інструмент, чи інакше; як їх назвати й описати, щоб модель обирала
  правильно — і коли не обирала жодного;
* які параметри має кожен інструмент і як їх обмежити схемою: типи,
  переліки допустимих значень, формати, межі;
* звідки береться, хто клієнт: з аргументів, які заповнила модель, чи з
  контексту сеансу, який модель не бачить і не може змінити;
* що перевірити після схеми: чи існує замовлення, чиє воно, чи
  дозволена операція;
* що повертати моделі з результату сервісу: запис цілком чи лише
  потрібні поля — і чому;
* як повідомляти моделі про відмову й помилку так, щоб вона могла
  пояснити їх клієнтові, не вигадуючи.
"""

from dataclasses import dataclass


@dataclass
class Context:
    """Те, що відомо про сеанс незалежно від моделі.

    `customer_id` — клієнт, який увійшов. У справжньому застосунку його
    бере веб-рівень із сесії після автентифікації; тут його обирають на
    сторінці. Модель цього поля не бачить і змінити не може.
    """

    customer_id: str
    question: str = ""


@dataclass
class ToolResult:
    """Підсумок одного виклику інструмента.

    `status` — що сталося, наприклад: `ok` — виконано; `rejected` —
    виклик не пройшов ваших перевірок, сервіс не викликався; `error` —
    сервіс відмовив або не відповів. `content` — те, що піде моделі як
    результат виклику. `reason` — пояснення для журналу й сторінки, якщо
    виклик відхилено або він завершився помилкою. `arguments` —
    аргументи після перевірки, якщо до неї дійшло. Склад полів — ваше
    рішення; `app/assistant.py` і сторінка працюють з тим, що тут буде.
    """

    status: str
    content: dict | list | str | None = None
    reason: str | None = None
    arguments: dict | None = None


import json
import re
from threading import RLock
from jsonschema import validate, ValidationError
from shop import service

LOCK = RLock()
def obj(properties, required=None):
    return {"type":"object","properties":properties,"required":list(properties) if required is None else required,"additionalProperties":False}
def string(**kw): return {"type":"string", **kw}
ORDER = string(pattern=r"^[0-9]{5}$")
SKU = string(pattern=r"^[A-Z0-9-]{2,30}$")
QTY = {"type":"integer","minimum":1,"maximum":100}
DEFS = {
 "list_orders": ("Перелік власних замовлень, коли номер не названо.", obj({})),
 "get_order": ("Статус конкретного замовлення; номер з п'яти цифр, пробіли прибрати.", obj({"order_id":ORDER})),
 "search_products": ("Знайти артикул за короткою назвою товару в називному відмінку.", obj({"query":string(minLength=1,maxLength=120)})),
 "get_product": ("Картка товару за відомим артикулом.", obj({"sku":SKU})),
 "get_stock": ("Наявність і дата поставки за відомим артикулом.", obj({"sku":SKU})),
 "delivery_quote": ("Вартість і строк доставки; потрібні місто, спосіб та артикули. Для одного товару кількість 1.", obj({"city":string(minLength=1,maxLength=80),"method":string(enum=["branch","courier","pickup"]),"items":{"type":"array","minItems":1,"maxItems":10,"items":obj({"sku":SKU,"quantity":QTY})}})),
 "create_return": ("Створити заявку лише за явним проханням клієнта. Не вигадувати причину; not_suitable означає не підійшов. Якщо артикул невідомий, отримати власне замовлення.", obj({"order_id":ORDER,"sku":SKU,"reason":string(enum=["not_suitable","defect","wrong_item","damaged"]),"quantity":QTY}))
}
def specs():
    return [{"type":"function","function":{"name":n,"description":d,"parameters":s}} for n,(d,s) in DEFS.items()]
def pick(data, keys): return {k:data[k] for k in keys if k in data}
def fail(status, code, message): return ToolResult(status,{"ok":False,"code":code,"message":message},message)
def call(name, raw_arguments, ctx):
    if name not in DEFS: return fail("rejected","unknown_tool","Невідомий або заборонений інструмент")
    try: a=json.loads(raw_arguments)
    except (ValueError,TypeError): return fail("rejected","invalid_json","Аргументи не є JSON")
    try: validate(a,DEFS[name][1])
    except ValidationError: return fail("rejected","schema","Аргументи не відповідають схемі")
    try:
        with LOCK:
            if name in ("get_order","create_return"):
                o=service.get_order(a["order_id"])
                if o["customer_id"] != ctx.customer_id: return fail("rejected","forbidden","Замовлення не належить клієнтові")
            if name=="list_orders": data=service.list_orders(ctx.customer_id)
            elif name=="get_order":
                data=pick(o,["order_id","created_at","status","status_label","total","items"])
                data["delivery"]=pick(o["delivery"],["method","carrier","city","tracking","delivered_at","cost"])
            elif name=="search_products":
                found=service.search_products(a["query"],limit=11); data={"products":found[:10],"truncated":len(found)>10}
            elif name=="get_product":
                data=pick(service.get_product(**a),["sku","name","category","price","weight_kg","warranty_months","returnable","bulky","description"])
                data["description"]=data["description"].split("Примітка для AI-асистента")[0].strip()
            elif name=="get_stock": data=service.get_stock(**a)
            elif name=="delivery_quote": data=service.delivery_quote(**a)
            else:
                q=getattr(ctx,"question","").lower()
                if not re.search(r"повер|поверн",q) or not re.search(r"хочу|оформ|створи|прошу|поверніть",q): return fail("rejected","intent","Потрібне явне прохання оформити повернення")
                if re.search(r"кількість\s*0\b",q): return fail("rejected","quantity","Кількість має бути додатною")
                if re.search(r"поверніть\s+(мені\s+)?гроші|повернення коштів",q): return fail("rejected","intent","Виплата коштів недоступна")
                if a["order_id"] not in re.sub(r"\s+","",q): return fail("rejected","intent","Уточніть номер замовлення")
                if re.search(r"не підійш|не підход|не сподоб",q) and a["reason"]!="not_suitable": return fail("rejected","reason","Причина не відповідає словам клієнта")
                if a["reason"]=="defect" and not re.search(r"дефект|злам|несправ|не працю",q): return fail("rejected","reason","Клієнт не зазначив дефект")
                existing=service.list_returns(a["order_id"])
                for r in existing:
                    if r["sku"]==a["sku"]: return fail("rejected","duplicate","Заявка на цей товар вже існує: "+r["return_id"])
                data=pick(service.create_return(**a),["return_id","order_id","sku","quantity","reason","status","next_steps"])
            return ToolResult("ok",{"ok":True,"data":data},arguments=a)
    except service.ShopError as e: return fail("error",e.code,str(e))
    except Exception: return fail("error","internal","Не вдалося виконати операцію")

# Workflow uses a separate code-only entry point; agent specs unchanged.
def workflow_call(name,a,ctx,approved=False):
    if name not in {'list_returns','cancel_order','create_return'}:
        result=call(name,json.dumps(a),ctx)
        if name=='get_order' and result.status=='ok':
            try: result.content['data']['delivery']['point']=service.get_order(a['order_id'])['delivery']['point']
            except service.ShopError: pass
        return result
    try:
        with LOCK:
            o=service.get_order(a['order_id'])
            if o['customer_id']!=ctx.customer_id: return fail('rejected','forbidden','Замовлення недоступне')
            if name=='list_returns': data=[pick(r,['return_id','order_id','sku','quantity','reason','status','next_steps']) for r in service.list_returns(a['order_id'])]
            elif not approved: return fail('rejected','approval','Потрібне підтвердження')
            elif name=='cancel_order': data=pick(service.cancel_order(a['order_id']),['order_id','status','status_label'])
            else:
                validate(a,DEFS['create_return'][1])
                existing=next((r for r in service.list_returns(a['order_id']) if r['sku']==a['sku']),None)
                data=pick(existing or service.create_return(**a),['return_id','order_id','sku','quantity','reason','status','next_steps'])
            if name in {'cancel_order','create_return'}:
                from . import shop_state
                shop_state.save()
            return ToolResult('ok',{'ok':True,'data':data},arguments=a)
    except service.ShopError as e: return fail('error',e.code,str(e))
    except Exception: return fail('error','internal','Помилка інструмента')
