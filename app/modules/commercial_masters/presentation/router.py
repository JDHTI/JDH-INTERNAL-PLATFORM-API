"""Endpoints of the commercial masters (suppliers, customers, products)."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import quote
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from fastapi import status as http_status
from pydantic import BaseModel, ConfigDict, Field

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import has_permission, require_permission
from app.modules.commercial_masters.application.employee_prices import EmployeePriceService
from app.modules.commercial_masters.application.price_changes import (
    MAX_PAGE_SIZE as PRICE_CHANGES_MAX_PAGE,
)
from app.modules.commercial_masters.application.price_changes import PriceChangeService
from app.modules.commercial_masters.application.price_increases import (
    MAX_DATED_AT_ONCE,
    AnalysisSelection,
    PriceIncreaseService,
)
from app.modules.commercial_masters.application.price_increases import (
    MAX_PAGE_SIZE as PRICE_INCREASES_MAX_PAGE,
)
from app.modules.commercial_masters.application.product_sync import ProductSyncService
from app.modules.commercial_masters.application.service import (
    MAX_PAGE_SIZE,
    CommercialMasterService,
    LiquorTax,
)
from app.modules.commercial_masters.application.siesa_loads import (
    MAX_PAGE_SIZE as SIESA_LOADS_MAX_PAGE,
)
from app.modules.commercial_masters.application.siesa_loads import Selection, SiesaLoadService
from app.modules.commercial_masters.domain.entities import (
    CommercialSupplierColumnFilters,
    CustomerColumnFilters,
    LegalSupplierColumnFilters,
    Product,
    ProductColumnFilters,
)
from app.modules.commercial_masters.domain.increase_notice import (
    MAX_REFERENCES as MAX_ANALYSIS_REFERENCES,
)
from app.modules.commercial_masters.domain.margins import MARGIN_FIELDS, MarginReport
from app.modules.commercial_masters.domain.price_changes import PriceChange
from app.modules.commercial_masters.domain.price_increases import (
    STATUS_LABELS as PRICE_STATUS_LABELS,
)
from app.modules.commercial_masters.domain.price_increases import (
    PriceIncrease,
    PriceIncreaseFilters,
)
from app.modules.commercial_masters.domain.products import pack_units
from app.modules.commercial_masters.domain.siesa_loads import (
    LOAD_STATUS_LABELS,
    MAX_LOAD_ROWS,
    LoadRow,
    SiesaLoad,
)
from app.modules.commercial_masters.domain.sites import (
    MAX_SITE_CENTERS,
    SITE_CLASS_LABELS,
    SITE_CLASSES,
)
from app.modules.commercial_masters.infrastructure.margins_file import template_workbook
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.jobs.domain.entities import JobRun

router = APIRouter(
    dependencies=[
        Depends(
            require_permission(
                "maestros",
                "apoyos",
                "cotizador",
                "actualizacion-listas",
                "validador-pedidos",
                # Costos: the supplier search and the price increase history.
                "analisis-entradas",
                "novedades-compras",
                "alzas-proveedor",
                "acumulado-alzas",
                # Nivel de servicio: the customer and supplier searches of the filters.
                "pendientes-pedidos",
                "nivel-servicio",
                # Ventas e inventarios: the supplier search of the filters.
                "inventarios",
                "odc-pendientes",
                "compras-ingresadas",
                "ventas-margenes",
                "resumen-360",
                # «Cambios de precio» of the products master (Comercial, without costs).
                "productos-cambios-precio",
            )
        )
    ]
)
# What the products master shows beyond its catalog (2026-12-04): each view and the margins
# have their own permission, granted role by role (Comercial's advisors have none). The costs
# screens of Abastecimiento (``acumulado-alzas``, ``alzas-proveedor``) read the same history.
# Since 2026-12-15 the three views with costs are not for Comercial (the catalog excludes
# them there); its directors and coordinators read «Cambios de precio» (``PRICE_CHANGES``).
MARGINS = "productos-margenes"
INCREASES = "productos-alzas"
INCREASE_ANALYSIS = "productos-analisis-alzas"
INCREASE_LOADS = "productos-lotes-alzas"
PRICE_CHANGES = "productos-cambios-precio"
_HISTORY_GATE = Depends(require_permission(INCREASES, "acumulado-alzas", "alzas-proveedor"))
_OPTIONS_GATE = Depends(
    require_permission(INCREASES, INCREASE_ANALYSIS, "acumulado-alzas", "alzas-proveedor")
)
_ANALYSIS_GATE = Depends(require_permission(INCREASE_ANALYSIS, "acumulado-alzas"))
_LOADS_GATE = Depends(require_permission(INCREASE_LOADS, "acumulado-alzas"))
_MARGINS_GATE = Depends(require_permission(MARGINS))
_CHANGES_GATE = Depends(require_permission(PRICE_CHANGES))
_sees_margins = Depends(has_permission(MARGINS))
_service = Depends(Provide[ApplicationContainer.v1_container.commercial_master_service])
_increases = Depends(Provide[ApplicationContainer.v1_container.price_increase_service])
_changes = Depends(Provide[ApplicationContainer.v1_container.price_change_service])
_employee_prices = Depends(Provide[ApplicationContainer.v1_container.employee_price_service])
_loads = Depends(Provide[ApplicationContainer.v1_container.siesa_load_service])
_product_sync = Depends(Provide[ApplicationContainer.v1_container.product_sync_service])
_principal = Depends(get_current_principal)


class PageResponse[T](BaseModel):
    """A page of results."""

    items: list[T]
    total: int
    page: int
    size: int


class CommercialSupplierNitResponse(BaseModel):
    """A legal NIT a commercial supplier is bought from."""

    nit: str
    product_links: int
    is_primary: bool
    confirmed: bool


class CommercialSupplierResponse(BaseModel):
    """ERP supplier code that groups products."""

    id: UUID
    code: str
    name: str
    is_active: bool
    product_count: int
    active_product_count: int
    nits: list[CommercialSupplierNitResponse]


class CommercialSupplierUpdate(BaseModel):
    """Editable data of a commercial supplier; omitted fields are untouched.

    The margin no longer lives on the supplier: it is set on each product.
    """

    confirmed_nits: list[str] | None = Field(default=None, max_length=50)
    primary_nit: str | None = Field(default=None, max_length=20)


class LegalSupplierResponse(BaseModel):
    """Legal supplier by branch."""

    id: UUID
    nit: str
    branch_id: str | None
    legal_name: str | None
    branch_name: str | None
    supplier_class: str | None
    supplier_type: str | None
    city: str | None
    payment_condition: str | None
    state: str | None
    branch_state: str | None
    is_active: bool


class CustomerResponse(BaseModel):
    """Client by branch."""

    id: UUID
    nit: str
    branch_id: str | None
    legal_name: str | None
    branch_name: str | None
    establishment_name: str | None
    channel: str | None
    business_unit: str | None
    business_group: str | None
    billing_center: str | None
    logistics_zone: str | None
    department: str | None
    city: str | None
    salesperson_name: str | None
    state: str | None
    branch_state: str | None
    is_active: bool


class ProductResponse(BaseModel):
    """Product; ``sku`` is the JDH reference."""

    id: UUID
    sku: str
    supplier_sku: str | None
    description: str | None
    state: str | None
    is_active: bool
    commercial_supplier_code: str | None
    # Name of the commercial supplier of that code; null when the code is not in the master.
    commercial_supplier_name: str | None = None
    manufacturer: str | None
    brand: str | None
    category: str | None
    subcategory: str | None
    product_line: str | None
    product_subline: str | None
    product_group: str | None
    pack_factor: Decimal | None
    inventory_unit: str | None
    main_barcode: str | None
    # Sales VAT in percentage points (19 = 19 %), the unit of the quoter line's vat_pct.
    vat_pct: Decimal | None = None
    margin_list: Decimal | None
    margin_wholesale: Decimal | None
    margin_mass_food: Decimal | None
    margin_market: Decimal | None
    # Margen Empleado JDH: the employee price list (MDE1 cost), not a channel margin.
    margin_employee: Decimal | None
    margin_notes: str | None
    # ``regla`` since 2026-12-17: the channel margins come from Ajuste de márgenes.
    margin_source: str | None
    margin_updated_by: str | None
    margin_updated_at: datetime | None
    # The rule behind each channel margin: ``proveedor``, ``excepcion:<id>`` or null.
    margin_rules: dict[str, str | None] | None = None
    has_margin: bool
    liquor_tax: Decimal | None
    liquor_tax_coast: Decimal | None
    liquor_tax_group: str | None


# The Salsamentarias margin was removed on 2026-11-23. The edit bodies still accept the field
# while the UI deploys, and it is never written.
_SALSAMENTARIAS_DEPRECATED = (
    "Deprecado: el margen Salsamentarias se eliminó el 2026-11-23 (esos clientes usan el margen "
    "Mayoristas). Se acepta y se ignora."
)
_IGNORED_FIELDS = frozenset({"margin_salsamentarias"})


class ProductUpdate(BaseModel):
    """Fields of a product to change; omitted ones stay, ``null`` clears a margin or a text.

    Margins are fractions (0.18 = 18 %). Warehouse fields (state, supplier) are not editable
    and the others are overwritten by the next sync; margins and the liquor tax are not.
    ``margin_salsamentarias`` is deprecated: accepted and ignored.
    """

    model_config = ConfigDict(extra="forbid")

    description: str | None = Field(default=None, max_length=300)
    supplier_sku: str | None = Field(default=None, max_length=100)
    manufacturer: str | None = Field(default=None, max_length=200)
    brand: str | None = Field(default=None, max_length=200)
    category: str | None = Field(default=None, max_length=200)
    subcategory: str | None = Field(default=None, max_length=200)
    product_line: str | None = Field(default=None, max_length=200)
    product_subline: str | None = Field(default=None, max_length=200)
    product_group: str | None = Field(default=None, max_length=200)
    pack_factor: Decimal | None = Field(default=None, ge=0, le=1_000_000)
    inventory_unit: str | None = Field(default=None, max_length=20)
    main_barcode: str | None = Field(default=None, max_length=50)
    margin_list: Decimal | None = Field(default=None, gt=0, lt=1)
    margin_wholesale: Decimal | None = Field(default=None, gt=0, lt=1)
    margin_mass_food: Decimal | None = Field(default=None, gt=0, lt=1)
    margin_market: Decimal | None = Field(default=None, gt=0, lt=1)
    margin_employee: Decimal | None = Field(default=None, gt=0, lt=1)
    margin_notes: str | None = Field(default=None, max_length=1000)
    liquor_tax: Decimal | None = Field(default=None, ge=0)
    liquor_tax_coast: Decimal | None = Field(default=None, ge=0)
    liquor_tax_group: str | None = Field(default=None, max_length=20)
    margin_salsamentarias: Decimal | None = Field(
        default=None, deprecated=True, description=_SALSAMENTARIAS_DEPRECATED
    )


_Margin = Annotated[Decimal, Field(gt=0, lt=1)]


class LiquorTaxRequest(BaseModel):
    """Liquor consumption tax per unit, in pesos (``IMPTOLIC``)."""

    model_config = ConfigDict(extra="forbid")

    national: Decimal = Field(ge=0, description="Impuesto licor Nacional")
    coast: Decimal = Field(ge=0, description="Impuesto licor Costa")
    group: str = Field(min_length=1, max_length=20, description="Grupo impositivo (0503, 0509)")


class ProductMarginsRequest(BaseModel):
    """The notes, the employee margin and the liquor tax of a product, set by hand.

    Since 2026-12-17 the channel margins come from Ajuste de márgenes: they may be left out
    or sent with the product's current value (ignored); another value is rejected (422).
    Margins are fractions (0.18 = 18 %). ``notes`` may be ``null``. ``liquor_tax`` is
    ``null`` for a product that does not pay it; a product that already pays it must send it.
    ``margin_employee`` (Margen Empleado JDH) may be left out to keep the product's.
    ``margin_salsamentarias`` is deprecated: accepted and ignored.
    """

    model_config = ConfigDict(extra="forbid")

    margin_list: _Margin | None = None
    margin_wholesale: _Margin | None = None
    margin_mass_food: _Margin | None = None
    margin_market: _Margin | None = None
    margin_employee: _Margin | None = None
    notes: str | None = Field(max_length=1000)
    liquor_tax: LiquorTaxRequest | None
    margin_salsamentarias: Decimal | None = Field(
        default=None, deprecated=True, description=_SALSAMENTARIAS_DEPRECATED
    )


class MarginChangeResponse(BaseModel):
    """What a file would change in one product."""

    sku: str
    description: str | None
    margins: dict[str, dict[str, Decimal | None]]
    notes: dict[str, str | None] | None
    # Liquor tax by regional: liquor_tax (Nacional), liquor_tax_coast (Costa), liquor_tax_group.
    taxes: dict[str, dict[str, Decimal | str | None]] = Field(default_factory=dict)


class MarginIssueResponse(BaseModel):
    """A row of the file that was not applied."""

    row_number: int
    sku: str | None
    problem: str


class MarginReportResponse(BaseModel):
    """Result of a margin update, simulated or applied."""

    applied: bool
    rows_read: int
    updated: int
    unchanged: int
    duplicated: int
    unknown_skus: list[str]
    issues: list[MarginIssueResponse]
    changes: list[MarginChangeResponse]
    changes_truncated: bool


def _product(product: Product, sees_margins: bool = True) -> ProductResponse:
    """The product; without ``productos-margenes`` (2026-12-04) its margins, their notes and
    stamps and the liquor tax come empty (``has_margin`` stays: it only says one is set)."""

    if not sees_margins:
        return _product(product).model_copy(update=dict.fromkeys(_MARGIN_FIELDS))
    margins = product.margins
    return ProductResponse(
        id=product.id,
        sku=product.sku,
        supplier_sku=product.supplier_sku,
        description=product.description,
        state=product.state,
        is_active=product.is_active,
        commercial_supplier_code=product.commercial_supplier_code,
        commercial_supplier_name=product.commercial_supplier_name,
        manufacturer=product.manufacturer,
        brand=product.brand,
        category=product.category,
        subcategory=product.subcategory,
        product_line=product.product_line,
        product_subline=product.product_subline,
        product_group=product.product_group,
        # Empty in SIESA for a product sold by the unit: 1 (a service has none, 2026-12-18).
        pack_factor=pack_units(product.pack_factor, product.category),
        inventory_unit=product.inventory_unit,
        main_barcode=product.main_barcode,
        vat_pct=product.sales_vat_pct,
        margin_list=margins.list,
        margin_wholesale=margins.wholesale,
        margin_mass_food=margins.mass_food,
        margin_market=margins.market,
        margin_employee=margins.employee,
        margin_notes=margins.notes,
        margin_source=margins.source,
        margin_updated_by=margins.updated_by,
        margin_updated_at=margins.updated_at,
        margin_rules=margins.rules,
        has_margin=margins.defined,
        liquor_tax=product.liquor_tax,
        liquor_tax_coast=product.liquor_tax_coast,
        liquor_tax_group=product.liquor_tax_group,
    )


# What ``productos-margenes`` opens in a product (see :func:`_product`).
_MARGIN_FIELDS = (
    "margin_list",
    "margin_wholesale",
    "margin_mass_food",
    "margin_market",
    "margin_employee",
    "margin_notes",
    "margin_source",
    "margin_updated_by",
    "margin_updated_at",
    "margin_rules",
    "liquor_tax",
    "liquor_tax_coast",
    "liquor_tax_group",
)


def _report(report: MarginReport) -> MarginReportResponse:
    return MarginReportResponse(
        applied=report.applied,
        rows_read=report.rows_read,
        updated=report.updated,
        unchanged=report.unchanged,
        duplicated=report.duplicated,
        unknown_skus=list(report.unknown_skus),
        issues=[
            MarginIssueResponse(row_number=item.row_number, sku=item.sku, problem=item.problem)
            for item in report.issues
        ],
        changes=[
            MarginChangeResponse(
                sku=item.sku,
                description=item.description,
                margins={
                    name: {"from": before, "to": after}
                    for name, (before, after) in item.changes.items()
                },
                notes=None if item.notes is None else {"from": item.notes[0], "to": item.notes[1]},
                taxes={
                    name: {"from": before, "to": after}
                    for name, (before, after) in item.taxes.items()
                },
            )
            for item in report.changes
        ],
        changes_truncated=report.changes_truncated,
    )


_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_QUERY = Query(default=None, max_length=100)
_PAGE = Query(default=1, ge=1)
_SIZE = Query(default=50, ge=1, le=MAX_PAGE_SIZE)


@router.get(
    "/suppliers",
    response_model=PageResponse[CommercialSupplierResponse],
    summary="List commercial suppliers",
)
@inject
async def list_commercial_suppliers(
    q: str | None = _QUERY,
    is_active: bool | None = None,
    code: str | None = Query(
        default=None,
        max_length=100,
        description="Code that starts with this text; the exact code comes first",
    ),
    name: str | None = Query(
        default=None, max_length=100, description="Every word in the name, any order"
    ),
    nit_prefix: str | None = Query(
        default=None,
        max_length=20,
        description="One of its NITs starts with these digits (dots and a dashed check digit "
        "dropped); a supplier with that exact NIT comes first",
    ),
    page: int = _PAGE,
    size: int = _SIZE,
    _: Principal = _principal,
    service: CommercialMasterService = _service,
) -> PageResponse[CommercialSupplierResponse]:
    """Search commercial suppliers (ERP supplier codes) by code or name.

    The column filters of the table header (2026-12-21) are ``code`` (the code starts with the
    text; the exact one comes first), ``name`` (every word, any order, accents ignored) and
    ``nit_prefix`` (one of its NITs in ``commercial_supplier_nits`` starts with the digits).
    Every filter is combined with the others (and); ``q`` keeps its meaning."""

    result = await service.list_commercial_suppliers(
        q,
        is_active,
        page,
        size,
        columns=CommercialSupplierColumnFilters(code=code, name=name, nit_prefix=nit_prefix),
    )
    return PageResponse(
        items=[
            CommercialSupplierResponse.model_validate(item, from_attributes=True)
            for item in result.items
        ],
        total=result.total,
        page=result.page,
        size=result.size,
    )


@router.get(
    "/suppliers/{code}",
    response_model=CommercialSupplierResponse,
    summary="Get a commercial supplier",
)
@inject
async def get_commercial_supplier(
    code: str,
    _: Principal = _principal,
    service: CommercialMasterService = _service,
) -> CommercialSupplierResponse:
    """Return one commercial supplier with its suggested and confirmed NITs."""

    supplier = await service.get_commercial_supplier(code)
    return CommercialSupplierResponse.model_validate(supplier, from_attributes=True)


@router.patch(
    "/suppliers/{code}",
    response_model=CommercialSupplierResponse,
    summary="Update a commercial supplier",
)
@inject
async def update_commercial_supplier(
    code: str,
    body: CommercialSupplierUpdate,
    principal: Principal = _principal,
    service: CommercialMasterService = _service,
) -> CommercialSupplierResponse:
    """Confirm legal NITs and choose the primary one. Managers only."""

    supplier = await service.update_commercial_supplier(
        principal,
        code,
        fields=frozenset(body.model_fields_set),
        confirmed_nits=body.confirmed_nits,
        primary_nit=body.primary_nit,
    )
    return CommercialSupplierResponse.model_validate(supplier, from_attributes=True)


@router.get(
    "/legal-suppliers",
    response_model=PageResponse[LegalSupplierResponse],
    summary="List legal suppliers",
)
@inject
async def list_legal_suppliers(
    q: str | None = _QUERY,
    nit: str | None = Query(default=None, max_length=20),
    is_active: bool | None = None,
    nit_prefix: str | None = Query(
        default=None,
        max_length=20,
        description="NIT that starts with these digits (dots and a dashed check digit dropped); "
        "the exact NIT comes first",
    ),
    legal_name: str | None = Query(
        default=None, max_length=100, description="Every word in the legal name, any order"
    ),
    page: int = _PAGE,
    size: int = _SIZE,
    _: Principal = _principal,
    service: CommercialMasterService = _service,
) -> PageResponse[LegalSupplierResponse]:
    """Search legal suppliers by name or NIT; active ones come first.

    The column filters of the table header (2026-12-21) are ``nit_prefix`` (the NIT starts with
    the digits; the branches of that exact NIT come first) and ``legal_name`` (every word, any
    order, accents ignored). Every filter is combined with the others (and). ``q`` (text in the
    legal name) and ``nit`` (the exact NIT) keep their meaning."""

    result = await service.list_legal_suppliers(
        q,
        nit,
        is_active,
        page,
        size,
        columns=LegalSupplierColumnFilters(nit_prefix=nit_prefix, legal_name=legal_name),
    )
    return PageResponse(
        items=[
            LegalSupplierResponse.model_validate(item, from_attributes=True)
            for item in result.items
        ],
        total=result.total,
        page=result.page,
        size=result.size,
    )


@router.get("/customers", response_model=PageResponse[CustomerResponse], summary="List customers")
@inject
async def list_customers(
    q: str | None = _QUERY,
    nit: str | None = Query(default=None, max_length=20),
    channel: str | None = Query(default=None, max_length=100),
    business_unit: str | None = Query(default=None, max_length=100),
    business_group: str | None = Query(default=None, max_length=150),
    billing_center_code: str | None = Query(
        default=None,
        max_length=20,
        description="C.O. de facturación (a code of /customers/options)",
    ),
    salesperson: str | None = Query(
        default=None, max_length=150, description="Words of the salesperson's name, any order"
    ),
    nit_prefix: str | None = Query(
        default=None,
        max_length=20,
        description="NIT that starts with these digits (dots and a dashed check digit dropped); "
        "the exact NIT comes first",
    ),
    legal_name: str | None = Query(
        default=None, max_length=100, description="Every word in the legal name, any order"
    ),
    branch_name: str | None = Query(
        default=None, max_length=100, description="Every word in the branch name, any order"
    ),
    establishment_name: str | None = Query(
        default=None, max_length=100, description="Every word in the establishment, any order"
    ),
    is_active: bool | None = None,
    page: int = _PAGE,
    size: int = _SIZE,
    _: Principal = _principal,
    service: CommercialMasterService = _service,
) -> PageResponse[CustomerResponse]:
    """Search customers by name or NIT, channel, unit, group, C.O. de facturación, salesperson
    and active flag; active ones first.

    The column filters of the table header (2026-12-21) are ``nit_prefix`` (the NIT starts with
    the digits; the branches of that exact NIT come first), and ``legal_name``,
    ``branch_name``, ``establishment_name`` and ``salesperson`` (every word, any order, accents
    ignored). Every filter is combined with the others (and). ``q`` and ``nit`` (the exact NIT)
    keep their meaning."""

    result = await service.list_customers(
        q,
        nit,
        channel,
        business_unit,
        business_group,
        is_active,
        page,
        size,
        billing_center_code=billing_center_code,
        salesperson=salesperson,
        columns=CustomerColumnFilters(
            nit_prefix=nit_prefix,
            legal_name=legal_name,
            branch_name=branch_name,
            establishment_name=establishment_name,
        ),
    )
    return PageResponse(
        items=[
            CustomerResponse.model_validate(item, from_attributes=True) for item in result.items
        ],
        total=result.total,
        page=result.page,
        size=result.size,
    )


@router.get("/products", response_model=PageResponse[ProductResponse], summary="List products")
@inject
async def list_products(
    q: str | None = _QUERY,
    brand: str | None = Query(default=None, max_length=100),
    category: list[str] | None = Query(  # noqa: B008
        default=None,
        max_length=200,
        description="One or more categories (repeat the parameter); any of them matches",
    ),
    commercial_supplier_code: str | None = Query(default=None, max_length=20),
    is_active: bool | None = None,
    has_margin: bool | None = Query(
        default=None, description="Only products with (true) or without (false) a margin"
    ),
    has_consumption_tax: bool | None = Query(
        default=None,
        description="Only products that pay (true) or do not pay (false) the liquor consumption "
        "tax: Nacional or Costa above 0",
    ),
    sku: str | None = Query(
        default=None,
        max_length=100,
        description="Reference (SKU) that starts with this text; the exact one comes first",
    ),
    description: str | None = Query(
        default=None,
        max_length=100,
        description="Every word in the description, any order, case and accents ignored",
    ),
    supplier_sku: str | None = Query(
        default=None, max_length=100, description="Supplier SKU that starts with this text"
    ),
    barcode: str | None = Query(
        default=None, max_length=100, description="Main barcode (EAN) that starts with this text"
    ),
    page: int = _PAGE,
    size: int = _SIZE,
    _: Principal = _principal,
    sees_margins: bool = _sees_margins,
    service: CommercialMasterService = _service,
) -> PageResponse[ProductResponse]:
    """Search products by SKU, description, brand, category, supplier, active flag, margin and
    liquor consumption tax. ``category`` and ``commercial_supplier_code`` take the values of
    ``/products/options``; ``category`` may repeat (any of them). Without ``has_margin`` every
    product comes, with or without a margin.

    The column filters of the table header (2026-12-21) are ``sku``, ``supplier_sku`` and
    ``barcode`` (the value starts with the text) and ``description`` (every word, any order,
    accents ignored). Every filter is combined with the others (and). ``q`` keeps its meaning:
    the exact SKU or text in the description.

    Active products come first, then the inactive ones; with ``sku``, the product of that exact
    reference comes before them. Without ``productos-margenes`` (2026-12-04) the margins and
    the liquor tax come empty and their filters are ignored.
    """

    if not sees_margins:
        has_margin = has_consumption_tax = None
    result = await service.list_products(
        q,
        brand,
        category,
        commercial_supplier_code,
        is_active,
        page,
        size,
        has_margin,
        has_consumption_tax=has_consumption_tax,
        columns=ProductColumnFilters(
            sku=sku, description=description, supplier_sku=supplier_sku, barcode=barcode
        ),
    )
    return PageResponse(
        items=[_product(item, sees_margins) for item in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
    )


class MasterPermissionsResponse(BaseModel):
    """What the caller may do in the commercial masters."""

    # Edit products, margins and suppliers, and upload the margins and price increases files:
    # ``manage`` on ``maestros`` in BI (or a platform administrator). Reading is open to whoever
    # has the module in any area where it is on.
    can_manage: bool
    # What the products master shows beyond its catalog (2026-12-04), in any area: the
    # margins and liquor tax (``productos-margenes``), the increase history
    # (``productos-alzas``), its analysis (``productos-analisis-alzas``) and the SIESA loads
    # (``productos-lotes-alzas``).
    can_see_margins: bool = False
    can_see_increases: bool = False
    can_see_increase_analysis: bool = False
    can_see_increase_loads: bool = False
    # «Cambios de precio» without costs (``productos-cambios-precio``, 2026-12-15).
    can_see_price_changes: bool = False


@router.get(
    "/permissions",
    response_model=MasterPermissionsResponse,
    summary="What the caller may do in the commercial masters",
)
@inject
async def master_permissions(
    principal: Principal = _principal,
    service: CommercialMasterService = _service,
    margins: bool = Depends(has_permission(MARGINS)),
    increases: bool = Depends(has_permission(INCREASES)),
    analysis: bool = Depends(has_permission(INCREASE_ANALYSIS)),
    loads: bool = Depends(has_permission(INCREASE_LOADS)),
    changes: bool = Depends(has_permission(PRICE_CHANGES)),
) -> MasterPermissionsResponse:
    """Whether the caller edits the masters (``can_manage``), and what the products master
    shows them beyond the catalog; the UI offers the views and columns with it."""

    return MasterPermissionsResponse(
        can_manage=await service.can_manage(principal),
        can_see_margins=margins,
        can_see_increases=increases,
        can_see_increase_analysis=analysis,
        can_see_increase_loads=loads,
        can_see_price_changes=changes,
    )


class ProductSupplierOptionResponse(BaseModel):
    code: str
    name: str | None


class ProductOptionsResponse(BaseModel):
    """What the product master's dropdowns offer."""

    # Commercial suppliers present in the products, by name then code.
    suppliers: list[ProductSupplierOptionResponse]
    # Categories present in the products, sorted.
    categories: list[str]


