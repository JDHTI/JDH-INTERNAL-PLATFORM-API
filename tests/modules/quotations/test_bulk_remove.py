"""Removing the chosen references in bulk (2026-12-07): any origin, and a refresh does not bring
the SIESA ones back."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.errors import ConflictError, InvalidInputError
from app.modules.quotations.domain.entities import ItemInfo
from tests.modules.quotations.conftest import LIST_MANAGER, NIT, cost, product, sale
from tests.modules.supplier_supports.conftest import person


async def test_any_reference_goes_and_a_refresh_does_not_bring_it_back(
    service, advisor, warehouse, masters
) -> None:
    warehouse.sales[NIT].append(sale("1485", "5000"))
    masters.catalog["1485"] = product("1485")
    warehouse.cost_rows["1485"] = cost("1485", inventory="3000")
    warehouse.item_rows["1485"] = ItemInfo("1485", "Producto 1485", "UNID", Decimal(19), "359")
    quotation = (await service.create(advisor, NIT, 12)).quotation
    local = await service.add_local_line(
        advisor, quotation.id, 1, description="Queso", supplier_name=None, price="12000", vat_pct=5
    )
    assert [line.sku for line in local.lines] == ["2537", "1485", "LOC-1"]

    # An active reference of the sales window and a local product, in one go; an unknown
    # SKU is ignored.
    removed = await service.remove_lines(advisor, quotation.id, 2, ["1485", "loc-1", "999"])

    assert [line.sku for line in removed.lines] == ["2537"]
    assert removed.quotation.excluded_skus == ("1485",)  # the local product just goes
    assert removed.quotation.version == 3 and removed.quotation.line_count == 1
    refreshed = await service.refresh(advisor, quotation.id, 3)
    assert [line.sku for line in refreshed.lines] == ["2537"]
    assert [line.position for line in refreshed.lines] == [1]
    # Adding it again brings it back for good.
    added, _ = await service.add_lines(advisor, quotation.id, 4, ["1485"])
    assert "1485" in [line.sku for line in added.lines]
    assert added.quotation.excluded_skus == ()


async def test_a_quotation_may_be_left_empty_but_a_list_update_may_not(service, advisor) -> None:
    quotation = (await service.create(advisor, NIT, 12)).quotation

    emptied = await service.remove_lines(advisor, quotation.id, 1, ["2537"])

    assert not emptied.lines and emptied.quotation.excluded_skus == ("2537",)

    lister = person(LIST_MANAGER)
    update = await service.create_list_update(lister, price_list_id="10U")
    skus = [line.sku for line in update.lines]
    with pytest.raises(InvalidInputError, match="retira la actualización"):
        await service.remove_lines(lister, update.quotation.id, 1, skus)
    kept = await service.remove_lines(lister, update.quotation.id, 1, skus[1:])
    assert [line.sku for line in kept.lines] == skus[:1]
    refreshed = await service.refresh(lister, update.quotation.id, kept.quotation.version)
    assert [line.sku for line in refreshed.lines] == skus[:1]


async def test_the_removal_checks_what_it_is_given(service, advisor) -> None:
    quotation = (await service.create(advisor, NIT, 12)).quotation

    with pytest.raises(InvalidInputError, match="Elige las referencias"):
        await service.remove_lines(advisor, quotation.id, 1, ["  "])
    with pytest.raises(InvalidInputError, match="Ninguna de esas"):
        await service.remove_lines(advisor, quotation.id, 1, ["999"])
    with pytest.raises(ConflictError):
        await service.remove_lines(advisor, quotation.id, 7, ["2537"])
