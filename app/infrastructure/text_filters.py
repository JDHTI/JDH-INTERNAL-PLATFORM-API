"""Text conditions for the filters of a listing, reusable by any module.

Two modes, both case-insensitive, with ``%`` and ``_`` taken literally:

- ``prefix``: the column starts with the text (:func:`prefix_condition`).
- ``words``: every word of the text is in the column, in any order, ignoring accents and ñ
  (:func:`words_condition`). With several columns, each word may be in any of them.

:func:`exact_first` orders the rows whose column equals the text before the others, for the
filters by code. Folding the accents is a SQL ``translate``: it needs no PostgreSQL extension
and uses no index.
"""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import ColumnElement, and_, case, func, or_

TextMode = Literal["prefix", "words"]

_ACCENTED = "áéíóúüñ"
_PLAIN = "aeiouun"
_FOLD = str.maketrans(_ACCENTED, _PLAIN)


def fold(text: str) -> str:
    """The text in lower case without accents nor ñ (``Ñandú`` → ``nandu``)."""

    return text.lower().translate(_FOLD)


def folded(column: Any) -> ColumnElement[str]:
    """The column in lower case without accents nor ñ, as :func:`fold` does in Python."""

    return func.translate(func.lower(column), _ACCENTED, _PLAIN)


def words(text: str | None) -> list[str]:
    """The folded words of the text; none when it is blank."""

    return fold(text).split() if text else []


def words_condition(text: str | None, *columns: Any) -> ColumnElement[bool] | None:
    """Every word of the text is contained in one of the columns, accents and case ignored.

    Args:
        text (str | None): What was typed; blank means no condition.
        *columns: The columns a word may be in.

    Returns:
        ColumnElement[bool] | None: The condition, or ``None`` when there are no words.
    """

    if not columns:
        raise ValueError("words_condition needs at least one column")
    tokens = words(text)
    if not tokens:
        return None
    return and_(
        *(
            or_(*(folded(column).contains(token, autoescape=True) for column in columns))
            for token in tokens
        )
    )


def prefix_condition(column: Any, text: str) -> ColumnElement[bool]:
    """The column starts with the text, case ignored (``ILIKE``, served by a trigram index)."""

    return column.istartswith(text, autoescape=True)


def exact_first(column: Any, text: str) -> ColumnElement[int]:
    """An ``ORDER BY`` key that puts the rows whose column equals the text (case ignored)
    first."""

    return case((func.lower(column) == text.lower(), 0), else_=1)


def text_condition(column: Any, text: str | None, mode: TextMode) -> ColumnElement[bool] | None:
    """The condition of one column filter in its mode; ``None`` when the text is blank."""

    if not text or not text.strip():
        return None
    if mode == "prefix":
        return prefix_condition(column, text.strip())
    return words_condition(text, column)


__all__ = [
    "TextMode",
    "exact_first",
    "fold",
    "folded",
    "prefix_condition",
    "text_condition",
    "words",
    "words_condition",
]
