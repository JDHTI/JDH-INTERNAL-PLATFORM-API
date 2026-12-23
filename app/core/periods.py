"""A year, or one month of it, as the first and last day the «Ventas e inventarios» views read.

The screens pick a whole year (a list of years) and, optionally, one month (a list of months)
instead of a range of days (2026-12-23). The current year or month ends today.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date

from app.core.errors import InvalidInputError

FIRST_YEAR = 2000


def year_month(year: int | None, month: int | None, today: date) -> tuple[date, date] | None:
    """The first and last day of ``year`` (or of its ``month``); ``None`` when neither is given.

    A month without a year is a month of this year. The current period ends today.

    Raises:
        InvalidInputError: A year or month out of range, or a period that has not started.
    """

    if year is None and month is None:
        return None
    chosen = today.year if year is None else year
    if not FIRST_YEAR <= chosen <= today.year:
        raise InvalidInputError(f"El año va de {FIRST_YEAR} a {today.year}")
    if month is not None and not 1 <= month <= 12:
        raise InvalidInputError("El mes va de 1 a 12")
    if month is None:
        first, last = date(chosen, 1, 1), date(chosen, 12, 31)
    else:
        first = date(chosen, month, 1)
        last = date(chosen, month, monthrange(chosen, month)[1])
    if first > today:
        raise InvalidInputError("Ese mes todavía no ha empezado")
    return first, min(last, today)
