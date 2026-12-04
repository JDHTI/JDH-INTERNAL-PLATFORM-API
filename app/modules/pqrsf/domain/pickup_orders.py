"""The pickup order (OR) of a case: asked of the sales executive, answered by email.

When a case has no pickup order, whoever works it emails the sales executive (a corporate
mailbox) from the PQRSF mailbox. The executive raises the order in the ERP and answers in
the same thread with a line «OR: número»; the mailbox reads it and stores it in the case.
"""

from __future__ import annotations

import re

from app.core.errors import InvalidInputError
from app.modules.pqrsf.domain.sales import CORPORATE_DOMAIN

# «OR: 12347», «OR 12347», «O.R. #12347», «OR No. 12347», «Se genera OR con #12347». Upper
# case only (or «Or» at a line start), so the English «or» in a quoted text never matches.
_NUMBER = re.compile(
    r"(?:\bOR\b|\bO\.R\.?|(?m:^\s*Or\b))\s*(?:con\s+)?(?:[nN](?:[°ºoO]|úmero)\.?\s*)?[:#\-–]?\s*#?\s*"
    r"(\d{3,12})\b"
)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def find_pickup_order_number(text: str) -> str | None:
    """The pickup order number an executive wrote in an answer, if there is one.

    Args:
        text (str): The answer without the quoted thread.

    Returns:
        str | None: The first number written after «OR».
    """

    found = _NUMBER.search(text or "")
    return found.group(1) if found else None


def clean_executive_email(value: str | None) -> str:
    """Validate the executive's address: a mailbox of the company.

    Raises:
        InvalidInputError: Empty, malformed or not a corporate address.
    """

    email = (value or "").strip().lower()
    if not email:
        raise InvalidInputError(
            "El caso no tiene ejecutivo comercial con correo: indica a quién pedir la orden"
        )
    if not _EMAIL.fullmatch(email):
        raise InvalidInputError("El correo del ejecutivo no es válido")
    if not email.endswith(f"@{CORPORATE_DOMAIN}"):
        raise InvalidInputError(f"La orden de recogida se pide a un correo @{CORPORATE_DOMAIN}")
    return email
