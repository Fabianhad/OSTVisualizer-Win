import re
from functools import lru_cache
from re import Pattern

from ...domain.services.file_error_reasons import file_error_reason
from ...shared import texts as _shared_texts

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_WORD = re.compile(r"[A-Za-z]{2,}")
_MIN_TEMPLATE_WORDS = 2


@lru_cache(maxsize=1)
def _shared_sentences() -> tuple[frozenset[str], tuple[Pattern[str], ...]]:
    exact = set()
    templates = []
    for name, value in vars(_shared_texts).items():
        if not name.isupper() or "_LOG_" in name or not isinstance(value, str):
            continue
        parts = _PLACEHOLDER.split(value)
        if len(parts) == 1:
            exact.add(value)
            continue
        if len(_WORD.findall("".join(parts))) < _MIN_TEMPLATE_WORDS:
            continue
        templates.append(
            re.compile("(?s)" + "(.*?)".join(re.escape(part) for part in parts))
        )
    return frozenset(exact), tuple(templates)


def shared_user_text(error: BaseException) -> str | None:
    return shared_user_sentence(str(error))


def shared_user_sentence(text: str) -> str | None:
    text = text.strip()
    if not text:
        return None
    exact, templates = _shared_sentences()
    if text in exact:
        return text
    if any(template.fullmatch(text) for template in templates):
        return text
    return None


def user_error_message(error: BaseException, fallback: str) -> str:
    return file_error_reason(error) or shared_user_text(error) or fallback
