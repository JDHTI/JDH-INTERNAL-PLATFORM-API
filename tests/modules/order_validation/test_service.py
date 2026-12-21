"""Use cases of the retained orders validator over in-memory ports."""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.errors import (
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
)
from app.modules.order_validation.domain import rules
from app.modules.order_validation.domain.entities import ProductInfo
from tests.modules.order_validation.conftest import agreement
from tests.modules.order_validation.test_order_file import HEADER, ROW, workbook
from tests.modules.supplier_supports.conftest import person

D = Decimal


def report() -> bytes:
    """Two orders: PV-1 has one line of 359, PV-2 one of 359 and one of 233."""

    def row(document: str, sku: int, margin: float, supplier: str) -> list:
        values = list(ROW)
        values[2], values[9], values[13], values[14] = document, sku, margin, supplier
        return values

    return workbook(
        HEADER,
        row("PV-1", 18294, 10.0, "359 - LOCERIA COLOMBIANA S.A."),
        row("PV-2", 28703, 10.0, "359 - LOCERIA COLOMBIANA S.A."),
        row("PV-2", 1128, 5.0, "233 - FAMILIA SANCELA"),
    )


async def test_upload_validates_every_line_and_counts_orders(service, source, manager) -> None:
    source.items.append(agreement(supplier_value=D("0.05"), target_margin_pct=D("0.14")))

    batch = await service.upload(manager, "Pedidos Retenidos.xlsx", report())

    assert batch.file_name == "Pedidos Retenidos.xlsx" and batch.uploaded_by == manager.email
    assert (batch.line_count, batch.order_count) == (3, 2)
    # Both 359 lines comply; the 233 line has no agreement, so PV-2 stays pending.
    assert (batch.ready_line_count, batch.ready_order_count) == (2, 1)
    assert batch.pending_order_count == 1


async def test_a_support_counts_by_price_not_by_the_discount_field(
    service, source, manager
) -> None:
    class Settlements:
        def __init__(self, codes) -> None:
            self.codes = frozenset(codes)

        async def full_support_suppliers(self):
            return self.codes

    source.items.append(agreement(supplier_value=D("0.05"), target_margin_pct=D("0.14")))

    service.settlements = Settlements(["359"])
    full = await service.upload(manager, "Pedidos Retenidos.xlsx", report())
    service.settlements = Settlements([])
    by_price = await service.upload(manager, "Pedidos Retenidos.xlsx", report())

    # The report carries no discount (BI, 2026-12-15): it no longer matters. Without a
    # negotiated price to compare with (no authorized minimum, no optimal margin), supplier
    # 359 counts its whole support whether it settles at full value or not.
    assert full.ready_line_count == 2
    assert by_price.ready_line_count == 2
    page = await service.orders(by_price.id, sort="file")
    order = page.items[0]
    assert order.file_margin_pct is not None
    assert order.margin_pct is not None and order.margin_pct > order.file_margin_pct


async def test_the_negotiation_threshold_comes_from_ajuste_de_criterios(
    service, source, manager
) -> None:
    """2026-12-21: two of the report's lines are at 10 % (the third at 5 %); with a 10,5 %
    target they pass at once with 1 point of negotiation, and need the whole target when it
    cannot be read."""

    class Negotiation:
        def __init__(self, value: Decimal | None) -> None:
            self.value = value

        async def negotiation_threshold(self) -> Decimal:
            if self.value is None:
                raise RuntimeError("cost settings down")
            return self.value

    for sku in ("18294", "28703", "1128"):
        source.catalog[sku] = ProductInfo(sku, {"margin_list": D("0.105")})

    service.negotiation = Negotiation(D("0.01"))
    with_threshold = await service.upload(manager, "Pedidos Retenidos.xlsx", report())
    service.negotiation = Negotiation(None)
    without = await service.upload(manager, "Pedidos Retenidos.xlsx", report())

    assert with_threshold.ready_line_count == 2 and with_threshold.ready_order_count == 1
    assert without.ready_line_count == 0


