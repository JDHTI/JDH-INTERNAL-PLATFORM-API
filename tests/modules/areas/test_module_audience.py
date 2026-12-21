"""Who in an area receives a notice that links to some modules (``module_audience``)."""

from __future__ import annotations

from app.modules.areas.application.dto import CreateAreaCommand

# The links of ``costos.alza-aprobada``: Comercial can only hold the last one (2026-12-15).
MODULES = ("acumulado-alzas", "productos-alzas", "productos-cambios-precio")
CHANGES = "productos-cambios-precio"


async def _comercial(areas, area_repo, admin, login, directory):
    """Comercial with a responsible, a director (the key), an advisor (none), a leader."""

    area_repo.default_grants = None
    responsible = await login("gerente@jdh.com.co")
    await areas.create_area(
        CreateAreaCommand(slug="comercial", name="Comercial", responsible_email=responsible.email),
        admin,
    )
    leader_role = (await areas.list_roles("comercial", admin))[0]
    director_role = await areas.create_role("comercial", "Director", admin)
    await areas.set_role_permissions("comercial", director_role.id, [(CHANGES, "read")], admin)
    advisor_role = await areas.create_role("comercial", "Asesor", admin)
    await areas.set_role_permissions("comercial", advisor_role.id, [("cotizador", "manage")], admin)
    people = {}
    for name, role in (
        ("lider", leader_role),
        ("director", director_role),
        ("asesor", advisor_role),
    ):
        people[name] = await login(f"{name}@jdh.com.co")
        await areas.add_member("comercial", people[name].email, role.id, admin)
    people["gerente"] = responsible
    return people


async def test_the_readers_of_a_module_with_the_first_one_they_can_open(
    areas, area_repo, admin, login, directory
) -> None:
    people = await _comercial(areas, area_repo, admin, login, directory)

    audience = await areas.module_audience("comercial", MODULES)

    assert audience.slug == "comercial" and audience.name == "Comercial"
    # ``productos-alzas`` is excluded from Comercial: even its leader opens «Cambios de precio»,
    # which every member reads since 2026-12-18, the advisor without the key included.
    assert dict(audience.members) == {
        people["gerente"].user_id: CHANGES,
        people["lider"].user_id: CHANGES,
        people["director"].user_id: CHANGES,
        people["asesor"].user_id: CHANGES,
    }
    # A module a role must be granted still leaves the advisor out.
    granted = await areas.module_audience("comercial", ("presupuesto-comercial",))
    assert people["asesor"].user_id not in dict(granted.members)


async def test_inactive_people_and_switched_off_modules_count_for_nobody(
    areas, area_repo, admin, login, directory
) -> None:
    people = await _comercial(areas, area_repo, admin, login, directory)
    directory.sign_in(people["director"].email, is_active=False)

    audience = await areas.module_audience("comercial", MODULES)
    assert people["director"].user_id not in dict(audience.members)

    await areas.set_area_module("comercial", CHANGES, False, None, admin)
    off = await areas.module_audience("comercial", MODULES)
    assert off.members == []


async def test_without_modules_the_whole_area_and_a_missing_area_is_none(
    areas, area_repo, admin, login, directory
) -> None:
    people = await _comercial(areas, area_repo, admin, login, directory)

    everyone = await areas.module_audience("comercial", ())

    assert set(dict(everyone.members)) == {p.user_id for p in people.values()}
    assert all(module is None for _, module in everyone.members)
    assert await areas.module_audience("no-existe", MODULES) is None