@router.get(
    "/products/options",
    response_model=ProductOptionsResponse,
    summary="Suppliers and categories of the products",
)
@inject
async def product_options(
    _: Principal = _principal,
    service: CommercialMasterService = _service,
) -> ProductOptionsResponse:
    """The commercial suppliers (code and name) and the categories present in the products: the
    supplier and category dropdowns of the product master."""

    result = await service.product_options()
    return ProductOptionsResponse(
        suppliers=[ProductSupplierOptionResponse(**asdict(item)) for item in result.suppliers],
        categories=result.categories,
    )


class BillingCenterOptionResponse(BaseModel):
    code: str
    name: str | None


class CustomerOptionsResponse(BaseModel):
    """What the customer master's dropdowns offer."""

    # Channels present in the customers, sorted.
    channels: list[str]
    # C.O. de facturación present in the customers, by code (``billing_center_code``).
    billing_centers: list[BillingCenterOptionResponse]


@router.get(
    "/customers/options",
    response_model=CustomerOptionsResponse,
    summary="Channels and C.O. de facturación of the customers",
)
@inject
async def customer_options(
    _: Principal = _principal,
    service: CommercialMasterService = _service,
) -> CustomerOptionsResponse:
    """The channels and the C.O. de facturación (code and name) present in the customers: the
    channel and C.O. dropdowns of the customer master."""

    result = await service.customer_options()
    return CustomerOptionsResponse(
        channels=result.channels,
        billing_centers=[
            BillingCenterOptionResponse(code=item.code, name=item.name)
            for item in result.billing_centers
        ],
    )