async def test_orders_group_lines_and_filter(service, source, manager) -> None:
    source.items.append(agreement(supplier_value=D("0.05"), target_margin_pct=D("0.14")))
    batch = await service.upload(manager, "p.xlsx", report())

    page = await service.orders(batch.id, sort="file")
    assert [order.document for order in page.items] == ["PV-1", "PV-2"]
    assert [order.status for order in page.items] == ["listo_para_liberar", "pendiente_validacion"]
    assert page.counts == {"listo_para_liberar": 1, "pendiente_validacion": 1, "liberado": 0}
    pv2 = page.items[1]
    assert len(pv2.lines) == 2 and pv2.ready_line_count == 1
    assert pv2.total_amount == D("118628") * 24 * 2

    pending = await service.orders(batch.id, status="pendiente_validacion")
    assert [order.document for order in pending.items] == ["PV-2"]
    assert pending.counts == page.counts
    assert (await service.orders(batch.id, reason="sin_acuerdo")).total == 1
    assert (await service.orders(batch.id, q="familia")).total == 1
    assert (await service.orders(batch.id, q="pv-1")).items[0].document == "PV-1"


async def test_orders_filter_by_operation_center(service, source, manager) -> None:
    def row(center: str, document: str) -> list:
        values = list(ROW)
        values[0], values[2] = center, document
        return values

    content = workbook(HEADER, row("004", "PV-1"), row("004", "PV-2"), row("012", "PV-3"))
    batch = await service.upload(manager, "p.xlsx", content)

    page = await service.orders(batch.id, sort="file")
    # Every center of the file, by code, with its orders.
    assert page.operation_centers == (("004", 2), ("012", 1))

    only = await service.orders(batch.id, operation_center="012", sort="file")
    assert [order.document for order in only.items] == ["PV-3"] and only.total == 1
    assert sum(only.counts.values()) == 1
    # The list of centers does not shrink with the filter or the search.
    assert only.operation_centers == page.operation_centers
    assert (await service.orders(batch.id, q="pv-1")).operation_centers == page.operation_centers
    assert (await service.orders(batch.id, operation_center="999")).total == 0


async def test_orders_filter_by_salesperson(service, manager) -> None:
    def row(seller: str, document: str) -> list:
        values = list(ROW)
        values[6], values[2] = seller, document
        return values

    content = workbook(
        HEADER,
        row("FLOREZ MERCADO SUSAN PAOLA", "PV-1"),
        row("ARDILA  HERNANDEZ YENITH", "PV-2"),
        row("FLOREZ MERCADO SUSAN PAOLA", "PV-3"),
    )
    batch = await service.upload(manager, "p.xlsx", content)

    page = await service.orders(batch.id, sort="file")
    # Every salesperson of the file, by name, spaces collapsed, with their orders.
    assert page.salespeople == (
        ("ARDILA HERNANDEZ YENITH", 1),
        ("FLOREZ MERCADO SUSAN PAOLA", 2),
    )

    only = await service.orders(batch.id, salesperson="florez mercado susan paola", sort="file")
    assert [order.document for order in only.items] == ["PV-1", "PV-3"]
    assert sum(only.counts.values()) == 2
    # The list does not shrink with the filter.
    assert only.salespeople == page.salespeople
    by_name = await service.orders(batch.id, salesperson="ARDILA HERNANDEZ YENITH")
    assert [order.document for order in by_name.items] == ["PV-2"]
    assert (await service.orders(batch.id, salesperson="NADIE")).total == 0


class _Teams:
    """The reps master: each salesperson's team, by name."""

    def __init__(self, teams: dict[str, str] | None = None, *, down: bool = False) -> None:
        self.master = {rules.seller_key(name): team for name, team in (teams or {}).items()}
        self.down = down

    async def teams(self, names):
        if self.down:
            raise DependencyUnavailableError("sin datawarehouse")
        return {
            key: self.master[key]
            for name in names
            if (key := rules.seller_key(name)) in self.master
        }


def _sellers_report() -> bytes:
    def row(seller: str, document: str) -> list:
        values = list(ROW)
        values[6], values[2] = seller, document
        return values

    return workbook(
        HEADER,
        row("FLOREZ MERCADO SUSAN PAOLA", "PV-1"),
        row("ARDILA  HERNANDEZ YENITH", "PV-2"),
        row("ROJAS GUTIERREZ CAROL", "PV-3"),
        row("NADIE DEL MAESTRO", "PV-4"),
    )


