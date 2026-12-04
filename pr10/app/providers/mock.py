import os, time, random
from .base import Chunk, ProviderError, Result
from .. import samples

class MockProvider:
    name='mock'; model='mock-1'
    def __init__(self, healthy=False): self.healthy=healthy
    def stream(self, request):
        kind=os.getenv('MOCK_FAILURE_KIND','unavailable')
        fail=not self.healthy and (request.metadata.get('force_failure',False) or random.random()<float(os.getenv('MOCK_FAILURE_RATE','0')))
        if fail and kind not in ('mid_stream','timeout'):
            raise ProviderError(kind,'Імітований збій провайдера',retryable=kind in ('unavailable','rate_limit'),retry_after=float(os.getenv('MOCK_RETRY_AFTER','2')) if kind=='rate_limit' else None)
        def wait(seconds):
            stop=request.metadata.get('_stop')
            if stop and stop.wait(seconds): raise ProviderError('cancelled','Скасовано')
            if not stop: time.sleep(seconds)
        wait(float(os.getenv('MOCK_FIRST_DELAY_MS','600'))/1000 if not self.healthy else .05)
        if fail and kind=='timeout': wait(120)
        text=samples.get(request.metadata['request_id'])['reply_example']
        for i in range(0,len(text),16):
            if i: wait(float(os.getenv('MOCK_DELAY_MS','40'))/1000 if not self.healthy else .01)
            if fail and kind=='mid_stream' and i>=48: raise ProviderError('unavailable','Потік перервано',retryable=True)
            yield Chunk(text[i:i+16])
        yield Chunk('',{'total_tokens':len(text)//4,'estimated':True},'stop')
    def complete(self,request):
        chunks=list(self.stream(request)); return Result(''.join(c.text for c in chunks),self.name,self.model,chunks[-1].usage,'stop')
