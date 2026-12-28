"""Section-aware Markdown documentation parser and BM25 search index."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from rank_bm25 import BM25Okapi

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_COMPOUND_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
_SUB_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "for",
        "to",
        "of",
        "in",
        "on",
        "at",
        "by",
        "with",
        "and",
        "or",
        "as",
        "be",
        "can",
        "do",
        "does",
        "if",
        "my",
        "our",
        "we",
        "you",
        "your",
        "what",
        "when",
        "where",
        "which",
        "how",
        "who",
    }
)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "section"


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _COMPOUND_TOKEN_RE.findall(text.lower()):
        if raw in _STOPWORDS:
            continue
        tokens.append(raw)
        if any(sep in raw for sep in ("-", "_", ".")):
            for sub in _SUB_TOKEN_RE.findall(raw):
                if sub not in _STOPWORDS and sub != raw:
                    tokens.append(sub)
        if raw.endswith("x") and raw[:-1].replace(".", "").isdigit():
            tokens.append(raw[:-1])
    return tokens


def _parse_frontmatter(raw: str, source: Path) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER_RE.match(raw)
    if not match:
        return {}, raw
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML frontmatter in {source}: {exc}") from exc
    if not isinstance(meta, dict):
        meta = {}
    return meta, raw[match.end() :]


@dataclass(frozen=True)
class DocRecord:
    doc_id: str
    title: str
    status: str
    effective_date: str
    superseded_by: str | None
    path: str


@dataclass(frozen=True)
class DocChunk:
    chunk_id: str
    doc_id: str
    title: str
    heading: str
    status: str
    effective_date: str
    superseded_by: str | None
    content: str
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "doc_id": self.doc_id,
            "title": self.title,
            "heading": self.heading,
            "status": self.status,
            "effective_date": self.effective_date,
            "superseded_by": self.superseded_by,
            "content": self.content,
            "score": round(self.score, 4),
        }


class DocIndex:
    """In-memory BM25 index over YAML-frontmattered Markdown sections."""

    def __init__(self, docs: list[DocRecord], chunks: list[DocChunk]) -> None:
        self.docs = docs
        self.chunks = chunks
        self._chunk_map = {chunk.chunk_id: chunk for chunk in chunks}
        self._corpus_tokens = [
            _tokenize(f"{c.doc_id} {c.title} {c.heading} {c.content}") for c in chunks
        ]
        self._corpus_sets = [frozenset(t) for t in self._corpus_tokens]
        self._bm25 = BM25Okapi(self._corpus_tokens) if self._corpus_tokens else None

    @classmethod
    def from_directory(cls, docs_dir: Path) -> DocIndex:
        docs: list[DocRecord] = []
        chunks: list[DocChunk] = []
        seen_doc_ids: set[str] = set()
        seen_chunk_ids: set[str] = set()

        for path in sorted(docs_dir.glob("*.md")):
            if not path.is_file():
                continue
            raw = path.read_text(encoding="utf-8")
            meta, body = _parse_frontmatter(raw, path)
            doc_id = str(meta.get("doc_id") or path.stem).strip()
            if doc_id in seen_doc_ids:
                raise ValueError(f"Duplicate doc_id '{doc_id}' found in {path.name}.")
            seen_doc_ids.add(doc_id)

            title = str(meta.get("title") or path.stem).strip()
            status = str(meta.get("status") or "active").strip()
            effective_date = str(meta.get("effective_date") or "").strip()
            superseded_by_raw = meta.get("superseded_by")
            superseded_by = (
                str(superseded_by_raw).strip()
                if superseded_by_raw not in (None, "", "None", "null")
                else None
            )

            docs.append(
                DocRecord(
                    doc_id=doc_id,
                    title=title,
                    status=status,
                    effective_date=effective_date,
                    superseded_by=superseded_by,
                    path=path.name,
                )
            )

            matches = list(_HEADING_RE.finditer(body))
            if not matches:
                text = body.strip()
                if text:
                    cid = f"{doc_id}#overview"
                    if cid in seen_chunk_ids:
                        raise ValueError(f"Duplicate chunk_id '{cid}' in {path.name}.")
                    seen_chunk_ids.add(cid)
                    chunks.append(
                        DocChunk(
                            chunk_id=cid,
                            doc_id=doc_id,
                            title=title,
                            heading="Overview",
                            status=status,
                            effective_date=effective_date,
                            superseded_by=superseded_by,
                            content=text,
                        )
                    )
                continue

            seen_slugs: dict[str, int] = {}
            for i, match in enumerate(matches):
                heading = match.group(1).strip()
                start = match.end()
                end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
                section_text = body[start:end].strip()
                base_slug = _slugify(heading)
                count = seen_slugs.get(base_slug, 0)
                seen_slugs[base_slug] = count + 1
                slug = base_slug if count == 0 else f"{base_slug}-{count + 1}"
                cid = f"{doc_id}#{slug}"
                if cid in seen_chunk_ids:
                    raise ValueError(f"Duplicate chunk_id '{cid}' in {path.name}.")
                seen_chunk_ids.add(cid)
                chunks.append(
                    DocChunk(
                        chunk_id=cid,
                        doc_id=doc_id,
                        title=title,
                        heading=heading,
                        status=status,
                        effective_date=effective_date,
                        superseded_by=superseded_by,
                        content=f"## {heading}\n{section_text}",
                    )
                )

        return cls(docs=docs, chunks=chunks)

    def get_section(self, chunk_id: str) -> DocChunk | None:
        return self._chunk_map.get(chunk_id.strip())

    def doc_catalog_summary(self) -> str:
        lines = []
        for d in self.docs:
            sup = f" (superseded by `{d.superseded_by}`)" if d.superseded_by else ""
            lines.append(
                f"- `{d.doc_id}` [{d.status}, effective {d.effective_date}]{sup}: {d.title}"
            )
        return "\n".join(lines)

    def search(
        self,
        query: str,
        top_k: int = 5,
        include_superseded: bool = True,
    ) -> list[DocChunk]:
        if not self._bm25 or not self.chunks or top_k <= 0:
            return []

        tokens = _tokenize(query)
        if not tokens:
            return []
        token_set = frozenset(tokens)

        raw_scores = self._bm25.get_scores(tokens)
        scored: list[DocChunk] = []
        for chunk, raw_score, doc_tokens in zip(
            self.chunks, raw_scores, self._corpus_sets, strict=True
        ):
            if not include_superseded and chunk.status == "superseded":
                continue
            score = float(raw_score)
            # Tiny-corpus BM25 fallback when IDF is zero/negative despite exact term overlap.
            if score <= 0:
                overlap = len(token_set & doc_tokens)
                if overlap > 0 and len(self.chunks) <= 3:
                    score = float(overlap) * 0.5
            if score > 0:
                if chunk.status == "active":
                    score *= 1.35
                elif chunk.status == "superseded":
                    score *= 0.65
                scored.append(
                    DocChunk(
                        chunk_id=chunk.chunk_id,
                        doc_id=chunk.doc_id,
                        title=chunk.title,
                        heading=chunk.heading,
                        status=chunk.status,
                        effective_date=chunk.effective_date,
                        superseded_by=chunk.superseded_by,
                        content=chunk.content,
                        score=score,
                    )
                )

        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:top_k]