async def test_orders_filter_by_sales_team(service, manager) -> None:
    # BI, 2026-12-16: a team filter shows what is held for every salesperson of the team.
    service.seller_teams = _Teams(
        {
            "FLOREZ MERCADO SUSAN PAOLA": "COSTA CARTAGENA",
            "ROJAS GUTIERREZ CAROL": "MAYORISTAS CARTAGENA",
            "ARDILA HERNÁNDEZ YENITH": "POBLACIONES ANTIOQUIA",
        }
    )
    batch = await service.upload(manager, "p.xlsx", _sellers_report())

    page = await service.orders(batch.id, sort="file")
    # Every team of the file with its orders; the name is matched without accents or spaces.
    assert page.teams == (
        ("COSTA CARTAGENA", 1),
        ("MAYORISTAS CARTAGENA", 1),
        ("POBLACIONES ANTIOQUIA", 1),
    )
    assert page.order_teams == {
        "PV-1": "COSTA CARTAGENA",
        "PV-2": "POBLACIONES ANTIOQUIA",
        "PV-3": "MAYORISTAS CARTAGENA",
    }

    cartagena = await service.orders(
        batch.id, teams=["costa cartagena", "MAYORISTAS  CARTAGENA"], sort="file"
    )
    assert [order.document for order in cartagena.items] == ["PV-1", "PV-3"]
    assert sum(cartagena.counts.values()) == 2
    # The list of teams does not shrink with the filter.
    assert cartagena.teams == page.teams
    held = await service.orders(batch.id, teams=["COSTA CARTAGENA"], status="pendiente_validacion")
    assert [order.document for order in held.items] == ["PV-1"]
    assert (await service.orders(batch.id, teams=["OTRO"])).total == 0


async def test_without_the_reps_master_the_page_has_no_teams(service, manager) -> None:
    service.seller_teams = _Teams(down=True)
    batch = await service.upload(manager, "p.xlsx", _sellers_report())

    page = await service.orders(batch.id)

    assert page.teams == () and page.total == 4
    with pytest.raises(DependencyUnavailableError):
        await service.orders(batch.id, teams=["COSTA CARTAGENA"])


async def test_revalidate_uses_the_supports_as_they_are_now(service, source, manager) -> None:
    batch = await service.upload(manager, "p.xlsx", report())
    assert batch.ready_order_count == 0

    source.items.append(agreement(supplier_value=D("0.05"), target_margin_pct=D("0.14")))
    source.catalog["1128"] = ProductInfo("1128", {"margin_list": D("0.05")})
    again = await service.revalidate(manager, batch.id)

    assert (again.ready_line_count, again.ready_order_count) == (3, 2)
    reasons = [
        line.result.reason
        for order in (await service.orders(batch.id, sort="file")).items
        for line in order.lines
    ]
    assert reasons == ["cumple_con_apoyo", "cumple_con_apoyo", "cumple_margen_lista"]


async def test_only_managers_upload_and_revalidate(service, manager) -> None:
    outsider = person("otro@jdh.com.co")
    batch = await service.upload(manager, "p.xlsx", report())

    with pytest.raises(ForbiddenError):
        await service.upload(outsider, "p.xlsx", report())
    with pytest.raises(ForbiddenError):
        await service.revalidate(outsider, batch.id)
    assert await service.can_manage(outsider) is False
    assert await service.can_manage(manager) is True
    # Reading is open to everyone signed in.
    assert (await service.list_batches()).total == 1


async def test_upload_limits(service, manager) -> None:
    with pytest.raises(InvalidInputError, match="vacío"):
        await service.upload(manager, "p.xlsx", b"")
    with pytest.raises(InvalidInputError, match="máximo de 1 MB"):
        await service.upload(manager, "p.xlsx", b"x" * (1024 * 1024 + 1))
    with pytest.raises(InvalidInputError, match="no tiene líneas"):
        await service.upload(manager, "p.xlsx", workbook(HEADER))
    service.max_lines = 2
    with pytest.raises(InvalidInputError, match="máximo de 2 líneas"):
        await service.upload(manager, "p.xlsx", report())


async def test_unknown_batch_and_bad_filters(service, manager) -> None:

    with pytest.raises(NotFoundError):
        await service.get_batch(uuid4())
    with pytest.raises(NotFoundError):
        await service.revalidate(manager, uuid4())
    batch = await service.upload(manager, "p.xlsx", report())
    with pytest.raises(InvalidInputError):
        await service.orders(batch.id, status="aprobado")
    with pytest.raises(InvalidInputError):
        await service.orders(batch.id, size=500)


