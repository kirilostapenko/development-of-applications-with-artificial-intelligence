"""Run all 36 requests using the same application function as the UI."""
import argparse
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    from app import llm
    parser = argparse.ArgumentParser()
    parser.add_argument('--delay', type=float, default=5)
    args = parser.parse_args()
    if args.delay < 0:
        parser.error('delay must be nonnegative')
    requests = json.loads((ROOT/'compare/requests.json').read_text(encoding='utf-8'))
    context = (ROOT/'context.md').read_text(encoding='utf-8')
    path = ROOT/'compare/results.json'
    settings = {'model': llm.MODEL, 'base_url': os.getenv('LLM_BASE_URL'), 'temperature': os.getenv('LLM_TEMPERATURE','0.2'), 'max_tokens': llm.MAX_TOKENS, 'budget': llm.TOKEN_BUDGET}
    saved = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'settings':settings,'rows':{}}
    if saved['settings'] != settings:
        raise SystemExit('Settings changed. Rename compare/results.json before starting a new experiment.')
    rows = saved['rows']
    def save():
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(path)
    groups = [[x['текст']] for x in requests['звернення']] + [x['репліки'] for x in requests['діалоги']]
    for mode in ('context','structured','vague'):
        for g, turns in enumerate(groups,1):
            history = []
            for t, question in enumerate(turns,1):
                key = f'{mode}/{g}/{t}'
                if key in rows:
                    data = rows[key]['response']
                else:
                    try:
                        data = llm.ask(question, history, context, mode)
                    except llm.LLMError as exc:
                        print(f'API {exc.status}: {exc}. Saved {len(rows)}/36. Run again later.', flush=True)
                        return 1
                    rows[key] = {'mode':mode,'group':g,'turn':t,'question':question,'response':data}
                    save()
                    print(f'{len(rows)}/36 {key}: schema={data["schema_valid"]}, {data["elapsed"]} s', flush=True)
                    time.sleep(args.delay)
                if mode == 'context':
                    history.extend([{'role':'user','content':question},{'role':'assistant','content':data['result']['reply']}])
    lines = ['# Результати автоматичного експерименту', '', '| Режим | Група | Репліка | JSON | Тема | Номер | Час, с | Вхідні токени | Вихідні токени |', '|---|---:|---:|---|---|---|---:|---:|---:|']
    for row in rows.values():
        d=row['response']; r=d['result']; u=d['usage']
        lines.append(f"| {row['mode']} | {row['group']} | {row['turn']} | {d['schema_valid']} | {r['topic']} | {r['order_number'] or '—'} | {d['elapsed']} | {u['prompt_tokens']} | {u['completion_tokens']} |")
    lines += ['', 'Правильність змісту, вигадані факти та типи змістових помилок оцінюються окремо за context.md. Групи 1–6 — окремі питання, 7–8 — діалоги.']
    (ROOT/'compare/results.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print('Done: compare/results.json and compare/results.md')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())