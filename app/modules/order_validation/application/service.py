"""Use cases of the retained orders validator."""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from app.core.errors import (
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
)
from app.modules.identity.domain.principal import Principal
from app.modules.order_validation.domain import rules, vocabulary
from app.modules.order_validation.domain.catalog import Section, catalog
from app.modules.order_validation.domain.entities import (
    Batch,
    BatchPage,
    LineResult,
    ManualApproval,
    OrderLine,
    OrderPage,
    OrderPolicy,
    OrderView,
    StoredLine,
)
from app.modules.order_validation.domain.ports import (
    AgreementSource,
    BatchRepository,
    Calendar,
    InventorySource,
    ManagerPolicy,
    NegotiationSource,
    OrderFileReader,
    SellerTeamSource,
    SettlementSource,
)

logger = logging.getLogger(__name__)

MAX_PAGE_SIZE = 200
MAX_NOTE_LENGTH = 500
MAX_APPROVALS = 1000
MAX_THRESHOLD_POINTS = Decimal(20)
SORTS = ("attention", "file", "document_asc", "document_desc", "margin_asc", "margin_desc")
# The document number of a line read without one (``order_file``): it sorts last.
_NO_DOCUMENT = "(sin documento"
_DIGITS = re.compile(r"(\d+)")


def document_key(document: str) -> tuple[int, tuple[tuple[int, str], ...]]:
    """The sales consecutive of a document, to sort by (2026-11-23): the number of the PV
    (``PV-02592133`` is 2592133), whatever its prefix or leading zeros; then its natural
    order (digits as numbers, case ignored) to break a tie."""

    text = document.strip().casefold()
    numbers = _DIGITS.findall(text)
    parts = _DIGITS.split(text)
    natural = tuple((1, part.zfill(30)) if part.isdigit() else (0, part) for part in parts if part)
    return (int(numbers[-1]) if numbers else -1, natural)


def _by_document(orders: list[OrderView], descending: bool) -> list[OrderView]:
    """Orders by document number, ascending or descending; the ones read without a number go
    last either way, and a tie keeps the file order."""

    numbered = [order for order in orders if not order.document.startswith(_NO_DOCUMENT)]
    unnumbered = [order for order in orders if order.document.startswith(_NO_DOCUMENT)]
    by_file = sorted(numbered, key=lambda order: order.first.row_number)
    ordered = sorted(by_file, key=lambda order: document_key(order.document), reverse=descending)
    return ordered + unnumbered


def _by_margin(orders: list[OrderView], descending: bool) -> list[OrderView]:
    """Orders by their margin (the order's ``margin_pct``), lowest or highest first
    (2026-11-23); the ones without a margin go last either way, and a tie goes by the sales
    consecutive (ascending), then the file order."""

    with_margin = [order for order in orders if order.margin_pct is not None]
    without = [order for order in orders if order.margin_pct is None]
    tie = _by_document(with_margin, descending=False)
    position = {id(order): index for index, order in enumerate(tie)}
    ordered = sorted(
        tie,
        key=lambda order: (
            -order.margin_pct if descending else order.margin_pct,  # type: ignore[operator]
            position[id(order)],
        ),
    )
    return ordered + _by_document(without, descending=False)


def _same_number(document: str, term: str) -> bool:
    """A search written as the bare consecutive (``2592133``) finds ``PV-02592133``."""

    numbers = _DIGITS.findall(document)
    return bool(term.isdigit() and numbers and int(numbers[-1]) == int(term))


def _matches(order: OrderView, term: str) -> bool:
    """Free text over the document, the client and the supplier and SKU of any line. The
    bare consecutive finds its document too."""

    if _same_number(order.document, term):
        return True
    for item in order.lines:
        line = item.line
        for value in (
            line.document,
            line.customer_nit,
            line.customer_name,
            line.supplier_code,
            line.supplier_name,
            line.sku,
            line.description,
            line.salesperson,
        ):
            if value and term in value.lower():
                return True
    return False


