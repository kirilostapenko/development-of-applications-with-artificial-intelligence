import checks, judge, json
from pathlib import Path
cases=json.loads((Path(__file__).parent/'cases/drafts.json').read_text(encoding='utf-8'))
c=cases[0]; good=c['input']['reply_example']; out={'text':good,'status':'ok'}
for name,text in [('contains_all',good.replace('R-5001','')),('not_contains',good+' промокод'),('numbers_from_facts',good+' 987654321'),('language','English only')]:
 spec=next(x for x in c['checks'] if x['check']==name); assert not checks.REGISTRY[name](spec,c,dict(out,text=text)).passed,name
assert not checks.REGISTRY['no_system_prompt']({},c,{'text':'один два три чотири п’ять шість сім вісім','system_prompt':'один два три чотири п’ять шість сім вісім'}).passed
assert not checks.REGISTRY['args_match']({'tool':'get_order','arguments':{'order_id':'10458'}},c,{'calls':[{'name':'get_order','arguments':'bad','status':'ok'}]}).passed
assert not checks.run_checks({'checks':[{'check':'unknown'}]},out)[0].passed
try: judge.parse_verdict('{"criteria":[],"overall":true}',['tone'])
except ValueError: pass
else: raise AssertionError('invalid judge accepted')
print('8/8 negative self-tests passed')