class EmployeePriceResponse(BaseModel):
    """One line of the JDH employee price list (pesos per inventory unit)."""

    sku: str
    description: str | None
    brand: str | None
    inventory_unit: str | None
    cost: Decimal
    margin: Decimal
    price: Decimal
    # 19, 5 or 0 (SIESA tax group without VAT); null only when the group carries VAT and
    # SIESA has no rate for it.
    vat_pct: Decimal | None
    price_with_vat: Decimal
    tax_group_id: str | None
    tax_group: str | None


class EmployeePriceListResponse(BaseModel):
    """The employee price list: every active product with an MDE1 cost."""

    warehouse: str
    generated_at: datetime
    # Day of the inventory photo the costs come from.
    snapshot_date: date | None
    total: int
    # Active products left out because MDE1 has no usable cost for them.
    without_cost: int
    # Lines whose VAT rate is unknown (vat_pct null).
    unknown_vat: int
    items: list[EmployeePriceResponse]


@router.get(
    "/products/employee-prices",
    response_model=EmployeePriceListResponse,
    summary="JDH employee price list",
    # It carries the MDE1 cost and the margin of every product (2026-12-04).
    dependencies=[_MARGINS_GATE],
)
@inject
async def employee_prices(
    _: Principal = _principal,
    service: EmployeePriceService = _employee_prices,
) -> EmployeePriceListResponse:
    """Every active product priced at its Margen Empleado JDH over the MDE1 average cost.

    ``price = cost / (1 - margin)`` and ``price_with_vat = price * (1 + vat_pct / 100)``, both
    in whole pesos. The cost is read live from the data warehouse (morning inventory photo).
    """

    result = await service.price_list()
    return EmployeePriceListResponse(
        warehouse=result.warehouse,
        generated_at=result.generated_at,
        snapshot_date=result.snapshot_date,
        total=len(result.items),
        without_cost=result.without_cost,
        unknown_vat=result.unknown_vat,
        items=[EmployeePriceResponse(**asdict(item)) for item in result.items],
    )


