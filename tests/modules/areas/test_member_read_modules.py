"""A module every member of its area reads (2026-12-18): «Cambios de precio» for all of
Comercial, advisors included."""

from __future__ import annotations

from uuid import uuid4

from app.modules.areas.domain.catalog import AreaModule, get_module
from app.modules.areas.domain.entities import AccessProfile, AreaGrants

KEY = "productos-cambios-precio"


def member(area: str, role: bool = True, **values) -> AccessProfile:
    grants = AreaGrants(uuid4(), area, role_id=uuid4() if role else None, **values)
    return AccessProfile(role="user", areas={area: grants})


def test_every_member_of_comercial_reads_the_price_changes() -> None:
    advisor = member("comercial")

    assert get_module(KEY).member_read
    assert advisor.allows("comercial", KEY) and advisor.allows(None, KEY)
    assert advisor.modules("comercial")[KEY] == "read"
    # Reading is not managing, and another module still needs its grant.
    assert not advisor.allows("comercial", KEY, "manage")
    assert not advisor.allows("comercial", "productos-margenes")


def test_only_where_it_is_on_and_only_with_a_role() -> None:
    # BI does not have the module; a responsible without a role keeps manage as before.
    assert not member("bi").allows("bi", KEY)
    assert not member("comercial", role=False).areas["comercial"].action_for(KEY)
    switched_off = AccessProfile(
        role="user",
        areas=member("comercial").areas,
        overrides={"comercial": {KEY: AreaModule(is_enabled=False)}},
    )
    assert not switched_off.allows("comercial", KEY)
