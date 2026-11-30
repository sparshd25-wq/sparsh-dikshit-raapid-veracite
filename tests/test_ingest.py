from veracite.config import settings
from veracite.ingest import build_index_inputs, chunk_document, load_documents


def test_corpus_loads_9_synthetic_docs():
    docs = load_documents()
    assert len(docs) == 9
    assert all(d.meta["synthetic"] is True for d in docs)


def test_refuses_non_synthetic(tmp_path):
    (tmp_path / "real.md").write_text("---\ndoc_id: X\n---\nreal patient")
    try:
        load_documents(tmp_path)
        assert False, "should refuse"
    except ValueError as e:
        assert "synthetic" in str(e)


def test_chunks_never_cross_documents_and_offsets_map_back():
    docs, chunks = build_index_inputs()
    by_id = {d.doc_id: d for d in docs}
    for c in chunks:
        assert c.chunk_id.startswith(c.doc_id + "#")
        assert by_id[c.doc_id].body[c.char_start:c.char_end] == c.text


def test_oversized_section_split_with_overlap():
    doc = next(d for d in load_documents() if d.doc_id == "POL-TH-004")
    parts = [c for c in chunk_document(doc, max_tokens=120) if "faq" in c.chunk_id]
    assert len(parts) >= 2
    # one-sentence overlap: last sentence of part 1 starts part 2
    from veracite.ingest import SENT_SPLIT
    for a, b in zip(parts, parts[1:]):
        assert SENT_SPLIT.split(a.text)[-1] == SENT_SPLIT.split(b.text)[0]
    assert all(p.tokens <= 120 for p in parts)


def test_chunk_budget_respected():
    _, chunks = build_index_inputs()
    assert max(c.tokens for c in chunks) <= settings.chunk_max_tokens
