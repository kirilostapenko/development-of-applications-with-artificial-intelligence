"""Зберігає реальні відповіді та контекст; оцінка фактів виконується людиною."""
import argparse,json
from pathlib import Path
from app import index,rag
from app.main import answer_to_dict
from app.llm import LLMError

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--chunks',type=int,choices=[4,6],required=True); args=parser.parse_args()
    root=Path(__file__).parent; questions=json.loads((root/'questions.json').read_text(encoding='utf8'))['питання']; idx=index.load()
    path=root/f'results_{args.chunks}.json'; rows=json.loads(path.read_text(encoding='utf8')) if path.exists() else []
    for i,q in enumerate(questions,1):
        if any(r['id']==i and 'result' in r for r in rows): continue
        rows=[r for r in rows if r['id']!=i]; row={'id':i,**q}
        try:
            result=answer_to_dict(rag.answer(q['питання'],idx,filters=q.get('filters'),limit=args.chunks)); row['result']=result
            expected=set(q['очікувані_документи']); actual={h['source'] for h in result['retrieved']}; row['expected_documents_present']=expected<=actual if expected else None
        except LLMError as e:
            row['error']=str(e); rows.append(row); path.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8'); print(f'{i}: {e}. Повторіть команду після усунення причини.'); return
        rows.append(row); path.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8'); print(f'{i}/{len(questions)}: {result["found"]}')
    print(path)
if __name__=='__main__': main()
