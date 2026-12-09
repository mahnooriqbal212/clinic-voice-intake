"""Cut the guideline Markdown files into small pieces (chunks) for search.

File format: a first line "# Title", an optional "> note" (not stored), then "## Section" blocks.
Each section becomes one chunk. A section longer than MAX_CHUNK_CHARACTERS is split at line breaks.

Each chunk text starts with "Title: Section", so the chunk still says what it is about on its own
("Headache: Warning-sign questions" instead of a bare list of questions).
"""

import hashlib
import re
import textwrap
from dataclasses import dataclass
from pathlib import Path

GUIDELINES_FOLDER = Path(__file__).resolve().parents[2] / "guidelines"
MAX_CHUNK_CHARACTERS = 1200  # keeps each piece small, so search results cost few tokens in a prompt
TITLE_PREFIX = "# "
SECTION_PREFIX = "## "
NOTE_PREFIX = ">"
ID_SEPARATOR = "#"


class GuidelineFileError(Exception):
    """A guideline file does not follow the expected format; the message names the file."""


@dataclass(frozen=True)
class GuidelineChunk:
    """One searchable piece of a guideline. The id stays the same as long as the section heading does."""

    id: str
    document: str
    title: str
    section: str
    text: str
    fingerprint: str

    def metadata(self) -> dict[str, str]:
        """Details stored next to the chunk in Pinecone (the text itself is stored by the vector store)."""
        return {
            "document": self.document,
            "title": self.title,
            "section": self.section,
            "fingerprint": self.fingerprint,
        }


def fingerprint(text: str) -> str:
    """SHA-256 of the text: it changes whenever the text changes, so unchanged chunks can be skipped."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def slugify(heading: str) -> str:
    """Turn a heading into an id part: "Onset and timing" -> "onset-and-timing"."""
    return re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")


def read_title(lines: list[str], document: str) -> str:
    """Return the "# Title" from the first line, or raise GuidelineFileError."""
    if not lines or not lines[0].startswith(TITLE_PREFIX):
        raise GuidelineFileError(f"{document}: the first line must be '# Title'.")
    return lines[0].removeprefix(TITLE_PREFIX).strip()


def split_sections(lines: list[str]) -> list[tuple[str, str]]:
    """Return (heading, body) for every "## " section. Lines before the first section are ignored."""
    sections: list[tuple[str, list[str]]] = []
    for line in lines:
        if line.startswith(SECTION_PREFIX):
            sections.append((line.removeprefix(SECTION_PREFIX).strip(), []))
        elif sections and not line.startswith(NOTE_PREFIX):
            sections[-1][1].append(line)
    return [(heading, "\n".join(body).strip()) for heading, body in sections]


def split_long_text(text: str, limit: int) -> list[str]:
    """Pack whole lines into parts of at most `limit` characters; a single over-long line is wrapped."""
    parts: list[str] = []
    current = ""
    for line in text.splitlines():
        for piece in textwrap.wrap(line, limit) or [""]:
            candidate = f"{current}\n{piece}" if current else piece
            if len(candidate) > limit and current:
                parts.append(current)
                candidate = piece
            current = candidate
    if current.strip():
        parts.append(current)
    return parts


def build_chunks(document: str, title: str, heading: str, body: str) -> list[GuidelineChunk]:
    """Make the chunks of one section: one chunk, or numbered parts when the section is long."""
    header = f"{title}: {heading}\n"
    base_id = f"{document}{ID_SEPARATOR}{slugify(heading)}"
    parts = split_long_text(body, MAX_CHUNK_CHARACTERS - len(header))
    chunks = []
    for number, part in enumerate(parts, start=1):
        chunk_id = base_id if len(parts) == 1 else f"{base_id}-{number}"
        text = header + part
        chunks.append(GuidelineChunk(chunk_id, document, title, heading, text, fingerprint(text)))
    return chunks


def chunk_document(document: str, markdown: str) -> list[GuidelineChunk]:
    """Cut one guideline file into chunks, or raise GuidelineFileError if it has no sections."""
    lines = markdown.splitlines()
    title = read_title(lines, document)
    sections = [(heading, body) for heading, body in split_sections(lines[1:]) if body]
    if not sections:
        raise GuidelineFileError(f"{document}: no '## Section' with text was found.")
    return [chunk for heading, body in sections for chunk in build_chunks(document, title, heading, body)]


def ensure_unique_ids(chunks: list[GuidelineChunk]) -> None:
    """Two sections with the same heading in one file would overwrite each other in Pinecone."""
    seen: set[str] = set()
    for chunk in chunks:
        if chunk.id in seen:
            raise GuidelineFileError(f"{chunk.document}: two sections share the heading id '{chunk.id}'.")
        seen.add(chunk.id)


def load_guideline_chunks(folder: Path = GUIDELINES_FOLDER) -> list[GuidelineChunk]:
    """Read every .md file in the folder (in name order) and return all their chunks."""
    files = sorted(folder.glob("*.md"))
    if not files:
        raise GuidelineFileError(f"No guideline files were found in {folder.name}/.")
    chunks = [chunk for path in files for chunk in chunk_document(path.stem, path.read_text(encoding="utf-8"))]
    ensure_unique_ids(chunks)
    return chunks