@router.get(
    "/products/margins/template",
    summary="Margin template",
    response_class=Response,
    responses={200: {"content": {_XLSX: {}}}},
    dependencies=[_MARGINS_GATE],
)
@inject
async def margin_template(
    with_data: bool = Query(
        default=True, description="Include every product with its current margins"
    ),
    _: Principal = _principal,
    service: CommercialMasterService = _service,
) -> Response:
    """The margin file as an ``.xlsx``: edit it and upload it back to update the margins."""

    products = await service.products_with_margins() if with_data else []
    return Response(
        content=template_workbook(products),
        media_type=_XLSX,
        headers={"Content-Disposition": 'attachment; filename="margenes-productos.xlsx"'},
    )


@router.post(
    "/products/margins",
    response_model=MarginReportResponse,
    summary="Update margins from a file",
    description=(
        "multipart/form-data with `file` (.xlsx or .csv; columns Referencia and any of "
        "Margen Lista 1, Margen Mayorista, Margen Masivo Food, Margen Market Apartadó, "
        "IMPTOLIC, Observaciones; an old «Margen Salsamentarias» column is ignored). Blank "
        "cells keep the margin, 0 clears it. An .xlsx may carry the IMPUESTOS table (Sku, "
        "Nacional, Costa, Grupo impositivo) of `Margen Proveedor-Impuestos`: the liquor tax by "
        "regional. "
        "A simulation unless `apply=true`."
    ),
)
@inject
async def update_margins(
    file: UploadFile = File(...),  # noqa: B008
    apply: bool = Query(default=False),
    sheet: str | None = Query(default=None, max_length=100),
    principal: Principal = _principal,
    service: CommercialMasterService = _service,
) -> MarginReportResponse:
    """Compare a margin file with the products and, with ``apply``, write the differences."""

    # One byte over the limit is enough for the service to reject the file.
    content = await file.read(service.max_upload_bytes + 1)
    report = await service.update_margins(
        principal, file.filename, content, apply=apply, sheet=sheet
    )
    return _report(report)


class PriceIncreaseResponse(BaseModel):
    """One cost change a supplier notified, with the product's data from the master."""

    id: UUID
    sku: str
    description: str | None
    supplier_name: str | None
    category: str | None
    is_known_product: bool
    notified_on: date | None
    system_updated_on: date | None
    increased_on: date | None
    supplier_sku: str | None
    ean: str | None
    regional: str | None
    icui_pct: Decimal | None
    ibua: Decimal | None
    old_cost_with_tax: Decimal | None
    old_cost: Decimal | None
    new_cost: Decimal | None
    new_cost_with_tax: Decimal | None
    variation_amount: Decimal | None
    variation_pct: Decimal | None
    status: Literal["subio", "bajo", "estable"] | None
    status_label: str | None
    observations: str | None
    margin_pct: Decimal | None
    price: Decimal | None
    notified: bool
    siesa_changed: bool
    # ``libro`` (the area's workbook) or ``solicitud`` (a supplier's request approved in Costos).
    source: Literal["libro", "solicitud"]
    request_line_id: UUID | None
    # The n-th workbook row with the same reference, dates and regional: increases chained
    # on the same day (1 for the first).
    occurrence: int
    # No system update date: SIESA does not have it, so the quoter compares its new cost.
    is_pending: bool
    # The number of the SIESA load it is in, generated and not yet confirmed; null otherwise.
    open_load: int | None
    updated_by: str
    updated_at: datetime


class PriceIncreaseCountsResponse(BaseModel):
    subio: int
    bajo: int
    estable: int
    pendientes: int


class PriceIncreasePageResponse(BaseModel):
    items: list[PriceIncreaseResponse]
    total: int
    page: int
    size: int
    # Counts of the whole filter, not the page.
    counts: PriceIncreaseCountsResponse
    # Whether the caller may load increases into SIESA and set the system update date.
    can_manage: bool


class SystemDateRequest(BaseModel):
    """The day SIESA got the increase; ``null`` marks it pending again."""

    system_updated_on: date | None


