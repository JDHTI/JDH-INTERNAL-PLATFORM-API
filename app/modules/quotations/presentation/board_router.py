"""Endpoints of the board of Listas principales (``/price-list-updates/main``): every main list
in one table. Included before ``list_router`` so ``/main/...`` is never taken for an id."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.jobs.domain.entities import JobRun
from app.modules.quotations.application.list_review import StockTotal
from app.modules.quotations.application.main_board import BoardEdit, MainBoardService, PriceInput
from app.modules.quotations.application.service import Skipped
from app.modules.quotations.domain.board import (
    MAX_KEYS,
    MAX_PAGE_SIZE,
    BoardFilter,
    BoardKey,
    BoardRow,
)
from app.modules.quotations.domain.vocabulary import WARNING_LABELS
from app.modules.quotations.presentation.router import (
    LineResponse,
    ReviewStatus,
    SkippedResponse,
    WarningResponse,
    _line,
)

router = APIRouter()
_GATE = Depends(require_permission("listas-principales"))
_service = Depends(Provide[ApplicationContainer.v1_container.main_board_service])
_principal = Depends(get_current_principal)

Chip = Literal[
    "sin_marcar",
    "por_validar",
    "validada",
    "cargada",
    "alza",
    "objetivo",
    "encima",
    "alerta",
    "bajo_umbral",
    "no_aplicada",
]
Trend = Literal["sube", "baja", "estable", "transicion"]
Sort = Literal[
    "lista", "sku", "precio_actual", "margen_actual", "precio_nuevo", "variacion", "existencia"
]


class BoardListResponse(BaseModel):
    code: str
    name: str | None
    # ``None`` until the list is built on the board.
    quotation_id: UUID | None
    built_at: datetime | None
    line_count: int
    # Rows of each review state: ``sin_marcar``, ``por_validar``, ``validada``, ``cargada``;
    # ``por_asignar`` (2026-12-02): the ones pending to be assigned to the list; and
    # ``no_aplicada`` (2026-12-17): loaded ones whose price SIESA does not have.
    counts: dict[str, int]
    warnings: list[WarningResponse]
    # The warehouses whose stock the board reads for the list (2026-11-26).
    warehouses: list[str] = []


class SyncListResponse(BaseModel):
    code: str
    status: Literal["ok", "error"]
    line_count: int | None = None
    error: str | None = None


class SyncResponse(BaseModel):
    """The latest sync of the main lists (background job ``main-lists-sync``)."""

    id: UUID
    status: Literal["queued", "running", "success", "partial", "failed"]
    # ``dwh`` (the day's supply load), ``scheduled`` (daily fallback), ``manual`` or ``startup``.
    trigger: str
    triggered_by: str | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None
    lists: list[SyncListResponse]


class BoardOverviewResponse(BaseModel):
    lists: list[BoardListResponse]
    suppliers: list[str]
    categories: list[str]
    sync: SyncResponse | None = None
    # False when the background worker is off: the sync cannot run.
    sync_enabled: bool = False
    # Every warehouse of the main lists, in list order: the options of the warehouse filter.
    warehouses: list[str] = []
    # The least change of the current price that makes a row «sube» or «baja» (0.01 is 1 %,
    # Ajuste de criterios ``umbral_variacion_listas``): less is «estable».
    variation_threshold: Decimal = Decimal("0.01")


class WarehouseStockResponse(BaseModel):
    warehouse: str
    warehouse_name: str | None
    on_hand: Decimal
    available: Decimal | None


class IncreaseResponse(BaseModel):
    """The SKU's latest supplier price increase (2026-12-02): when, how much and why."""

    increased_on: date | None
    notified_on: date | None
    old_cost: Decimal | None
    new_cost: Decimal | None
    variation_pct: Decimal | None
    # ``subio``, ``bajo`` or ``estable``.
    status: str | None
    # The workbook's «Observaciones»; ``None`` when nobody wrote one.
    reason: str | None
    # SIESA does not have the new cost yet.
    pending: bool
    # ``libro`` (the area's workbook) or ``solicitud`` (a supplier's request in Costos).
    source: str