def test_catalogs_label_every_status_and_reason(service) -> None:
    catalogs = service.catalogs()

    assert [item["value"] for item in catalogs["statuses"]] == [
        "listo_para_liberar",
        "pendiente_validacion",
        "liberado",
    ]
    assert catalogs["statuses"][2]["label"] == "Liberado"
    ready = [
        item["value"] for item in catalogs["reasons"] if item["status"] == "listo_para_liberar"
    ]
    assert ready == [
        "cumple_con_apoyo",
        "cumple_margen_lista",
        "precio_libre",
        "margen_100_con_existencias",
    ]


async def test_marking_an_order_releases_it_and_keeps_its_lines(service, source, manager) -> None:
    source.items.append(agreement(supplier_value=D("0.05"), target_margin_pct=D("0.14")))
    batch = await service.upload(manager, "p.xlsx", report())

    marked = await service.approve(manager, batch.id, ["PV-2"], "  Autorizado por gerencia  ")

    assert (marked.ready_order_count, marked.pending_order_count) == (1, 0)
    assert marked.released_order_count == 1
    # Lines keep what the validation said.
    assert (marked.ready_line_count, marked.pending_line_count) == (2, 1)
    page = await service.orders(batch.id, sort="file")
    pv2 = page.items[1]
    assert pv2.status == "liberado" and pv2.release_basis == "manual"
    assert pv2.manual_approval.approved_by == manager.email
    assert pv2.manual_approval.note == "Autorizado por gerencia"
    assert [line.result.reason for line in pv2.lines] == ["cumple_con_apoyo", "sin_acuerdo"]
    assert page.counts == {"listo_para_liberar": 1, "pendiente_validacion": 0, "liberado": 1}
    assert (await service.orders(batch.id, reason="sin_acuerdo")).total == 1
    assert (await service.orders(batch.id, status="liberado")).total == 1


async def test_marking_is_all_or_nothing_and_takes_ready_orders_too(
    service, source, manager
) -> None:
    source.items.append(agreement(supplier_value=D("0.05"), target_margin_pct=D("0.14")))
    batch = await service.upload(manager, "p.xlsx", report())

    with pytest.raises(NotFoundError, match="PV-9"):
        await service.approve(manager, batch.id, ["PV-2", "PV-9"])
    assert (await service.get_batch(batch.id)).released_order_count == 0

    # PV-1 is ready and PV-2 pending: both can be released at once.
    both = await service.approve(manager, batch.id, ["PV-1", "PV-2"])
    assert (both.ready_order_count, both.pending_order_count, both.released_order_count) == (
        0,
        0,
        2,
    )
    with pytest.raises(ConflictError, match="PV-1"):
        await service.approve(manager, batch.id, ["PV-1"])
    with pytest.raises(InvalidInputError):
        await service.approve(manager, batch.id, [" "])
    with pytest.raises(InvalidInputError, match="500"):
        await service.approve(manager, batch.id, ["PV-1"], "x" * 501)


async def test_removing_the_approval_and_revalidating(service, source, manager) -> None:
    batch = await service.upload(manager, "p.xlsx", report())
    await service.approve(manager, batch.id, ["PV-1", "PV-2"], None)

    # Re-validating recomputes the lines and keeps the people's decisions.
    again = await service.revalidate(manager, batch.id)
    assert again.released_order_count == 2 and again.ready_line_count == 0

    await service.remove_approval(manager, batch.id, "PV-2")
    after = await service.get_batch(batch.id)
    assert (after.released_order_count, after.pending_order_count) == (1, 1)
    assert (await service.orders(batch.id, sort="file")).items[1].manual_approval is None
    with pytest.raises(NotFoundError):
        await service.remove_approval(manager, batch.id, "PV-2")


async def test_delete_and_permissions_of_the_new_actions(service, manager) -> None:
    outsider = person("otro@jdh.com.co")
    batch = await service.upload(manager, "p.xlsx", report())

    for action in (
        service.approve(outsider, batch.id, ["PV-1"]),
        service.remove_approval(outsider, batch.id, "PV-1"),
        service.delete(outsider, batch.id),
    ):
        with pytest.raises(ForbiddenError):
            await action

    await service.delete(manager, batch.id)
    with pytest.raises(NotFoundError):
        await service.get_batch(batch.id)
    with pytest.raises(NotFoundError):
        await service.delete(manager, batch.id)