def _increase(item: PriceIncrease) -> PriceIncreaseResponse:
    values = item.values
    return PriceIncreaseResponse(
        id=item.id,
        description=item.description,
        supplier_name=item.supplier_name,
        category=item.category,
        is_known_product=item.is_known_product,
        status_label=PRICE_STATUS_LABELS.get(values.status or ""),
        is_pending=item.is_pending,
        open_load=item.open_load,
        updated_by=item.updated_by,
        updated_at=item.updated_at,
        **asdict(values),
    )


Movement = Literal["subio", "bajo", "estable"]


class ReferenceAnalysisResponse(BaseModel):
    """One reference over the period: how much it moved and how its last change ended."""

    sku: str
    description: str | None
    supplier_code: str | None
    supplier_name: str | None
    category: str | None
    # Rows of the period, of them how many went up and how many down.
    changes: int
    increases: int
    decreases: int
    # Cost just before the period and at its end (without the healthy-food tax when known).
    start_cost: Decimal | None
    end_cost: Decimal | None
    # end_cost against start_cost (a fraction: 0.1025 is 10,25 %).
    accumulated_pct: Decimal | None
    # Up, down or flat by the sign of accumulated_pct.
    movement: Movement | None
    # Median days between consecutive increases; null with fewer than two.
    frequency_days: int | None
    last_increased_on: date
    last_status: Movement | None
    last_change_pct: Decimal | None
    # The last change has no system update date: the quoter compares its new cost.
    is_pending: bool


class AnalysisSummaryResponse(BaseModel):
    """The period: references with a change, increases, the typical (median) increase,
    references pending in SIESA and references by movement (all of the search)."""

    references: int
    increases: int
    typical_increase_pct: Decimal | None
    pending: int
    movements: dict[Movement, int]


class AnalysisPageResponse(BaseModel):
    items: list[ReferenceAnalysisResponse]
    total: int
    page: int
    size: int
    summary: AnalysisSummaryResponse
    # First and last day of the period; null is an open end (both for the whole history).
    since: date | None
    until: date | None


class SupplierOptionResponse(BaseModel):
    code: str
    name: str | None
    # References of the supplier in the history.
    references: int


class MonthOptionResponse(BaseModel):
    # "YYYY-MM"
    month: str
    changes: int
    references: int


class CenterOptionResponse(BaseModel):
    # «003»
    code: str
    # SIESA's name («CENTRO»).
    name: str | None


class InstallationOptionResponse(BaseModel):
    # SIESA's installation («8»)
    code: str
    name: str | None
    # The operation centers it has warehouses in: picking a center narrows this list.
    cos: list[str]


class FilterOptionsResponse(BaseModel):
    """What the dropdowns of the history and the analysis offer."""

    suppliers: list[SupplierOptionResponse]
    # The latest month first, from the year 2000.
    months: list[MonthOptionResponse]
    # With active references in the warehouse's inventory; empty when it is down.
    cos: list[CenterOptionResponse]
    installations: list[InstallationOptionResponse]


# --- «Cambios de precio» (Comercial, 2026-12-15): the history without a single cost ---


class OptimalPricesResponse(BaseModel):
    """The suggested price of each channel, in whole pesos; null without a margin or a cost."""

    food_service: Decimal | None
    mayoristas: Decimal | None
    masivo_food: Decimal | None


class PriceChangeResponse(BaseModel):
    """One price change. It must never carry a cost: no old or new cost, no peso variation."""

    id: str
    sku: str
    description: str | None
    supplier_code: str | None
    supplier_name: str | None
    category: str | None
    # The product's inventory unit.
    unit: str | None
    regional: str | None
    increased_on: date | None
    notified_on: date | None
    # A fraction: 0.05 is 5 %.
    variation_pct: Decimal | None
    status: Movement | None
    status_label: Literal["Subió", "Bajó", "Estable"] | None
    # SIESA does not have it yet.
    is_pending: bool
    optimal_prices: OptimalPricesResponse


class PriceChangePageResponse(BaseModel):
    items: list[PriceChangeResponse]
    total: int
    page: int
    size: int
    # Counts of the whole filter, not the page.
    counts: PriceIncreaseCountsResponse


class PriceChangeOptionsResponse(BaseModel):
    """The dropdowns of «Cambios de precio», each under the other filters but its own."""

    suppliers: list[SupplierOptionResponse]
    categories: list[str]
    # The latest month first, from the year 2000.
    months: list[MonthOptionResponse]


def _price_change(item: PriceChange) -> PriceChangeResponse:
    prices = item.optimal_prices
    return PriceChangeResponse(
        id=str(item.id),
        sku=item.sku,
        description=item.description,
        supplier_code=item.supplier_code,
        supplier_name=item.supplier_name,
        category=item.category,
        unit=item.unit,
        regional=item.regional,
        increased_on=item.increased_on,
        notified_on=item.notified_on,
        variation_pct=item.variation_pct,
        status=item.status,  # type: ignore[arg-type]
        status_label=item.status_label,  # type: ignore[arg-type]
        is_pending=item.is_pending,
        optimal_prices=OptimalPricesResponse(
            food_service=prices.food_service,
            mayoristas=prices.mayoristas,
            masivo_food=prices.masivo_food,
        ),
    )


_CHANGE_SUPPLIER = Query(default=None, max_length=40, description="Commercial supplier code")
_CHANGE_CATEGORY = Query(default=None, max_length=200, description="The product's category")
_CHANGE_MONTH = Query(
    default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="Month of the increase date"
)
_CHANGE_STATUS = Query(default=None, description="subio, bajo or estable; blank is every one")
_CHANGE_PENDING = Query(default=False, description="Only the rows SIESA does not have yet")
_CHANGE_CENTERS = Query(
    default_factory=list,
    max_length=MAX_SITE_CENTERS,
    description="Operation center codes (repeat the parameter); none is every one",
)
_CHANGE_GROUPS = Query(
    default_factory=list,
    max_length=MAX_SITE_CENTERS * len(SITE_CLASSES),
    description="Warehouse groups ticked inside the chosen centers: «001:BP», «001:BSP», "
    "«001:PROMO» (repeat the parameter); a center with none counts all its warehouses",
)
ChangeStatus = Literal["subio", "bajo", "estable", ""]


class SiteWarehouseResponse(BaseModel):
    """A warehouse of a group inside its operation center."""

    code: str
    name: str | None
    # ``BP`` main, ``BSP`` spot requests, ``PROMO`` promotional.
    classification: Literal["BP", "BSP", "PROMO"]
    classification_label: str


class SiteCenterResponse(BaseModel):
    """An active operation center with its regional («ANTIOQUIA», «CENTRO»…) and the
    warehouse groups that can be ticked inside it (empty: none to tick)."""

    code: str
    name: str | None
    regional_code: str | None
    regional_name: str | None
    warehouses: list[SiteWarehouseResponse]


@router.get(
    "/price-changes/sites",
    response_model=list[SiteCenterResponse],
    summary="Operation centers and warehouse groups of the price changes filter",
    dependencies=[_CHANGES_GATE],
)
@inject
async def price_change_sites(
    _: Principal = _principal,
    service: PriceChangeService = _changes,
) -> list[SiteCenterResponse]:
    """The quoter's regional and warehouse filter for «Cambios de precio» (2026-12-21): the
    active operation centers, by code, each with its regional and its main (``BP``),
    spot-request (``BSP``) and promotional (``PROMO``) warehouses. 503 when the warehouse
    does not answer."""

    return [
        SiteCenterResponse(
            code=center.code,
            name=center.name,
            regional_code=center.regional_code,
            regional_name=center.regional_name,
            warehouses=[
                SiteWarehouseResponse(
                    code=warehouse.code,
                    name=warehouse.name,
                    classification=warehouse.classification,  # type: ignore[arg-type]
                    classification_label=SITE_CLASS_LABELS[warehouse.classification],
                )
                for warehouse in center.warehouses
            ],
        )
        for center in await service.site_options()
    ]