class BoardRowResponse(LineResponse):
    """A SKU on one main list, with the update it lives in and its stock."""

    quotation_id: UUID
    quotation_version: int
    price_list_id: str
    price_list_name: str | None
    # In the list's warehouses; ``None`` without stock (or in an edit's answer, which does
    # not read it).
    stock_on_hand: Decimal | None = None
    stock_available: Decimal | None = None
    # Warehouses with stock behind ``stock_on_hand``.
    stock_warehouses: int = 0
    # The stock in each of the list's warehouses with some, the largest first (2026-11-26).
    # With a warehouse filter, ``stock_on_hand`` is the sum of the chosen ones; this keeps all.
    stock_by_warehouse: list[WarehouseStockResponse] = []
    # The SKU's latest supplier price increase, if it has one (2026-12-02).
    increase: IncreaseResponse | None = None
    # Loaded, and the list's current price (SIESA's, synced on or after the activation date)
    # is not the loaded one (2026-12-17). Putting a price again takes it back to the staging.
    not_applied: bool = False


class BoardPageResponse(BaseModel):
    items: list[BoardRowResponse]
    total: int
    page: int
    size: int
    counts: dict[str, int]
    # False when the warehouse did not answer the stock of rows the sync had not read.
    stock_read: bool


class BoardKeyModel(BaseModel):
    quotation_id: UUID
    sku: str = Field(min_length=1, max_length=50)


class PriceChange(BoardKeyModel):
    # ``None`` clears the new price.
    new_price: Decimal | None = Field(default=None, gt=0)


class PricesRequest(BaseModel):
    changes: list[PriceChange] = Field(min_length=1, max_length=MAX_KEYS)


class ApplyRequest(BaseModel):
    keys: list[BoardKeyModel] = Field(min_length=1, max_length=MAX_KEYS)
    mode: Literal["optimo", "minimo", "limpiar"]


class ReviewRequest(BaseModel):
    keys: list[BoardKeyModel] = Field(min_length=1, max_length=MAX_KEYS)
    status: ReviewStatus


class NoteRequest(BoardKeyModel):
    note: str | None = Field(default=None, max_length=2000)


class ActionResponse(BaseModel):
    done: int
    skipped: list[SkippedResponse]
    # The rows written, as they are now (prices and review; not the bulk prices).
    rows: list[BoardRowResponse] = []


def _row(row: BoardRow, stock: StockTotal | None = None) -> BoardRowResponse:
    # The line already carries its own stock; the board's comes from the list's
    # warehouses and replaces it, so it is left out of the spread.
    line = _line(row.line, "changed").model_dump(exclude={"stock_on_hand", "stock_available"})
    return BoardRowResponse(
        **line,
        quotation_id=row.quotation_id,
        quotation_version=row.quotation_version,
        price_list_id=row.price_list_id,
        price_list_name=row.price_list_name,
        stock_on_hand=stock.on_hand if stock else None,
        stock_available=stock.available if stock else None,
        stock_warehouses=stock.warehouses if stock else 0,
        stock_by_warehouse=[
            WarehouseStockResponse(
                warehouse=item.warehouse,
                warehouse_name=item.warehouse_name,
                on_hand=item.on_hand,
                available=item.available,
            )
            for item in row.stock_by_warehouse
        ],
        increase=(
            IncreaseResponse(
                increased_on=row.increase.increased_on,
                notified_on=row.increase.notified_on,
                old_cost=row.increase.old_cost,
                new_cost=row.increase.new_cost,
                variation_pct=row.increase.variation_pct,
                status=row.increase.status,
                reason=row.increase.reason,
                pending=row.increase.pending,
                source=row.increase.source,
            )
            if row.increase
            else None
        ),
        not_applied=row.not_applied,
    )


def _action(edit: BoardEdit, rows: bool = True) -> ActionResponse:
    return ActionResponse(
        done=edit.done,
        skipped=_skipped(edit.skipped),
        rows=[_row(row) for row in edit.rows] if rows else [],
    )