async def test_the_threshold_releases_orders_by_their_margin_and_is_kept(
    service, source, manager
) -> None:
    # PV-1 is one 10 % line against a 10,5 % margin; PV-2 has nothing to compare with.
    source.catalog["18294"] = ProductInfo("18294", {"margin_list": D("0.105")})

    plain = await service.upload(manager, "p.xlsx", report())
    with_threshold = await service.upload(manager, "p.xlsx", report(), D("0.5"))

    assert plain.margin_threshold == D("0") and with_threshold.margin_threshold == D("0.005")
    assert (plain.ready_order_count, with_threshold.ready_order_count) == (0, 1)
    # The lines are the same: the threshold does not act on them.
    assert plain.ready_line_count == with_threshold.ready_line_count == 0
    page = await service.orders(with_threshold.id, sort="file")
    pv1, pv2 = page.items
    assert pv1.status == "listo_para_liberar" and pv1.release_basis == "margen"
    assert pv1.lines[0].result.reason == "sin_acuerdo"
    assert pv1.margin_pct == D("0.100000") and pv1.margin_with_threshold_pct == D("0.105000")
    assert pv2.status == "pendiente_validacion" and pv2.release_basis is None
    assert page.counts == {"listo_para_liberar": 1, "pendiente_validacion": 1, "liberado": 0}

    # Revalidating keeps the stored threshold; a new value replaces it.
    assert (await service.revalidate(manager, with_threshold.id)).ready_order_count == 1
    cleared = await service.revalidate(manager, with_threshold.id, D("0"))
    assert cleared.ready_order_count == 0 and cleared.margin_threshold == D("0")
    with pytest.raises(InvalidInputError, match="umbral"):
        await service.revalidate(manager, plain.id, D("25"))
    with pytest.raises(InvalidInputError, match="umbral"):
        await service.upload(manager, "p.xlsx", report(), D("-1"))


async def test_the_threshold_on_each_item_is_kept_and_marks_the_lines(
    service, source, manager
) -> None:
    # PV-1 is one 10 % line against a 10,5 % margin: the item threshold covers the line.
    source.catalog["18294"] = ProductInfo("18294", {"margin_list": D("0.105")})

    batch = await service.upload(manager, "p.xlsx", report(), D("0.5"), "item")

    assert batch.threshold_scope == "item" and batch.ready_order_count == 1
    page = await service.orders(batch.id, sort="file")
    pv1 = page.items[0]
    assert pv1.release_basis == "umbral_item" and pv1.released_by_threshold
    assert pv1.threshold_lines == frozenset({pv1.lines[0].id})
    assert pv1.margin_with_threshold_pct is None
    assert page.threshold_released_count == 1
    # Tried on the order instead, without saving it: the same order, by its margin.
    tried = await service.orders(batch.id, sort="file", threshold_scope="pedido")
    assert tried.items[0].release_basis == "margen" and not tried.items[0].threshold_lines
    # Saving only the points keeps the scope; revalidating too.
    assert (await service.set_threshold(manager, batch.id, D("0.4"))).threshold_scope == "item"
    assert (await service.revalidate(manager, batch.id)).threshold_scope == "item"
    back = await service.set_threshold(manager, batch.id, D("0.5"), "pedido")
    assert back.threshold_scope == "pedido" and back.ready_order_count == 1
    with pytest.raises(InvalidInputError, match="alcance"):
        await service.set_threshold(manager, batch.id, D("0.5"), "linea")


async def test_the_threshold_can_be_tried_and_then_saved(service, source, manager) -> None:
    source.catalog["18294"] = ProductInfo("18294", {"margin_list": D("0.105")})
    batch = await service.upload(manager, "p.xlsx", report())

    tried = await service.orders(batch.id, margin_threshold_points=D("0.5"))
    saved = await service.get_batch(batch.id)

    assert tried.counts == {"listo_para_liberar": 1, "pendiente_validacion": 1, "liberado": 0}
    assert saved.margin_threshold == D("0") and saved.ready_order_count == 0
    after = await service.set_threshold(manager, batch.id, D("0.5"))
    assert after.margin_threshold == D("0.005") and after.ready_order_count == 1
    assert (await service.orders(batch.id)).counts == tried.counts
    # A release mark and the threshold do not cancel each other.
    marked = await service.approve(manager, batch.id, ["PV-2"])
    assert (marked.ready_order_count, marked.released_order_count) == (1, 1)
    cleared = await service.set_threshold(manager, batch.id, D("0"))
    assert (cleared.ready_order_count, cleared.released_order_count) == (0, 1)
    with pytest.raises(ForbiddenError):
        await service.set_threshold(person("otro@jdh.com.co"), batch.id, D("1"))
    with pytest.raises(InvalidInputError, match="umbral"):
        await service.set_threshold(manager, batch.id, D("21"))
    with pytest.raises(NotFoundError):
        await service.set_threshold(manager, uuid4(), D("1"))


