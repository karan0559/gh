"""The ``lookup_glossary`` tool: keyword search over the delivery-operations definitions, policies and playbook.

Uses SQLite FTS5, or a small keyword scorer where the SQLite build has no FTS5. A small corpus of
exact business terms does not need embeddings, and every hit can be cited by its document ID.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from tools.evidence import evidence_id

GLOSSARY_DIR = Path(__file__).resolve().parent.parent / "data" / "glossary"
TITLE_WEIGHT = 10.0
ALIAS_WEIGHT = 5.0
BODY_WEIGHT = 1.0
STOPWORDS = frozenset(
    "a about an and are calculate calculated can counts define defined definition did do does explain for how i in "
    "is it me mean meaning means of on or our please tell the to we what when who why with you".split()
)
Engine = Literal["fts5", "keyword"]


@dataclass(frozen=True)
class GlossaryDocument:
    doc_id: str
    title: str
    doc_type: str
    aliases: str
    body: str
    metadata: dict[str, str]


class GlossaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    term: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=3, ge=1, le=10)


class GlossaryHit(BaseModel):
    citation: str = Field(description="Cite this in answers, for example glossary:net_revenue.")
    title: str
    doc_type: str
    text: str
    score: float


class GlossaryResult(BaseModel):
    evidence_id: str
    term: str
    hits: list[GlossaryHit]
    match: Literal["all_terms", "partial", "none"] = Field(
        description="partial means no document has every search word, so the term may be undefined."
    )
    no_data: bool
    engine: Engine


def _parse_document(path: Path) -> GlossaryDocument:
    """Read a document: a block of ``key: value`` lines between ``---`` markers, then the body."""
    _, front_matter, body = path.read_text(encoding="utf-8").split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in front_matter.strip().splitlines())
    known = {"title", "type", "aliases"}
    return GlossaryDocument(
        doc_id=path.stem,
        title=fields["title"],
        doc_type=fields["type"],
        aliases=fields.get("aliases", ""),
        body=body.strip(),
        metadata={key: value for key, value in fields.items() if key not in known},
    )


def load_documents(directory: Path = GLOSSARY_DIR) -> list[GlossaryDocument]:
    return [_parse_document(path) for path in sorted(directory.glob("*.md"))]


def _search_words(term: str) -> list[str]:
    """Keep only plain words, so user text cannot reach FTS5 as query syntax."""
    words = re.findall(r"[a-z0-9]+", term.lower())
    return [word for word in words if word not in STOPWORDS] or words


def fts5_available() -> bool:
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE VIRTUAL TABLE probe USING fts5(text)")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        connection.close()


class _Fts5Index:
    engine: Engine = "fts5"

    def __init__(self, documents: list[GlossaryDocument]) -> None:
        self._connection = sqlite3.connect(":memory:", check_same_thread=False)
        self._connection.execute(
            "CREATE VIRTUAL TABLE docs USING fts5(doc_id UNINDEXED, title, aliases, body, tokenize='porter unicode61')"
        )
        self._connection.executemany(
            "INSERT INTO docs VALUES (?, ?, ?, ?)",
            [(doc.doc_id, doc.title, doc.aliases, doc.body) for doc in documents],
        )

    def search(self, words: list[str], require_all: bool, limit: int) -> list[tuple[str, float]]:
        query = (" AND " if require_all else " OR ").join(f'"{word}"' for word in words)
        weights = f"0, {TITLE_WEIGHT}, {ALIAS_WEIGHT}, {BODY_WEIGHT}"
        rows = self._connection.execute(
            f"SELECT doc_id, bm25(docs, {weights}) AS rank FROM docs WHERE docs MATCH ? ORDER BY rank, doc_id LIMIT ?",
            (query, limit),
        ).fetchall()
        return [(doc_id, round(-rank, 4)) for doc_id, rank in rows]


class _KeywordIndex:
    """Fallback for SQLite builds without FTS5: weighted counts of whole-word matches."""

    engine: Engine = "keyword"

    def __init__(self, documents: list[GlossaryDocument]) -> None:
        self._fields = {
            doc.doc_id: [
                (TITLE_WEIGHT, self._stems(doc.title)),
                (ALIAS_WEIGHT, self._stems(doc.aliases)),
                (BODY_WEIGHT, self._stems(doc.body)),
            ]
            for doc in documents
        }

    @staticmethod
    def _stem(word: str) -> str:
        return word[:-1] if word.endswith("s") and len(word) > 3 else word

    def _stems(self, text: str) -> list[str]:
        return [self._stem(word) for word in re.findall(r"[a-z0-9]+", text.lower())]

    def search(self, words: list[str], require_all: bool, limit: int) -> list[tuple[str, float]]:
        stems = [self._stem(word) for word in words]
        scored = []
        for doc_id, fields in self._fields.items():
            matches = [sum(weight * tokens.count(stem) for weight, tokens in fields) for stem in stems]
            if all(matches) if require_all else any(matches):
                scored.append((doc_id, float(sum(matches)), sum(1 for match in matches if match)))
        # More different search words first, so a document repeating one word does not win.
        scored.sort(key=lambda item: (-item[2], -item[1], item[0]))
        return [(doc_id, score) for doc_id, score, _ in scored[:limit]]


@lru_cache(maxsize=1)
def _default_index() -> tuple[_Fts5Index | _KeywordIndex, dict[str, GlossaryDocument]]:
    return build_index(load_documents())


def build_index(
    documents: list[GlossaryDocument], use_fts5: bool | None = None
) -> tuple[_Fts5Index | _KeywordIndex, dict[str, GlossaryDocument]]:
    fts5 = fts5_available() if use_fts5 is None else use_fts5
    index = _Fts5Index(documents) if fts5 else _KeywordIndex(documents)
    return index, {doc.doc_id: doc for doc in documents}


def lookup_glossary(
    request: GlossaryRequest,
    index: tuple[_Fts5Index | _KeywordIndex, dict[str, GlossaryDocument]] | None = None,
) -> GlossaryResult:
    """Search for documents with every word first, then for documents with any word."""
    search_index, documents = index or _default_index()
    words = _search_words(request.term)
    results = search_index.search(words, True, request.limit) if words else []
    match: Literal["all_terms", "partial", "none"] = "all_terms"
    if not results:
        results = search_index.search(words, False, request.limit) if words else []
        match = "partial" if results else "none"
    return GlossaryResult(
        evidence_id=evidence_id("lookup_glossary", request.model_dump()),
        term=request.term,
        hits=[
            GlossaryHit(
                citation=f"glossary:{doc_id}",
                title=documents[doc_id].title,
                doc_type=documents[doc_id].doc_type,
                text=documents[doc_id].body,
                score=score,
            )
            for doc_id, score in results
        ],
        match=match,
        no_data=not results,
        engine=search_index.engine,
    )


def get_document(doc_id: str) -> GlossaryDocument:
    """Read one document directly, for policy checks that must not depend on search ranking."""
    return _default_index()[1][doc_id]
