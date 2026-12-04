import json
from jsonschema import validate as check

def request_schema():
    p={'route':{'type':'string','enum':['return','cancel','status','other','multiple']},'order_id':{'type':'string'},'product':{'type':'string'},'reason':{'type':'string','enum':['not_suitable','defect','wrong_item','damaged','unknown']},'quantity':{'type':'integer'}}
    return {'type':'object','properties':p,'required':list(p),'additionalProperties':False}

def validate(raw):
    data=json.loads(raw); check(data,request_schema()); return data
