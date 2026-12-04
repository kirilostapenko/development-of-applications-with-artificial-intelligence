"""Цикл помічника: від питання клієнта до відповіді, спертої на дані
магазину.

Єдине місце, яке знає послідовність: спитати модель з описами
інструментів (`llm.chat`), виконати виклики, які вона запропонувала
(`tools.call`), повернути їй результати і спитати ще раз — доки вона не
відповість текстом або доки не вичерпано обмеження. Учасники одне про
одного не знають: модель — про сервіс магазину, інструменти — про API
моделі, веб-рівень — ні про що з цього.

Функція `answer` — заготовка. Рішення з розділу 2 практичної роботи:

* скільки разів можна повернутися до моделі і що робити, коли ліміт
  вичерпано, а відповіді текстом так і немає;
* що робити, якщо модель запропонувала кілька викликів одразу: виконати
  всі, частину, жодного? Чи залежить це від того, що саме вони роблять?
* як звʼязати результат із викликом, до якого він належить;
* що потрапляє в журнал викликів (`ToolTrace`) і що з нього показувати
  на сторінці;
* що рахувати окремо: час моделі й час інструментів — це різні витрати.
"""

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

# Скільки разів можна звернутися до моделі за одне питання клієнта.
MAX_ROUNDS = int(os.getenv("TOOL_MAX_ROUNDS", "3"))


@dataclass
class ToolTrace:
    """Запис про один виклик інструмента — для сторінки й для перевірки.

    `round` — на якому звертанні до моделі його запропоновано (з 1).
    `name` і `arguments` — як їх повернула модель, до будь-яких
    перевірок. `status` і `reason` — що з викликом зробив ваш код.
    `result` — що повернулося моделі. `elapsed` — час виконання, секунди.
    """

    round: int
    name: str
    arguments: str
    status: str
    reason: str | None = None
    result: dict | list | str | None = None
    elapsed: float | None = None


@dataclass
class Answer:
    """Результат циклу — те, з чим працює веб-рівень.

    `text` — відповідь клієнтові. `calls` — журнал викликів інструментів
    у порядку виконання. `rounds` — скільки разів звертались до моделі.
    `stopped` — чому цикл завершився, наприклад `answer` (модель
    відповіла текстом) чи `limit` (вичерпано обмеження). `elapsed` — час
    за видами, наприклад `{"model": 3.4, "tools": 0.02}`. `usage` —
    токени запиту й відповіді, сумарно за всі звертання.
    """

    text: str
    calls: list[ToolTrace] = field(default_factory=list)
    rounds: int = 0
    stopped: str = "answer"
    model: str | None = None
    elapsed: dict = field(default_factory=dict)
    usage: dict | None = None
    retry_after: str | None = None


import json
from time import perf_counter
from . import llm, tools

def answer(question,customer_id):
    out=Answer("",model=llm.MODEL,elapsed={"model":0.,"tools":0.},usage={"prompt_tokens":0,"completion_tokens":0})
    messages=llm.build_messages(question)
    ctx=tools.Context(customer_id); ctx.question=question
    for i in range(max(1,MAX_ROUNDS)):
        out.rounds+=1
        start=perf_counter()
        try: r=llm.chat(messages,tools.specs(),"none" if i==MAX_ROUNDS-1 else "auto")
        except llm.ToolLimitError:
            out.elapsed["model"]+=perf_counter()-start
            out.text="Вичерпано ліміт звертань. Уточніть питання або зверніться до підтримки."
            out.stopped="limit"
            return out
        except llm.LLMError as e:
            out.elapsed["model"]+=perf_counter()-start; out.text=str(e); out.stopped=f"api_{e.status}"; out.retry_after=e.retry_after; return out
        out.elapsed["model"]+=r["elapsed"]; out.model=r["model"]
        for k in out.usage: out.usage[k]+=r["usage"].get(k,0) or 0
        m=r["message"]; calls=m.get("tool_calls") or []
        if not calls:
            out.text=m.get("content") or "Не вдалося отримати відповідь."; out.stopped="answer" if r["finish_reason"]!="length" else "truncated"; return out
        if i==MAX_ROUNDS-1: break
        messages.append(m)
        for c in calls:
            f=c["function"]; start=perf_counter()
            result=tools.call(f["name"],f["arguments"],ctx); elapsed=perf_counter()-start
            out.elapsed["tools"]+=elapsed
            out.calls.append(ToolTrace(i+1,f["name"],f["arguments"],result.status,result.reason,result.content,elapsed))
            messages.append({"role":"tool","tool_call_id":c["id"],"content":json.dumps(result.content,ensure_ascii=False)})
    out.text="Вичерпано ліміт звертань. Уточніть питання або зверніться до підтримки."; out.stopped="limit"; return out