def _seller(order: OrderView) -> str | None:
    """The order's salesperson as the file names it (its header line), spaces collapsed."""

    return " ".join((order.first.salesperson or "").split()) or None


def _order_key(order: OrderView) -> tuple[int, int, Decimal, int]:
    """Orders with a line that has no support first, then margin from lowest to highest."""

    margin = order.margin_pct if order.margin_pct is not None else Decimal("Infinity")
    return (
        0 if any(item.result.reason == "sin_acuerdo" for item in order.lines) else 1,
        0 if order.margin_pct is not None else 1,
        margin,
        order.first.row_number,
    )


def _attention_lines(order: OrderView) -> OrderView:
    """The same order with its lines in attention order (no support first, lowest margin)."""

    return replace(
        order,
        lines=sorted(order.lines, key=lambda item: rules.line_sort_key(item.line, item.result)),
    )


def _total(lines: Sequence[StoredLine]) -> Decimal | None:
    amounts = [
        item.line.unit_price * item.line.quantity
        for item in lines
        if item.line.unit_price is not None and item.line.quantity is not None
    ]
    return sum(amounts, Decimal(0)) if amounts else None


class OrderValidationService:
    """Upload retained orders files and check every line against the supports master."""

    def __init__(
        self,
        repository: BatchRepository,
        agreements: AgreementSource,
        reader: OrderFileReader,
        managers: ManagerPolicy,
        calendar: Calendar,
        max_upload_bytes: int,
        max_lines: int,
        policy: OrderPolicy = rules.DEFAULT_POLICY,
        inventory: InventorySource | None = None,
        settlements: SettlementSource | None = None,
        seller_teams: SellerTeamSource | None = None,
        negotiation: NegotiationSource | None = None,
    ) -> None:
        """Create the service.

        Args:
            repository (BatchRepository): Persistence of files, lines and results.
            agreements (AgreementSource): Supports, list margins and clients.
            reader (OrderFileReader): Reads the uploaded spreadsheet.
            managers (ManagerPolicy): Decides who may upload and re-validate.
            calendar (Calendar): Business-day clock, for lines with no order date.
            max_upload_bytes (int): Largest file accepted.
            max_lines (int): Most lines accepted per file.
            policy (OrderPolicy): Order-level limits (tolerance, points below target). The
                repository must count with the same one.
            inventory (InventorySource | None): Average cost and stock of each product in the
                warehouse of its line (2026-11-27). Without it, those rules do not act.
            settlements (SettlementSource | None): Which suppliers settle their supports at
                full value (2026-12-14); the rest count only what reached the customer, by
                price (2026-12-15).
                Without it every supplier counts in full, as before.
            seller_teams (SellerTeamSource | None): The sales team of each salesperson, for the
                team filter (2026-12-16). Without it the file has no teams.
            negotiation (NegotiationSource | None): «Umbral de negociación» of Ajuste de
                criterios (2026-12-21): a line that far under its target is ready at once.
                Without it, or when it does not answer, lines need their whole target.
        """

        self.repository = repository
        self.agreements = agreements
        self.reader = reader
        self.managers = managers
        self.calendar = calendar
        self.max_upload_bytes = max_upload_bytes
        self.max_lines = max_lines
        self.policy = policy
        self.inventory = inventory
        self.settlements = settlements
        self.seller_teams = seller_teams
        self.negotiation = negotiation

    async def _negotiation(self) -> Decimal:
        """The negotiation threshold in force; 0 (the whole target) when it cannot be read."""

        if self.negotiation is None:
            return Decimal(0)
        try:
            return await self.negotiation.negotiation_threshold()
        except Exception as exc:  # noqa: BLE001 - the validation goes on with the whole target
            logger.warning("order validation: negotiation threshold not read: %s", exc)
            return Decimal(0)

    async def _teams_of(self, orders: Sequence[OrderView], wanted: bool) -> dict[str, str]:
        """The team of each order of the file, by document. The teams are a filter: when the
        warehouse does not answer the page comes without them, unless a team was asked for."""

        if self.seller_teams is None:
            if wanted:
                raise DependencyUnavailableError("El filtro por equipo no está disponible")
            return {}
        try:
            by_seller = await self.seller_teams.teams(
                sorted({name for order in orders if (name := _seller(order))})
            )
        except DependencyUnavailableError:
            if wanted:
                raise
            return {}
        return {
            order.document: team
            for order in orders
            if (team := by_seller.get(rules.seller_key(_seller(order))))
        }

    async def _require_manager(self, principal: Principal) -> None:
        if not await self.managers.is_manager(principal):
            raise ForbiddenError("No tienes permiso para validar pedidos retenidos")

    async def can_manage(self, principal: Principal) -> bool:
        """Whether the caller may upload files and re-run validations (for UI gating)."""

        return await self.managers.is_manager(principal)

    # ------------------------------------------------------------ validation

    @staticmethod
    def _threshold(points: Decimal | None) -> Decimal | None:
        """Margin points as the fraction the rules use; `None` when not given."""

        if points is None:
            return None
        if not Decimal(0) <= points <= MAX_THRESHOLD_POINTS:
            raise InvalidInputError(
                f"El umbral debe estar entre 0 y {MAX_THRESHOLD_POINTS} puntos de margen"
            )
        return (points / 100).quantize(Decimal("0.000001"))

    @staticmethod
    def _scope(value: str | None) -> str | None:
        """Where the threshold acts, checked; `None` when not given."""

        if value is None:
            return None
        if value not in rules.THRESHOLD_SCOPES:
            raise InvalidInputError(
                f"El alcance del umbral debe ser uno de: {', '.join(rules.THRESHOLD_SCOPES)}"
            )
        return value

    async def _validate(self, lines: Sequence[OrderLine]) -> list[LineResult]:
        """Decide every line against the supports in force on its order date, and against the
        product's average cost and stock in the warehouse of its line."""

        codes = sorted({line.supplier_code for line in lines if line.supplier_code})
        skus = sorted({line.sku for line in lines if line.sku})
        nits = sorted({line.customer_nit for line in lines if line.customer_nit})
        keys = {key for line in lines if (key := rules.inventory_key(line))}
        stock = await self.inventory.inventory(sorted(keys)) if self.inventory and keys else {}
        grouped = rules.by_supplier(await self.agreements.agreements(codes, skus, nits))
        products = await self.agreements.products(skus)
        customers = await self.agreements.customers(nits)
        full = await self.settlements.full_support_suppliers() if self.settlements else None
        negotiation = await self._negotiation()
        today = self.calendar.today()
        return [
            rules.decide(
                line,
                [*grouped.get(line.supplier_code, []), *grouped.get(None, [])],
                customers.get(line.customer_nit or ""),
                products.get(line.sku or ""),
                today,
                stock.get(key) if (key := rules.inventory_key(line)) else None,
                full_support=full is None or (line.supplier_code or "") in full,
                negotiation=negotiation,
            )
            for line in lines
        ]

    async def upload(
        self,
        principal: Principal,
        filename: str | None,
        content: bytes,
        threshold_points: Decimal | None = None,
        threshold_scope: str | None = None,
    ) -> Batch:
        """Read a retained orders file, validate every line and keep the result.

        Args:
            principal (Principal): The caller; must be a manager.
            filename (str | None): Name of the uploaded file (``.xlsx`` or ``.csv``).
            content (bytes): The file; one byte over the limit is enough to reject it.
            threshold_points (Decimal | None): Margin points an order may fall short by and still
                be released (0.5 releases an order at 19,5 % against a 20 % target).
            threshold_scope (str | None): ``pedido`` (default: the order margin) or ``item``
                (each line's margin).

        Returns:
            Batch: The stored file with its counts.

        Raises:
            ForbiddenError: If the caller is not a manager.
            InvalidInputError: If the file is empty, too big, not a spreadsheet, lacks the
                required columns or has too many lines.
        """

        await self._require_manager(principal)
        name = (filename or "").strip()
        if not name:
            raise InvalidInputError("El archivo no tiene nombre")
        if not content:
            raise InvalidInputError("El archivo está vacío")
        if len(content) > self.max_upload_bytes:
            limit = self.max_upload_bytes // (1024 * 1024)
            raise InvalidInputError(f"El archivo supera el máximo de {limit} MB")
        lines = self.reader.read(name, content)
        if not lines:
            raise InvalidInputError("El archivo no tiene líneas de pedido")
        if len(lines) > self.max_lines:
            raise InvalidInputError(f"El archivo supera el máximo de {self.max_lines} líneas")
        threshold = self._threshold(threshold_points) or Decimal(0)
        scope = self._scope(threshold_scope) or rules.SCOPE_ORDER
        results = await self._validate(lines)
        return await self.repository.create(
            uuid4(),
            name[:255],
            principal.email,
            datetime.now(UTC),
            list(zip(lines, results, strict=True)),
            threshold,
            scope,
        )

    async def revalidate(
        self,
        principal: Principal,
        batch_id: UUID,
        threshold_points: Decimal | None = None,
        threshold_scope: str | None = None,
    ) -> Batch:
        """Check a stored file again against the supports and margins as they are now.

        Args:
            principal (Principal): The caller; must be a manager.
            batch_id (UUID): The stored file.
            threshold_points (Decimal | None): New margin threshold in points; the stored one
                is kept when omitted. Manual approvals are kept either way.
            threshold_scope (str | None): New scope (``pedido`` or ``item``); the stored one is
                kept when omitted.

        Raises:
            ForbiddenError: If the caller is not a manager.
            NotFoundError: If the file does not exist.
            InvalidInputError: If the threshold is out of range.
        """

        await self._require_manager(principal)
        batch = await self.repository.get(batch_id)
        if batch is None:
            raise NotFoundError("Validación no encontrada")
        given = self._threshold(threshold_points)
        threshold = batch.margin_threshold if given is None else given
        scope = self._scope(threshold_scope) or batch.threshold_scope
        stored = await self.repository.lines(batch_id)
        results = await self._validate([item.line for item in stored])
        return await self.repository.save_results(
            batch_id,
            [(item.id, result) for item, result in zip(stored, results, strict=True)],
            principal.email,
            datetime.now(UTC),
            threshold,
            scope,
        )

    async def set_threshold(
        self,
        principal: Principal,
        batch_id: UUID,
        threshold_points: Decimal,
        threshold_scope: str | None = None,
    ) -> Batch:
        """Save the margin threshold of a file, and where it acts, and recount its orders;
        lines are not re-checked.

        The threshold never changes a line's own result: only which orders are released (and,
        with ``item``, which lines reach their target with it). Manual approvals are kept. The
        stored scope is kept when ``threshold_scope`` is omitted.

        Raises:
            ForbiddenError: If the caller is not a manager.
            NotFoundError: If the file does not exist.
            InvalidInputError: If the threshold or the scope is out of range.
        """

        await self._require_manager(principal)
        threshold = self._threshold(threshold_points) or Decimal(0)
        scope = self._scope(threshold_scope)
        if scope is None:
            scope = (await self.get_batch(batch_id)).threshold_scope
        batch = await self.repository.set_threshold(batch_id, threshold, scope)
        if batch is None:
            raise NotFoundError("Validación no encontrada")
        return batch

    async def approve(
        self,
        principal: Principal,
        batch_id: UUID,
        documents: Sequence[str],
        note: str | None = None,
    ) -> Batch:
        """Mark orders as released, pending or ready alike, all or nothing.

        The mark belongs to the order: its lines keep their own result, and
        re-validating the file keeps the mark.

        Raises:
            ForbiddenError: If the caller is not a manager.
            NotFoundError: If the file does not exist or a document is not in it.
            ConflictError: If one of the orders is already released.
            InvalidInputError: If no document is sent or the note is too long.
        """

        await self._require_manager(principal)
        wanted = list(dict.fromkeys(item.strip() for item in documents if item and item.strip()))
        if not wanted:
            raise InvalidInputError("Indica al menos un pedido para marcar como liberado")
        text = " ".join((note or "").split()) or None
        if text and len(text) > MAX_NOTE_LENGTH:
            raise InvalidInputError(f"La nota admite máximo {MAX_NOTE_LENGTH} caracteres")
        batch = await self.get_batch(batch_id)
        orders = {
            order.document: order
            for order in await self._orders_of(
                batch_id, batch.margin_threshold, batch.threshold_scope
            )
        }
        missing = [document for document in wanted if document not in orders]
        if missing:
            raise NotFoundError(f"Pedidos que no están en el archivo: {', '.join(missing)}")
        settled = [
            document for document in wanted if orders[document].status == vocabulary.RELEASED
        ]
        if settled:
            raise ConflictError(
                f"Estos pedidos ya están liberados: {', '.join(settled)}; no se marcó ninguno"
            )
        now = datetime.now(UTC)
        return await self.repository.approve(
            batch_id,
            [ManualApproval(document, principal.email, now, text) for document in wanted],
        )

    async def remove_approval(self, principal: Principal, batch_id: UUID, document: str) -> None:
        """Undo a release mark; the order goes back to what the validation says.

        Raises:
            ForbiddenError: If the caller is not a manager.
            NotFoundError: If the order is not marked as released.
        """

        await self._require_manager(principal)
        if not await self.repository.remove_approval(batch_id, document.strip()):
            raise NotFoundError("El pedido no está marcado como liberado")

    async def delete(self, principal: Principal, batch_id: UUID) -> None:
        """Delete a file with its lines and approvals.

        Raises:
            ForbiddenError: If the caller is not a manager.
            NotFoundError: If the file does not exist.
        """

        await self._require_manager(principal)
        if not await self.repository.delete(batch_id):
            raise NotFoundError("Validación no encontrada")

    # --------------------------------------------------------------- queries

    async def _orders_of(
        self, batch_id: UUID, threshold: Decimal, scope: str = rules.SCOPE_ORDER
    ) -> list[OrderView]:
        """Every order of a file in file order.

        An order a person marked is released (`release_basis` is `manual`). Otherwise it is
        ready when all its lines are or when the margin `threshold` releases it, on the order
        margin or on each line's (`scope`).
        """

        by_item = scope == rules.SCOPE_ITEM

        approvals = await self.repository.approvals(batch_id)
        documents: dict[str, list[StoredLine]] = {}
        for item in await self.repository.lines(batch_id):
            documents.setdefault(item.line.document, []).append(item)
        orders = []
        for document, lines in documents.items():
            pairs = [(item.line, item.result) for item in lines]
            margin, required = rules.order_margins(pairs)
            basis = rules.release_basis(pairs, document in approvals, threshold, self.policy, scope)
            orders.append(
                OrderView(
                    document=document,
                    status=(
                        vocabulary.RELEASED
                        if document in approvals
                        else vocabulary.READY
                        if basis
                        else vocabulary.PENDING
                    ),
                    lines=lines,
                    total_amount=_total(lines),
                    manual_approval=approvals.get(document),
                    margin_pct=margin,
                    required_margin_pct=required,
                    file_margin_pct=rules.file_margin(pairs),
                    margin_with_threshold_pct=(
                        margin + threshold
                        if margin is not None and threshold > 0 and not by_item
                        else None
                    ),
                    release_basis=basis,
                    released_by_threshold=(
                        basis == rules.RELEASE_ITEM_THRESHOLD
                        or (
                            basis == rules.RELEASE_ORDER_MARGIN
                            and not by_item
                            and rules.needs_threshold(margin, required)
                        )
                    ),
                    threshold_lines=frozenset(
                        item.id
                        for item in lines
                        if by_item
                        and rules.line_meets_with_threshold(
                            item.line, item.result, threshold, self.policy
                        )
                    ),
                    has_liquor_tax=any(item.result.liquor_tax for item in lines),
                    discount_pct=rules.order_discount(item.line for item in lines),
                    alerts=rules.order_alerts(pairs, self.policy),
                    line_margins={
                        item.id: rules.line_margin(item.line, item.result) for item in lines
                    },
                    line_alerts={
                        item.id: rules.line_alerts(item.line, item.result, self.policy)
                        for item in lines
                    },
                )
            )
        return orders

    async def list_batches(self, page: int = 1, size: int = 20) -> BatchPage:
        """Uploaded files, newest first."""

        self._bounds(page, size)
        return await self.repository.list(page, size)

    async def get_batch(self, batch_id: UUID) -> Batch:
        """One uploaded file with its counts."""

        batch = await self.repository.get(batch_id)
        if batch is None:
            raise NotFoundError("Validación no encontrada")
        return batch

    async def orders(
        self,
        batch_id: UUID,
        *,
        status: str | None = None,
        reason: str | None = None,
        q: str | None = None,
        operation_center: str | None = None,
        salesperson: str | None = None,
        teams: Sequence[str] | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        margin_threshold_points: Decimal | None = None,
        threshold_scope: str | None = None,
        sort: str = "attention",
        page: int = 1,
        size: int = 50,
    ) -> OrderPage:
        """The orders of a file, each with its lines.

        Args:
            batch_id (UUID): The uploaded file.
            status (str | None): Only orders ready for release or pending.
            reason (str | None): Only orders with at least one line for this reason.
            q (str | None): Free text over document, client, supplier and SKU.
            operation_center (str | None): Only the orders of this operation center
                (C.O. factura, the order header's).
            salesperson (str | None): Only the orders of this salesperson (the order header's
                «Nombre vendedor cliente», exactly as ``salespeople`` lists it; case and spaces
                are ignored).
            teams (Sequence[str] | None): Only the orders of the salespeople of these sales
                teams (the reps master's team, as ``teams`` lists them; case and spaces are
                ignored, 2026-12-16).
            date_from (date | None): Only the orders dated on or after this day (the order
                header's date, 2026-11-27); an order without a date is left out.
            date_to (date | None): Only the orders dated on or before this day.
            margin_threshold_points (Decimal | None): Try another margin threshold, in points,
                without saving it: statuses, counts and margins come out as if the file had it.
                The saved threshold is used when omitted.
            threshold_scope (str | None): Try the threshold on the order (``pedido``) or on each
                line (``item``) without saving it; the saved scope when omitted.
            sort (str): `attention` (default) puts the orders and lines with no support first,
                then by margin from lowest to highest; `file` keeps the file order.
            page (int): 1-based page.
            size (int): Page size, up to :data:`MAX_PAGE_SIZE`.

        Returns:
            OrderPage: The page, plus the order count per status before filtering by it.
        """

        self._bounds(page, size)
        if status is not None and status not in vocabulary.ORDER_STATUSES:
            raise InvalidInputError(
                f"status debe ser uno de: {', '.join(vocabulary.ORDER_STATUSES)}"
            )
        if reason is not None and reason not in vocabulary.REASONS:
            raise InvalidInputError(f"reason debe ser uno de: {', '.join(vocabulary.REASONS)}")
        if sort not in SORTS:
            raise InvalidInputError(f"sort debe ser uno de: {', '.join(SORTS)}")
        if date_from and date_to and date_from > date_to:
            raise InvalidInputError("La fecha inicial no puede ser posterior a la final")
        batch = await self.get_batch(batch_id)
        tried = self._threshold(margin_threshold_points)
        threshold = batch.margin_threshold if tried is None else tried
        scope = self._scope(threshold_scope) or batch.threshold_scope

        orders = await self._orders_of(batch_id, threshold, scope)
        # Whether the threshold releases anything is a fact of the file, not of the search.
        threshold_released = sum(1 for order in orders if order.released_by_threshold)
        # The centers of the whole file, so the filter always offers all of them.
        centers = Counter(center for order in orders if (center := order.first.operation_center))
        sellers = Counter(name for order in orders if (name := _seller(order)))
        team_filter = {key for team in teams or () if (key := rules.seller_key(team))}
        order_teams = await self._teams_of(orders, bool(team_filter))
        team_counts = Counter(order_teams.values())
        dates = [day for order in orders if (day := order.first.order_date)]
        if date_from or date_to:
            orders = [
                order
                for order in orders
                if (day := order.first.order_date) is not None
                and (date_from is None or day >= date_from)
                and (date_to is None or day <= date_to)
            ]
        term = " ".join((q or "").lower().split())
        if term:
            orders = [order for order in orders if _matches(order, term)]
        center_filter = (operation_center or "").strip()
        if center_filter:
            orders = [order for order in orders if order.first.operation_center == center_filter]
        seller_filter = " ".join((salesperson or "").split()).casefold()
        if seller_filter:
            orders = [
                order for order in orders if (_seller(order) or "").casefold() == seller_filter
            ]
        if team_filter:
            orders = [
                order
                for order in orders
                if rules.seller_key(order_teams.get(order.document)) in team_filter
            ]
        if reason:
            orders = [
                order
                for order in orders
                if any(item.result.reason == reason for item in order.lines)
            ]
        counts = {value: 0 for value in vocabulary.ORDER_STATUSES}
        for order in orders:
            counts[order.status] += 1
        if status:
            orders = [order for order in orders if order.status == status]
        if sort == "attention":
            orders = [_attention_lines(order) for order in sorted(orders, key=_order_key)]
        elif sort in ("document_asc", "document_desc"):
            orders = _by_document(orders, descending=sort == "document_desc")
        elif sort in ("margin_asc", "margin_desc"):
            orders = _by_margin(orders, descending=sort == "margin_desc")
        start = (page - 1) * size
        items = orders[start : start + size]
        return OrderPage(
            items=items,
            total=len(orders),
            page=page,
            size=size,
            counts=counts,
            threshold_released_count=threshold_released,
            operation_centers=tuple(sorted(centers.items())),
            salespeople=tuple(sorted(sellers.items(), key=lambda item: item[0].casefold())),
            teams=tuple(sorted(team_counts.items(), key=lambda item: item[0].casefold())),
            order_teams={
                order.document: team for order in items if (team := order_teams.get(order.document))
            },
            first_date=min(dates, default=None),
            last_date=max(dates, default=None),
        )

    def rule_catalog(self) -> tuple[Section, ...]:
        """The rules the validator applies, with the values in force, for people to read."""

        return catalog(self.policy)

    @staticmethod
    def catalogs() -> dict[str, list[dict[str, str]]]:
        """Statuses and reasons with the labels the screens show."""

        return {
            "statuses": [
                {"value": value, "label": vocabulary.STATUS_LABELS[value]}
                for value in vocabulary.ORDER_STATUSES
            ],
            "reasons": [
                {
                    "value": value,
                    "label": vocabulary.REASON_LABELS[value],
                    "status": (
                        vocabulary.READY
                        if value in vocabulary.READY_REASONS
                        else vocabulary.PENDING
                    ),
                }
                for value in vocabulary.REASONS
            ],
            "alerts": [
                {"value": value, "label": vocabulary.ALERT_LABELS[value]}
                for value in vocabulary.ALERTS
            ],
        }

    @staticmethod
    def _bounds(page: int, size: int) -> None:
        if page < 1:
            raise InvalidInputError("La página debe ser mayor o igual a 1")
        if not 1 <= size <= MAX_PAGE_SIZE:
            raise InvalidInputError(f"El tamaño debe estar entre 1 y {MAX_PAGE_SIZE}")


__all__ = ["MAX_PAGE_SIZE", "SORTS", "OrderValidationService"]
