"""Use cases of «Cambios de precio»: the increase history for Comercial, without costs
(2026-12-15).

Read only, behind ``productos-cambios-precio`` (the router's gate). The rows are the history's
(:class:`SqlAlchemyPriceIncreaseRepository`), with its filters, its order and its counts; what
each row shows is :mod:`..domain.price_changes`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Protocol

from app.core.errors import DependencyUnavailableError, InvalidInputError
from app.modules.commercial_masters.domain.price_changes import (
    ChannelMargins,
    Increments,
    PriceChangeOptions,
    PriceChangePage,
    price_change,
)
from app.modules.commercial_masters.domain.price_increases import (
    STATUSES,
    PriceIncreaseFilters,
    PriceIncreasePage,
    Scope,
    month_range,
)
from app.modules.commercial_masters.domain.sites import SiteCenter, site_choice

MAX_PAGE_SIZE = 100


class PriceChangeRows(Protocol):
    """The stored rows of the history (:class:`SqlAlchemyPriceIncreaseRepository`)."""

    async def page(
        self, filters: PriceIncreaseFilters, page: int, size: int
    ) -> PriceIncreasePage: ...

    async def channel_margins(self, skus: Sequence[str]) -> dict[str, ChannelMargins]: ...

    async def change_options(self, filters: PriceIncreaseFilters) -> PriceChangeOptions: ...


class ChannelIncrements(Protocol):
    """The quoter's increments on the cost (``CostSettingsService``)."""

    async def general_increment(self) -> Decimal: ...

    async def wholesale_increment(self) -> Decimal: ...


class SiteSource(Protocol):
    """The operation centers with their warehouse groups, and the references active in the
    inventory of some of them (:class:`WarehousePlacementSource`)."""

    async def sites(self) -> list[SiteCenter]: ...

    async def site_skus(
        self, centers: Sequence[str], warehouses: Sequence[str]
    ) -> frozenset[str]: ...


class PriceChangeService:
    """The price changes of the products, as Comercial sees them."""

    def __init__(
        self,
        repository: PriceChangeRows,
        increments: ChannelIncrements,
        sites: SiteSource | None = None,
    ) -> None:
        """Create the service.

        Args:
            repository (PriceChangeRows): The history's rows.
            increments (ChannelIncrements): The quoter's increments of the General and the
                Wholesale lists, for the optimal prices.
            sites (SiteSource | None): The regional and warehouse filter (2026-12-21).
        """

        self.repository = repository
        self.increments = increments
        self.sites = sites

    async def site_options(self) -> list[SiteCenter]:
        """The active operation centers, by code, with their regional and their warehouse
        groups: what the regional and warehouse filter offers.

        Raises:
            DependencyUnavailableError: No source, or the warehouse did not answer.
        """

        if self.sites is None:
            raise DependencyUnavailableError("El filtro por regional y bodegas no está disponible")
        return sorted(await self.sites.sites(), key=lambda center: center.code)

    async def site_scope(self, centers: Sequence[str], groups: Sequence[str]) -> Scope | None:
        """The rows a choice of the regional and warehouse filter keeps (2026-12-21), as the
        history's C.O. filter does (:class:`Scope`): the references active in those
        warehouses, with their national rows and those of the centers' regionals. A center
        with no group ticked counts every active warehouse it has. ``None`` without a center.

        Args:
            centers (Sequence[str]): Operation center codes.
            groups (Sequence[str]): Groups ticked inside them, ``"001:BP"`` (``BP``, ``BSP``,
                ``PROMO``).

        Raises:
            InvalidInputError: An unknown center or group, a group without its center or one
                the center does not have, or too many centers.
            DependencyUnavailableError: No source, or the warehouse did not answer.
        """

        if not any(code and code.strip() for code in centers) and not any(
            value and value.strip() for value in groups
        ):
            return None
        options = await self.site_options()
        try:
            choice = site_choice(options, centers, groups)
        except ValueError as exc:
            raise InvalidInputError(str(exc)) from exc
        if choice is None:
            return None
        assert self.sites is not None  # site_options raised otherwise
        skus = await self.sites.site_skus(choice.whole_centers, choice.warehouses)
        return Scope(skus=frozenset(skus), centers=frozenset(choice.centers))

    @staticmethod
    def filters(
        *,
        q: str | None = None,
        supplier: str | None = None,
        category: str | None = None,
        month: str | None = None,
        status: str | None = None,
        pending: bool = False,
    ) -> PriceIncreaseFilters:
        """The history's filters for a search of «Cambios de precio».

        Args:
            q (str | None): Reference prefix or description.
            supplier (str | None): A commercial supplier code.
            category (str | None): The product's category.
            month (str | None): A month of the increase date, ``YYYY-MM``.
            status (str | None): ``subio``, ``bajo``, ``estable``; blank is every one.
            pending (bool): Only the rows SIESA does not have yet.

        Returns:
            PriceIncreaseFilters: The filters, blanks dropped.

        Raises:
            InvalidInputError: An unknown status or a month that is not ``YYYY-MM``.
        """

        status = (status or "").strip() or None
        if status is not None and status not in STATUSES:
            raise InvalidInputError("Estado desconocido: subio, bajo o estable")
        month = (month or "").strip() or None
        if month is not None:
            try:
                month_range(month)
            except ValueError as exc:
                raise InvalidInputError("El mes debe tener la forma AAAA-MM") from exc
        return PriceIncreaseFilters(
            q=(q or "").strip() or None,
            supplier=(supplier or "").strip() or None,
            category=(category or "").strip() or None,
            month=month,
            status=status,
            pending=True if pending else None,
        )

    async def page(
        self,
        filters: PriceIncreaseFilters,
        page: int,
        size: int,
        scope: Scope | None = None,
    ) -> PriceChangePage:
        """A page of the price changes, the latest increase first, with the counts of the
        whole filter.

        Args:
            filters (PriceIncreaseFilters): From :meth:`filters`.
            page (int): Page, from 1.
            size (int): Rows per page, up to :data:`MAX_PAGE_SIZE`.
            scope (Scope | None): From :meth:`site_scope`; ``None`` is every row.

        Returns:
            PriceChangePage: The rows without costs, with their optimal prices.

        Raises:
            InvalidInputError: A bad page or size.
        """

        if page < 1 or not 1 <= size <= MAX_PAGE_SIZE:
            raise InvalidInputError(f"Página inválida; el tamaño máximo es {MAX_PAGE_SIZE}")
        result = await self.repository.page(replace(filters, scope=scope, skus=()), page, size)
        margins = await self.repository.channel_margins([item.values.sku for item in result.items])
        increments = Increments(
            general=await self.increments.general_increment(),
            wholesale=await self.increments.wholesale_increment(),
        )
        return PriceChangePage(
            items=tuple(
                price_change(item, margins.get(item.values.sku), increments)
                for item in result.items
            ),
            total=result.total,
            page=result.page,
            size=result.size,
            counts=dict(result.counts),
        )

    async def options(
        self, filters: PriceIncreaseFilters, scope: Scope | None = None
    ) -> PriceChangeOptions:
        """The suppliers, categories and months the dropdowns offer, each under the other
        filters but its own.

        Args:
            filters (PriceIncreaseFilters): From :meth:`filters`.
            scope (Scope | None): From :meth:`site_scope`; ``None`` is every row.

        Returns:
            PriceChangeOptions: The three lists.
        """

        return await self.repository.change_options(replace(filters, scope=scope, skus=()))


__all__ = [
    "MAX_PAGE_SIZE",
    "ChannelIncrements",
    "PriceChangeRows",
    "PriceChangeService",
    "SiteSource",
]