async def test_orders_come_with_their_margin_and_the_liquor_tax_flag(
    service, source, manager
) -> None:
    source.catalog["1128"] = ProductInfo("1128", {"margin_list": D("0.18")}, D("6911"))
    batch = await service.upload(manager, "p.xlsx", report())

    page = await service.orders(batch.id, sort="file")
    pv1, pv2 = page.items

    # PV-1 has one 10 % line; PV-2 weights 10 % and 5 % by amount (the same amount: 7,5 %).
    assert pv1.margin_pct == D("0.100000") and not pv1.has_liquor_tax
    assert pv2.margin_pct == D("0.075000") and pv2.has_liquor_tax
    assert pv2.required_margin_pct == D("0.180000")
    assert pv2.without_support_line_count == 2 and pv2.margin_with_threshold_pct is None
    assert [line.result.liquor_tax for line in pv2.lines] == [False, True]


async def test_orders_and_their_lines_come_by_attention_by_default(
    service, source, manager
) -> None:
    source.items.append(agreement(supplier_value=D("0.05"), target_margin_pct=D("0.14")))
    batch = await service.upload(manager, "p.xlsx", report())

    attention = await service.orders(batch.id)
    in_file = await service.orders(batch.id, sort="file")

    # PV-2 has a line with no support, so it goes first, and that line leads inside it.
    assert [order.document for order in attention.items] == ["PV-2", "PV-1"]
    assert [item.line.sku for item in attention.items[0].lines] == ["1128", "28703"]
    assert [order.document for order in in_file.items] == ["PV-1", "PV-2"]
    assert [item.line.sku for item in in_file.items[0 + 1].lines] == ["28703", "1128"]
    with pytest.raises(InvalidInputError, match="sort"):
        await service.orders(batch.id, sort="margen")


async def test_lower_margins_come_first_among_orders_with_support(service, source, manager) -> None:
    def row(document: str, margin: float) -> list:
        values = list(ROW)
        values[2], values[9], values[13] = document, 18294, margin
        values[14] = "359 - LOCERIA COLOMBIANA S.A."
        return values

    source.items.append(agreement(supplier_value=D("0.5"), target_margin_pct=D("0.1")))
    content = workbook(HEADER, row("A", 30.0), row("B", 12.0), row("C", 20.0))
    batch = await service.upload(manager, "p.xlsx", content)

    page = await service.orders(batch.id)

    assert [order.document for order in page.items] == ["B", "C", "A"]


async def test_a_wine_without_its_tax_is_held_back_and_only_a_person_releases_it(
    service, source, manager
) -> None:
    source.catalog["12013"] = ProductInfo("12013", {"margin_list": D("0.57")}, D("6911"))
    header = [*HEADER[:16], "Vlr. imp. IMPTOLIC", HEADER[16]]

    def wine(document: str, tax: int) -> list:
        values = [*ROW[:16], tax, ROW[16]]
        values[2], values[9], values[13] = document, 12013, 62.8
        values[14] = "1002 - MCCAIN"
        return values

    batch = await service.upload(
        manager, "p.xlsx", workbook(header, wine("WITH-TAX", 6911), wine("NO-TAX", 0)), D("20")
    )

    page = await service.orders(batch.id, sort="file")
    with_tax, without_tax = page.items
    # Both meet the margin; the one without the tax stays pending, whatever the threshold.
    assert with_tax.status == "listo_para_liberar" and with_tax.release_basis == "lineas"
    assert without_tax.status == "pendiente_validacion" and without_tax.release_basis is None
    assert without_tax.lines[0].result.reason == "falta_impuesto_licor"
    assert without_tax.has_liquor_tax and not with_tax.has_liquor_tax
    assert (batch.ready_order_count, batch.pending_order_count) == (1, 1)
    # A person can release it.
    approved = await service.approve(manager, batch.id, ["NO-TAX"])
    assert (approved.ready_order_count, approved.released_order_count) == (1, 1)


