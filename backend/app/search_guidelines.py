"""Try a guideline search by hand and see the raw scores.

Run inside the backend container:  python -m app.search_guidelines "headache follow-up questions"

Skips the Redis cache and shows every match with its score, marking the ones below RETRIEVAL_MIN_SCORE,
which the agent would not receive. Useful for choosing that minimum.
"""

import asyncio
import sys

from app.agent.retriever import MAX_QUERY_CHARACTERS, GuidelineMatch, clean_query, search_pinecone
from app.config import get_settings
from app.db.pinecone import PINECONE_ERRORS, PineconeNotConfiguredError

USAGE = 'Usage: python -m app.search_guidelines "short topic, for example: fever questions"'


def format_match(match: GuidelineMatch, min_score: float) -> str:
    """One line per match: score, kept or dropped, and where it comes from."""
    verdict = "kept   " if match.score >= min_score else "dropped"
    return f"{match.score:.4f}  {verdict}  {match.document} / {match.section}"


async def run(arguments: list[str]) -> int:
    """Search for the topic given on the command line and print the matches (exit code 0 = success)."""
    query = clean_query(" ".join(arguments))
    if not query or len(query) > MAX_QUERY_CHARACTERS:
        print(USAGE, file=sys.stderr)
        return 1
    settings = get_settings()
    try:
        matches = await search_pinecone(query, settings, store=None)
    except PineconeNotConfiguredError as error:
        print(f"Search not possible: {error}", file=sys.stderr)
        return 1
    except PINECONE_ERRORS as error:
        print(f"Search failed: Pinecone could not be reached ({type(error).__name__}).", file=sys.stderr)
        return 1
    print(f"Minimum score: {settings.retrieval_min_score}")
    for match in matches:
        print(format_match(match, settings.retrieval_min_score))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run(sys.argv[1:])))
