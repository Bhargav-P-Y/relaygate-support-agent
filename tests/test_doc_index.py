from pathlib import Path

from relaygate.knowledge.doc_index import DocIndex

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"


def test_loads_all_12_docs_with_stable_chunk_ids() -> None:
    index = DocIndex.from_directory(DOCS_DIR)
    assert len(index.docs) == 12
    chunk = index.get_section("rate_limits_v2#tier-limits")
    assert chunk is not None
    assert chunk.doc_id == "rate_limits_v2"
    assert chunk.status == "active"
    assert "5,000 RPM" in chunk.content


def test_superseded_legacy_doc_carries_metadata() -> None:
    index = DocIndex.from_directory(DOCS_DIR)
    legacy = index.get_section("rate_limits_v1_legacy#historical-tier-limits")
    assert legacy is not None
    assert legacy.status == "superseded"
    assert legacy.superseded_by == "rate_limits_v2"


def test_bm25_search_prefers_active_v2_over_legacy_for_enterprise_limits() -> None:
    index = DocIndex.from_directory(DOCS_DIR)
    results = index.search("current enterprise RPM rate limit", top_k=5)
    assert len(results) >= 1
    doc_ids = [r.doc_id for r in results]
    assert "rate_limits_v2" in doc_ids
    # Active v2 must rank ahead of superseded legacy v1 when both are present
    if "rate_limits_v1_legacy" in doc_ids:
        assert doc_ids.index("rate_limits_v2") < doc_ids.index("rate_limits_v1_legacy")


def test_search_can_exclude_superseded_docs() -> None:
    index = DocIndex.from_directory(DOCS_DIR)
    results = index.search("rate limits 1000 RPM", top_k=10, include_superseded=False)
    assert all(r.status != "superseded" for r in results)


def test_search_finds_zdr_and_changelog_facts() -> None:
    index = DocIndex.from_directory(DOCS_DIR)
    zdr_hits = index.search("ZDR signed addendum batch artifacts", top_k=3)
    assert any(h.doc_id == "zdr_and_data_retention" for h in zdr_hits)

    cache_hits = index.search("prompt caching write multiplier 1.25", top_k=3)
    assert any(h.doc_id in {"pricing_and_batch_api", "changelog_2026"} for h in cache_hits)
