"""Tests for cutting guideline files into chunks."""

import pytest

from app.agent.chunking import (
    MAX_CHUNK_CHARACTERS,
    GuidelineFileError,
    chunk_document,
    fingerprint,
    load_guideline_chunks,
    slugify,
    split_long_text,
)

SAMPLE = """# Headache

> Synthetic note that is never stored.

## Onset and timing
Ask when it started.

## Warning-sign questions
- Was it sudden?
- Did you faint?
"""


def write_guideline(folder, name: str, text: str) -> None:
    (folder / f"{name}.md").write_text(text, encoding="utf-8")


def test_each_section_becomes_one_chunk():
    chunks = chunk_document("headache", SAMPLE)
    assert [chunk.id for chunk in chunks] == ["headache#onset-and-timing", "headache#warning-sign-questions"]
    assert [chunk.section for chunk in chunks] == ["Onset and timing", "Warning-sign questions"]
    assert all(chunk.title == "Headache" and chunk.document == "headache" for chunk in chunks)


def test_chunk_text_starts_with_title_and_section():
    first = chunk_document("headache", SAMPLE)[0]
    assert first.text == "Headache: Onset and timing\nAsk when it started."


def test_note_and_text_before_sections_are_not_stored():
    texts = " ".join(chunk.text for chunk in chunk_document("headache", SAMPLE))
    assert "Synthetic note" not in texts


def test_metadata_carries_the_fingerprint_but_not_the_text():
    chunk = chunk_document("headache", SAMPLE)[0]
    assert chunk.metadata() == {
        "document": "headache",
        "title": "Headache",
        "section": "Onset and timing",
        "fingerprint": fingerprint(chunk.text),
    }


def test_fingerprint_changes_only_when_text_changes():
    before = chunk_document("headache", SAMPLE)
    after = chunk_document("headache", SAMPLE.replace("Did you faint?", "Did you fall?"))
    assert before[0].fingerprint == after[0].fingerprint
    assert before[1].fingerprint != after[1].fingerprint
    assert before[1].id == after[1].id


def test_long_section_is_split_into_numbered_parts():
    long_body = "\n".join(f"- Question number {n} about the problem?" for n in range(80))
    chunks = chunk_document("cough", f"# Cough\n## Long list\n{long_body}\n")
    assert len(chunks) > 1
    assert [chunk.id for chunk in chunks] == [f"cough#long-list-{n}" for n in range(1, len(chunks) + 1)]
    assert all(len(chunk.text) <= MAX_CHUNK_CHARACTERS for chunk in chunks)
    assert all(chunk.text.startswith("Cough: Long list\n") for chunk in chunks)
    joined = "\n".join(chunk.text.removeprefix("Cough: Long list\n") for chunk in chunks)
    assert joined == long_body


def test_single_over_long_line_is_wrapped():
    parts = split_long_text("word " * 100, limit=50)
    assert len(parts) > 1
    assert all(len(part) <= 50 for part in parts)


def test_slugify_keeps_letters_and_digits_only():
    assert slugify("  Medicines & things (already) tried ") == "medicines-things-already-tried"


def test_file_without_title_is_refused():
    with pytest.raises(GuidelineFileError, match="fever"):
        chunk_document("fever", "## Onset\nAsk.\n")


def test_file_without_sections_is_refused():
    with pytest.raises(GuidelineFileError, match="fever"):
        chunk_document("fever", "# Fever\nJust text.\n")


def test_empty_sections_are_skipped():
    chunks = chunk_document("fever", "# Fever\n## Empty\n\n## Onset\nAsk.\n")
    assert [chunk.id for chunk in chunks] == ["fever#onset"]


def test_duplicate_headings_are_refused(tmp_path):
    write_guideline(tmp_path, "fever", "# Fever\n## Onset\nAsk.\n## Onset\nAsk again.\n")
    with pytest.raises(GuidelineFileError, match="fever#onset"):
        load_guideline_chunks(tmp_path)


def test_empty_folder_is_refused(tmp_path):
    with pytest.raises(GuidelineFileError, match="No guideline files"):
        load_guideline_chunks(tmp_path)


def test_files_are_read_in_name_order(tmp_path):
    write_guideline(tmp_path, "b-cough", "# Cough\n## Onset\nAsk.\n")
    write_guideline(tmp_path, "a-fever", "# Fever\n## Onset\nAsk.\n")
    assert [chunk.document for chunk in load_guideline_chunks(tmp_path)] == ["a-fever", "b-cough"]


def test_real_guidelines_load_into_small_unique_chunks():
    chunks = load_guideline_chunks()
    documents = {chunk.document for chunk in chunks}
    assert "general-history" in documents and len(documents) >= 13
    assert len({chunk.id for chunk in chunks}) == len(chunks)
    assert all(len(chunk.text) <= MAX_CHUNK_CHARACTERS for chunk in chunks)
