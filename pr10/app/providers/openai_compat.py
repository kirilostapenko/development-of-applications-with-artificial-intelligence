from .base import Chunk, ProviderError, Result
class OpenAICompatProvider:
    name='openai'
    def __init__(self,base_url,api_key,model,timeout):
        self.base_url=base_url; self.api_key=api_key; self.model=model; self.timeout=timeout
    def stream(self,request):
        import openai
        if not self.api_key: raise ProviderError('auth','Не налаштовано ключ API')
        try:
            with openai.OpenAI(base_url=self.base_url,api_key=self.api_key,timeout=self.timeout,max_retries=0) as client:
                with client.chat.completions.create(model=self.model,messages=request.messages,max_tokens=request.max_tokens,temperature=request.temperature,stream=True,stream_options={'include_usage':True}) as stream:
                    for c in stream:
                        if request.metadata.get('_stop') and request.metadata['_stop'].is_set(): return
                        choice=c.choices[0] if c.choices else None
                        yield Chunk(choice.delta.content or '' if choice else '',c.usage.model_dump() if c.usage else None,choice.finish_reason if choice else None)
        except openai.APIError as e:
            code=getattr(e,'status_code',0); retry=None
            if isinstance(e,openai.APITimeoutError): kind='timeout'
            elif code==429:
                kind='rate_limit'
                try: retry=float(e.response.headers.get('Retry-After',''))
                except (ValueError,TypeError): pass
            elif code in (401,403): kind='auth'
            elif isinstance(e,openai.APIConnectionError) or code>=500: kind='unavailable'
            else: kind='bad_request'
            raise ProviderError(kind,{'timeout':'Провайдер не відповів вчасно','rate_limit':'Ліміт провайдера вичерпано','auth':'Перевірте ключ API','unavailable':'Провайдер недоступний','bad_request':'Провайдер відхилив запит'}[kind],retryable=kind in ('timeout','rate_limit','unavailable'),retry_after=retry,detail=type(e).__name__) from None
    def complete(self,request):
        chunks=list(self.stream(request)); return Result(''.join(c.text for c in chunks),self.name,self.model,next((c.usage for c in reversed(chunks) if c.usage),None),next((c.finish_reason for c in reversed(chunks) if c.finish_reason),None))
