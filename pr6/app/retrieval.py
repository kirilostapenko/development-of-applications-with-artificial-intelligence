import os
from dataclasses import dataclass
from dotenv import load_dotenv
from .documents import Chunk
from .index import Hit, SearchIndex, search, DEFAULT_TOP_K, SIMILARITY_THRESHOLD
from .embeddings import embed_query
load_dotenv()
CONTEXT_CHUNKS = int(os.getenv('RAG_CONTEXT_CHUNKS','4'))
CONTEXT_BUDGET = int(os.getenv('RAG_CONTEXT_BUDGET','1500'))

@dataclass
class Source:
    ref: int
    chunk: Chunk
    score: float


def safe_filters(filters=None):
    filters = dict(filters or {})
    if set(filters)-{'category','product','audience','status'}:
        raise ValueError('Невідоме поле фільтра')
    if any(not isinstance(v,str) for v in filters.values()):
        raise ValueError('Значення фільтра має бути рядком')
    if filters.get('audience','клієнти') != 'клієнти' or filters.get('status','чинний') != 'чинний':
        raise PermissionError('Внутрішні та архівні документи недоступні клієнтам')
    return {**filters,'audience':'клієнти','status':'чинний'}


def retrieve(query, index, keyword_index=None, filters=None):
    filters = safe_filters(filters)
    return search(index, embed_query(query), top_k=DEFAULT_TOP_K, filters=filters, threshold=SIMILARITY_THRESHOLD)


def build_context(hits, budget=CONTEXT_BUDGET, limit=None):
    limit = CONTEXT_CHUNKS if limit is None else limit
    blocks, sources, seen = [], [], set()
    for hit in hits:
        c = hit.chunk
        if c.metadata.get('audience') != 'клієнти' or c.metadata.get('status') != 'чинний':
            continue
        key = (c.source,c.text)
        if key in seen: continue
        ref = len(sources)+1
        block = f"[{ref}] {c.metadata.get('title',c.source)} | {c.metadata.get('heading','')} | {c.metadata.get('updated','')}\n{c.text}"
        candidate = '\n\n'.join(blocks+[block])
        if (len(candidate)+1)//2 > budget: continue
        blocks.append(block); sources.append(Source(ref,c,hit.score)); seen.add(key)
        if len(sources)>=limit: break
    return '\n\n'.join(blocks), sources