async def test_orders_released_by_margin_say_whether_the_threshold_was_needed(
    service, source, manager
) -> None:
    # PV-1: a 10 % line against 10,5 % (needs the threshold); PV-2 has nothing to compare.
    source.catalog["18294"] = ProductInfo("18294", {"margin_list": D("0.105")})
    batch = await service.upload(manager, "p.xlsx", report(), D("0.5"))

    page = await service.orders(batch.id, sort="file")
    by_threshold, other = page.items

    assert by_threshold.release_basis == "margen" and by_threshold.released_by_threshold
    assert other.release_basis is None and not other.released_by_threshold
    # Raise the target below the margin: released by margin alone, no threshold needed.
    source.catalog["18294"] = ProductInfo("18294", {"margin_list": D("0.09")})
    again = await service.revalidate(manager, batch.id)
    page = await service.orders(again.id, sort="file")
    # The line now meets the margin, so the order is released by its lines.
    assert page.items[0].release_basis == "lineas" and not page.items[0].released_by_threshold


async def test_the_page_tells_whether_the_threshold_releases_any_order(
    service, source, manager
) -> None:
    source.catalog["18294"] = ProductInfo("18294", {"margin_list": D("0.105")})
    batch = await service.upload(manager, "p.xlsx", report())

    none = await service.orders(batch.id)
    tried = await service.orders(batch.id, margin_threshold_points=D("0.5"))
    searched = await service.orders(batch.id, margin_threshold_points=D("0.5"), q="no-such-order")

    assert none.threshold_released_count == 0
    assert tried.threshold_released_count == 1
    # A search does not change whether the threshold releases something in the file.
    assert searched.total == 0 and searched.threshold_released_count == 1
    await service.set_threshold(manager, batch.id, D("0.5"))
    assert (await service.orders(batch.id)).threshold_released_count == 1
    # The orders it releases are the same that carry the per-order mark.
    page = await service.orders(batch.id, sort="file")
    assert [order.document for order in page.items if order.released_by_threshold] == ["PV-1"]


def full_margin_report() -> bytes:
    """PV-1 is fine; PV-3 has a product at 100 % margin next to a good one."""

    def row(document: str, sku: int, margin: float) -> list:
        values = list(ROW)
        values[2], values[9], values[13] = document, sku, margin
        return values

    return workbook(
        HEADER, row("PV-1", 18294, 10.0), row("PV-3", 18294, 10.0), row("PV-3", 28703, 100.0)
    )


async def test_an_order_with_a_full_margin_product_is_released_only_by_hand(
    service, source, manager
) -> None:
    source.items.append(agreement(supplier_value=D("0.05"), target_margin_pct=D("0.14")))
    batch = await service.upload(manager, "Pedidos.xlsx", full_margin_report())

    pv3 = next(
        order for order in (await service.orders(batch.id)).items if order.document == "PV-3"
    )
    assert pv3.status == "pendiente_validacion" and pv3.release_basis is None
    assert [alert.code for alert in pv3.alerts] == ["margen_100"]
    full = next(item for item in pv3.lines if item.line.margin_pct == D("1"))
    assert full.result.reason == "margen_100" and pv3.line_alerts[full.id] == ("margen_100",)

    assert full.result.detail.startswith("Margen 100,00 %, revisar")
    assert (await service.get_batch(batch.id)).ready_order_count == 1

    approved = await service.approve(manager, batch.id, ["PV-3"])

    assert (approved.ready_order_count, approved.released_order_count) == (1, 1)
    pv3 = next(
        order for order in (await service.orders(batch.id)).items if order.document == "PV-3"
    )
    assert pv3.status == "liberado" and pv3.release_basis == "manual"
    # The line keeps its reason and the alert stays in the breakdown.
    assert [alert.code for alert in pv3.alerts] == ["margen_100"]


def test_the_rule_catalog_carries_the_policy_in_force(service) -> None:
    sections = service.rule_catalog()

    codes = [rule.code for section in sections for rule in section.rules]
    assert {
        "margen_100",
        "falta_impuesto_licor",
        "margen_pedido",
        "tolerancia",
        "bajo_objetivo",
    } <= set(codes)
    tolerance = next(
        rule for section in sections for rule in section.rules if rule.code == "tolerancia"
    )
    assert tolerance.parameters == {
        "margen_minimo_pedido": "18 %",
        "lineas_maximas": "2",
        "puntos_maximos": "4",
    }
    assert "18 %" in tolerance.description and "4 puntos" in tolerance.description
