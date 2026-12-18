"""The work behind each job key: the master caches and the commercial syncs."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from app.modules.commercial_masters.application.sync import MasterSyncService
from app.modules.jobs.domain.ports import JobHandler
from app.modules.masters.application.service import MasterService
from app.modules.supplier_supports.application.costs import SupportCostService


class MainListsSync(Protocol):
    """The board of the main lists (quotations module), as the job runs it."""

    async def sync_all(self) -> Mapping[str, Any]: ...


def _warm(build: Callable[[], MasterService], sequence: str) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().warm(sequence)

    return handler


def _commercial(build: Callable[[], MasterSyncService], only: Sequence[str]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        reports = await build().run(list(only), apply=True)
        return {
            "masters": [
                {
                    "master": report.master,
                    "read": report.read,
                    "upserted": report.upserted,
                    "deactivated": report.deactivated,
                    **report.extra,
                }
                for report in reports
            ],
            "errors": [],
        }

    return handler


def _support_costs(build: Callable[[], SupportCostService]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().run()

    return handler


class Rollover(Protocol):
    """The supports' rollover (programmed ones replace the previous)."""

    async def run(self) -> Mapping[str, Any]: ...


def _rollover(build: Callable[[], Rollover]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().run()

    return handler


class StaleDrafts(Protocol):
    """The quoter's cleanup of drafts never sent to validation."""

    async def purge_stale_drafts(self) -> Mapping[str, Any]: ...


def _stale_drafts(build: Callable[[], StaleDrafts]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().purge_stale_drafts()

    return handler


class NotificationsPurge(Protocol):
    """The bells' cleanup: removed and expired notices deleted for good."""

    async def purge(self) -> Mapping[str, Any]: ...


def _notifications_purge(build: Callable[[], NotificationsPurge]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().purge()

    return handler


def _main_lists(build: Callable[[], MainListsSync]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().sync_all()

    return handler


class CostNovelties(Protocol):
    """The novelties of the purchase entries (Costos), as the job runs them."""

    async def sync(self) -> Mapping[str, Any]: ...


def _cost_novelties(build: Callable[[], CostNovelties]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().sync()

    return handler


class SupportSettlements(Protocol):
    """The settlement of the supplier supports: the open months, recalculated."""

    async def refresh_open(self) -> Mapping[str, Any]: ...


def _support_settlements(build: Callable[[], SupportSettlements]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().refresh_open()

    return handler


class CommercialBudget(Protocol):
    """The commercial budget: the rep master and the months of sales, copied."""

    async def refresh(self) -> Mapping[str, Any]: ...


def _commercial_budget(build: Callable[[], CommercialBudget]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().refresh()

    return handler


class ServiceLevel(Protocol):
    """Nivel de servicio: the lines of the fulfilled orders, copied, and the ABCD classes."""

    async def sync(self) -> Mapping[str, Any]: ...

    async def refresh_automatic_reasons(self, since: Any = None) -> Mapping[str, int]: ...


def _service_level(build: Callable[[], ServiceLevel]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().sync()

    return handler


class SupplierServiceLevel(Protocol):
    """Nivel de servicio de proveedores: the fulfilled purchase order lines and the headers."""

    async def sync(self) -> Mapping[str, Any]: ...

    async def sync_order_history(self) -> Mapping[str, Any]: ...


def _supplier_service_level(
    build: Callable[[], SupplierServiceLevel],
    service_level: Callable[[], ServiceLevel] | None = None,
) -> JobHandler:
    """The purchase orders' copy; then Nivel de servicio works out its automatic reasons again,
    so a supplier's «AGOTADO» of today reaches the sales orders today (2026-12-18), whichever
    of the two jobs ran first."""

    async def handler() -> Mapping[str, Any]:
        report = dict(await build().sync())
        if service_level is not None and not report.get("skipped"):
            report["service_level_automatic"] = dict(
                await service_level().refresh_automatic_reasons()
            )
        return report

    return handler


def _supplier_orders(build: Callable[[], SupplierServiceLevel]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().sync_order_history()

    return handler


class SalesMargins(Protocol):
    """Ventas y márgenes: the sales copied by day."""

    async def refresh(self) -> Mapping[str, Any]: ...


def _sales_margins(build: Callable[[], SalesMargins]) -> JobHandler:
    async def handler() -> Mapping[str, Any]:
        return await build().refresh()

    return handler


def build_job_handlers(
    masters: Callable[[], MasterService],
    commercial_sync: Callable[[], MasterSyncService],
    support_costs: Callable[[], SupportCostService],
    main_lists: Callable[[], MainListsSync] | None = None,
    support_rollover: Callable[[], Rollover] | None = None,
    stale_drafts: Callable[[], StaleDrafts] | None = None,
    cost_novelties: Callable[[], CostNovelties] | None = None,
    support_settlements: Callable[[], SupportSettlements] | None = None,
    commercial_budget: Callable[[], CommercialBudget] | None = None,
    service_level: Callable[[], ServiceLevel] | None = None,
    supplier_service_level: Callable[[], SupplierServiceLevel] | None = None,
    sales_margins: Callable[[], SalesMargins] | None = None,
    notifications: Callable[[], NotificationsPurge] | None = None,
) -> dict[str, JobHandler]:
    """Bind every job key of the registry to its work.

    Args:
        masters (Callable[[], MasterService]): Builds the master catalog service.
        commercial_sync (Callable[[], MasterSyncService]): Builds the commercial sync.
        support_costs (Callable[[], SupportCostService]): Builds the supports' DWH costs.
        main_lists (Callable[[], MainListsSync] | None): Builds the board of the main lists.
        cost_novelties (Callable[[], CostNovelties] | None): Builds the Costos novelties.

    Returns:
        dict[str, JobHandler]: Job key -> handler.
    """

    extra = {"main-lists-sync": _main_lists(main_lists)} if main_lists is not None else {}
    if support_rollover is not None:
        extra["supplier-supports-rollover"] = _rollover(support_rollover)
    if stale_drafts is not None:
        extra["quotations-stale-drafts"] = _stale_drafts(stale_drafts)
    if cost_novelties is not None:
        extra["costs-novelties-sync"] = _cost_novelties(cost_novelties)
    if support_settlements is not None:
        extra["support-settlements-refresh"] = _support_settlements(support_settlements)
    if commercial_budget is not None:
        extra["commercial-budget-sales"] = _commercial_budget(commercial_budget)
    if service_level is not None:
        extra["service-level-sync"] = _service_level(service_level)
    if supplier_service_level is not None:
        extra["supplier-service-level-sync"] = _supplier_service_level(
            supplier_service_level, service_level
        )
        extra["supplier-orders-history"] = _supplier_orders(supplier_service_level)
    if sales_margins is not None:
        extra["sales-margins-sync"] = _sales_margins(sales_margins)
    if notifications is not None:
        extra["notifications-purge"] = _notifications_purge(notifications)
    return {
        **extra,
        "masters-warm-identity": _warm(masters, "identidad"),
        "masters-warm-products": _warm(masters, "reporte_ventas"),
        "commercial-sync-identity": _commercial(commercial_sync, ("suppliers", "customers")),
        "commercial-sync-products": _commercial(
            commercial_sync, ("commercial_suppliers", "products")
        ),
        "commercial-sync-supply": _commercial(commercial_sync, ("unit_costs", "product_suppliers")),
        "supplier-supports-costs": _support_costs(support_costs),
    }
