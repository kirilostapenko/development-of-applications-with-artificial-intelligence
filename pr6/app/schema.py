import json
import re
from jsonschema import validate as check


def output_schema():
    return {'type':'object','additionalProperties':False,'required':['answer','sources','found'],'properties':{'answer':{'type':'string','minLength':1},'sources':{'type':'array','items':{'type':'integer','minimum':1},'uniqueItems':True},'found':{'type':'boolean'}}}


def validate(raw):
    raw = raw.strip().lstrip('\ufeff')
    raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw, flags=re.I)
    data = json.loads(raw)
    check(data, output_schema())
    return data
