"""The price increases the suppliers send: the «MAESTRA» workbook, the manual form and the
review that moves them into the history of increases."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from app.core.errors import ConflictError, InvalidInputError, NotFoundError
from app.modules.commercial_masters.domain.price_increases import suggested_price
from app.modules.commercial_masters.infrastructure.increase_notice_file import (
    INACTIVE_REFERENCE,
    LOADED,
    PENDING,
    SUPPLIER_NOVELTY,
    NoticeRow,
    notice_name,
    notice_workbook,
    novelties_notice_name,
)
from app.modules.costs.application.access import CostAccess
from app.modules.costs.application.novelties import UploadedFile
from app.modules.costs.domain.entries import supplier_name
from app.modules.costs.domain.increases import (
    APPROVED,
    CHANGE_LABELS,
    FROM_FORM,
    FROM_TEMPLATE,
    IN_REVIEW,
    MAX_LINES,
    MAX_NOTE,
    NATIONAL,
    REJECTED,
    REQUEST_STATUSES,
    REST,
    SCOPES,
    IncreaseRequest,
    IncreaseRequestPage,
    LineInput,
    RequestLine,
    RowIssue,
    SupplierItem,
    SupportFile,
    UploadReport,
    build_line,
    list_price,
    scope_problems,
    with_coverage,
)
from app.modules.costs.domain.modules import INCREASES
from app.modules.costs.domain.ports import (
    CostIncrement,
    FileGuard,
    IncreaseLedger,
    IncreaseRepository,
    LedgerEntry,
    LedgerRow,
    Notifier,
    ObjectStorage,
    SupplierItemSource,
    WorkbookReader,
)
from app.modules.costs.domain.supplier_novelties import (
    INACTIVE,
    MAX_NOTICE_NOVELTIES,
    SUPPLIER,
    NoveltyDraft,
    SupplierNotice,
    SupplierNovelty,
    SupplierNoveltyFilters,
    SupplierNoveltyPage,
    item_state,
)
from app.modules.costs.domain.supplier_novelties import KINDS as NOVELTY_KINDS
from app.modules.costs.domain.supplier_novelties import MAX_PAGE_SIZE as NOVELTIES_MAX_PAGE
from app.modules.identity.domain.principal import Principal

logger = logging.getLogger(__name__)

MAX_PAGE_SIZE = 100
MAX_REPORTED_ISSUES = 500
MAX_NOTICE_REQUESTS = 200
_BOGOTA = ZoneInfo("America/Bogota")
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class LineChanges:
    """What a reviewer may correct on a line; ``None`` leaves it as it is."""

    accepted: bool | None = None
    new_cost: Decimal | None = None
    increased_on: date | None = None
    regular_discount_pct: Decimal | None = None
    public_price: Decimal | None = None
    observation: str | None = None


@dataclass(frozen=True)
class Notice:
    """A notice workbook and what it has: its rows, the increases not yet in SIESA and the
    supplier novelties."""

    name: str
    content: bytes
    rows: int
    pending: int
    novelties: int
    # The raise on the cost its prices carry (0.004: 0,4 %); ``None`` when not asked.
    increment: Decimal | None = None


async def notice_increment(increment: CostIncrement | None, wanted: bool) -> Decimal | None:
    """The quoter's increment on the cost of the General lists when the notice asks for it
    (2026-12-09), else ``None`` (the prices the history keeps).

    Raises:
        InvalidInputError: Asked for and there is no increment to read.
    """

    if not wanted:
        return None
    if increment is None:
        raise InvalidInputError("El incremento de costo de las listas no está disponible")
    return await increment.general_increment()


def _label(code: str | None, name: str | None) -> str | None:
    """``50 - ASCENDER S.A.``."""

    return " - ".join(part for part in (code, name) if part) or None


def _notice_price(row: LedgerRow | None, increment: Decimal | None) -> Decimal | None:
    """The kept «Lista 1» price, or, with an increment, the new cost (with the healthy-food
    tax when it has it) raised by it at the kept margin."""

    if row is None:
        return None
    if increment is None:
        return row.price
    return suggested_price(row.new_cost_with_tax or row.new_cost, row.margin_pct, increment)


def _novelty_row(novelty: SupplierNovelty) -> NoticeRow:
    return NoticeRow(
        increased_on=None,
        loaded_on=None,
        state=SUPPLIER_NOVELTY if novelty.kind == SUPPLIER else INACTIVE_REFERENCE,
        sku=novelty.sku,
        supplier=_label(novelty.supplier_code, novelty.supplier_name),
        description=novelty.description,
        variation_pct=None,
        analysis=novelty.observation or novelty.item_state,
        price=None,
    )


def _clean_note(note: str | None) -> str | None:
    text = " ".join((note or "").split())
    if len(text) > MAX_NOTE:
        raise InvalidInputError(f"La nota pasa de {MAX_NOTE} caracteres")
    return text or None


def _check_values(line: LineInput) -> list[str]:
    problems: list[str] = []
    if line.new_cost is None or line.new_cost <= 0:
        problems.append("El costo nuevo debe ser mayor que cero")
    if line.increased_on is None:
        problems.append("Falta la fecha de incremento")
    for label, value in (
        ("El ICUI", line.icui_pct),
        ("El descuento regular", line.regular_discount_pct),
    ):
        if value is not None and not 0 <= value <= 1:
            problems.append(f"{label} debe estar entre 0 % y 100 %")
    if line.ibua is not None and line.ibua < 0:
        problems.append("El IBUA no puede ser negativo")
    if line.public_price is not None and line.public_price <= 0:
        problems.append("El PVP sin IVA debe ser mayor que cero")
    if line.regional not in SCOPES:
        problems.append(f"Regional desconocida: {line.regional}; usa {', '.join(SCOPES)}")
    return problems


class IncreaseService:
    """Supplier increase requests (``alzas-proveedor``)."""

    def __init__(
        self,
        repository: IncreaseRepository,
        items: SupplierItemSource,
        ledger: IncreaseLedger,
        access: CostAccess,
        storage: ObjectStorage,
        reader: WorkbookReader,
        writer: Callable[[Sequence[SupplierItem], Sequence[str], date], bytes],
        namer: Callable[[str, str | None, date], str],
        reasons: Callable[[], Any],
        max_upload_bytes: int,
        today: Callable[[], date] = lambda: datetime.now(_BOGOTA).date(),
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        support_guard: FileGuard | None = None,
        area_slug: str = "abastecimiento",
        increment: CostIncrement | None = None,
        notifier: Notifier | None = None,
    ) -> None:
        """Create the service.

        Args:
            repository (IncreaseRepository): The requests and their lines.
            items (SupplierItemSource): The suppliers' active products (the warehouse).
            ledger (IncreaseLedger): The history of increases, where approved lines go.
            access (CostAccess): Who reads and manages each Costos key.
            storage (ObjectStorage): Where the returned workbooks are kept.
            reader (WorkbookReader): Reads a returned «MAESTRA».
            writer (Callable): Writes a supplier's «MAESTRA».
            namer (Callable): Names it (``MAESTRA 50 - ASCENDER S.A. 23-11-2026.xlsx``).
            reasons (Callable): The reason names for the hidden ``Motivos`` sheet (awaitable).
            max_upload_bytes (int): Largest workbook accepted.
            today (Callable[[], date]): Today in Bogotá.
            clock (Callable[[], datetime]): Now, in UTC.
            support_guard (FileGuard | None): Type, size and antivirus of the supports.
            area_slug (str): The area whose folder of the bucket keeps the supports.
            increment (CostIncrement | None): The quoter's increment on the cost of the
                General lists, which a notice may add to its prices (0,4 %).
            notifier (Notifier | None): Tells the areas TI routes an approval to;
                ``None``, nobody.
        """

        self.repository = repository
        self.items_source = items
        self.ledger = ledger
        self.access = access
        self.storage = storage
        self.reader = reader
        self.writer = writer
        self.namer = namer
        self.reasons = reasons
        self.max_upload_bytes = max_upload_bytes
        self.today = today
        self.clock = clock
        self.support_guard = support_guard
        self.area_slug = area_slug
        self.increment = increment
        self.notifier = notifier

    async def _require_manager(self, principal: Principal) -> None:
        await self.access.require_manage(
            principal, INCREASES, message="No tienes permiso para gestionar las alzas de proveedor"
        )

    async def _items(self, supplier_code: str) -> list[SupplierItem]:
        code = (supplier_code or "").strip()
        if not code or len(code) > 20:
            raise InvalidInputError("Elige el proveedor")
        items = await self.items_source.items(code)
        if not items:
            raise NotFoundError("El proveedor no tiene productos activos en SIESA")
        return items

    # --- Template and items ---

    async def items(self, supplier_code: str, q: str | None = None) -> list[SupplierItem]:
        """The supplier's active products for the manual form, narrowed by reference prefix or
        description."""

        items = await self._items(supplier_code)
        term = (q or "").strip().lower()
        if not term:
            return items
        return [
            item
            for item in items
            if item.sku.startswith(term) or term in (item.description or "").lower()
        ]

    async def template(self, supplier_code: str) -> tuple[str, bytes]:
        """The supplier's «MAESTRA» workbook and its name.

        Raises:
            InvalidInputError: No supplier.
            NotFoundError: The supplier has no active products.
            DependencyUnavailableError: The warehouse did not answer.
        """

        items = await self._items(supplier_code)
        # As the area's workbook: the products the supplier quotes today. One without a
        # quotation may still come back typed in a new row, or by the form.
        quoted = [item for item in items if item.old_cost is not None] or items
        day = self.today()
        reasons = [reason.name for reason in await self.reasons()]
        content = await asyncio.to_thread(self.writer, quoted, reasons, day)
        name = supplier_name(items[0].supplier_label)
        return self.namer(supplier_code.strip(), name, day), content

    # --- Creating requests ---

    def _lines(
        self, items: Sequence[SupplierItem], inputs: Sequence[LineInput]
    ) -> tuple[list[RequestLine], list[RowIssue], list[LineInput]]:
        """The good lines, the problems of the rest, and the rows of references that are not
        active products of the supplier (their issue is written once SIESA names them)."""

        by_sku = {item.sku: item for item in items}
        lines: list[RequestLine] = []
        issues: list[RowIssue] = []
        missing: list[LineInput] = []
        scoped = scope_problems(inputs)
        for position, values in enumerate(inputs):
            row = values.row_number or position + 1
            item = by_sku.get(values.sku)
            if item is None:
                missing.append(values)
                continue
            problems = [*_check_values(values), *scoped.get(position, [])]
            if problems:
                issues.extend(
                    RowIssue(row, values.sku, problem, item.description) for problem in problems
                )
                continue
            lines.append(build_line(uuid4(), item, values))
        return with_coverage(lines), issues, missing

    async def _novelties(
        self,
        code: str,
        items: Sequence[SupplierItem],
        missing: Sequence[LineInput],
        notices: Sequence[SupplierNotice],
    ) -> tuple[list[NoveltyDraft], list[RowIssue]]:
        """The supplier novelties of a workbook and the issues of its inactive references, each
        named by SIESA (or the workbook when SIESA does not know it)."""

        by_sku = {item.sku: item for item in items}
        unknown = sorted(
            {values.sku for values in missing} | {n.sku for n in notices if n.sku not in by_sku}
        )
        products = await self.items_source.describe(unknown) if unknown else {}
        drafts: list[NoveltyDraft] = []
        issues: list[RowIssue] = []
        for values in missing:
            product = products.get(values.sku)
            name = (product.description if product else None) or values.description
            state = item_state(product, code)
            issues.append(
                RowIssue(
                    values.row_number or 0,
                    values.sku,
                    f"La referencia no es un producto activo del proveedor ({state})",
                    name,
                )
            )
            drafts.append(
                NoveltyDraft(
                    values.sku, INACTIVE, name, values.observation, state, values.row_number
                )
            )
        for notice in notices:
            item = by_sku.get(notice.sku)
            product = products.get(notice.sku)
            name = (
                (item.description if item else None)
                or (product.description if product else None)
                or notice.description
            )
            state = item.state if item else item_state(product, code)
            drafts.append(
                NoveltyDraft(
                    notice.sku, SUPPLIER, name, notice.observation, state, notice.row_number
                )
            )
        return drafts, issues

    def _request(
        self,
        principal: Principal,
        supplier_code: str,
        items: Sequence[SupplierItem],
        source: str,
        lines: Sequence[RequestLine],
        note: str | None,
        file_name: str | None = None,
        storage_key: str | None = None,
        request_id: UUID | None = None,
    ) -> IncreaseRequest:
        now = self.clock()
        return IncreaseRequest(
            id=request_id or uuid4(),
            supplier_code=supplier_code,
            supplier_name=supplier_name(items[0].supplier_label),
            source=source,
            status=IN_REVIEW,
            file_name=file_name,
            storage_key=storage_key,
            note=note,
            created_by=principal.email,
            created_at=now,
            decided_by=None,
            decided_at=None,
            decision_note=None,
            line_count=len(lines),
            accepted_count=sum(1 for line in lines if line.accepted),
            lines=tuple(lines),
        )

    async def upload(
        self,
        principal: Principal,
        supplier_code: str,
        filename: str | None,
        content: bytes,
        *,
        apply: bool,
        note: str | None = None,
        support: UploadedFile | None = None,
    ) -> UploadReport:
        """Read a returned «MAESTRA»: the rows with a new cost become a request in review.

        With ``apply`` false nothing is stored (a simulation). A row with a problem is left out
        and listed; the good rows still load (2026-11-30). The references that are not active
        products of the supplier (named by SIESA) and the rows marked in «OBSERVACIONES»
        («DESCONTINUADO» …) are kept apart as supplier novelties. ``support`` (the supplier's
        letter or email) is optional and goes with the request; a simulation only checks its
        type and size.

        Raises:
            ForbiddenError: The caller does not manage the increases.
            InvalidInputError: Empty, too large or unreadable workbook, no new cost in it, or a
                support that cannot be kept.
            NotFoundError: The supplier has no active products.
        """

        await self._require_manager(principal)
        note = _clean_note(note)
        if support is not None and support.content:
            self._refuse_support(support)
        else:
            support = None
        if not content:
            raise InvalidInputError("El archivo está vacío")
        if len(content) > self.max_upload_bytes:
            raise InvalidInputError(
                f"El archivo pasa de {self.max_upload_bytes // (1024 * 1024)} MB"
            )
        code = (supplier_code or "").strip()
        items = await self._items(code)
        read = await asyncio.to_thread(self.reader.read, filename, content)
        if not read.lines and not read.issues and not read.notices:
            raise InvalidInputError("El archivo no trae ningún costo nuevo")
        if len(read.lines) > MAX_LINES:
            raise InvalidInputError(f"El archivo pasa de {MAX_LINES} referencias con costo nuevo")
        lines, issues, missing = self._lines(items, read.lines)
        drafts, inactive = await self._novelties(code, items, missing, read.notices)
        issues = [*read.issues, *issues, *inactive]
        issues.sort(key=lambda issue: issue.row_number)
        request_id = None
        recorded = 0
        if apply and lines:
            request_id = uuid4()
            stored = await self._store_support(principal, request_id, support) if support else None
            key = f"costs/increase-requests/{request_id}.xlsx"
            try:
                await self.storage.put_object(key, content, _XLSX)
            except Exception:
                if stored is not None:
                    await self._drop(stored.storage_key)
                raise
            request = replace(
                self._request(
                    principal,
                    code,
                    items,
                    FROM_TEMPLATE,
                    lines,
                    note,
                    filename or "maestra.xlsx",
                    key,
                    request_id,
                ),
                support=stored,
            )
            try:
                await self.repository.create(request)
            except Exception:
                await self._drop(key)
                if stored is not None:
                    await self._drop(stored.storage_key)
                raise
        if apply and drafts:
            recorded = await self.repository.record_novelties(
                code,
                supplier_name(items[0].supplier_label),
                drafts,
                request_id,
                filename or "maestra.xlsx",
                principal.email,
                self.today(),
                self.clock(),
            )
        return UploadReport(
            applied=request_id is not None or recorded > 0,
            supplier_code=code,
            rows_read=read.rows_read,
            lines=tuple(lines),
            issues=tuple(issues[:MAX_REPORTED_ISSUES]),
            request_id=request_id,
            novelties=tuple(drafts),
            novelties_recorded=recorded,
        )

    async def create(
        self,
        principal: Principal,
        supplier_code: str,
        inputs: Sequence[LineInput],
        note: str | None = None,
    ) -> IncreaseRequest:
        """A request typed by hand: a few references of one supplier.

        Raises:
            ForbiddenError: The caller does not manage the increases.
            InvalidInputError: No lines, too many, or a line with problems (all listed).
            NotFoundError: The supplier has no active products.
        """

        await self._require_manager(principal)
        note = _clean_note(note)
        if not inputs:
            raise InvalidInputError("Agrega al menos una referencia")
        if len(inputs) > MAX_LINES:
            raise InvalidInputError(f"Máximo {MAX_LINES} referencias por solicitud")
        code = (supplier_code or "").strip()
        items = await self._items(code)
        lines, issues, missing = self._lines(items, inputs)
        issues += [
            RowIssue(
                values.row_number or position + 1,
                values.sku,
                "La referencia no es un producto activo del proveedor",
            )
            for position, values in enumerate(missing)
        ]
        if issues:
            detail = "; ".join(f"{issue.sku or '-'}: {issue.problem}" for issue in issues[:20])
            raise InvalidInputError(f"Hay referencias con problemas: {detail}")
        request = self._request(principal, code, items, FROM_FORM, lines, note)
        await self.repository.create(request)
        return await self.get(request.id)

    # --- Reading ---

    async def page(
        self, status: str | None, supplier: str | None, page: int, size: int
    ) -> IncreaseRequestPage:
        """The requests, the latest first, with the counts by status.

        Raises:
            InvalidInputError: Unknown status or bad page.
        """

        if page < 1 or not 1 <= size <= MAX_PAGE_SIZE:
            raise InvalidInputError(f"Página inválida; el tamaño máximo es {MAX_PAGE_SIZE}")
        if status is not None and status not in REQUEST_STATUSES:
            raise InvalidInputError("Estado desconocido: en_revision, aprobada o rechazada")
        return await self.repository.page(status, (supplier or "").strip() or None, page, size)

    async def get(self, request_id: UUID) -> IncreaseRequest:
        """A request with its lines.

        Raises:
            NotFoundError: No such request.
        """

        request = await self.repository.get(request_id, with_lines=True)
        if request is None:
            raise NotFoundError("Solicitud no encontrada")
        return request

    async def file(self, request_id: UUID) -> tuple[str, bytes]:
        """The workbook the supplier returned.

        Raises:
            NotFoundError: No such request, or it was typed by hand.
        """

        request = await self.repository.get(request_id, with_lines=False)
        if request is None or not request.storage_key:
            raise NotFoundError("La solicitud no tiene archivo")
        return request.file_name or "maestra.xlsx", await self.storage.get_object(
            request.storage_key
        )

    # --- The notice («Comunicado») ---

    async def notice(
        self,
        request_ids: Sequence[UUID] = (),
        *,
        all_approved: bool = False,
        supplier: str | None = None,
        add_increment: bool = False,
    ) -> Notice:
        """The notice of the picked requests (or every approved one, of a supplier when
        given), to warn Comercial in time (2026-11-30):

        - one row per approved line, loaded in SIESA or not: its increase date, the day SIESA
          got it (empty while pending) and «Estado SIESA»;
        - one row per supplier novelty the requests reported («DESCONTINUADO» …), with the
          observation as «Analisis».

        «Precio Nuevo» is the «Lista 1» price the history keeps; with ``add_increment`` it is
        worked out again with the quoter's 0,4 % on the cost of the General lists (2026-12-09).

        Raises:
            InvalidInputError: Nothing picked, too many, or neither an approved line nor a
                novelty in them.
        """

        increment = await notice_increment(self.increment, add_increment)
        if all_approved:
            page = await self.repository.page(
                APPROVED, (supplier or "").strip() or None, 1, MAX_NOTICE_REQUESTS + 1
            )
            ids = [item.id for item in page.items]
        else:
            ids = list(dict.fromkeys(request_ids))
        if not ids:
            raise InvalidInputError("Elige al menos una solicitud aprobada")
        if len(ids) > MAX_NOTICE_REQUESTS:
            raise InvalidInputError(
                f"El comunicado lleva hasta {MAX_NOTICE_REQUESTS} solicitudes; filtra por proveedor"
            )
        requests = [await self.repository.get(request_id, with_lines=True) for request_id in ids]
        lines = [
            (request, line)
            for request in requests
            if request is not None and request.status == APPROVED
            for line in request.lines
            if line.accepted and line.ledger_id is not None
        ]
        history = await self.ledger.rows([line.ledger_id for _, line in lines])
        rows: list[NoticeRow] = []
        pending = 0
        for request, line in lines:
            loaded = history.get(line.ledger_id)
            loaded_on = loaded.system_updated_on if loaded else None
            if loaded_on is None:
                pending += 1
            change = (loaded.status if loaded else None) or line.change
            rows.append(
                NoticeRow(
                    increased_on=line.increased_on,
                    loaded_on=loaded_on,
                    state=LOADED if loaded_on else PENDING,
                    sku=line.sku,
                    supplier=_label(request.supplier_code, request.supplier_name),
                    description=line.description,
                    variation_pct=(
                        loaded.variation_pct
                        if loaded is not None and loaded.variation_pct is not None
                        else line.variation_pct
                    ),
                    analysis=CHANGE_LABELS.get(change or ""),
                    price=_notice_price(loaded, increment),
                )
            )
        novelties = await self.repository.novelties_for(
            request_ids=[request.id for request in requests if request is not None],
            kind=SUPPLIER,
            limit=MAX_NOTICE_NOVELTIES,
        )
        if not rows and not novelties:
            raise InvalidInputError(
                "Las solicitudes elegidas no tienen alzas aprobadas ni novedades del proveedor"
            )
        rows.sort(key=lambda row: (row.supplier or "", row.sku))
        rows += [_novelty_row(novelty) for novelty in novelties]
        content = await asyncio.to_thread(notice_workbook, rows)
        return Notice(
            notice_name(self.today()), content, len(rows), pending, len(novelties), increment
        )

    # --- Supplier novelties ---

    async def novelties(
        self, filters: SupplierNoveltyFilters, page: int, size: int
    ) -> SupplierNoveltyPage:
        """The supplier novelties, the last reported first, with the counts by kind.

        Raises:
            InvalidInputError: Unknown kind, a period that ends before it starts, or bad page.
        """

        if page < 1 or not 1 <= size <= NOVELTIES_MAX_PAGE:
            raise InvalidInputError(f"Página inválida; el tamaño máximo es {NOVELTIES_MAX_PAGE}")
        return await self.repository.novelties(self._novelty_filters(filters), page, size)

    @staticmethod
    def _novelty_filters(filters: SupplierNoveltyFilters) -> SupplierNoveltyFilters:
        if filters.kind is not None and filters.kind not in NOVELTY_KINDS:
            raise InvalidInputError("Tipo de novedad desconocido")
        if filters.since and filters.until and filters.since > filters.until:
            raise InvalidInputError("La fecha inicial es posterior a la final")
        observation = " ".join((filters.observation or "").upper().split()) or None
        return replace(
            filters,
            supplier=(filters.supplier or "").strip() or None,
            observation=observation,
            q=(filters.q or "").strip() or None,
        )

    async def novelties_notice(
        self, ids: Sequence[UUID] = (), filters: SupplierNoveltyFilters | None = None
    ) -> Notice:
        """A notice of supplier novelties only: the picked ones, or every one of the filters.

        Raises:
            InvalidInputError: Nothing picked or found, or too many.
        """

        if not ids and filters is None:
            raise InvalidInputError("Elige al menos una novedad")
        found = await self.repository.novelties_for(
            ids=list(dict.fromkeys(ids)),
            filters=None if ids else self._novelty_filters(filters or SupplierNoveltyFilters()),
            limit=MAX_NOTICE_NOVELTIES + 1,
        )
        if not found:
            raise InvalidInputError("No hay novedades para el comunicado")
        if len(found) > MAX_NOTICE_NOVELTIES:
            raise InvalidInputError(
                f"El comunicado lleva hasta {MAX_NOTICE_NOVELTIES} novedades; filtra por proveedor"
            )
        rows = [_novelty_row(novelty) for novelty in found]
        content = await asyncio.to_thread(notice_workbook, rows)
        return Notice(novelties_notice_name(self.today()), content, len(rows), 0, len(rows))

    # --- The supplier's support ---

    def _refuse_support(self, upload: UploadedFile) -> FileGuard:
        """The guard, once it takes the support's type and size."""

        if self.support_guard is None:
            raise InvalidInputError("Los soportes no están habilitados")
        reason = self.support_guard.refuse(upload.filename, len(upload.content), 0, 0)
        if reason:
            raise InvalidInputError(f"El soporte no se puede cargar: {reason}")
        return self.support_guard

    async def _store_support(
        self, principal: Principal, request_id: UUID, upload: UploadedFile
    ) -> SupportFile:
        """Clean the support (type, antivirus) and keep it in the area's folder of the bucket:
        ``areas/<area>/costos/alzas/<request>/``."""

        guard = self._refuse_support(upload)
        name, extension, content_type, data = await guard.clean(upload.filename, upload.content)
        key = f"areas/{self.area_slug}/costos/alzas/{request_id}/soporte-{uuid4()}.{extension}"
        await self.storage.put_object(key, data, content_type)
        return SupportFile(
            file_name=name,
            content_type=content_type,
            size_bytes=len(data),
            storage_key=key,
            uploaded_by=principal.email,
            uploaded_at=self.clock(),
        )

    async def attach_support(
        self, principal: Principal, request_id: UUID, upload: UploadedFile
    ) -> IncreaseRequest:
        """Attach the supplier's support to a request in review, replacing the one it had
        (a form typed by hand gets it this way).

        Raises:
            ForbiddenError: The caller does not manage the increases.
            NotFoundError: No such request.
            ConflictError: The request was decided.
            InvalidInputError: No file, or one that cannot be kept.
        """

        request = await self._open(principal, request_id)
        if not upload.content:
            raise InvalidInputError("Adjunta el soporte del alza")
        stored = await self._store_support(principal, request.id, upload)
        try:
            await self.repository.set_support(request.id, stored, self.clock())
        except Exception:
            await self._drop(stored.storage_key)
            raise
        if request.support is not None:
            await self._drop(request.support.storage_key)
        return await self.get(request.id)

    async def remove_support(self, principal: Principal, request_id: UUID) -> IncreaseRequest:
        """Take the support off a request in review.

        Raises:
            ForbiddenError: The caller does not manage the increases.
            NotFoundError: No such request, or it has no support.
            ConflictError: The request was decided.
        """

        request = await self._open(principal, request_id)
        if request.support is None:
            raise NotFoundError("La solicitud no tiene soporte")
        await self.repository.set_support(request.id, None, self.clock())
        await self._drop(request.support.storage_key)
        return await self.get(request.id)

    async def support(self, request_id: UUID) -> tuple[SupportFile, bytes]:
        """The request's support and its bytes.

        Raises:
            NotFoundError: No such request, or it has no support.
        """

        request = await self.repository.get(request_id, with_lines=False)
        if request is None or request.support is None:
            raise NotFoundError("La solicitud no tiene soporte")
        return request.support, await self.storage.get_object(request.support.storage_key)

    # --- Review ---

    async def _open(self, principal: Principal, request_id: UUID) -> IncreaseRequest:
        await self._require_manager(principal)
        request = await self.get(request_id)
        if request.status != IN_REVIEW:
            raise ConflictError("La solicitud ya fue decidida")
        return request

    async def update_line(
        self, principal: Principal, request_id: UUID, line_id: UUID, changes: LineChanges
    ) -> IncreaseRequest:
        """Correct a line in review, or leave it out (``accepted`` false).

        Raises:
            ForbiddenError: The caller does not manage the increases.
            NotFoundError: No such request or line.
            ConflictError: The request was decided.
            InvalidInputError: A value out of range.
        """

        request = await self._open(principal, request_id)
        line = next((item for item in request.lines if item.id == line_id), None)
        if line is None:
            raise NotFoundError("Línea no encontrada")
        observation = line.observation
        if changes.observation is not None:
            observation = " ".join(changes.observation.split()).upper()[:MAX_NOTE] or None
        values = LineInput(
            sku=line.sku,
            new_cost=changes.new_cost if changes.new_cost is not None else line.new_cost,
            increased_on=changes.increased_on
            if changes.increased_on is not None
            else line.increased_on,
            supplier_sku=line.supplier_sku,
            ean=line.ean,
            icui_pct=line.icui_pct,
            ibua=line.ibua,
            regular_discount_pct=(
                changes.regular_discount_pct
                if changes.regular_discount_pct is not None
                else line.regular_discount_pct
            ),
            regional=line.regional,
            public_price=(
                changes.public_price if changes.public_price is not None else line.public_price
            ),
            observation=observation,
            accepted=changes.accepted if changes.accepted is not None else line.accepted,
            row_number=line.row_number,
        )
        problems = _check_values(values)
        if problems:
            raise InvalidInputError("; ".join(problems))
        item = SupplierItem(
            sku=line.sku,
            supplier_sku=line.supplier_sku,
            ean=line.ean,
            nit=None,
            supplier_label=None,
            description=line.description,
            pack_factor=line.pack_factor,
            state="Activo",
            category=line.category,
            tax_group=line.tax_group,
            icui_pct=line.icui_pct,
            ibua=line.ibua,
            old_cost=line.old_cost,
            old_cost_with_tax=line.old_cost_with_tax,
        )
        await self.repository.update_line(
            request.id, build_line(line.id, item, values), self.clock()
        )
        return await self.get(request.id)

    async def approve(
        self, principal: Principal, request_id: UUID, note: str | None = None
    ) -> IncreaseRequest:
        """Approve a request: each accepted line becomes a row of the history of increases,
        without a SIESA date (the quoter takes it as pending), with the «Lista 1» margin and
        its price.

        Raises:
            ForbiddenError: The caller does not manage the increases.
            NotFoundError: No such request.
            ConflictError: Already decided.
            InvalidInputError: No accepted line, or one without increase date.
        """

        request = await self._open(principal, request_id)
        note = _clean_note(note)
        accepted = [line for line in request.lines if line.accepted]
        if not accepted:
            raise InvalidInputError("No hay líneas aceptadas para aprobar; rechaza la solicitud")
        undated = [line.sku for line in accepted if line.increased_on is None]
        if undated:
            raise InvalidInputError(f"Falta la fecha de incremento en: {', '.join(undated[:20])}")
        margins = await self.ledger.margins([line.sku for line in accepted])
        notified = request.created_at.astimezone(_BOGOTA).date()
        entries = []
        for line in accepted:
            margin = margins.get(line.sku)
            # NACIONAL is one row; a regional, its own; RESTO, one per regional it covers.
            regionals = (NATIONAL,) if line.regional == NATIONAL else line.regionals
            for regional in regionals:
                entries.append(
                    LedgerEntry(
                        line_id=line.id,
                        sku=line.sku,
                        notified_on=notified,
                        increased_on=line.increased_on,
                        supplier_sku=line.supplier_sku,
                        ean=line.ean,
                        icui_pct=line.icui_pct,
                        ibua=line.ibua,
                        old_cost=line.old_cost,
                        old_cost_with_tax=line.old_cost_with_tax,
                        new_cost=line.new_cost,
                        new_cost_with_tax=line.new_cost_with_tax,
                        variation_amount=line.variation_amount,
                        variation_pct=line.variation_pct,
                        status=line.change,
                        observations=self._observations(line),
                        margin_pct=margin,
                        price=list_price(line.new_cost_with_tax, margin),
                        regional=regional,
                    )
                )
        now = self.clock()
        ids = await self.ledger.record(entries, principal.email, now)
        await self.repository.decide(request.id, APPROVED, principal.email, now, note, ids)
        await self._announce_approval(principal, request, accepted)
        return await self.get(request.id)

    async def _announce_approval(
        self, principal: Principal, request: IncreaseRequest, accepted: Sequence[RequestLine]
    ) -> None:
        """Tell the areas TI routes ``costos.alza-aprobada`` to; a failure only logs, the
        approval is already stored."""

        if self.notifier is None:
            return
        supplier = request.supplier_name or request.supplier_code
        skus = len({line.sku for line in accepted})
        since = min(line.increased_on for line in accepted if line.increased_on is not None)
        products = "1 producto" if skus == 1 else f"{skus} productos"
        try:
            await self.notifier.notify(
                "costos.alza-aprobada",
                key=f"alza:{request.id}:aprobada",
                title=f"Alza de precios: {supplier}",
                summary=f"{products}, vigencia desde {since:%d/%m/%Y}",
                params={"request_id": str(request.id)},
                data={
                    "solicitud_id": str(request.id),
                    "proveedor_codigo": request.supplier_code,
                    "proveedor": supplier,
                    "productos": skus,
                    "vigencia_desde": since.isoformat(),
                },
                actor=principal,
            )
        except Exception:
            logger.warning(
                "Could not announce the approval of increase %s", request.id, exc_info=True
            )

    @staticmethod
    def _observations(line: RequestLine) -> str | None:
        parts = []
        if line.observation:
            parts.append(line.observation)
        if line.regular_discount_pct is not None:
            parts.append(f"Descuento regular {line.regular_discount_pct * 100:.2f} %")
        if line.public_price is not None:
            parts.append(f"PVP sin IVA {line.public_price:.2f}")
        if line.regional == REST:
            parts.append(f"{REST} ({', '.join(line.regionals)})")
        return " · ".join(parts) or None

    async def reject(
        self, principal: Principal, request_id: UUID, note: str | None
    ) -> IncreaseRequest:
        """Reject a request; it says why.

        Raises:
            ForbiddenError: The caller does not manage the increases.
            NotFoundError: No such request.
            ConflictError: Already decided.
            InvalidInputError: No reason given.
        """

        request = await self._open(principal, request_id)
        note = _clean_note(note)
        if not note:
            raise InvalidInputError("Escribe por qué se rechaza")
        await self.repository.decide(request.id, REJECTED, principal.email, self.clock(), note, {})
        return await self.get(request.id)

    async def _drop(self, key: str) -> None:
        try:
            await self.storage.delete_object(key)
        except Exception:
            logger.warning("Could not remove increase file %s", key)


__all__ = ["MAX_PAGE_SIZE", "IncreaseService", "LineChanges", "Notice"]
