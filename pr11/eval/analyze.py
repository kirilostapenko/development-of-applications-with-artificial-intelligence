"""Аналіз журналу: повільні, невдалі й повторні виклики, витрати, кеш.

Запуск із папки pr11:

    python eval/analyze.py                       # logs/app.jsonl, усі розділи
    python eval/analyze.py logs/app.jsonl --since 2026-10-23 --section slow

Читання файлу, відбір за датою і допоміжні функції готові. Розділи
звіту — заготовки: поля, за якими вони працюють, — ваші, бо назви
подій і полів ви обрали, коли писали записи в шлюзі й фонових задачах.
`summary` працює на будь-якому журналі й показує, що в ньому взагалі є.

Орієнтир для кожного розділу — питання, на яке він відповідає; воно в
докстрінгу. Відповідь — числа й кілька рядків журналу, а не переказ.
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def load(path: Path, since: str | None = None) -> list[dict]:
    """Прочитати JSON lines. Рядки, які не розбираються, рахуються й
    пропускаються; `since` — дата або час у форматі ISO, від якого брати
    записи (порівнюється з полем `ts` як рядок)."""
    records: list[dict] = []
    broken = 0
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                broken += 1
                continue
            if since and str(record.get("ts", "")) < since:
                continue
            records.append(record)
    if broken:
        print(f"(пропущено рядків, що не розбираються: {broken})", file=sys.stderr)
    return records


def percentile(values: list[float], p: float) -> float | None:
    """p-й процентиль (0 ≤ p ≤ 1) за найближчим рангом; `None` для
    порожнього списку."""
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * p)))
    return ordered[index]


def group(records: list[dict], key: str) -> dict:
    """Згрупувати записи за значенням поля."""
    groups: dict = defaultdict(list)
    for record in records:
        groups[record.get(key)].append(record)
    return groups


def summary(records: list[dict]) -> None:
    """Що взагалі є в журналі: скільки записів, за який час, яких подій і
    рівнів скільки. Працює на будь-якому журналі."""
    if not records:
        print("записів немає")
        return
    stamps = [r.get("ts", "") for r in records]
    print(f"записів: {len(records)}; від {min(stamps)} до {max(stamps)}")
    print("рівні:", dict(Counter(r.get("level") for r in records)))
    print("події:")
    for event, count in Counter(r.get("event") for r in records).most_common():
        print(f"  {count:>6}  {event}")


def attempts(records): return [r for r in records if r.get('event')=='llm.attempt']
def slow(records):
    rows=attempts(records)
    for key in ('duration_ms','queue_ms','first_token_ms'):
        v=[r[key] for r in rows if isinstance(r.get(key),(int,float))]
        print(key, 'p50',percentile(v,.5),'p95',percentile(v,.95),'max',max(v,default=None))
    for r in sorted(rows,key=lambda r:r['duration_ms'],reverse=True)[:10]:
        print({k:r.get(k) for k in ('request_id','draft_id','provider','model','attempt','queue_ms','first_token_ms','duration_ms')})
    for k,v in group(rows,'provider').items(): print(k,'p95',percentile([r['duration_ms'] for r in v],.95))
def failed(records):
    rows=[r for r in attempts(records) if r['status']!='done']; print('Види збоїв:',dict(Counter(r.get('kind') for r in rows)))
    done={r.get('draft_id') for r in records if r.get('event')=='draft.done'}; bad={r.get('draft_id') for r in rows if r.get('attempt')==1}
    print('Врятовано після першої невдалої спроби:',len(done&bad),'з',len(bad),'вартість збоїв',sum(r.get('cost',0) for r in rows))
def repeated(records):
    for field,rows in [('cache_key',[r for r in records if r.get('event')=='cache.lookup']),('draft_id',attempts(records))]:
        print(field,{k:len(v) for k,v in group(rows,field).items() if k and len(v)>1})
def spend(records):
    rows=attempts(records)
    for field in ('day','model','client'):
        for k,v in group([{**r,'day':r['ts'][:10]} for r in rows],field).items():
            print(field,k,'USD',round(sum(r.get('cost',0) for r in v),8),'tokens',sum((r.get('usage') or {}).get('total_tokens',0) for r in v))
    print('Оцінки:',sum(bool(r.get('cost_estimated')) for r in rows),'fallback USD:',sum(r.get('cost',0) for r in rows if r.get('fallback')))
def cache_report(records):
    rows=[r for r in records if r.get('event')=='cache.lookup']; hits=sum(bool(r.get('cached')) for r in rows); fresh=sum(bool(r.get('fresh')) for r in rows)
    print('hits',hits,'misses',len(rows)-hits-fresh,'fresh',fresh,'hit rate',hits/len(rows) if rows else 0)
    print('Заощаджено викликів (мінімум):',hits)

SECTIONS = {
    "summary": summary,
    "slow": slow,
    "failed": failed,
    "repeated": repeated,
    "spend": spend,
    "cache": cache_report,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log", nargs="?", default="logs/app.jsonl")
    parser.add_argument("--since", help="брати записи від цієї дати/часу (ISO), наприклад 2026-10-23")
    parser.add_argument("--section", choices=["all", *SECTIONS], default="all")
    args = parser.parse_args()

    path = Path(args.log)
    if not path.exists():
        print(f"журналу немає: {path}", file=sys.stderr)
        return 1
    records = load(path, args.since)

    names = list(SECTIONS) if args.section == "all" else [args.section]
    for name in names:
        print(f"\n=== {name}")
        try:
            SECTIONS[name](records)
        except NotImplementedError as exc:
            print(f"(заготовка: {exc})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