def _filter(
    lists: list[str] | None,
    q: str | None,
    suppliers: list[str] | None,
    categories: list[str] | None,
    chip: str | None,
    sort: str,
    desc: bool,
    trend: str | None = None,
    without_list_price: bool = False,
    in_stock: bool = True,
    warehouses: list[str] | None = None,
    not_listed: bool = False,
    exclude_suppliers: list[str] | None = None,
    exclude_categories: list[str] | None = None,
) -> BoardFilter:
    return BoardFilter(
        exclude_suppliers=tuple(exclude_suppliers or ())[:200],
        exclude_categories=tuple(exclude_categories or ())[:200],
        warehouses=tuple(
            dict.fromkeys(code.strip().upper() for code in warehouses or () if code.strip())
        )[:30],
        lists=tuple(dict.fromkeys(code.strip() for code in lists or () if code.strip()))[:20],
        q=(q or "").strip() or None,
        suppliers=tuple(suppliers or ())[:200],
        categories=tuple(categories or ())[:200],
        chip=chip,
        trend=trend,
        without_list_price=without_list_price,
        not_listed=not_listed,
        in_stock=in_stock,
        sort=sort,
        descending=desc,
    )


def _skipped(items: tuple[Skipped, ...]) -> list[SkippedResponse]:
    return [SkippedResponse(sku=item.sku, reason=item.reason) for item in items]


ListsQuery = Annotated[list[str] | None, Query()]
TextsQuery = Annotated[list[str] | None, Query()]


@router.get(
    "/main",
    dependencies=[_GATE],
    response_model=BoardOverviewResponse,
    summary="The main lists on the board",
)
@inject
async def overview(
    principal: Principal = _principal,
    service: MainBoardService = _service,
) -> BoardOverviewResponse:
    """Every main list, with its update's counts once built, and the filter options."""

    result = await service.overview(principal)
    return BoardOverviewResponse(
        lists=[
            BoardListResponse(
                code=item.code,
                name=item.name,
                quotation_id=item.quotation_id,
                built_at=item.built_at,
                line_count=item.line_count,
                counts=item.counts,
                warnings=[
                    WarningResponse(code=code, label=WARNING_LABELS.get(code, code))
                    for code in item.warnings
                ],
                warehouses=list(item.warehouses),
            )
            for item in result.lists
        ],
        suppliers=list(result.suppliers),
        categories=list(result.categories),
        sync=_sync(result.sync),
        sync_enabled=result.sync_enabled,
        warehouses=list(result.warehouses),
        variation_threshold=result.variation,
    )


def _sync(run: JobRun | None) -> SyncResponse | None:
    if run is None:
        return None
    return SyncResponse(
        id=run.id,
        status=run.status.value,  # type: ignore[arg-type]
        trigger=run.trigger.value,
        triggered_by=run.triggered_by,
        queued_at=run.queued_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        error=run.error,
        lists=[
            SyncListResponse(
                code=str(item.get("code", "")),
                status="ok" if item.get("status") == "ok" else "error",
                line_count=item.get("line_count"),
                error=item.get("error"),
            )
            for item in (run.detail or {}).get("lists", [])
        ],
    )


@router.post(
    "/main/sync",
    dependencies=[_GATE],
    response_model=SyncResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Sync every main list with the day's loads",
)
@inject
async def sync(
    principal: Principal = _principal,
    service: MainBoardService = _service,
) -> SyncResponse:
    """Queues the background job that builds or refreshes the 14 lists (new prices, reviews
    and notes kept). It also runs by itself when the DWH finishes the supply load. 409 when
    the worker is off or a sync is already queued or running."""

    return _sync(await service.sync(principal))  # type: ignore[return-value]


