"""The text conditions of the listing filters compile for PostgreSQL and say what they should
(no database: the SQL is compiled with its values)."""

from __future__ import annotations

import pytest
from sqlalchemy import Column, MetaData, Table, Text, select
from sqlalchemy.dialects import postgresql

from app.infrastructure.text_filters import (
    exact_first,
    fold,
    prefix_condition,
    text_condition,
    words,
    words_condition,
)

_TABLE = Table(
    "things", MetaData(), Column("code", Text), Column("name", Text), Column("alt", Text)
)
CODE, NAME, ALT = _TABLE.c.code, _TABLE.c.name, _TABLE.c.alt


def _sql(element) -> str:
    compiled = element.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    # Literal binds double the percent sign for the driver's paramstyle.
    return str(compiled).replace("%%", "%")


def test_fold_lowers_and_drops_accents_and_enye() -> None:
    assert fold("ÁNGEL Ñandú Pingüino") == "angel nandu pinguino"
    assert words("  Miguel   ÁNGEL ") == ["miguel", "angel"]
    assert words("   ") == [] and words(None) == []


def test_prefix_is_case_insensitive_and_takes_wildcards_literally() -> None:
    sql = _sql(prefix_condition(CODE, "a1_%"))

    assert sql == "things.code ILIKE 'a1/_/%' || '%' ESCAPE '/'"


def test_words_need_every_word_in_any_order_and_ignore_accents() -> None:
    sql = _sql(words_condition("Ángel  salamanca", NAME))

    folded = "translate(lower(things.name), 'áéíóúüñ', 'aeiouun')"
    assert sql == (
        f"({folded} LIKE '%' || 'angel' || '%' ESCAPE '/') "
        f"AND ({folded} LIKE '%' || 'salamanca' || '%' ESCAPE '/')"
    )


def test_with_several_columns_each_word_may_be_in_any_of_them() -> None:
    sql = _sql(words_condition("texas 50_", NAME, ALT))

    assert sql.count(" OR ") == 2 and sql.count(" AND ") == 1
    assert "'50/_'" in sql
    assert "translate(lower(things.alt)" in sql


def test_blank_text_gives_no_condition() -> None:
    assert words_condition("  ", NAME) is None
    assert text_condition(CODE, None, "prefix") is None
    assert text_condition(CODE, "   ", "words") is None
    with pytest.raises(ValueError):
        words_condition("x")


def test_text_condition_picks_the_mode() -> None:
    assert _sql(text_condition(CODE, " 117 ", "prefix")) == _sql(prefix_condition(CODE, "117"))
    assert _sql(text_condition(NAME, "aceite", "words")) == _sql(words_condition("aceite", NAME))


def test_exact_first_orders_the_equal_rows_before_the_others() -> None:
    query = select(CODE).order_by(exact_first(CODE, "AB1"), CODE)

    assert "ORDER BY CASE WHEN (lower(things.code) = 'ab1') THEN 0 ELSE 1 END, things.code" in (
        _sql(query)
    )
