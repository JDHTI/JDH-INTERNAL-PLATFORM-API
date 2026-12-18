"""Nivel de servicio de proveedores: the lines of the fulfilled purchase orders, their reasons,
the original orders, the late orders and the daily job that copies them from the warehouse."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from app.core.errors import ConflictError, InvalidInputError, NotFoundError
from app.modules.identity.domain.principal import Principal
from app.modules.supplier_service_level.application.access import (
    ModuleAccess,
    SupplierServiceLevelAccess,
)
from app.modules.supplier_service_level.domain.entities import (
    CLASSES,
    DELAY,
    DELIVERY_TYPES,
    DIMENSIONS,
    GROUP_SORTS,
    LATE,
    LINE_SORTS,
    MAX_LEAD_DAYS,
    MAX_NOTE,
    MAX_REASON_NAME,
    MAX_REFERENCE_HOPS,
    MAX_RESPONSIBLE,
    ORDER_SORTS,
    OUT_OF_STOCK_ACTOR,
    OUT_OF_STOCK_REASON,
    REASON_KINDS,
    REFERENCE_FOUND,
    REFERENCE_REVIEW,
    STATUSES,
    DashboardGroup,
    EntrySummary,
    LeadTime,
    LineFilters,
    LineRow,
    OrderCorrection,
    OrderFilters,
    OrderGroup,
    OrderHeader,
    OtifTotals,
    PurchaseLine,
    Reason,
    SyncReport,
    Totals,
    add_months,
    check_original,
    month_chunks,
    month_start,
    months_to_copy,
    normalize_co,
    normalize_nit,
    order_document,
    resolve_original,
)
from app.modules.supplier_service_level.domain.modules import (
    DELIVERY_NOVELTIES,
    SUPPLIER_SERVICE_LEVEL,
)
from app.modules.supplier_service_level.domain.ports import (
    FilterChoices,
    LeadTimePage,
    PurchaseSource,
    SupplierServiceLevelRepository,
)

logger = logging.getLogger(__name__)

MAX_PAGE_SIZE = 200
MAX_LINES_AT_ONCE = 500
MAX_ORDERS_AT_ONCE = 200
# The late lines one bulk assignment by order may touch.
MAX_ORDER_LINES = 5000
_BOGOTA = ZoneInfo("America/Bogota")


@dataclass(frozen=True)
class LinesPage:
    items: list[LineRow]
    total: int
    page: int
    size: int
    totals: Totals
    since: date
    until: date
    as_of: datetime | None


@dataclass(frozen=True)
class Dashboard:
    since: date
    until: date
    totals: OtifTotals
    by_co: list[DashboardGroup]
    as_of: datetime | None


@dataclass(frozen=True)
class GroupPage:
    dimension: str
    items: list[DashboardGroup]
    total: int
    page: int
    size: int


@dataclass(frozen=True)
class OrdersPage:
    items: list[OrderGroup]
    total: int
    page: int
    size: int
    # The KPIs of every line of the period and filters (late lines, without reason …).
    totals: Totals
    since: date
    until: date
    as_of: datetime | None


@dataclass(frozen=True)
class OrderCorrectionResult:
    co: str
    document: str
    correction: OrderCorrection | None
    lines: list[LineRow]


@dataclass(frozen=True)
class LeadTimeUpload:
    saved: int
    replaced: bool
    problems: list[str]


def reason_code(name: str) -> str:
    """``"NO CUMPLE PEDIDO MINIMO"`` → ``"no-cumple-pedido-minimo"``."""

    words = "".join(c.lower() if c.isalnum() else " " for c in name).split()
    return "-".join(words)[:80]


def _clean_name(value: str | None, label: str, limit: int) -> str:
    text = " ".join((value or "").split()).upper()
    if not text or len(text) > limit:
        raise InvalidInputError(f"{label} debe tener entre 1 y {limit} caracteres")
    return text


def _entry_key(co: str, document: str, sku: str, warehouse: str | None) -> tuple:
    return (co, document, sku, (warehouse or "").upper())


class SupplierServiceLevelService:
    """Nivel de servicio de proveedores (``nivel-servicio-proveedores``) and Novedades por
    incumplimiento de entrega (``novedades-entrega-proveedores``)."""

    def __init__(
        self,
        repository: SupplierServiceLevelRepository,
        source: PurchaseSource,
        access: SupplierServiceLevelAccess,
        sync_days: int,
        orders_days: int,
        start_date: date,
        max_range_days: int,
        backfill_months: int = 6,
        today: Callable[[], date] = lambda: datetime.now(_BOGOTA).date(),
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Create the service.

        Args:
            repository (SupplierServiceLevelRepository): The copied lines, reasons and times.
            source (PurchaseSource): The warehouse's purchase orders and entries.
            access (SupplierServiceLevelAccess): Who reads and manages each key.
            sync_days (int): Fulfilled days the job re-reads.
            orders_days (int): Days of order headers the daily job re-reads (original orders).
            start_date (date): The job never copies orders fulfilled before this.
            max_range_days (int): Longest period a query reads.
            backfill_months (int): Whole months of history the job copies per run.
            today (Callable[[], date]): Today in Bogotá.
            clock (Callable[[], datetime]): Now, in UTC.
        """

        self.repository = repository
        self.source = source
        self.access = access
        self.sync_days = sync_days
        self.orders_days = orders_days
        self.start_date = start_date
        self.max_range_days = max_range_days
        self.backfill_months = backfill_months
        self.today = today
        self.clock = clock

    async def permissions(self, principal: Principal) -> dict[str, ModuleAccess]:
        return await self.access.permissions(principal)

    async def _require(self, principal: Principal, keys: tuple[str, ...], message: str) -> None:
        await self.access.require_manage(principal, keys, message)

    # --- filters ---

    def period(self, since: date | None, until: date | None) -> tuple[date, date]:
        """The fulfilled days a query reads: the current month by default.

        Raises:
            InvalidInputError: The period ends before it starts, or is too long.
        """

        today = self.today()
        until = until or (today if since is None or since <= today else since)
        since = since or month_start(until)
        if since > until:
            raise InvalidInputError("La fecha inicial es posterior a la final")
        if (until - since).days + 1 > self.max_range_days:
            raise InvalidInputError(f"El periodo no puede pasar de {self.max_range_days} días")
        return since, until

    def _check(self, filters: LineFilters) -> None:
        self.period(filters.since, filters.until)
        if filters.status is not None and filters.status not in STATUSES:
            raise InvalidInputError("Estado de cumplimiento desconocido")
        for value in (filters.supplier_class, filters.item_class):
            if value is not None and value not in CLASSES:
                raise InvalidInputError("Clase ABCD desconocida")

    # --- dashboard ---

    async def dashboard(self, filters: LineFilters) -> Dashboard:
        """The cards (quantities, orders, delivery time, OTIF, value and lines) of the filter
        and the same by C.O. (the horizontal bars of the OTIF).

        Raises:
            InvalidInputError: Bad period, status or class.
        """

        self._check(filters)
        totals = await self.repository.dashboard_totals(filters)
        by_co, _ = await self.repository.dashboard_groups(filters, "co", "key", False, None, 0)
        return Dashboard(
            filters.since,
            filters.until,
            totals,
            by_co,
            await self.repository.data_as_of(),
        )

    async def breakdown(
        self,
        filters: LineFilters,
        dimension: str,
        sort: str,
        descending: bool,
        page: int,
        size: int,
    ) -> GroupPage:
        """One table of the dashboard: the lines grouped by supplier, reference, supplier ×
        reference, C.O. × supplier, ABCD class or reason, with the same sums as the cards.

        Raises:
            InvalidInputError: Bad period, status, class, grouping, sort or page.
        """

        self._check(filters)
        if dimension not in DIMENSIONS:
            raise InvalidInputError("Agrupación desconocida")
        if sort not in GROUP_SORTS:
            raise InvalidInputError("Orden desconocido")
        self._page(page, size)
        items, total = await self.repository.dashboard_groups(
            filters, dimension, sort, descending, size, (page - 1) * size
        )
        return GroupPage(dimension, items, total, page, size)

    @staticmethod
    def _page(page: int, size: int) -> None:
        if page < 1 or not 1 <= size <= MAX_PAGE_SIZE:
            raise InvalidInputError(f"Página inválida; el tamaño máximo es {MAX_PAGE_SIZE}")

    # --- reasons ---

    async def reasons(self, kind: str | None, include_inactive: bool = False) -> list[Reason]:
        if kind is not None and kind not in REASON_KINDS:
            raise InvalidInputError("Tipo de motivo desconocido")
        return await self.repository.reasons(kind, include_inactive)

    async def responsibles(self) -> list[str]:
        return await self.repository.responsibles()

    async def create_reason(
        self, principal: Principal, kind: str, name: str, responsible: str
    ) -> Reason:
        """Add a reason to one of the two catalogs.

        Raises:
            ForbiddenError: The caller does not manage the module.
            InvalidInputError: Unknown kind, empty or too long name or responsible.
            ConflictError: A reason of that kind with that name exists.
        """

        await self._require(
            principal, (SUPPLIER_SERVICE_LEVEL,), "No tienes permiso para cambiar los motivos"
        )
        if kind not in REASON_KINDS:
            raise InvalidInputError("Tipo de motivo desconocido")
        name = _clean_name(name, "El nombre del motivo", MAX_REASON_NAME)
        responsible = _clean_name(responsible, "El responsable", MAX_RESPONSIBLE)
        code = reason_code(name)
        if not code:
            raise InvalidInputError("El nombre del motivo necesita letras o números")
        existing = await self.repository.reasons(kind, include_inactive=True)
        if any(reason.code == code for reason in existing):
            raise ConflictError("Ya existe un motivo con ese nombre")
        return await self.repository.create_reason(kind, code, name, responsible)

    async def update_reason(
        self,
        principal: Principal,
        reason_id: UUID,
        *,
        name: str | None = None,
        responsible: str | None = None,
        is_active: bool | None = None,
    ) -> Reason:
        """Rename a reason, change who answers for it, or switch it off (lines keep it).

        Raises:
            ForbiddenError: The caller does not manage the module.
            InvalidInputError: Empty or too long name or responsible.
            NotFoundError: No such reason.
            ConflictError: Another reason of the kind has that name.
        """

        await self._require(
            principal, (SUPPLIER_SERVICE_LEVEL,), "No tienes permiso para cambiar los motivos"
        )
        current = await self.repository.get_reason(reason_id)
        if current is None:
            raise NotFoundError("Motivo no encontrado")
        code = None
        if name is not None:
            name = _clean_name(name, "El nombre del motivo", MAX_REASON_NAME)
            code = reason_code(name)
            existing = await self.repository.reasons(current.kind, include_inactive=True)
            if any(reason.code == code and reason.id != reason_id for reason in existing):
                raise ConflictError("Ya existe un motivo con ese nombre")
        if responsible is not None:
            responsible = _clean_name(responsible, "El responsable", MAX_RESPONSIBLE)
        return await self.repository.update_reason(
            reason_id, name=name, code=code, responsible=responsible, is_active=is_active
        )

    # --- the lines ---

    async def lines(
        self, filters: LineFilters, sort: str, descending: bool, page: int, size: int
    ) -> LinesPage:
        """A page of the lines with the KPIs of the whole filter.

        Raises:
            InvalidInputError: Bad period, status, sort or page.
        """

        self._check(filters)
        self._page(page, size)
        if sort not in LINE_SORTS:
            raise InvalidInputError("Orden desconocido")
        items, total = await self.repository.page(filters, sort, descending, page, size)
        return LinesPage(
            items,
            total,
            page,
            size,
            await self.repository.totals(filters),
            filters.since,
            filters.until,
            await self.repository.data_as_of(),
        )

    async def choices(self, since: date, until: date) -> FilterChoices:
        self.period(since, until)
        return await self.repository.choices(since, until)

    async def set_reason(
        self,
        principal: Principal,
        kind: str,
        line_keys: Sequence[str],
        reason_id: UUID | None,
    ) -> list[LineRow]:
        """Give lines a reason of one catalog (``None`` takes it away).

        A reason of *incumplimiento* only goes to late lines; one of *faltante* only to lines
        with quantity pending.

        Raises:
            ForbiddenError: The caller does not manage the module (novelties also give the
                reasons of the delay).
            InvalidInputError: Unknown kind, no lines, too many, a line that does not take that
                reason, an inactive reason or one of the other catalog.
            NotFoundError: No such line or reason.
        """

        if kind not in REASON_KINDS:
            raise InvalidInputError("Tipo de motivo desconocido")
        keys_allowed = (
            (SUPPLIER_SERVICE_LEVEL, DELIVERY_NOVELTIES)
            if kind == DELAY
            else (SUPPLIER_SERVICE_LEVEL,)
        )
        await self._require(principal, keys_allowed, "No tienes permiso para asignar motivos")
        keys = list(dict.fromkeys(key.strip() for key in line_keys if key and key.strip()))
        if not keys:
            raise InvalidInputError("Elige al menos una línea")
        if len(keys) > MAX_LINES_AT_ONCE:
            raise InvalidInputError(f"Se pueden asignar hasta {MAX_LINES_AT_ONCE} líneas a la vez")
        await self._check_reason(kind, reason_id)
        found = await self.repository.lines_by_key(keys)
        missing = [key for key in keys if key not in found]
        if missing:
            raise NotFoundError(f"{len(missing)} línea(s) no existen")
        if reason_id is not None:
            if kind == DELAY:
                wrong = [key for key in keys if found[key].status != LATE]
                message = "no están incumplidas en tiempo de entrega"
            else:
                wrong = [key for key in keys if not found[key].line.is_pending]
                message = "no tienen cantidad pendiente"
            if wrong:
                raise InvalidInputError(f"{len(wrong)} línea(s) {message}")
        await self.repository.set_reasons(kind, keys, reason_id, principal.email, self.clock())
        updated = await self.repository.lines_by_key(keys)
        return [updated[key] for key in keys]

    async def _check_reason(self, kind: str, reason_id: UUID | None) -> None:
        if reason_id is None:
            return
        reason = await self.repository.get_reason(reason_id)
        if reason is None:
            raise NotFoundError("Motivo no encontrado")
        if reason.kind != kind:
            raise InvalidInputError(f"El motivo no es de {kind}")
        if not reason.is_active:
            raise InvalidInputError("El motivo está inactivo")

    async def set_note(self, principal: Principal, line_key: str, note: str | None) -> LineRow:
        """Write the line's observation (empty takes it away).

        Raises:
            ForbiddenError: The caller does not manage the module.
            InvalidInputError: Too long.
            NotFoundError: No such line.
        """

        await self._require(
            principal,
            (SUPPLIER_SERVICE_LEVEL,),
            "No tienes permiso para escribir observaciones",
        )
        note = " ".join((note or "").split()) or None
        if note is not None and len(note) > MAX_NOTE:
            raise InvalidInputError(f"La observación pasa de {MAX_NOTE} caracteres")
        if line_key not in await self.repository.lines_by_key([line_key]):
            raise NotFoundError("Línea no encontrada")
        await self.repository.set_note(line_key, note, principal.email, self.clock())
        return (await self.repository.lines_by_key([line_key]))[line_key]

    # --- the original order ---

    async def correct_order(
        self,
        principal: Principal,
        co: str,
        document: str,
        original: str | None,
        original_co: str | None = None,
    ) -> OrderCorrectionResult:
        """Type the original order of an order by hand (``None`` takes it away): its date
        counts for every line of the order.

        It must be an order of the same supplier (NIT), other than this one and not newer.
        When the number exists in several C.O., ``original_co`` chooses; else the same C.O.
        first.

        Raises:
            ForbiddenError: The caller does not manage the module.
            NotFoundError: The order is not in the platform.
            InvalidInputError: Not an order number, or an order that cannot be the original.
        """

        await self._require(
            principal,
            (SUPPLIER_SERVICE_LEVEL,),
            "No tienes permiso para corregir la orden original",
        )
        co = normalize_co(co) or ""
        number = order_document(document)
        order = await self.repository.order(co, number or document.strip())
        if order is None:
            raise NotFoundError("La orden no está en la plataforma")
        correction = None
        if original is not None and original.strip():
            target = order_document(original)
            if target is None:
                raise InvalidInputError("Escribe un número de orden de compra (ODC-35123)")
            candidates = (await self.repository.orders_by_document([target])).get(target, [])
            wanted_co = normalize_co(original_co) if original_co else None
            if wanted_co:
                candidates = [header for header in candidates if header.co == wanted_co]
            chosen = self._choose_original(order, candidates)
            try:
                check_original(order, chosen)
            except ValueError as exc:
                raise InvalidInputError(str(exc)) from exc
            assert chosen is not None
            correction = OrderCorrection(
                co=order.co,
                document=order.document,
                original_co=chosen.co,
                original_document=chosen.document,
                original_date=chosen.order_date,
                corrected_by=principal.email,
                corrected_at=self.clock(),
            )
        await self.repository.set_correction(order.co, order.document, correction)
        page, _ = await self.repository.page(
            LineFilters(
                since=self.start_date,
                until=self.today(),
                co=order.co,
                document=order.document,
            ),
            "sku",
            False,
            1,
            MAX_PAGE_SIZE,
        )
        return OrderCorrectionResult(order.co, order.document, correction, page)

    @staticmethod
    def _choose_original(order: OrderHeader, candidates: list[OrderHeader]) -> OrderHeader | None:
        """The same supplier first, then the same C.O., then the most recent."""

        if not candidates:
            return None
        same_supplier = [
            header for header in candidates if header.supplier_nit == order.supplier_nit
        ]
        pool = same_supplier or candidates
        same_co = [header for header in pool if header.co == order.co]
        pool = same_co or pool
        return max(pool, key=lambda header: (header.order_date, header.co))

    # --- late orders (Novedades por incumplimiento de entrega) ---

    async def orders(
        self, filters: OrderFilters, sort: str, descending: bool, page: int, size: int
    ) -> OrdersPage:
        """The fulfilled orders with late lines, one row per C.O. + order.

        Raises:
            InvalidInputError: Bad period, sort or page.
        """

        self.period(filters.since, filters.until)
        self._page(page, size)
        if sort not in ORDER_SORTS:
            raise InvalidInputError("Orden desconocido")
        items, total = await self.repository.order_groups(filters, sort, descending, page, size)
        totals = await self.repository.totals(
            LineFilters(
                since=filters.since,
                until=filters.until,
                co=filters.co,
                supplier=filters.supplier,
                q=filters.document,
            )
        )
        return OrdersPage(
            items,
            total,
            page,
            size,
            totals,
            filters.since,
            filters.until,
            await self.repository.data_as_of(),
        )

    async def assign_orders(
        self, principal: Principal, orders: Sequence[tuple[str, str]], reason_id: UUID | None
    ) -> int:
        """Give every late line of some orders the same reason of *incumplimiento*.

        Raises:
            ForbiddenError: The caller manages neither view.
            InvalidInputError: No orders, too many, no late line, or a bad reason.
            NotFoundError: No such reason.
        """

        await self._require(
            principal,
            (DELIVERY_NOVELTIES, SUPPLIER_SERVICE_LEVEL),
            "No tienes permiso para asignar motivos",
        )
        pairs = list(
            dict.fromkeys(
                (normalize_co(co) or "", order_document(document) or document.strip())
                for co, document in orders
                if co and document and document.strip()
            )
        )
        if not pairs:
            raise InvalidInputError("Elige al menos una orden")
        if len(pairs) > MAX_ORDERS_AT_ONCE:
            raise InvalidInputError(
                f"Se pueden asignar hasta {MAX_ORDERS_AT_ONCE} órdenes a la vez"
            )
        await self._check_reason(DELAY, reason_id)
        keys = await self.repository.late_line_keys(pairs)
        if not keys:
            raise InvalidInputError("Las órdenes elegidas no tienen líneas incumplidas")
        if len(keys) > MAX_ORDER_LINES:
            raise InvalidInputError(f"Las órdenes suman más de {MAX_ORDER_LINES} líneas")
        return await self.repository.set_reasons(
            DELAY, keys, reason_id, principal.email, self.clock()
        )

    # --- delivery times ---

    async def lead_times(self, co: str | None, q: str | None, page: int, size: int) -> LeadTimePage:
        self._page(page, size)
        return await self.repository.lead_times(
            normalize_co(co) if co else None, q, size, (page - 1) * size
        )

    async def save_lead_time(
        self,
        principal: Principal,
        co: str,
        nit: str,
        supplier_name: str | None,
        days: int | None,
        delivery_type: str | None,
    ) -> LeadTime:
        """Add or change the delivery days of a supplier in a C.O.

        Raises:
            ForbiddenError: The caller does not manage the module.
            InvalidInputError: No C.O. or NIT, days out of range or an unknown type.
        """

        await self._require(
            principal,
            (SUPPLIER_SERVICE_LEVEL,),
            "No tienes permiso para cambiar los tiempos de entrega",
        )
        item = self._lead_time(co, nit, supplier_name, days, delivery_type, principal.email)
        await self.repository.save_lead_times([item], replace=False)
        return item

    def _lead_time(
        self,
        co: str,
        nit: str,
        supplier_name: str | None,
        days: int | None,
        delivery_type: str | None,
        actor: str,
    ) -> LeadTime:
        code = normalize_co(co)
        number = normalize_nit(nit)
        if not code or not number:
            raise InvalidInputError("El C.O. y el NIT son obligatorios")
        if days is not None and not 0 <= days <= MAX_LEAD_DAYS:
            raise InvalidInputError(f"Los días van de 0 a {MAX_LEAD_DAYS}")
        kind = (delivery_type or "").strip().upper() or None
        if kind is not None and kind not in DELIVERY_TYPES:
            raise InvalidInputError("Tipo de entrega desconocido (DIRECTA, INDIRECTA, TRASLADO)")
        name = " ".join((supplier_name or "").split()) or None
        return LeadTime(code, number, name, days, kind, actor, self.clock())

    async def delete_lead_time(self, principal: Principal, co: str, nit: str) -> None:
        """Forget the delivery days of a supplier in a C.O.

        Raises:
            ForbiddenError: The caller does not manage the module.
            NotFoundError: There were none.
        """

        await self._require(
            principal,
            (SUPPLIER_SERVICE_LEVEL,),
            "No tienes permiso para cambiar los tiempos de entrega",
        )
        if not await self.repository.delete_lead_time(
            normalize_co(co) or "", normalize_nit(nit) or ""
        ):
            raise NotFoundError("Ese proveedor no tiene tiempo de entrega en ese C.O.")

    async def upload_lead_times(
        self,
        principal: Principal,
        items: Sequence[LeadTime],
        problems: Sequence[str],
        replace_all: bool,
    ) -> LeadTimeUpload:
        """Take the delivery times of the area's workbook (read by the caller).

        Raises:
            ForbiddenError: The caller does not manage the module.
            InvalidInputError: The workbook has no row to take.
        """

        await self._require(
            principal,
            (SUPPLIER_SERVICE_LEVEL,),
            "No tienes permiso para cambiar los tiempos de entrega",
        )
        if not items:
            raise InvalidInputError("El archivo no tiene tiempos de entrega")
        now = self.clock()
        stamped = [replace(item, updated_by=principal.email, updated_at=now) for item in items]
        saved = await self.repository.save_lead_times(stamped, replace=replace_all)
        return LeadTimeUpload(saved, replace_all, list(problems))

    # --- the daily job ---

    async def sync(self) -> Mapping[str, Any]:
        """Copy the lines of the purchase orders fulfilled in the last days, with their entries
        and original orders, and a few whole months of the history.

        - The order headers of the last ``orders_days`` days are refreshed first: a
          reference is looked for among them.
        - Every run re-reads the last ``sync_days`` fulfilled days, a month at a time; the
          months before are copied whole once, the most recent first, at most
          ``backfill_months`` per run, back to the start date.
        - A line no longer in the warehouse goes away, or stays voided when it has a reason or
          an observation. An empty read keeps the copy.
        - Until the warehouse publishes the purchase order lines, the job does nothing.
        """

        if not await self.source.available():
            logger.warning("supplier-service-level-sync: no purchase order lines view yet")
            return SyncReport(
                None, None, skipped="El DWH aún no publica las líneas de órdenes de compra"
            ).as_dict()
        today = self.today()
        headers = await self.source.orders(today - timedelta(days=self.orders_days), today)
        stored_orders = await self.repository.store_orders(headers, self.clock())
        window_since = max(self.start_date, today - timedelta(days=self.sync_days - 1))
        loaded = await self.repository.loaded_months()
        pending_months = months_to_copy(self.start_date, window_since, loaded, 10_000)
        chosen = pending_months[: self.backfill_months]
        chunks = [
            (max(month, self.start_date), min(add_months(month, 1) - timedelta(days=1), today))
            for month in chosen
        ]
        chunks += month_chunks(window_since, today)
        read = upserted = removed = voided = with_entries = found = review = 0
        copied: list[date] = []
        for index, (start, end) in enumerate(chunks):
            lines = await self.source.lines(start, end)
            # A fulfilled order older than the headers' window is still found and corrected.
            await self.repository.store_orders(
                [line.header() for line in lines], self.clock(), keep_existing=True
            )
            lines = await self.enrich(lines)
            read += len(lines)
            with_entries += sum(1 for line in lines if line.last_entry_on is not None)
            found += sum(1 for line in lines if line.reference_status == REFERENCE_FOUND)
            review += sum(1 for line in lines if line.reference_status == REFERENCE_REVIEW)
            result = await self.repository.store_lines(start, end, lines, self.clock())
            upserted += result.upserted
            removed += result.removed
            voided += result.voided
            if index < len(chosen) and lines:
                await self.repository.mark_month(chosen[index], len(lines), self.clock())
                copied.append(chosen[index])
        given, taken = await self.mark_out_of_stock()
        return SyncReport(
            min(start for start, _ in chunks),
            today,
            orders=stored_orders,
            read=read,
            upserted=upserted,
            removed=removed,
            voided=voided,
            with_entries=with_entries,
            references_found=found,
            references_to_review=review,
            months=tuple(month.strftime("%Y-%m") for month in copied),
            months_missing=len(pending_months) - len(copied),
            out_of_stock_given=given,
            out_of_stock_removed=taken,
        ).as_dict()

    async def mark_out_of_stock(self) -> tuple[int, int]:
        """The shortage reason «AGOTADO» on every line with something entered and something
        pending, worked out again (2026-12-18); a person's reason is never replaced.

        Returns:
            tuple[int, int]: Lines that took it, lines that lost it.
        """

        return await self.repository.refresh_automatic_shortage(
            OUT_OF_STOCK_REASON, OUT_OF_STOCK_ACTOR, self.clock()
        )

    async def sync_order_history(self) -> Mapping[str, Any]:
        """Copy every order header since the start date (the weekly job, on Sundays): the
        original orders older than the daily window and the changes of old orders."""

        if not await self.source.available():
            return {"skipped": "El DWH aún no publica las líneas de órdenes de compra"}
        since = add_months(self.start_date, -12)
        headers = await self.source.orders(since, self.today())
        stored = await self.repository.store_orders(headers, self.clock())
        return {"since": since.isoformat(), "until": self.today().isoformat(), "orders": stored}

    async def enrich(self, lines: Sequence[PurchaseLine]) -> list[PurchaseLine]:
        """The lines with their purchase entries and the original order of their reference."""

        if not lines:
            return []
        own = [line.header() for line in lines]
        # The entries arrive between the order and its closing (a month of slack for a late EA).
        entries = await self.source.entries(
            [line.document for line in lines],
            min(line.order_date for line in lines),
            min(self.today(), max(line.fulfilled_on for line in lines) + timedelta(days=31)),
        )
        by_line: dict[tuple, EntrySummary] = {}
        for entry in entries:
            by_line[_entry_key(entry.co, entry.document, entry.sku, entry.warehouse)] = entry
        headers = await self._reference_headers(own)
        lookup = self._lookup(headers, own)
        resolved: dict[tuple[str, str], Any] = {}
        result: list[PurchaseLine] = []
        for line in lines:
            entry = by_line.get(_entry_key(line.co, line.document, line.sku, line.warehouse))
            order_key = (line.co, line.document)
            if order_key not in resolved:
                resolved[order_key] = resolve_original(line.header(), lookup)
            resolution = resolved[order_key]
            original = resolution.original
            result.append(
                replace(
                    line,
                    first_entry_on=None if entry is None else entry.first_on,
                    last_entry_on=None if entry is None else entry.last_on,
                    entry_documents=None if entry is None else ", ".join(entry.documents),
                    reference_status=resolution.status,
                    original_document=None if original is None else original.document,
                    original_co=None if original is None else original.co,
                    original_date=None if original is None else original.order_date,
                )
            )
        return result

    async def _reference_headers(self, own: Sequence[OrderHeader]) -> dict[str, list[OrderHeader]]:
        """The copied orders the references point to, following the chains."""

        headers: dict[str, list[OrderHeader]] = {}
        wanted = {order_document(order.reference) for order in own} - {None}
        for _ in range(MAX_REFERENCE_HOPS):
            missing = sorted(document for document in wanted if document not in headers)
            if not missing:
                break
            found = await self.repository.orders_by_document(missing)  # type: ignore[arg-type]
            for document in missing:
                headers[document] = found.get(document, [])  # type: ignore[index]
            wanted = {
                order_document(header.reference)
                for document in missing
                for header in headers[document]  # type: ignore[index]
            } - {None}
        return headers

    @staticmethod
    def _lookup(
        headers: Mapping[str, list[OrderHeader]], own: Sequence[OrderHeader]
    ) -> Callable[[str], list[OrderHeader]]:
        # The fulfilled orders themselves may be another order's original.
        extra: dict[str, dict[tuple[str, str], OrderHeader]] = {}
        for order in own:
            extra.setdefault(order.document, {})[(order.co, order.document)] = order

        def lookup(document: str) -> list[OrderHeader]:
            merged = {(header.co, header.document): header for header in headers.get(document, [])}
            for key, header in extra.get(document, {}).items():
                merged.setdefault(key, header)
            return list(merged.values())

        return lookup


__all__ = [
    "MAX_LINES_AT_ONCE",
    "MAX_ORDERS_AT_ONCE",
    "MAX_PAGE_SIZE",
    "LeadTimeUpload",
    "LinesPage",
    "OrderCorrectionResult",
    "OrdersPage",
    "SupplierServiceLevelService",
    "reason_code",
]