@router.get(
    "/main/rows",
    dependencies=[_GATE],
    response_model=BoardPageResponse,
    summary="A page of the board",
)
@inject
async def rows(
    lists: ListsQuery = None,
    q: str | None = Query(default=None, max_length=120),
    suppliers: TextsQuery = None,
    categories: TextsQuery = None,
    chip: Chip | None = None,
    trend: Trend | None = None,
    without_list_price: bool = False,
    not_listed: bool = False,
    in_stock: bool = True,
    warehouses: TextsQuery = None,
    sort: Sort = "lista",
    desc: bool = False,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=100, ge=1, le=MAX_PAGE_SIZE),
    exclude_suppliers: TextsQuery = None,
    exclude_categories: TextsQuery = None,
    principal: Principal = _principal,
    service: MainBoardService = _service,
) -> BoardPageResponse:
    """Rows of every main list (or the chosen ``lists``), filtered and sorted.

    ``trend`` (2026-11-26): ``sube`` when the current price is under the floor by at least
    ``variation_threshold`` of ``GET /main`` (2026-12-11, 1 % unless BI changes it); the floor
    is the row's minimum price (2026-12-02): the highest cost at the minimum margin, net of the
    supplier's support. A row without a current price or a minimum price is in none. The
    «alza» chip is ``sube``. At or over the floor (2026-12-09): ``transicion`` when the price
    would go down but waits for an old dearer lot (``cost_transition``: the inventory cost
    more than ``QUOTATIONS_COST_CONVERGENCE_PCT`` over the quotation), its suggestion keeps
    the current price; else ``baja`` when the margin with support is more than half a point
    over the target (the «encima» chip) and the optimal price is at least the threshold under
    the current one; else ``estable`` (a row under the floor by less than the threshold
    too). Each row brings ``increase``, the
    SKU's latest supplier price increase (date, costs, variation and reason).
    The ``bajo_umbral`` chip (2026-12-14) keeps the rows not loaded whose new price moves the
    current one less than ``variation_threshold`` either way; they can still be validated and
    loaded. The ``no_aplicada`` chip (2026-12-17) keeps the loaded rows whose current price is
    not the loaded one once the list was synced after the load and on or after its activation
    date (``not_applied`` on each row): SIESA did not take it. Putting a price on one again,
    even the same, takes it back to «Por cargar».
    ``without_list_price`` keeps only the rows on the list without a price. ``not_listed``
    (2026-12-02) keeps only the rows pending to be assigned to their list: active SKUs in
    stock in one of the list's warehouses that the list does not carry (added lines, priced
    and loaded like any other). ``in_stock`` (default ``true``) leaves out what the sync read
    without stock; ``false`` shows it too. ``counts`` has the rows of each chip (under every
    filter but the chip), of ``sube``, ``baja``, ``estable``, ``transicion``, ``sin_precio`` and
    ``por_asignar`` (one group, under every filter but the trend, ``without_list_price`` and
    ``not_listed``), and
    ``todos``; every count follows ``in_stock``.

    ``warehouses`` (2026-11-26, the warehouses of ``GET /main``): only the lists that have
    one of them and, with ``in_stock``, the rows with stock in one of them; the stock shown
    (and sorted by ``existencia``) is theirs. ``stock_by_warehouse`` breaks down every row.

    ``exclude_suppliers`` and ``exclude_categories`` (2026-12-11, «todos menos»): leave those
    out; a row without a supplier or a category stays. With ``suppliers`` (or ``categories``)
    both apply."""

    result = await service.rows(
        principal,
        _filter(
            lists,
            q,
            suppliers,
            categories,
            chip,
            sort,
            desc,
            trend,
            without_list_price,
            in_stock,
            warehouses,
            not_listed,
            exclude_suppliers,
            exclude_categories,
        ),
        page,
        size,
    )
    return BoardPageResponse(
        items=[
            _row(row, result.stock.get((row.quotation_id, row.line.sku)))
            for row in result.page.rows
        ],
        total=result.page.total,
        page=result.page.page,
        size=result.page.size,
        counts=result.page.counts,
        stock_read=result.stock_read,
    )


@router.get(
    "/main/keys",
    dependencies=[_GATE],
    response_model=list[BoardKeyModel],
    summary="Every row of a filter of the board",
)
@inject
async def keys(
    lists: ListsQuery = None,
    q: str | None = Query(default=None, max_length=120),
    suppliers: TextsQuery = None,
    categories: TextsQuery = None,
    chip: Chip | None = None,
    trend: Trend | None = None,
    without_list_price: bool = False,
    not_listed: bool = False,
    in_stock: bool = True,
    warehouses: TextsQuery = None,
    exclude_suppliers: TextsQuery = None,
    exclude_categories: TextsQuery = None,
    principal: Principal = _principal,
    service: MainBoardService = _service,
) -> list[BoardKeyModel]:
    """At most 10,000, for a bulk action on every row of the filter (``trend``,
    ``without_list_price``, ``not_listed``, ``in_stock``, ``warehouses`` and the exclusions
    as in ``/main/rows``)."""

    found = await service.keys(
        principal,
        _filter(
            lists,
            q,
            suppliers,
            categories,
            chip,
            "lista",
            False,
            trend,
            without_list_price,
            in_stock,
            warehouses,
            not_listed,
            exclude_suppliers,
            exclude_categories,
        ),
    )
    return [BoardKeyModel(quotation_id=item.quotation_id, sku=item.sku) for item in found]