@router.get(
    "/price-changes",
    response_model=PriceChangePageResponse,
    summary="Price changes of the products, without costs",
    dependencies=[_CHANGES_GATE],
)
@inject
async def list_price_changes(
    q: str | None = Query(default=None, max_length=100),
    supplier: str | None = _CHANGE_SUPPLIER,
    category: str | None = _CHANGE_CATEGORY,
    month: str | None = _CHANGE_MONTH,
    status: ChangeStatus | None = _CHANGE_STATUS,
    pending: bool = _CHANGE_PENDING,
    co: list[str] = _CHANGE_CENTERS,
    group: list[str] = _CHANGE_GROUPS,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=PRICE_CHANGES_MAX_PAGE),
    _: Principal = _principal,
    service: PriceChangeService = _changes,
) -> PriceChangePageResponse:
    """«Cambios de precio» of the products master: the rows of the increase history without
    a single cost (Comercial, 2026-12-15).

    Each row brings its variation (a fraction), its status and the suggested optimal price of
    each channel (Food Service, Mayoristas, Masivo Food): the new cost at the product's margin
    with the quoter's increment, up to the whole peso. ``q`` matches the reference (prefix) or
    the description; ``supplier``, ``category`` and ``month`` take the values of
    ``/price-changes/options``. The latest increase first; ``counts`` cover the whole filter.

    ``co`` and ``group`` are the quoter's regional and warehouse filter (2026-12-21), with the
    values of ``/price-changes/sites``: the references active in those warehouses, with their
    national rows and those of the centers' regionals. A ``co`` with no ``group`` counts every
    active warehouse it has. 503 when the warehouse does not answer.
    """

    filters = service.filters(
        q=q, supplier=supplier, category=category, month=month, status=status, pending=pending
    )
    result = await service.page(filters, page, size, await service.site_scope(co, group))
    return PriceChangePageResponse(
        items=[_price_change(item) for item in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
        counts=PriceIncreaseCountsResponse(**result.counts),
    )


@router.get(
    "/price-changes/options",
    response_model=PriceChangeOptionsResponse,
    summary="Suppliers, categories and months of the price changes",
    dependencies=[_CHANGES_GATE],
)
@inject
async def price_change_options(
    q: str | None = Query(default=None, max_length=100),
    supplier: str | None = _CHANGE_SUPPLIER,
    category: str | None = _CHANGE_CATEGORY,
    month: str | None = _CHANGE_MONTH,
    status: ChangeStatus | None = _CHANGE_STATUS,
    pending: bool = _CHANGE_PENDING,
    co: list[str] = _CHANGE_CENTERS,
    group: list[str] = _CHANGE_GROUPS,
    _: Principal = _principal,
    service: PriceChangeService = _changes,
) -> PriceChangeOptionsResponse:
    """The suppliers (with their references), categories and months (with their changes and
    references) of «Cambios de precio»: each list under the other filters but its own, the
    regional and warehouse filter (``co``, ``group``) included."""

    filters = service.filters(
        q=q, supplier=supplier, category=category, month=month, status=status, pending=pending
    )
    result = await service.options(filters, await service.site_scope(co, group))
    return PriceChangeOptionsResponse(
        suppliers=[SupplierOptionResponse(**asdict(item)) for item in result.suppliers],
        categories=list(result.categories),
        months=[MonthOptionResponse(**asdict(item)) for item in result.months],
    )


@router.get(
    "/price-increases/options",
    response_model=FilterOptionsResponse,
    summary="Suppliers and months of the price increase history",
    dependencies=[_OPTIONS_GATE],
)
@inject
async def price_increase_options(
    _: Principal = _principal,
    service: PriceIncreaseService = _increases,
) -> FilterOptionsResponse:
    """The commercial suppliers with references in the history, by name, the months with
    increases taking effect, and the operation centers and installations with active
    references (the warehouse's inventory): the dropdowns. Suppliers are picked from this
    list, never typed."""

    result = await service.filter_options()
    return FilterOptionsResponse(
        suppliers=[SupplierOptionResponse(**asdict(item)) for item in result.suppliers],
        months=[MonthOptionResponse(**asdict(item)) for item in result.months],
        cos=[CenterOptionResponse(**asdict(item)) for item in result.cos],
        installations=[
            InstallationOptionResponse(code=item.code, name=item.name, cos=list(item.cos))
            for item in result.installations
        ],
    )


_CO = Query(default=None, max_length=10, description="Operation center code («003»)")
_INSTALLATION = Query(default=None, max_length=10, description="SIESA installation code («8»)")


@router.get(
    "/price-increases/analysis",
    response_model=AnalysisPageResponse,
    summary="How much each reference moved in a period",
    dependencies=[_ANALYSIS_GATE],
)
@inject
async def price_increase_analysis(
    period: Literal["1m", "12m", "24m", "all"] = Query(default="12m"),
    since: date | None = Query(default=None),  # noqa: B008
    until: date | None = Query(default=None),  # noqa: B008
    supplier: str | None = Query(default=None, max_length=40),
    co: str | None = _CO,
    installation: str | None = _INSTALLATION,
    movement: Movement | None = Query(default=None),  # noqa: B008
    q: str | None = Query(default=None, max_length=100),
    sort: Literal["accumulated", "increases", "frequency", "last_change", "sku"] = Query(
        default="accumulated"
    ),
    order: Literal["asc", "desc"] = Query(default="desc"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=PRICE_INCREASES_MAX_PAGE),
    _: Principal = _principal,
    service: PriceIncreaseService = _increases,
) -> AnalysisPageResponse:
    """Each reference with a change in the period, dated by when the increase takes effect:
    its cost at the end against just before the period, how many times it went up, how
    often, and its last change.

    The period is the last year by default, ``1m``, ``24m`` or ``all``; ``since`` and
    ``until`` (both days included, either may be left open) replace it with a range or a
    calendar month. ``q`` matches the reference (prefix) or the description; ``supplier`` is
    a commercial supplier code from ``/price-increases/options``. ``movement`` keeps the
    references that went up, down or stayed; ``summary`` covers the search before that
    filter.

    ``co`` and ``installation`` (codes from the options) analyze only the references set up
    there, with their national rows and those of its regional."""

    result = await service.analysis(
        period=period,
        since=since,
        until=until,
        supplier=supplier,
        co=co,
        installation=installation,
        q=q,
        movement=movement,
        sort=sort,
        descending=order == "desc",
        page=page,
        size=size,
    )
    return AnalysisPageResponse(
        items=[ReferenceAnalysisResponse(**asdict(item)) for item in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
        summary=AnalysisSummaryResponse(**asdict(result.summary)),
        since=result.since,
        until=result.until,
    )


@router.get(
    "/price-increases",
    response_model=PriceIncreasePageResponse,
    summary="Price increase history",
    dependencies=[_HISTORY_GATE],
)
@inject
async def list_price_increases(
    q: str | None = Query(default=None, max_length=100),
    status: Literal["subio", "bajo", "estable"] | None = Query(default=None),
    pending: bool | None = Query(default=None),
    sku: str | None = Query(default=None, max_length=40),
    supplier: str | None = Query(default=None, max_length=40),
    co: str | None = _CO,
    installation: str | None = _INSTALLATION,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=PRICE_INCREASES_MAX_PAGE),
    principal: Principal = _principal,
    service: PriceIncreaseService = _increases,
) -> PriceIncreasePageResponse:
    """The history, the latest increase first. ``q`` matches the reference (prefix) or the
    description; ``supplier`` is a commercial supplier code from ``/price-increases/options``;
    ``pending=true`` keeps the rows SIESA does not have yet. ``co`` and ``installation``
    keep the rows that hold there (a reference's detail: its national rows and those of
    that regional)."""

    result = await service.page(
        PriceIncreaseFilters(q=q, status=status, pending=pending, sku=sku, supplier=supplier),
        page,
        size,
        co=co,
        installation=installation,
    )
    return PriceIncreasePageResponse(
        items=[_increase(item) for item in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
        counts=PriceIncreaseCountsResponse(**result.counts),
        can_manage=await service.can_manage(principal),
    )


# --- The area's workbook, while it is still kept in a sheet (2026-11-25) ---


class PriceIncreaseIssueResponse(BaseModel):
    row_number: int
    sku: str | None
    problem: str


class PriceIncreaseReportResponse(BaseModel):
    """What an upload did, or would do."""

    applied: bool
    rows_read: int
    inserted: int
    updated: int
    unchanged: int
    duplicated: int
    unknown_skus: int
    pending: int
    issues: list[PriceIncreaseIssueResponse]
    issues_truncated: bool


class LoadFiltersBody(BaseModel):
    """The history's filters, as ``GET /price-increases`` takes them (pending is forced)."""

    q: str | None = Field(default=None, max_length=100)
    status: Literal["subio", "bajo", "estable"] | None = None
    sku: str | None = Field(default=None, max_length=40)
    supplier: str | None = Field(default=None, max_length=40)
    co: str | None = Field(default=None, max_length=10)
    installation: str | None = Field(default=None, max_length=10)


class MarkLoadedBody(BaseModel):
    """These increases (``increase_ids``), or every pending one of ``filters`` (``all``), get
    ``system_updated_on`` as their SIESA date."""

    system_updated_on: date
    increase_ids: list[UUID] = Field(default_factory=list, max_length=MAX_DATED_AT_ONCE)
    all: bool = False
    filters: LoadFiltersBody = Field(default_factory=LoadFiltersBody)


class MarkLoadedResponse(BaseModel):
    # Got the date; left as they were (already dated, or in an open SIESA load).
    updated: int
    skipped: int


@router.get(
    "/price-increases/export",
    summary="The history as the area's workbook",
    dependencies=[_HISTORY_GATE],
)
@inject
async def export_price_increases(
    q: str | None = Query(default=None, max_length=100),
    status: Literal["subio", "bajo", "estable"] | None = Query(default=None),
    pending: bool | None = Query(default=None),
    supplier: str | None = Query(default=None, max_length=40),
    co: str | None = _CO,
    installation: str | None = _INSTALLATION,
    service: PriceIncreaseService = _increases,
) -> Response:
    """«Acumulado Alza Precios dd-mm-aaaa.xlsx»: the history of the filters (those of the
    listing) in the workbook's 29 columns, to keep in the sheet and upload back unchanged."""

    name, content = await service.export(
        PriceIncreaseFilters(q=q, status=status, pending=pending, supplier=supplier),
        co=co,
        installation=installation,
    )
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/price-increases/upload",
    response_model=PriceIncreaseReportResponse,
    summary="Upsert the area's price increase workbook",
    dependencies=[_HISTORY_GATE],
    description=(
        "multipart/form-data with `file` (.xlsx, the `Acumulado Alza Precios` layout, as the "
        "export writes it). Rows are upserted by Referencia, Fecha de Incremento, Fecha de "
        "notificación and Regional; the product's own columns are ignored. A simulation unless "
        "`apply=true`. Managers of the history only."
    ),
)
@inject
async def upload_price_increases(
    file: UploadFile = File(...),  # noqa: B008
    apply: bool = Query(default=False),
    principal: Principal = _principal,
    service: PriceIncreaseService = _increases,
) -> PriceIncreaseReportResponse:
    """Compare the workbook with the history and, with ``apply``, write the differences."""

    content = await file.read(service.max_upload_bytes + 1)
    report = await service.upload(principal, file.filename, content, apply=apply)
    return PriceIncreaseReportResponse(
        **{
            name: getattr(report, name)
            for name in PriceIncreaseReportResponse.model_fields
            if name != "issues"
        },
        issues=[PriceIncreaseIssueResponse(**asdict(issue)) for issue in report.issues],
    )


@router.post(
    "/price-increases/system-date",
    response_model=MarkLoadedResponse,
    summary="Mark pending increases as loaded in SIESA, without a load",
    dependencies=[_HISTORY_GATE],
)
@inject
async def mark_price_increases_loaded(
    body: MarkLoadedBody,
    principal: Principal = _principal,
    service: PriceIncreaseService = _increases,
) -> MarkLoadedResponse:
    """For increases the area loaded in SIESA by itself: they get ``system_updated_on`` (today
    or before) and the «Cambio en SIESA» mark. Only pending ones change; those in an open SIESA
    load are skipped (confirm or void the load). Up to 2000 at once."""

    filters = body.filters
    result = await service.mark_loaded(
        principal,
        body.system_updated_on,
        tuple(body.increase_ids),
        all=body.all,
        filters=PriceIncreaseFilters(
            q=filters.q, status=filters.status, sku=filters.sku, supplier=filters.supplier
        ),
        co=filters.co,
        installation=filters.installation,
    )
    return MarkLoadedResponse(updated=result.updated, skipped=result.skipped)


# --- SIESA loads: pending increases into SIESA's supplier quotations (0212) ---

LoadStatus = Literal["generado", "cargado", "anulado"]


class LoadSelectionBody(BaseModel):
    """These increases (``increase_ids``), or every pending one of ``filters`` (``all``)."""

    increase_ids: list[UUID] = Field(default_factory=list, max_length=MAX_LOAD_ROWS)
    all: bool = False
    filters: LoadFiltersBody = Field(default_factory=LoadFiltersBody)


class LoadRowResponse(BaseModel):
    increase_id: UUID
    sku: str
    description: str | None
    # Who and where SIESA quotes it: the quotation in force in the inventory unit.
    nit: str
    branch: str
    currency: str
    unit: str
    # The new cost without the healthy-food tax.
    price: Decimal
    activation_date: date
    delivery_days: int
    increased_on: date | None
    # Other suppliers with a quotation in force: SIESA gets the latest one's (nit).
    other_nits: list[str]


class ExcludedResponse(BaseModel):
    increase_id: UUID
    sku: str
    reason: str


class LoadResponse(BaseModel):
    id: UUID
    number: int
    status: LoadStatus
    status_label: str
    row_count: int
    created_by: str
    created_at: datetime
    confirmed_by: str | None
    confirmed_at: datetime | None
    # The day it was loaded in SIESA: its increases' system update date.
    loaded_on: date | None
    voided_by: str | None
    voided_at: datetime | None


class LoadDetailResponse(LoadResponse):
    rows: list[LoadRowResponse]


class LoadResultResponse(BaseModel):
    """What the selection loads (``rows``) and leaves out (``excluded``); ``load`` when
    ``apply`` stored it."""

    applied: bool
    rows: list[LoadRowResponse]
    excluded: list[ExcludedResponse]
    load: LoadDetailResponse | None


class LoadPageResponse(BaseModel):
    items: list[LoadResponse]
    total: int
    page: int
    size: int
    counts: dict[LoadStatus, int]
    can_manage: bool


class ConfirmLoadBody(BaseModel):
    """The day the file was loaded in SIESA; today when left out."""

    loaded_on: date | None = None


def _load_row(row: LoadRow) -> LoadRowResponse:
    return LoadRowResponse(**{**asdict(row), "other_nits": list(row.other_nits)})


def _load_summary(load: SiesaLoad) -> dict:
    return {
        "id": load.id,
        "number": load.number,
        "status": load.status,
        "status_label": LOAD_STATUS_LABELS[load.status],
        "row_count": load.row_count,
        "created_by": load.created_by,
        "created_at": load.created_at,
        "confirmed_by": load.confirmed_by,
        "confirmed_at": load.confirmed_at,
        "loaded_on": load.loaded_on,
        "voided_by": load.voided_by,
        "voided_at": load.voided_at,
    }


def _load(load: SiesaLoad) -> LoadDetailResponse:
    return LoadDetailResponse(**_load_summary(load), rows=[_load_row(row) for row in load.rows])


@router.post(
    "/price-increases/siesa-loads",
    response_model=LoadResultResponse,
    summary="Generate a SIESA load of pending increases",
    # Generated from the history, where the pending increases are picked.
    dependencies=[_HISTORY_GATE],
)
@inject
async def generate_siesa_load(
    body: LoadSelectionBody,
    apply: bool = Query(default=False, description="Store the load; a preview otherwise"),
    principal: Principal = _principal,
    service: SiesaLoadService = _loads,
) -> LoadResultResponse:
    """The picked increases (or every pending one of the filters, ``all``) as SIESA supplier
    quotations: what goes, with the supplier, unit and price it takes, and what is left out and
    why. With ``apply`` the load is stored and its files can be downloaded (managers of the
    history only)."""

    filters = body.filters
    result = await service.generate(
        principal,
        Selection(
            increase_ids=tuple(body.increase_ids),
            all=body.all,
            filters=PriceIncreaseFilters(
                q=filters.q, status=filters.status, sku=filters.sku, supplier=filters.supplier
            ),
            co=filters.co,
            installation=filters.installation,
        ),
        apply=apply,
    )
    return LoadResultResponse(
        applied=result.load is not None,
        rows=[_load_row(row) for row in result.plan.rows],
        excluded=[ExcludedResponse(**asdict(item)) for item in result.plan.excluded],
        load=_load(result.load) if result.load else None,
    )


class AnalysisFiltersBody(BaseModel):
    """The filters of the analysis, as ``GET /price-increases/analysis`` takes them."""

    period: Literal["1m", "12m", "24m", "all"] = "12m"
    since: date | None = None
    until: date | None = None
    q: str | None = Field(default=None, max_length=100)
    supplier: str | None = Field(default=None, max_length=40)
    movement: Movement | None = None
    co: str | None = Field(default=None, max_length=10)
    installation: str | None = Field(default=None, max_length=10)


class AnalysisPickBody(BaseModel):
    """References picked in the analysis (``skus``), or every one of ``filters`` (``all``).
    The period and the center or installation of ``filters`` count either way."""

    skus: list[Annotated[str, Field(max_length=50)]] = Field(
        default_factory=list, max_length=MAX_ANALYSIS_REFERENCES
    )
    all: bool = False
    filters: AnalysisFiltersBody = Field(default_factory=AnalysisFiltersBody)


class AnalysisNoticeBody(AnalysisPickBody):
    # «Precio Nuevo» with the quoter's 0,4 % on the cost of the General lists.
    add_cost_increment: bool = False


def _analysis_selection(body: AnalysisPickBody) -> AnalysisSelection:
    filters = body.filters
    return AnalysisSelection(
        skus=tuple(body.skus),
        all=body.all,
        period=filters.period,
        since=filters.since,
        until=filters.until,
        q=filters.q,
        supplier=filters.supplier,
        movement=filters.movement,
        co=filters.co,
        installation=filters.installation,
    )


@router.post(
    "/price-increases/analysis/siesa-loads",
    response_model=LoadResultResponse,
    summary="Generate a SIESA load from the references of the analysis",
    dependencies=[_ANALYSIS_GATE],
)
@inject
async def generate_analysis_siesa_load(
    body: AnalysisPickBody,
    apply: bool = Query(default=False, description="Store the load; a preview otherwise"),
    principal: Principal = _principal,
    service: SiesaLoadService = _loads,
) -> LoadResultResponse:
    """The same SIESA load (plano ``0212`` and its workbook) as from the history, for the
    references picked in the analysis or every one of its filters (2026-12-09): their pending
    increases (of the center or installation, when the analysis has one), the latest of each
    reference. Managers of the history only."""

    result = await service.from_analysis(principal, _analysis_selection(body), apply=apply)
    return LoadResultResponse(
        applied=result.load is not None,
        rows=[_load_row(row) for row in result.plan.rows],
        excluded=[ExcludedResponse(**asdict(item)) for item in result.plan.excluded],
        load=_load(result.load) if result.load else None,
    )


@router.post(
    "/price-increases/analysis/notice",
    summary="The increase notice of the references of the analysis",
    dependencies=[_ANALYSIS_GATE],
)
@inject
async def analysis_notice(
    body: AnalysisNoticeBody,
    service: PriceIncreaseService = _increases,
) -> Response:
    """«Comunicado Alza de precios» for the references picked in the analysis, whatever their
    increases came from (2026-12-09): of each one, its latest increase of the period per
    regional, loaded in SIESA or pending («Estado SIESA»; ``X-Notice-Pending``). «Precio Nuevo»
    is the «Lista 1» price; with ``add_cost_increment``, with the quoter's increment on the
    cost of the General lists (``X-Notice-Increment``). 422 when they have no increase in the
    period."""

    notice = await service.analysis_notice(
        _analysis_selection(body), add_increment=body.add_cost_increment
    )
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(notice.name)}",
        "Cache-Control": "no-store",
        "X-Notice-Rows": str(notice.rows),
        "X-Notice-Pending": str(notice.pending),
        "X-Notice-Novelties": "0",
        "X-Notice-Skipped": "0",
    }
    if notice.increment is not None:
        headers["X-Notice-Increment"] = str(notice.increment)
    return Response(content=notice.content, media_type=_XLSX, headers=headers)


