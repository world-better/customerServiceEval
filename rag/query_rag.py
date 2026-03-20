from __future__ import annotations

from llama_index.core import Settings, StorageContext, load_index_from_storage
from llama_index.embeddings.openai import OpenAIEmbedding


def retrieve_context(ticket: str) -> str:
    # Ensure the same embed model is used at query time.
    Settings.embed_model = OpenAIEmbedding(model="text-embedding-3-small")

    storage = StorageContext.from_defaults(persist_dir="./storage")
    index = load_index_from_storage(storage)
    retriever = index.as_retriever(similarity_top_k=3)
    nodes = retriever.retrieve(ticket)

    parts: list[str] = []
    for n in nodes:
        try:
            parts.append(n.get_content())
        except Exception:
            parts.append(getattr(n, "text", "") or "")

    return "\n\n---\n\n".join([p for p in parts if p.strip()])
