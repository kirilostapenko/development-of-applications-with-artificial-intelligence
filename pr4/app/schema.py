import json
import re
from jsonschema import validate as check

TOPICS = ['payment', 'delivery', 'order', 'return', 'warranty', 'support', 'other']

def output_schema():
    return {'type':'object','additionalProperties':False,'properties':{
        'reply':{'type':'string','minLength':1,'maxLength':3000},
        'topic':{'type':'string','enum':TOPICS},
        'grounded':{'type':'boolean'},'needs_clarification':{'type':'boolean'},
        'escalate':{'type':'boolean'},'order_number':{'anyOf':[{'type':'string','pattern':'^[0-9]{6}$'},{'type':'null'}]}},
        'required':['reply','topic','grounded','needs_clarification','escalate','order_number']}

def validate(raw):
    raw = raw.strip().lstrip('\ufeff').strip()
    # Допускаємо лише зовнішню Markdown-обгортку, не виправляємо поля.
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw, flags=re.S | re.I)
    if fenced:
        raw = fenced.group(1)
    result=json.loads(raw)
    check(result, output_schema())
    return result