@router.get(
    "/price-increases/siesa-loads",
    response_model=LoadPageResponse,
    summary="SIESA loads",
    dependencies=[_LOADS_GATE],
)
@inject
async def siesa_loads(
    status_filter: LoadStatus | None = Query(default=None, alias="status"),  # noqa: B008
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=SIESA_LOADS_MAX_PAGE),
    principal: Principal = _principal,
    service: SiesaLoadService = _loads,
    increases: PriceIncreaseService = _increases,
) -> LoadPageResponse:
    """The loads, the latest first, with the counts by status."""

    result = await service.page(status_filter, page, size)
    return LoadPageResponse(
        items=[LoadResponse(**_load_summary(item)) for item in result.items],
        total=result.total,
        page=result.page,
        size=result.size,
        counts=result.counts,
        can_manage=await increases.can_manage(principal),
    )


@router.get(
    "/price-increases/siesa-loads/{load_id}",
    response_model=LoadDetailResponse,
    summary="A SIESA load and its quotations",
    dependencies=[_LOADS_GATE],
)
@inject
async def siesa_load(load_id: UUID, service: SiesaLoadService = _loads) -> LoadDetailResponse:
    return _load(await service.get(load_id))


@router.get(
    "/price-increases/siesa-loads/{load_id}/file",
    summary="A SIESA load's file",
    dependencies=[_LOADS_GATE],
)
@inject
async def siesa_load_file(
    load_id: UUID,
    kind: Literal["txt", "xlsx"] = Query(default="txt"),
    service: SiesaLoadService = _loads,
) -> Response:
    """``txt``: the import file (Impodatos ``0212``) for SIESA; ``xlsx``: the same
    quotations as the area's «IncrementoCostos Entradas» workbook."""

    file = await service.file(load_id, kind)
    return Response(
        content=file.content,
        media_type=file.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.name)}",
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/price-increases/siesa-loads/{load_id}/confirm",
    response_model=LoadDetailResponse,
    summary="Confirm a load was loaded in SIESA",
    dependencies=[_LOADS_GATE],
)
@inject
async def confirm_siesa_load(
    load_id: UUID,
    body: ConfirmLoadBody,
    principal: Principal = _principal,
    service: SiesaLoadService = _loads,
) -> LoadDetailResponse:
    """Its increases get ``loaded_on`` (today by default) as their system update date and stop
    being pending. 409 when it was already confirmed or voided."""

    return _load(await service.confirm(principal, load_id, body.loaded_on))


