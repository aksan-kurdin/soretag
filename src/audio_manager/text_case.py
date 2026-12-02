import re
from collections.abc import Sequence


DEFAULT_PROTECTED_TERMS = (
    "DJ",
    "EDM",
    "iTunes",
    "MP3",
    "M4A",
    "WMA",
    "UK",
    "USA",
)


def proper_text(value: str, protected_terms: Sequence[str]) -> str:
    result = value.title()
    terms = sorted(
        {term.strip() for term in protected_terms if term.strip()},
        key=len,
        reverse=True,
    )
    for term in terms:
        result = re.sub(
            rf"(?<!\w){re.escape(term)}(?!\w)",
            lambda _: term,
            result,
            flags=re.IGNORECASE,
        )
    return result
