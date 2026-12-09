"""In-memory stand-ins for the few Pinecone calls the app makes.

Pinecone's hosted embedding model cannot run locally, so unit tests use these fakes and one optional live
test (test_pinecone_live.py) checks the real service. Replies have the same shape as the real ones.
"""

import asyncio
from types import SimpleNamespace

from langchain_core.documents import Document


class FakeGuidelineIndex:
    """Plays the Pinecone index (list, fetch) and the LangChain vector store (aadd_texts, adelete)."""

    def __init__(self, page_size: int = 2) -> None:
        self.vectors: dict[str, dict] = {}  # id -> metadata, including the text under "text"
        self.embedded_texts: list[str] = []  # every text sent to be embedded
        self.deleted_ids: list[str] = []
        self.fetch_calls = 0
        self.page_size = page_size

    async def fetch(self, ids: list[str], namespace: str) -> SimpleNamespace:
        self.fetch_calls += 1
        found = {chunk_id: SimpleNamespace(id=chunk_id, metadata=dict(self.vectors[chunk_id])) for chunk_id in ids}
        return SimpleNamespace(namespace=namespace, vectors=found)

    async def aadd_texts(self, texts: list[str], metadatas: list[dict], ids: list[str]) -> list[str]:
        for text, metadata, chunk_id in zip(texts, metadatas, ids, strict=True):
            self.embedded_texts.append(text)
            self.vectors[chunk_id] = {**metadata, "text": text}
        return ids

    async def adelete(self, ids: list[str]) -> None:
        for chunk_id in ids:
            self.vectors.pop(chunk_id, None)
        self.deleted_ids.extend(ids)

    # Defined last: inside the class body this name hides the built-in list for the lines after it
    async def list(self, namespace: str):
        ids = sorted(self.vectors)
        for start in range(0, len(ids), self.page_size):
            yield ids[start : start + self.page_size]


class FakeSearchStore:
    """Plays PineconeVectorStore.asimilarity_search_with_score with preset results."""

    def __init__(self, results: list[tuple[Document, float]] | None = None, error: Exception | None = None,
                 delay: float = 0) -> None:
        self.results = results or []
        self.error = error
        self.delay = delay
        self.queries: list[tuple[str, int]] = []

    async def asimilarity_search_with_score(self, query: str, k: int = 4) -> list[tuple[Document, float]]:
        self.queries.append((query, k))
        await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.results[:k]


def guideline_result(document: str, section: str, score: float, text: str = "Ask when it started.") -> tuple:
    """One search result in the shape PineconeVectorStore returns: (Document, score)."""
    metadata = {"document": document, "title": document.title(), "section": section, "fingerprint": "f" * 64}
    return Document(id=f"{document}#{section}", page_content=text, metadata=metadata), score


class FakePineconeControl:
    """Plays the index-management calls of PineconeAsyncio (has_index, create_index)."""

    def __init__(self, existing: set[str] | None = None) -> None:
        self.existing = existing or set()
        self.created: list[dict] = []

    async def has_index(self, name: str) -> bool:
        return name in self.existing

    async def create_index(self, **settings) -> None:
        self.created.append(settings)
        self.existing.add(settings["name"])