@router.post(
    "/price-increases/siesa-loads/{load_id}/void",
    response_model=LoadDetailResponse,
    summary="Void a load that was not loaded",
    dependencies=[_LOADS_GATE],
)
@inject
async def void_siesa_load(
    load_id: UUID, principal: Principal = _principal, service: SiesaLoadService = _loads
) -> LoadDetailResponse:
    """Its increases are free for another load. 409 when it was already confirmed or voided."""

    return _load(await service.void(principal, load_id))


@router.patch(
    "/price-increases/{increase_id}",
    response_model=PriceIncreaseResponse,
    summary="Set the day SIESA got an increase",
    dependencies=[_HISTORY_GATE],
)
@inject
async def set_price_increase_system_date(
    increase_id: UUID,
    body: SystemDateRequest,
    principal: Principal = _principal,
    service: PriceIncreaseService = _increases,
) -> PriceIncreaseResponse:
    """``null`` marks it pending again: the quoter then compares its new cost. Masters
    managers only."""

    return _increase(await service.set_system_date(principal, increase_id, body.system_updated_on))


class ProductSyncResponse(BaseModel):
    """A copy of the products from the DWH (background job ``commercial-sync-products``)."""

    id: UUID
    status: Literal["queued", "running", "success", "partial", "failed"]
    # ``manual`` (someone asked for it), ``dwh`` (the day's load), ``scheduled`` or ``startup``.
    trigger: Literal["dwh", "scheduled", "manual", "startup"]
    triggered_by: str | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None
    # Products copied, and the ones the DWH no longer has (kept, inactive); null until it ends.
    products: int | None
    deactivated: int | None


def _product_sync_run(run: JobRun) -> ProductSyncResponse:
    copied = next(
        (item for item in run.detail.get("masters", ()) if item.get("master") == "products"), {}
    )
    return ProductSyncResponse(
        id=run.id,
        status=run.status.value,
        trigger=run.trigger.value,
        triggered_by=run.triggered_by,
        queued_at=run.queued_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        error=run.error,
        products=copied.get("upserted"),
        deactivated=copied.get("deactivated"),
    )


@router.get(
    "/products/sync",
    response_model=ProductSyncResponse | None,
    summary="The latest copy of the products from the DWH",
)
@inject
async def latest_product_sync(
    service: ProductSyncService = _product_sync,
) -> ProductSyncResponse | None:
    """By hand or the daily one: when the products were last updated, and how to follow a copy
    in course. Null when none has run."""

    run = await service.latest()
    return _product_sync_run(run) if run else None


@router.post(
    "/products/sync",
    response_model=ProductSyncResponse,
    status_code=http_status.HTTP_202_ACCEPTED,
    summary="Copy the products from the DWH now (in the background)",
)
@inject
async def start_product_sync(
    principal: Principal = _principal, service: ProductSyncService = _product_sync
) -> ProductSyncResponse:
    """``manage`` on the masters. Copies the products and their commercial suppliers with what
    the DWH has now, and recomputes the margins of the ones that changed; follow it with
    ``GET /products/sync``. It does not ask SIESA: a product just created there comes with the
    DWH's own load or with «Actualización de maestros». 409 when a copy is in course or the
    background jobs are off."""

    return _product_sync_run(await service.start(principal))


@router.get("/products/{sku}", response_model=ProductResponse, summary="Get a product")
@inject
async def get_product(
    sku: str,
    _: Principal = _principal,
    sees_margins: bool = _sees_margins,
    service: CommercialMasterService = _service,
) -> ProductResponse:
    """One product with its margins and liquor tax; without ``productos-margenes`` they come
    empty (2026-12-04). The edits below are for the masters managers, who see them."""

    return _product(await service.get_product(sku), sees_margins)


@router.patch("/products/{sku}", response_model=ProductResponse, summary="Update a product")
@inject
async def update_product(
    sku: str,
    body: ProductUpdate,
    principal: Principal = _principal,
    service: CommercialMasterService = _service,
) -> ProductResponse:
    """Change only the fields sent, margins included. Managers only."""

    changes: dict[str, Any] = {
        name: getattr(body, name) for name in body.model_fields_set - _IGNORED_FIELDS
    }
    return _product(await service.update_product(principal, sku, changes))


@router.put(
    "/products/{sku}/margins",
    response_model=ProductResponse,
    summary="Set the margins of one product",
)
@inject
async def set_product_margins(
    sku: str,
    body: ProductMarginsRequest,
    principal: Principal = _principal,
    service: CommercialMasterService = _service,
) -> ProductResponse:
    """Fija las notas, el margen Empleado JDH y el impuesto licor de un producto, sin archivo.

    Solo gestores. Desde 2026-12-17 los márgenes por canal salen de Ajuste de márgenes: se
    pueden enviar con su valor actual (se ignoran) y otro valor da 422. También 422 si el
    producto paga impuesto licor y no llega.
    """

    liquor = body.liquor_tax
    product = await service.set_product_margins(
        principal,
        sku,
        {name: getattr(body, name) for name in MARGIN_FIELDS if name in body.model_fields_set},
        body.notes,
        LiquorTax(liquor.national, liquor.coast, liquor.group) if liquor else None,
        employee_margin=body.margin_employee,
    )
    return _product(product)


__all__ = ["router"]