class FacetValueResponse(BaseModel):
    value: str
    count: int


class BoardFacetsResponse(BaseModel):
    """Each option with the rows it would show, under every filter but its own field's."""

    suppliers: list[FacetValueResponse]
    categories: list[FacetValueResponse]


@router.get(
    "/main/facets",
    dependencies=[_GATE],
    response_model=BoardFacetsResponse,
    summary="The suppliers and categories of a filter of the board",
)
@inject
async def facets(
    lists: ListsQuery = None,
    q: str | None = Query(default=None, max_length=120),
    suppliers: TextsQuery = None,
    exclude_suppliers: TextsQuery = None,
    categories: TextsQuery = None,
    exclude_categories: TextsQuery = None,
    chip: Chip | None = None,
    trend: Trend | None = None,
    without_list_price: bool = False,
    not_listed: bool = False,
    in_stock: bool = True,
    warehouses: TextsQuery = None,
    principal: Principal = _principal,
    service: MainBoardService = _service,
) -> BoardFacetsResponse:
    """Chained filters (2026-12-11): the suppliers (not null) of the rows under every filter
    of ``/main/rows`` but ``suppliers`` and ``exclude_suppliers``, and the categories (not
    null nor empty) under every filter but ``categories`` and ``exclude_categories``. Each
    ``count`` is the rows (SKU × list) as ``/main/rows`` counts ``total``; only values with
    rows, sorted by value."""

    result = await service.facets(
        principal,
        _filter(
            lists,
            q,
            suppliers,
            categories,
            chip,
            "lista",
            False,
            trend,
            without_list_price,
            in_stock,
            warehouses,
            not_listed,
            exclude_suppliers,
            exclude_categories,
        ),
    )
    return BoardFacetsResponse(
        suppliers=[FacetValueResponse(value=i.value, count=i.count) for i in result.suppliers],
        categories=[FacetValueResponse(value=i.value, count=i.count) for i in result.categories],
    )


@router.put(
    "/main/prices",
    dependencies=[_GATE],
    response_model=ActionResponse,
    summary="Write new prices on rows of any list",
)
@inject
async def prices(
    body: PricesRequest,
    principal: Principal = _principal,
    service: MainBoardService = _service,
) -> ActionResponse:
    """Whole pesos; ``null`` clears it. A new price sends the item to ``por_validar`` (when
    it is active and has a unit), a cleared one to ``sin_marcar``. ``rows`` has the rows as
    they are now."""

    edit = await service.set_prices(
        principal,
        [PriceInput(item.quotation_id, item.sku, item.new_price) for item in body.changes],
    )
    return _action(edit)


@router.post(
    "/main/apply",
    dependencies=[_GATE],
    response_model=ActionResponse,
    summary="Price rows at their optimal or minimum price, or clear them",
)
@inject
async def apply(
    body: ApplyRequest,
    principal: Principal = _principal,
    service: MainBoardService = _service,
) -> ActionResponse:
    """Up to 10,000 rows: the answer does not carry them (``rows`` is empty)."""

    edit = await service.apply(
        principal, [BoardKey(item.quotation_id, item.sku) for item in body.keys], body.mode
    )
    return _action(edit, rows=False)


@router.put(
    "/main/review",
    dependencies=[_GATE],
    response_model=ActionResponse,
    summary="Mark rows of any list",
)
@inject
async def review(
    body: ReviewRequest,
    principal: Principal = _principal,
    service: MainBoardService = _service,
) -> ActionResponse:
    """``por_validar`` and ``sin_marcar``: whoever edits; ``validada``: who validates."""

    edit = await service.mark(
        principal, [BoardKey(item.quotation_id, item.sku) for item in body.keys], body.status
    )
    return _action(edit)


@router.put(
    "/main/note",
    dependencies=[_GATE],
    response_model=BoardRowResponse,
    summary="Write the observation of a row",
)
@inject
async def note(
    body: NoteRequest,
    principal: Principal = _principal,
    service: MainBoardService = _service,
) -> BoardRowResponse:
    return _row(await service.note(principal, body.quotation_id, body.sku, body.note))


__all__ = ["router"]
