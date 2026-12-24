"""Use cases of the quoter."""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

from app.core.errors import (
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
)
from app.modules.commercial_masters.domain.entities import clean_nit
from app.modules.commercial_masters.domain.margins import customer_margin_field
from app.modules.identity.domain.principal import Principal
from app.modules.order_validation.domain.catalog import Section
from app.modules.order_validation.domain.entities import Agreement, CustomerScope
from app.modules.order_validation.domain.rules import BASIS
from app.modules.quotations.application.sales_backfill import SalesBackfill
from app.modules.quotations.domain import list_codes, offer, pricing, rules, vocabulary
from app.modules.quotations.domain.catalog import catalog
from app.modules.quotations.domain.entities import (
    BillingCenter,
    Branch,
    CenterWarehouse,
    CostInfo,
    CustomerBranchOption,
    CustomerContext,
    CustomerPage,
    GroupPage,
    ItemInfo,
    LastSale,
    ListItem,
    ListPrice,
    PriceListInfo,
    Quotation,
    QuotationDetail,
    QuotationLine,
    QuotationPage,
    QuotationPolicy,
    Seller,
    SellerContact,
    StockRow,
    StockTotal,
    TemporaryCustomer,
    stock_totals,
)
from app.modules.quotations.domain.export import (
    ExportRow,
    ExportTaxRow,
    NewPriceList,
    PriceListExport,
    combined,
    loadable_date,
)
from app.modules.quotations.domain.list_notice import list_notice
from app.modules.quotations.domain.ports import (
    Calendar,
    CostRules,
    ExportWriter,
    LinesWriter,
    ListNoticeWriter,
    ManagerPolicy,
    MasterSource,
    Notifier,
    OfferWriter,
    People,
    QuotationRepository,
    SalesScope,
    SalesScopeResolver,
    SupportRequestLinks,
    SupportSource,
    TeamLookup,
    TemplateReader,
    WarehouseSource,
)

logger = logging.getLogger(__name__)

# The salespeople module's scope of a person linked to SIESA supervisor codes: a coordinator.
TEAM_SCOPE = "team"
MAX_PAGE_SIZE = 100
# Updates one combined SIESA file may take: what «Por cargar» shows of each kind.
MAX_COMBINED = 200
MAX_PRICE = Decimal(10) ** 15
# Most SKUs of a list update: list 1 (GENERAL) has about 7,600.
LIST_MAX_LINES = 10_000
# Suppliers a quotation may start with, and up to how many a message names.
MAX_START_SUPPLIERS = 50
NAMED_SUPPLIERS = 4
# A list with more active branches than this reads the whole company's last sales: reading
# by its 28 thousand branches (list 1) passed 20 s.
LIST_SALES_BRANCH_LIMIT = 1_000
# A list with more customers (NITs) than this is a general list (1 GENERAL…): only BI and
# directors update it; a restricted person updates their own customers' lists and the group
# lists where they have a branch (2026-12-04, Daniel).
GROUP_LIST_MAX_CUSTOMERS = 50
# SKUs one paste may carry.
MAX_PASTED_SKUS = 500
# The list update template of a 10.000-reference list weighs about 1 MB.
TEMPLATE_MAX_BYTES = 10 * 1024 * 1024
# Excel columns arrive one per line; lists may use commas, semicolons, tabs or spaces.
_SEPARATORS = re.compile(r"[\s,;|]+")
# A number cell copied from Excel may come as ``26278.0``.
_EXCEL_INTEGER = re.compile(r"^(\d+)\.0+$")


def _sellers_of(branches: Sequence[Branch]) -> tuple[str, ...]:
    """The salesperson codes of these branches, sorted."""

    return tuple(
        sorted({item.salesperson_code.strip() for item in branches if item.salesperson_code})
    )


_LIST_ID = re.compile(r"^[A-Z0-9]{1,3}$")
_LIST_NAME_LENGTH = 40
_QUOTER_PREFIX = "COTIZADOR"
# Longest description and supplier name of a local product.
LOCAL_TEXT_LENGTH = 120
_LOCAL_NO_MARGIN = "Producto solo para cotización: sin costo para calcular el precio"
_QUANTITY_STEP = Decimal("0.01")
# Characters a file name may not carry on Windows, macOS or Linux.
_FILE_UNSAFE = re.compile(r'[\\/:*?"<>|]+')
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def parse_skus(values: Sequence[str]) -> tuple[list[str], int]:
    """SKUs of a pasted list, in order and without repeats.

    Args:
        values (Sequence[str]): SKUs or chunks of pasted text.

    Returns:
        tuple[list[str], int]: The unique SKUs and how many repeats were dropped.
    """

    tokens: list[str] = []
    for value in values:
        for token in _SEPARATORS.split(value or ""):
            token = token.strip().strip("'\"")
            if token:
                match = _EXCEL_INTEGER.match(token)
                tokens.append(match.group(1) if match else token)
    unique = list(dict.fromkeys(tokens))
    return unique, len(tokens) - len(unique)


def list_name(value: str) -> str:
    """A SIESA list description: plain ASCII upper case, at most 40 characters.

    The quoter's own name never goes first (2026-12-18): «COTIZADOR HOTEL X», the old
    default, broke the clean load of the list in SIESA; it becomes «HOTEL X».
    """

    text = unicodedata.normalize("NFKD", value)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = "".join(char if char.isascii() and char.isprintable() else " " for char in text)
    words = text.upper().split()
    while words and words[0] == _QUOTER_PREFIX:
        words = words[1:]
    return " ".join(words)[:_LIST_NAME_LENGTH].rstrip()


@dataclass(frozen=True)
class ImportResult:
    """What a pasted list did: SKUs added, revalidated, unknown, inactive and repeats."""

    added: tuple[str, ...]
    revalidated: tuple[str, ...]
    not_found: tuple[str, ...]
    inactive: tuple[str, ...]
    repeated: int


@dataclass(frozen=True)
class Skipped:
    """A SKU a change could not price, and why."""

    sku: str
    reason: str
    row_number: int | None = None


@dataclass(frozen=True)
class _Entry:
    """A SKU to price: its place in the quotation and where its data comes from."""

    sku: str
    position: int
    line_id: UUID
    sale: LastSale | None = None
    item: ItemInfo | None = None
    # A list update's line: ``lista`` or ``agregado``.
    origin: str | None = None


@dataclass(frozen=True)
class _Audience:
    """Who a list update serves: the NITs whose supports count and the branches whose sales
    give the last sale (``None``: the whole company, for a list of thousands of branches)."""

    nits: tuple[str, ...]
    sale_keys: tuple[str, ...] | None


@dataclass(frozen=True)
class TemplateRemoval:
    """What an uploaded list update template leaves out: the references of the update that
    are no longer in the file (``removed``, with their description), the file's references
    the update does not have (``unknown``, ignored) and how many stay."""

    removed: tuple[tuple[str, str | None], ...]
    unknown: tuple[str, ...]
    kept: int
    applied: bool


@dataclass(frozen=True)
class _WarehouseChoice:
    """The warehouse groups chosen inside the centers and their breakdown, by center."""

    sites: dict[str, tuple[str, ...]] = field(default_factory=dict)
    promos: dict[str, tuple[str, ...]] = field(default_factory=dict)
    groups: dict[str, tuple[str, ...]] = field(default_factory=dict)


def _list_entry_of(line: QuotationLine) -> _Entry:
    """A list update's stored line as an entry: its item and the last sale it was built with
    (the list price is read again)."""

    item = ItemInfo(
        sku=line.sku,
        description=line.description,
        unit=line.unit,
        vat_pct=line.vat_pct,
        supplier_code=line.supplier_code,
        pack_factor=line.pack_factor,
        category=line.category,
    )
    sale = None
    if line.last_sale_date is not None and line.last_sale_price is not None:
        sale = LastSale(
            sku=line.sku,
            sale_date=line.last_sale_date,
            document=line.last_document,
            sale_unit=line.last_sale_unit,
            quantity=line.last_quantity or Decimal(1),
            gross_price=line.last_gross_price or line.last_sale_price,
            net_price=line.last_sale_price,
            discount_pct=line.last_discount_pct,
            sales_in_window=line.sales_in_window,
            unit_cost=line.last_sale_cost,
        )
    return _Entry(line.sku, line.position, line.id, sale=sale, item=item, origin=line.origin)


def _entry_of(line: QuotationLine, for_list: bool = False) -> _Entry:
    """Rebuild a stored line's source, to price it again without asking for its last sale."""

    if for_list:
        return _list_entry_of(line)
    if line.last_price is not None:
        sale = LastSale(
            sku=line.sku,
            sale_date=line.last_sale_date or date.min,
            document=line.last_document,
            sale_unit=line.last_sale_unit,
            quantity=line.last_quantity or Decimal(1),
            gross_price=line.last_gross_price or line.last_price,
            net_price=line.last_price,
            discount_pct=line.last_discount_pct,
            sales_in_window=line.sales_in_window,
            description=line.description,
            unit=line.unit,
            vat_pct=line.vat_pct,
            supplier_code=line.supplier_code,
            pack_factor=line.pack_factor,
            category=line.category,
        )
        return _Entry(line.sku, line.position, line.id, sale=sale, origin=line.origin)
    item = ItemInfo(
        sku=line.sku,
        description=line.description,
        unit=line.unit,
        vat_pct=line.vat_pct,
        supplier_code=line.supplier_code,
        pack_factor=line.pack_factor,
        category=line.category,
    )
    return _Entry(line.sku, line.position, line.id, item=item)


@dataclass(frozen=True)
class LineChange:
    """The advisor's price for a SKU (``None`` clears it), or the margin to price it at, and
    the quantity the customer would buy.

    ``set_price`` is false for a change that only carries a quantity; ``set_quantity`` says
    the quantity was sent (``None`` then clears it).
    """

    sku: str
    new_price: Decimal | None = None
    margin_pct: Decimal | None = None
    quantity: Decimal | str | None = None
    set_price: bool = True
    set_quantity: bool = False


@dataclass(frozen=True)
class Permissions:
    can_manage: bool
    seller: Seller | None
    can_validate: bool = False
    # ``all``, ``team``, ``mine`` or ``none``; ``None`` when no scope resolver is wired.
    sales_scope: str | None = None
    # May ask an internal support from a customer quotation (quotes and does not review).
    can_request_support: bool = False
    # The calculation rules (costs, warehouses, formulas) are BI's; Comercial gets the manual.
    can_see_rules: bool = False
    # Sees the quotations of others (``mine=false``): validators, and the call center's
    # leader those of its members (2026-11-23).
    can_see_team: bool = False
    # What ``mine=false`` lists: ``all`` (validators, moderators, Comercial's directors),
    # ``assigned`` (a coordinator's sellers or the call center's members) or ``None``.
    team_scope: str | None = None
    # The salespeople delegated to the caller today (Delegación de clientes, 2026-12-21).
    delegated_sellers: tuple[DelegatedSellerInfo, ...] = ()


@dataclass(frozen=True)
class DelegatedSellerInfo:
    """A salesperson delegated to the caller and their last day."""

    code: str
    name: str
    valid_until: date


@dataclass(frozen=True)
class ExportFile:
    content: bytes
    filename: str
    media_type: str


# References one stock breakdown may ask for.
MAX_STOCK_SKUS = 500


@dataclass(frozen=True)
class StockBreakdown:
    """The stock of some references in a quotation's warehouses: where it is read, every
    warehouse with stock and the total per SKU."""

    scope: pricing.StockScope
    # The references asked (SIESA lines of the quotation), with or without stock.
    skus: tuple[str, ...]
    rows: tuple[StockRow, ...]
    totals: dict[str, StockTotal]


@dataclass(frozen=True)
class _Setup:
    """How a customer's quotation is costed and priced."""

    family: str
    # The stock plans compared, by the center each one stands for (see pricing.stock_plans).
    plans: dict[str | None, pricing.StockPlan]
    regional: str

    @property
    def stock_label(self) -> str:
        return pricing.stock_label(self.plans)


def normalize_nit(value: str) -> str:
    """Digits of a NIT without a separated check digit (``900.123.456-7`` -> ``900123456``)."""

    text = re.sub(r"-\s*\d\s*$", "", value.strip())
    nit = clean_nit(text)
    if not nit:
        raise InvalidInputError("Escribe el NIT del cliente")
    return nit


def _margin_field(context: CustomerContext, scope: CustomerScope | None = None) -> str:
    """The customer's margin list: the platform's master (with the seller's team) when it
    knows the customer, else the channel and operation center the quotation read."""

    if scope is not None and scope.margin_field:
        return scope.margin_field
    return customer_margin_field(context.channel, context.billing_center_code)


_NO_ID = UUID(int=0)


def _same_group(value: str | None, group: str) -> bool:
    return " ".join((value or "").split()).casefold() == " ".join(group.split()).casefold()


def _group_scope(nit: str, group: str, scopes: Mapping[str, CustomerScope]) -> CustomerScope:
    """The scope a business group's quotation checks its supports against (2026-11-24): the
    group itself, with every channel, business unit, regional and branch of its customers.

    Without it the quotation had no customer, and a group's support (no NIT, the group's name)
    never applied, since it only covers a customer of that group.
    """

    every = list(scopes.values())
    return CustomerScope(
        nit=nit,
        channels=frozenset().union(*(item.channels for item in every)),
        business_units=frozenset().union(*(item.business_units for item in every)),
        regionals=frozenset().union(*(item.regionals for item in every)),
        branches=frozenset().union(*(item.branches for item in every)),
        business_group=group,
    )


def _group_agreements(agreements: Sequence[Agreement], group: str) -> list[Agreement]:
    """The supports of a business group's quotation (2026-11-19): the general ones (no NIT)
    and the group's (``customer_group``). A support of one NIT of the group never covers the
    whole group.

    The group's supports are loaded one per NIT (``bulk/groups``, ``group_wide``): the source
    already gives them as one, with no NIT (:func:`~app.modules.order_validation.domain.rules.
    whole_groups`), and they are taken for the whole quotation.

    A support of one NIT keeps its NIT and stays that customer's, even though it carries the
    customer's group (the master fills ``customer_group`` of every customer support): before
    2026-11-23 it covered the whole group's quotation by mistake.
    """

    kept: dict[Agreement, Agreement] = {}
    for item in agreements:
        if item.customer_nit is None and not item.customer_group:
            kept.setdefault(item, item)
            continue
        if item.customer_nit is not None or not _same_group(item.customer_group, group):
            continue
        whole = replace(item, customer_nit=None, customer_branch_id=None)
        kept.setdefault(replace(whole, id=_NO_ID, dwh_unit_cost=None), whole)
    return list(kept.values())


def _setup(context: CustomerContext) -> _Setup:
    basis = BASIS.get(_margin_field(context), "lista")
    # A customer's quotation with the Mayoristas margin is costed as Mayoristas, whatever its
    # list (2026-11-27), as the supports master does; a list update keeps its list's family.
    family = (
        pricing.customer_family(context.price_list_id, basis)
        if context.nit
        else pricing.family(context.price_list_id, basis)
    )
    return _Setup(
        family=family,
        plans=pricing.stock_plans(
            context.price_list_id,
            context.cost_centers,
            context.cost_warehouses,
            context.promo_warehouses,
        ),
        regional=pricing.regional_of(context.cost_centers, context.billing_center_code),
    )


class QuotationService:
    """Build quotations from the warehouse, price them, validate them and export the update."""

    def __init__(
        self,
        repository: QuotationRepository,
        warehouse: WarehouseSource,
        masters: MasterSource,
        supports: SupportSource,
        managers: ManagerPolicy,
        calendar: Calendar,
        workbook: ExportWriter,
        flat_file: ExportWriter,
        policy: QuotationPolicy | None = None,
        max_lines: int = 3000,
        approvers: ManagerPolicy | None = None,
        sales: SalesScopeResolver | None = None,
        offer_writer: OfferWriter | None = None,
        lines_writer: LinesWriter | None = None,
        list_managers: ManagerPolicy | None = None,
        list_approvers: ManagerPolicy | None = None,
        main_lists: Sequence[str] = (),
        main_managers: ManagerPolicy | None = None,
        main_approvers: ManagerPolicy | None = None,
        support_requests: SupportRequestLinks | None = None,
        sales_backfill: SalesBackfill | None = None,
        team: TeamLookup | None = None,
        directors: ManagerPolicy | None = None,
        template_reader: TemplateReader | None = None,
        template_max_bytes: int = TEMPLATE_MAX_BYTES,
        cost_rules: CostRules | None = None,
        notifier: Notifier | None = None,
        notice_writer: ListNoticeWriter | None = None,
        people: People | None = None,
    ) -> None:
        """Create the service.

        Args:
            repository (QuotationRepository): Quotations and lines.
            warehouse (WarehouseSource): Live warehouse reads.
            masters (MasterSource): Local master copy (products, suppliers, customers).
            supports (SupportSource): Supports master and customer scope.
            managers (ManagerPolicy): Who may quote (commercial area and admins).
            calendar (Calendar): Bogotá calendar.
            workbook (ExportWriter): Writes the update workbook.
            flat_file (ExportWriter): Writes the SIESA import file.
            policy (QuotationPolicy | None): The general rule.
            max_lines (int): Most SKUs per quotation.
            approvers (ManagerPolicy | None): Who validates a confirmed quotation; without
                one only administrators do.
            sales (SalesScopeResolver | None): Each person's customers (salespeople module).
                Without one every reader sees every customer and quotation.
            offer_writer (OfferWriter | None): Writes the offer the customer receives.
            lines_writer (LinesWriter | None): Writes BI's workbook of lines and costs.
            list_managers (ManagerPolicy | None): Who updates price lists (module
                ``actualizacion-listas``); without one only administrators do.
            list_approvers (ManagerPolicy | None): Who validates list updates; without one
                only administrators do.
            main_lists (Sequence[str]): The main lists (general, wholesale, Market): only
                module ``listas-principales`` updates them, never ``actualizacion-listas``.
            main_managers (ManagerPolicy | None): Who updates the main lists.
            main_approvers (ManagerPolicy | None): Who validates their items (BI's analysts
                and leader).
            support_requests (SupportRequestLinks | None): Internal support requests asked
                from a customer quotation (supports module): who reviews them and the latest
                one of each SKU. Without it nobody asks from the quoter.
            sales_backfill (SalesBackfill | None): Reads again, in the background, the last
                sales of a list update built without them. Without it only a refresh does.
            team (TeamLookup | None): The call center (2026-11-23): its leader sees the
                customer quotations of every member of the area.
            directors (ManagerPolicy | None): Comercial's directors (permission
                ``comercial-director``, 2026-11-23): they read every customer quotation and
                edit only their own.
            template_reader (TemplateReader | None): Reads the list update template an
                advisor uploads back without the references to leave out (2026-11-25).
            template_max_bytes (int): Largest template accepted.
            cost_rules (CostRules | None): Module ``ajuste-costos`` (2026-11-25): the
                negotiation threshold and the cost factor of each list family in force.
                Without it, ``policy`` and the code's factors.
            notifier (Notifier | None): Tells BI that a quotation or a list update went to
                validation (2026-12-18), and whoever asked for it that it was loaded in
                SIESA (2026-12-23). Without it nobody is told.
            notice_writer (ListNoticeWriter | None): Writes the «Actualización de lista de
                precios» workbook of a list update (2026-12-18).
            people (People | None): Finds who sent an update to validation when another
                person created it. Without it only the creator is told.
        """

        self.notifier = notifier
        self.people = people
        self.notice_writer = notice_writer
        self.cost_rules = cost_rules
        self.template_reader = template_reader
        self.template_max_bytes = template_max_bytes
        self.directors = directors
        self.team = team
        self.sales_backfill = sales_backfill
        self.support_requests = support_requests
        self.list_managers = list_managers
        self.list_approvers = list_approvers
        self.main_managers = main_managers
        self.main_approvers = main_approvers
        self.list_max_lines = LIST_MAX_LINES
        # Seconds the last sales of a list update may take; ``None`` is the warehouse's own
        # limit. The background sync of the main lists raises it: list 1 and 1M took 32 to 33 s.
        self.list_sales_timeout: float | None = None
        self.main_list_order = tuple(
            dict.fromkeys(code.strip() for code in main_lists if code.strip())
        )
        self.main_lists = frozenset(self.main_list_order)
        self.repository = repository
        self.offer_writer = offer_writer
        self.lines_writer = lines_writer
        self.warehouse = warehouse
        self.masters = masters
        self.supports = supports
        self.managers = managers
        self.calendar = calendar
        self.workbook = workbook
        self.flat_file = flat_file
        self.policy = policy or QuotationPolicy()
        self.max_lines = max_lines
        self.approvers = approvers
        self.sales = sales

    # ------------------------------------------------------------ access

    def _policies(self, kind: str) -> tuple[ManagerPolicy | None, ManagerPolicy | None]:
        """Who manages and who validates each kind (module ``cotizador`` or
        ``actualizacion-listas``)."""

        if kind == vocabulary.LIST_UPDATE:
            return self.list_managers, self.list_approvers
        if kind == vocabulary.MAIN_LIST:
            return self.main_managers, self.main_approvers
        if kind != vocabulary.QUOTATION:
            raise InvalidInputError("Tipo desconocido: cotizacion, lista o principal")
        return self.managers, self.approvers

    @staticmethod
    def _noun(kind: str) -> str:
        return "la actualización" if kind in vocabulary.LIST_KINDS else "la cotización"

    async def can_manage(self, principal: Principal, kind: str = vocabulary.QUOTATION) -> bool:
        """Whether the caller quotes: Comercial, and BI too (it validates and also quotes).
        For list updates, whoever manages ``actualizacion-listas``."""

        managers, approvers = self._policies(kind)
        if principal.is_platform_admin:
            return True
        if managers is not None and await managers.is_manager(principal):
            return True
        return approvers is not None and await approvers.is_manager(principal)

    async def can_validate(self, principal: Principal, kind: str = vocabulary.QUOTATION) -> bool:
        """Who validates each kind. A customer quotation pending validation is also validated
        from ``actualizacion-listas`` (BI, 2026-11-19): whoever validates list updates
        validates it too."""

        _, approvers = self._policies(kind)
        if principal.is_platform_admin:
            return True
        if approvers is not None and await approvers.is_manager(principal):
            return True
        return (
            kind == vocabulary.QUOTATION
            and self.list_approvers is not None
            and await self.list_approvers.is_manager(principal)
        )

    async def _sees_all(self, principal: Principal, kind: str = vocabulary.QUOTATION) -> bool:
        """Validators and moderators read every quotation, and Comercial's directors every
        customer quotation (2026-11-23); anyone else only the ones they reach."""

        if principal.is_moderator or await self.can_validate(principal, kind):
            return True
        return (
            kind == vocabulary.QUOTATION
            and self.directors is not None
            and await self.directors.is_manager(principal)
        )

    async def can_edit(self, principal: Principal, quotation: Quotation) -> bool:
        """Whether the caller may change the quotation, whatever its status: its creator, its
        validators, the coordinator of the seller who created it (2026-12-10) and, on the
        main lists, whoever manages them. Those who only see it (a quotation of a team
        customer made by someone else, a director, the call center's leader) never do.

        Made by delegation (2026-12-21): the holder of its salesperson and the holder's
        coordinator edit it; its creator, only while one of its salespeople is still delegated
        to them (afterwards they only read it).
        """

        if await self.can_validate(principal, quotation.kind):
            return True
        if quotation.kind == vocabulary.MAIN_LIST:
            # The main lists are one shared board: whoever manages the module edits every list.
            return quotation.created_by_id == principal.access_user_id or await self.can_manage(
                principal, quotation.kind
            )
        scope = await self._scope(principal, quotation.kind)
        if quotation.created_by_id == principal.access_user_id:
            return not self._delegation_over(scope, quotation)
        if self._holds(scope, quotation):
            return True
        return quotation.kind == vocabulary.QUOTATION and (
            self._team_made(scope, quotation) or self._made_in_view(principal, scope, quotation)
        )

    async def _require_owner_or_validator(
        self, principal: Principal, quotation: Quotation, action: str
    ) -> None:
        if await self.can_edit(principal, quotation):
            return
        reason = await self.read_only_reason(principal, quotation, editable=False)
        if reason is not None:
            raise ForbiddenError(reason)
        raise ForbiddenError(f"Solo quien creó {self._noun(quotation.kind)} puede {action}")

    async def read_only_reason(
        self, principal: Principal, quotation: Quotation, *, editable: bool | None = None
    ) -> str | None:
        """Why its creator may no longer change a quotation made by delegation: «La delegación
        terminó: la cotización pasó a {titular}» (2026-12-21). ``None`` in any other case.

        Args:
            principal (Principal): The caller.
            quotation (Quotation): The quotation.
            editable (bool | None): :meth:`can_edit` when already known.

        Returns:
            str | None: The reason, or ``None``.
        """

        if (
            not quotation.delegated_seller_codes
            or quotation.created_by_id != principal.access_user_id
        ):
            return None
        if editable is None:
            editable = await self.can_edit(principal, quotation)
        if editable:
            return None
        holders = ", ".join(
            f"{name} ({code})" if name != code else code
            for code, name in await self.delegated_from(quotation) or []
        )
        return f"La delegación terminó: {self._noun(quotation.kind)} pasó a {holders}"

    async def _require_manager(
        self, principal: Principal, kind: str = vocabulary.QUOTATION
    ) -> None:
        if not await self.can_manage(principal, kind):
            if kind == vocabulary.MAIN_LIST:
                raise ForbiddenError("No tienes permiso para actualizar las listas principales")
            if kind == vocabulary.LIST_UPDATE:
                raise ForbiddenError("No tienes permiso para actualizar listas de precios")
            raise ForbiddenError("No tienes permiso para usar el cotizador")

    async def can_read(self, principal: Principal, kind: str = vocabulary.QUOTATION) -> bool:
        """Read on the quoter in either area (comercial quotes, BI validates); the customer
        quotations also for whoever validates list updates (:meth:`can_validate`)."""

        managers, approvers = self._policies(kind)
        if principal.is_platform_admin:
            return True
        if managers is not None and await managers.can_read(principal):
            return True
        if approvers is not None and await approvers.can_read(principal):
            return True
        return kind == vocabulary.QUOTATION and await self.can_validate(principal, kind)

    async def _require_reader(self, principal: Principal, kind: str = vocabulary.QUOTATION) -> None:
        if not await self.can_read(principal, kind):
            if kind == vocabulary.MAIN_LIST:
                raise ForbiddenError("No tienes permiso para consultar las listas principales")
            if kind == vocabulary.LIST_UPDATE:
                raise ForbiddenError(
                    "No tienes permiso para consultar las actualizaciones de listas"
                )
            raise ForbiddenError("No tienes permiso para consultar el cotizador")

    def is_main_list(self, price_list_id: str | None) -> bool:
        """One of the main lists: only module ``listas-principales`` updates it."""

        return (price_list_id or "").strip() in self.main_lists

    def list_allowed(self, kind: str, price_list_id: str | None) -> bool:
        """Whether a list update of this kind may take the list: the main lists go to
        ``principal`` and every other list to ``lista``."""

        return (kind == vocabulary.MAIN_LIST) == self.is_main_list(price_list_id)

    def _check_list_kind(self, kind: str, price_list_id: str | None) -> None:
        """Raise when the list belongs to the other module.

        Raises:
            ForbiddenError: A main list asked from ``actualizacion-listas``.
            InvalidInputError: Any other list asked from ``listas-principales``.
        """

        if self.list_allowed(kind, price_list_id):
            return
        if kind == vocabulary.MAIN_LIST:
            raise InvalidInputError(
                f"La lista {price_list_id} no es una lista principal: actualízala en "
                "Actualización de listas"
            )
        raise ForbiddenError(
            f"La lista {price_list_id} es una lista principal: solo se actualiza en Listas "
            "principales (BI)"
        )

    async def _check_restricted(self, principal: Principal, quotation: Quotation) -> None:
        """A stored list update whose list moved to the other module is not touched here."""

        if quotation.is_list_update:
            self._check_list_kind(quotation.kind, quotation.price_list_id)

    async def permissions(
        self, principal: Principal, kind: str = vocabulary.QUOTATION
    ) -> Permissions:
        """Whether the caller may quote or validate, and the salesperson linked by e-mail.

        A warehouse outage never hides the page: the seller is just unknown. A list update
        has no salesperson.
        """

        can_manage = await self.can_manage(principal, kind)
        seller = None
        if can_manage and kind == vocabulary.QUOTATION:
            try:
                sellers = await self.warehouse.sellers(principal.identity_email)
            except Exception:  # noqa: BLE001 - the link is a convenience
                sellers = []
            seller = sellers[0] if sellers else None
        scope = await self._scope(principal) if kind == vocabulary.QUOTATION else None
        # Everyone who quotes asks, approvers too (2026-11-19); nobody approves their own.
        can_request = (
            kind == vocabulary.QUOTATION and can_manage and self.support_requests is not None
        )
        sees_all = await self._sees_all(principal, kind)
        assigned = kind == vocabulary.QUOTATION and (
            await self._led_members(principal) is not None or self._coordinates(scope)
        )
        team_scope = "all" if sees_all else "assigned" if assigned else None
        return Permissions(
            can_manage,
            seller,
            await self.can_validate(principal, kind),
            scope.scope if scope is not None else None,
            can_request,
            await self.can_see_rules(principal),
            can_see_team=team_scope is not None,
            team_scope=team_scope,
            delegated_sellers=tuple(await self.delegated_sellers(principal))
            if kind in (vocabulary.QUOTATION, vocabulary.LIST_UPDATE)
            else (),
        )

    async def can_see_rules(self, principal: Principal) -> bool:
        """BI's members (the quoter's validators and the main lists' area) and admins see
        the calculation rules; Comercial sees the operating manual."""

        if principal.is_platform_admin:
            return True
        for policy in (
            self.approvers,
            self.list_approvers,
            self.main_approvers,
            self.main_managers,
        ):
            if policy is not None and await policy.can_read(principal):
                return True
        return False

    async def support_requests_for(self, detail: QuotationDetail) -> Mapping[str, Any]:
        """The latest internal support request of each SKU of a customer quotation.

        Never fails the quotation: when the supports side cannot answer, no request shows.
        """

        if self.support_requests is None or detail.quotation.kind != vocabulary.QUOTATION:
            return {}
        try:
            return await self.support_requests.latest_for(detail.quotation.id)
        except Exception as exc:  # noqa: BLE001 - the request status is a convenience
            logger.warning(
                "quotations: support requests of %s not read: %s", detail.quotation.id, exc
            )
            return {}

    async def rule_catalog(self) -> tuple[Section, ...]:
        return catalog(await self._load_policy())

    async def _load_policy(self) -> QuotationPolicy:
        """The negotiation threshold and the cost factors of module ``ajuste-costos``
        (2026-11-25), kept for the rest of the request. Without the module, or when it does
        not answer, the policy the service was built with (``QUOTATIONS_MAX_POINTS_BELOW_
        TARGET`` and the code's factors)."""

        if self.cost_rules is None:
            return self.policy
        try:
            threshold, factors = await self.cost_rules.threshold_and_factors()
        except Exception as exc:  # noqa: BLE001 - the quoter goes on with its defaults
            logger.warning("quotations: cost settings not read: %s", exc)
            return self.policy
        self.policy = replace(
            self.policy, max_points_below_target=threshold, cost_factors=dict(factors)
        )
        return self.policy

    # ------------------------------------------------------------ sales scope

    async def _scope(
        self, principal: Principal, kind: str = vocabulary.QUOTATION
    ) -> SalesScope | None:
        """The caller's sales scope; ``None`` when no resolver is wired (everything).

        A list update takes the scope's ``list_scope`` when it has one (Delegación de clientes,
        2026-12-21): a classification ``all`` gives every customer only in the quoter.
        """

        if self.sales is None:
            return None
        scope = await self.sales.scope_for(principal)
        if kind == vocabulary.LIST_UPDATE and getattr(scope, "list_scope", None) is not None:
            return scope.list_scope  # type: ignore[union-attr]
        return scope

    @staticmethod
    def _base_codes(scope: SalesScope | None) -> tuple[str, ...]:
        """The person's own codes and their team's, never the delegated ones: a delegated
        salesperson never gives a coordinator's powers (2026-12-21)."""

        if scope is None or scope.codes is None:
            return ()
        delegated = set(getattr(scope, "delegated_codes", ()) or ())
        return tuple(code for code in scope.codes if code not in delegated)

    # ------------------------------------------------------------ delegations (2026-12-21)

    @staticmethod
    def _ended(scope: SalesScope | None) -> dict[str, date]:
        """The salespeople delegated to the person before and not any more, with their last
        day: they explain a refusal."""

        if scope is None:
            return {}
        return dict(getattr(scope, "ended_delegations", ()) or ())

    def _delegated_now(self, scope: SalesScope | None) -> list[str]:
        """The salespeople delegated to the person today, without the company's accounts
        (``scope=delegated``)."""

        if scope is None:
            return []
        codes = {code for code, _ in getattr(scope, "delegated", ()) or ()}
        return sorted(codes - self.policy.internal_accounts)

    @staticmethod
    def _by_delegation(scope: SalesScope | None, sellers: Sequence[str]) -> tuple[str, ...]:
        """The delegated codes among the salespeople of the branches a restricted person
        quoted or updated: what makes it a quotation made by delegation."""

        delegated = set(getattr(scope, "delegated_codes", ()) or ()) if scope else set()
        return tuple(sorted(delegated & set(sellers)))

    @staticmethod
    def _outside(
        what: str,
        branches: Sequence[Branch],
        ended: Mapping[str, date] | None,
        default: str | None = None,
    ) -> ForbiddenError:
        """«{what} no está en tu cartera», or that the delegation of its salesperson ended,
        and when, when that is why (2026-12-21)."""

        hits = sorted(
            (ended[code], code, item.salesperson_name or "")
            for item in branches
            if (code := (item.salesperson_code or "").strip()) and code in (ended or {})
        )
        if not hits:
            return ForbiddenError(default or f"{what} no está en tu cartera")
        day, code, name = hits[-1]
        who = f"{name} ({code})" if name else code
        return ForbiddenError(
            f"La delegación de {who} terminó el {day:%d/%m/%Y}: {what[0].lower()}{what[1:]} "
            "ya no está en tu cartera"
        )

    def _holds(self, scope: SalesScope | None, quotation: Quotation) -> bool:
        """The holder of a salesperson the quotation or list update was made for by
        delegation, or that holder's coordinator: they see and edit it."""

        codes = set(quotation.delegated_seller_codes)
        if not codes or scope is None:
            return False
        if codes & set(scope.seller_codes):
            return True
        return self._coordinates(scope) and bool(codes & set(self._base_codes(scope)))

    @staticmethod
    def _delegation_over(scope: SalesScope | None, quotation: Quotation) -> bool:
        """Made by delegation and none of its salespeople is delegated to the caller any more:
        the creator only reads it (it passed to the holder)."""

        codes = quotation.delegated_seller_codes
        if not codes or scope is None or scope.is_all:
            return False
        return not any(scope.allows(code) for code in codes)

    async def _seller_names(self, codes: Sequence[str]) -> dict[str, str]:
        """The salespeople's names, when the scope resolver knows them."""

        lookup = getattr(self.sales, "seller_names", None)
        if lookup is None or not codes:
            return {}
        try:
            return dict(await lookup(list(codes)))
        except Exception as exc:  # noqa: BLE001 - the names are a convenience
            logger.warning("quotations: salespeople names not read: %s", exc)
            return {}

    async def delegated_from(self, quotation: Quotation) -> list[tuple[str, str]] | None:
        """The salespeople a quotation or list update was made for by delegation, as
        ``(code, name)``; ``None`` when it was not.

        Args:
            quotation (Quotation): The quotation.

        Returns:
            list[tuple[str, str]] | None: The salespeople.
        """

        codes = quotation.delegated_seller_codes
        if not codes:
            return None
        names = await self._seller_names(codes)
        if quotation.salesperson_code and quotation.salesperson_name:
            names.setdefault(quotation.salesperson_code, quotation.salesperson_name)
        return [(code, names.get(code) or code) for code in codes]

    async def delegated_sellers(self, principal: Principal) -> list[DelegatedSellerInfo]:
        """The salespeople delegated to the caller today, with their last day.

        Args:
            principal (Principal): The caller.

        Returns:
            list[DelegatedSellerInfo]: The salespeople.
        """

        scope = await self._scope(principal)
        delegated = list(getattr(scope, "delegated", ()) or ()) if scope else []
        names = await self._seller_names([code for code, _ in delegated])
        return [
            DelegatedSellerInfo(code, names.get(code) or code, until) for code, until in delegated
        ]

    @staticmethod
    def _restricted(scope: SalesScope | None) -> bool:
        return scope is not None and not scope.is_all

    def _seller_scope(self, scope: SalesScope | None) -> tuple[str, ...] | None:
        """The seller codes a restricted person works on, without the company's own accounts
        (2026-12-04): a salesperson's, or a coordinator's team. ``None`` for everyone else
        (BI, directors, administrators), who see every branch."""

        if not self._restricted(scope):
            return None
        return tuple(sorted(set(scope.codes or ()) - self.policy.internal_accounts))  # type: ignore[union-attr]

    def _own_codes(self, scope: SalesScope | None) -> tuple[str, ...]:
        """The person's own seller codes, without the company's own accounts: stored on what
        they create so their coordinator reaches it (2026-12-10)."""

        if scope is None:
            return ()
        return tuple(sorted(set(scope.seller_codes) - self.policy.internal_accounts))

    @classmethod
    def _coordinates(cls, scope: SalesScope | None) -> bool:
        """A coordinator: linked to SIESA supervisor codes, so the scope is their sellers'
        (never the delegated ones)."""

        return scope is not None and scope.scope == TEAM_SCOPE and bool(cls._base_codes(scope))

    def _team_made(self, scope: SalesScope | None, quotation: Quotation) -> bool:
        """A customer quotation one of the coordinator's sellers created (2026-12-10), a
        temporary customer's or an empty one included."""

        return (
            quotation.kind == vocabulary.QUOTATION
            and self._coordinates(scope)
            and bool(set(quotation.creator_seller_codes) & set(self._base_codes(scope)))
        )

    @staticmethod
    def _made_in_view(principal: Principal, scope, quotation: Quotation) -> bool:
        """Under a commercial view: a quotation the real user made acting as one of the viewed
        person's sellers (its creator codes are theirs). It is the viewed person's to work on,
        though its author stays the real user (2026-12-18)."""

        return (
            principal.view is not None
            and scope is not None
            and quotation.created_by_id == principal.user_id
            and bool(set(quotation.creator_seller_codes) & set(scope.seller_codes))
        )

    async def _led_members(self, principal: Principal) -> frozenset[UUID] | None:
        """The members of the call center when the caller leads it; ``None`` otherwise."""

        if self.team is None:
            return None
        return await self.team.led_members(principal)

    async def _check_visible(self, principal: Principal, quotation: Quotation) -> None:
        """Outside validation, each person reaches only the quotations they created; the call
        center's leader, also those of its members (2026-11-23). What was made by delegation,
        also the holder of its salesperson and the holder's coordinator (2026-12-21)."""

        if quotation.created_by_id == principal.access_user_id or await self._sees_all(
            principal, quotation.kind
        ):
            return
        if quotation.delegated_seller_codes and self._holds(
            await self._scope(principal, quotation.kind), quotation
        ):
            return
        if quotation.kind == vocabulary.QUOTATION:
            members = await self._led_members(principal)
            if members is not None and quotation.created_by_id in members:
                return
            # A coordinator sees the quotations of their sellers' customers (2026-11-23) and
            # whatever their sellers created (2026-12-10). Under a commercial view, a seller
            # too: the real user's quotations made as them are among them (2026-12-18).
            scope = await self._scope(principal)
            if self._team_made(scope, quotation) or (
                (self._coordinates(scope) or principal.view is not None)
                and scope is not None
                and (
                    scope.is_all
                    or (quotation.salesperson_code or "").strip() in self._base_codes(scope)
                )
            ):
                return
            if self._made_in_view(principal, scope, quotation):
                return
        # The main lists are one shared board: whoever reads the module sees every list.
        if quotation.kind == vocabulary.MAIN_LIST and await self.can_read(
            principal, quotation.kind
        ):
            return
        if quotation.is_list_update:
            raise ForbiddenError("Solo puedes ver las actualizaciones que creaste")
        raise ForbiddenError("Solo puedes ver las cotizaciones que creaste")

    async def customers(
        self,
        principal: Principal,
        scope: str,
        q: str | None,
        page: int,
        size: int,
        kind: str = vocabulary.QUOTATION,
    ) -> tuple[CustomerPage, bool]:
        """Customers to quote: the caller's portfolio (``mine``) or all.

        With a scope resolver the server decides: a salesperson or supervisor gets their
        portfolio or their team's whatever ``scope`` asks, and someone without a link gets
        none. Only a person whose scope is ``all`` chooses between ``mine`` and ``all``.
        ``delegated`` (2026-12-21) gives only the customers of the salespeople delegated to the
        caller today, in the quoter and in the list updates.

        Returns:
            tuple[CustomerPage, bool]: The page and whether the caller is linked to a seller.
        """

        internal = sorted(self.policy.internal_accounts)
        if kind in vocabulary.LIST_KINDS:
            await self._require_manager(principal, kind)
            _page(page, size)
            sales = await self._scope(principal, kind) if kind == vocabulary.LIST_UPDATE else None
            if scope == "delegated":
                codes = self._delegated_now(sales)
                return await self.masters.customers(codes, q, page, size, internal=internal), False
            # A list update of a restricted person starts from their own customers
            # (2026-12-04); the rest search every customer.
            mine = self._seller_scope(sales) if kind == vocabulary.LIST_UPDATE else None
            found = await self.masters.customers(
                list(mine) if mine is not None else None, q, page, size, internal=internal
            )
            return found, False
        await self._require_manager(principal)
        _page(page, size)
        sales = await self._scope(principal)
        if scope == "delegated":
            linked = sales is not None and bool(
                sales.seller_codes or sales.supervisor_codes or self._delegated_now(sales)
            )
            codes = self._delegated_now(sales)
            return await self.masters.customers(codes, q, page, size, internal=internal), linked
        if sales is not None:
            linked = bool(
                sales.seller_codes or sales.supervisor_codes or self._delegated_now(sales)
            )
            if sales.is_all:
                codes = list(sales.seller_codes) if scope == "mine" else None
            else:
                # Only their branches, never the company's own accounts (2026-12-04).
                codes = list(self._seller_scope(sales) or ())
            return await self.masters.customers(codes, q, page, size, internal=internal), linked
        if scope == "mine":
            codes = [
                seller.code for seller in await self.warehouse.sellers(principal.identity_email)
            ]
            return await self.masters.customers(codes, q, page, size, internal=internal), bool(
                codes
            )
        try:
            linked = bool(await self.warehouse.sellers(principal.identity_email))
        except Exception:  # noqa: BLE001 - searching every customer needs no warehouse
            linked = False
        return await self.masters.customers(None, q, page, size, internal=internal), linked

    async def business_groups(
        self, principal: Principal, scope: str, q: str | None, page: int, size: int
    ) -> tuple[GroupPage, bool]:
        """Business groups to quote, with the same portfolio rule as :meth:`customers`: a
        salesperson or supervisor gets the groups of their customers (or their team's), and
        only a person who sees every customer chooses between ``mine`` and ``all``.
        ``delegated`` gives the groups of the delegated salespeople's customers (2026-12-21).

        Returns:
            tuple[GroupPage, bool]: The page and whether the caller is linked to a seller.
        """

        await self._require_manager(principal)
        _page(page, size)
        sales = await self._scope(principal)
        if scope == "delegated":
            codes = self._delegated_now(sales)
            return await self.masters.business_groups(codes, q, page, size), bool(codes)
        if sales is not None:
            linked = bool(
                sales.seller_codes or sales.supervisor_codes or self._delegated_now(sales)
            )
            if sales.is_all:
                codes = list(sales.seller_codes) if scope == "mine" else None
            else:
                codes = list(self._seller_scope(sales) or ())
            return await self.masters.business_groups(codes, q, page, size), linked
        if scope == "mine":
            codes = [
                seller.code for seller in await self.warehouse.sellers(principal.identity_email)
            ]
            return await self.masters.business_groups(codes, q, page, size), bool(codes)
        return await self.masters.business_groups(None, q, page, size), False

    async def customer_branches(
        self, principal: Principal, customer_nit: str
    ) -> list[CustomerBranchOption]:
        """The branches of a customer, to quote one alone (2026-11-24). The selector only
        shows up when the customer has more than one; the same portfolio rule as quoting it.
        """

        await self._require_manager(principal)
        nit = normalize_nit(customer_nit)
        branches = await self.masters.customer_branches(nit)
        if not branches:
            raise NotFoundError(f"No se encontró el cliente con NIT {nit}")
        sales = await self._scope(principal)
        mine = self._seller_scope(sales)
        if mine is None:
            return branches
        # A restricted person sees only their own branches of the customer (2026-12-04).
        own = [branch for branch in branches if branch.salesperson_code in mine]
        if not own:
            raise self._outside(f"El cliente {nit}", branches, self._ended(sales))  # type: ignore[arg-type]
        return own

    # ------------------------------------------------------------ build

    async def _context(
        self,
        nit: str,
        seller_scope: tuple[str, ...] | None = None,
        branch_id: str | None = None,
        *,
        ended: Mapping[str, date] | None = None,
    ) -> CustomerContext:
        """The customer as one (its branches merged), or one branch of it (``branch_id``,
        2026-11-24): then only that branch decides the list, channel, center and seller.

        Segmentation by branch and seller (2026-12-04, Daniel): with ``seller_scope`` (a
        restricted person's codes) only their branches count, for the context, the sales and
        the supports, and a branch of another seller is refused. Without it, the branches of
        the company's own accounts do not vote while a commercial one exists.

        Branches of several channels or lists never block the quotation (2026-12-24, Daniel;
        from 2026-12-04 a branch had to be picked): the highest channel gives the list, the
        margin and the seller (:func:`rules.leading_branches`), and when its branches carry
        several lists, the dearest one. The seller checks the prices before sending it.
        ``ended`` (delegated codes no longer delegated, with their last day) explains a refusal.

        Raises:
            NotFoundError: No such customer, or no such branch.
            ForbiddenError: Not in the person's portfolio, or a branch of another seller.
            InvalidInputError: The branch is not one of the customer's.
        """

        branches = await self.warehouse.branches(nit)
        if not branches:
            raise NotFoundError(f"No se encontró el cliente con NIT {nit}")
        visible = rules.visible_branches(branches, seller_scope, self.policy.internal_accounts)
        if seller_scope is not None and not visible:
            raise self._outside(f"El cliente {nit}", branches, ended)
        if branch_id is not None:
            # Anyone else picks any branch, the company's own accounts included.
            pool = visible if seller_scope is not None else branches
            chosen = [item for item in pool if item.branch_id == branch_id]
            if not chosen:
                if any(item.branch_id == branch_id for item in branches):
                    raise self._outside(
                        f"La sucursal {branch_id} del cliente {nit}",
                        [item for item in branches if item.branch_id == branch_id],
                        ended,
                    )
                known = ", ".join(sorted({item.branch_id or "" for item in pool} - {""}))
                raise InvalidInputError(
                    f"La sucursal {branch_id} no existe para el NIT {nit} (sucursales: {known})"
                )
            deciding = leading = chosen
        else:
            deciding = visible
            _, leading = rules.leading_branches(deciding, await self.supports.branch_margins(nit))
        several = len(leading) < len([item for item in deciding if item.is_active] or deciding)
        lists = rules.price_lists_of(leading)
        if len(lists) > 1:
            highest = await self.warehouse.highest_price_list(lists)
            leading = [item for item in leading if item.price_list_id == highest] or leading
        draft = rules.customer_context(nit, deciding, leading=leading)
        shared = await self.warehouse.price_list_customers(draft.price_list_id)
        context = rules.customer_context(nit, deciding, shared, leading)
        if several:
            context = replace(context, warnings=(*context.warnings, "canales_distintos"))
        if branch_id is not None:
            context = replace(context, customer_branch_id=branch_id)
        if seller_scope is not None:
            context = replace(
                context,
                seller_scope=seller_scope,
                scope_branches=tuple(item.branch_id for item in deciding if item.branch_id),
                scope_sellers=_sellers_of(deciding),
            )
        if context.price_list_id == vocabulary.GENERAL_PRICE_LIST:
            context = replace(context, warnings=(*context.warnings, "lista_general"))
        return context

    async def _group_context(
        self,
        group: str,
        seller_scope: tuple[str, ...] | None = None,
        ended: Mapping[str, date] | None = None,
    ) -> CustomerContext:
        """A business group as one customer (2026-11-19): the branches of every NIT decide
        the list, channel and center by majority (``listas_distintas`` when they differ); the
        NIT with the most active branches stands for the group. With ``seller_scope`` (a
        restricted person, 2026-12-04) only their branches of the group count, for the
        context and the sales; without it the company's own accounts do not vote."""

        name = (group or "").strip()
        if not name:
            raise InvalidInputError("Elige el grupo empresarial")
        nits = await self.masters.group_nits(name)
        if not nits:
            raise NotFoundError(f"No se encontró el grupo empresarial {name}")
        every = await self.warehouse.group_branches(nits)
        if not every:
            raise NotFoundError(f"El grupo empresarial {name} no tiene sucursales en SIESA")
        branches = rules.visible_branches(every, seller_scope, self.policy.internal_accounts)
        if seller_scope is not None:
            if not branches:
                raise self._outside(f"El grupo empresarial {name}", every, ended)
            # Only the NITs where the person has a branch.
            nits = sorted({branch.nit for branch in branches if branch.nit}) or nits
        active: dict[str, int] = {}
        for branch in branches:
            if branch.nit:
                active[branch.nit] = active.get(branch.nit, 0) + int(branch.is_active)
        leader = min(active or {nits[0]: 0}, key=lambda nit: (-active.get(nit, 0), nit))
        draft = rules.customer_context(leader, branches)
        shared = await self.warehouse.price_list_customers(draft.price_list_id)
        context = replace(
            rules.customer_context(leader, branches, shared),
            name=name,
            business_group=name,
            group_nits=tuple(nits),
            seller_scope=seller_scope,
            scope_sellers=_sellers_of(branches) if seller_scope is not None else (),
        )
        if context.price_list_id == vocabulary.GENERAL_PRICE_LIST:
            context = replace(context, warnings=(*context.warnings, "lista_general"))
        return context

    async def _price(
        self,
        context: CustomerContext,
        entries: Sequence[_Entry],
        audience: _Audience | None = None,
    ) -> tuple[list[QuotationLine], date | None]:
        """Price SKUs (from the sales window or added) keeping each entry's id and position.

        The product copy goes first (it gives the supplier of each SKU); then the warehouse
        reads and the supports are fetched at the same time.

        With an ``audience`` (a list update) each line is compared against the list's price
        in force (a placeholder of $1 or less is no price), the supports are those of every
        customer of the list, and each entry carries its last sale.
        """

        # The threshold and the cost factors in force (module ``ajuste-costos``), also for a
        # quotation that starts empty: it stores the threshold it was built with.
        await self._load_policy()
        if not entries:
            return [], None
        setup = _setup(context)
        skus = [entry.sku for entry in entries]
        sources = {entry.sku: entry.sale or entry.item for entry in entries}
        products = await self.masters.products(skus)

        def supplier_of(sku: str) -> str | None:
            product = products.get(sku)
            source = sources.get(sku)
            return (product.supplier_code if product else None) or (
                source.supplier_code if source else None
            )

        codes = sorted({code for code in map(supplier_of, skus) if code})

        async def list_prices() -> dict[str, ListPrice]:
            # A temporary customer has no list in SIESA.
            if not context.price_list_id:
                return {}
            return await self.warehouse.list_prices(context.price_list_id, skus)

        async def costs_by_center() -> dict[str, CostInfo]:
            # One read per center, at the same time; each SKU keeps the costliest.
            rows = await asyncio.gather(
                *(self.warehouse.costs(skus, plan) for plan in setup.plans.values())
            )
            return pricing.highest_cost(dict(zip(setup.plans, rows, strict=True)))

        group = context.business_group if audience is None else None
        if group:
            nits = list(context.group_nits) or await self.masters.group_nits(group)
        else:
            nits = list(audience.nits) if audience is not None else [context.nit]
        # The main lists never take a support (BI, 2026-12-15): one customer's tactical
        # support priced a whole list (21674 on list 001 with DARTUL's 15 %).
        unsupported = audience is not None and self.is_main_list(context.price_list_id)

        async def agreements_of() -> list[Agreement]:
            if unsupported:
                return []
            return list(await self.supports.agreements(codes, skus, nits))

        async def scopes_of() -> dict[str, CustomerScope]:
            if unsupported:
                return {}
            return dict(await self.supports.customers(nits))

        stock_scope = pricing.stock_scope(
            context.price_list_id,
            context.cost_centers,
            context.cost_warehouses,
            context.promo_warehouses,
        )
        (
            costs,
            prices,
            taxes,
            agreements,
            scopes,
            names,
            increases,
            latest_increases,
            increase_dates,
            stock_rows,
        ) = await asyncio.gather(
            costs_by_center(),
            list_prices(),
            self.warehouse.value_tax_keys(skus),
            agreements_of(),
            scopes_of(),
            self.masters.supplier_names(codes),
            self.masters.pending_increases(skus),
            self.masters.latest_increase_costs(skus),
            self.masters.increase_dates(skus),
            self.warehouse.stock(skus, stock_scope.warehouses, stock_scope.centers),
        )
        stock = stock_totals(stock_rows)
        if group:
            agreements = _group_agreements(agreements, group)
        # A group has no one customer: its margin list comes from the majority channel, and its
        # supports are checked against the whole group (_group_scope).
        scope = _group_scope(context.nit, group, scopes) if group else scopes.get(context.nit)
        branch = context.customer_branch_id if audience is None and not group else None
        if branch:
            # A quotation by branch (2026-11-24): that branch's scope and margin list, and its
            # NIT-sucursal supports, which never cover the NIT as a whole.
            scope = await self.supports.branch_scope(context.nit, branch) or (
                replace(scope, branches=frozenset({branch})) if scope else None
            )
        elif (
            context.seller_scope is not None and scope is not None and audience is None
        ) and not group:
            # A restricted person's NIT (2026-12-04): the NIT-sucursal supports of their own
            # branches only; a support of another seller's branch never applies. A stored
            # quotation does not keep its branches: they are read again.
            own = context.scope_branches or tuple(
                item.branch_id
                for item in await self.warehouse.branches(context.nit)
                if item.branch_id and item.salesperson_code in context.seller_scope
            )
            scope = replace(scope, branches=frozenset(own))
        if audience is None and not group and not branch and scope is not None:
            scope = await self._highest_margin(context, scope)
        margin_scope = None if group else scope
        today = self.calendar.today()
        lines: list[QuotationLine] = []
        for entry in entries:
            sku, supplier = entry.sku, supplier_of(entry.sku)
            if audience is not None:
                listed = prices.get(sku)
                base = listed.price if listed is not None else None
                placeholder = base is not None and base <= 1
                line = rules.build_line(
                    entry.position,
                    sku,
                    entry.sale,
                    item=entry.item,
                    nit=context.nit,
                    channel=context.channel,
                    # A list of the skill's families takes its family's margin (2026-11-26).
                    margin_field=pricing.list_margin_field(context.price_list_id)
                    or _margin_field(context),
                    scope=None,
                    product=products.get(sku),
                    supplier_name=names.get(supplier or ""),
                    cost=costs.get(sku),
                    list_price=listed,
                    tax=taxes.get(sku),
                    agreements=[
                        item
                        for item in agreements
                        if item.supplier_code in (supplier, None)
                        and item.product_sku in (sku, None)
                    ],
                    policy=self.policy,
                    day=today,
                    line_id=entry.line_id,
                    price_family=setup.family,
                    regional=setup.regional,
                    increase=increases.get(sku),
                    latest_increase=latest_increases.get(sku),
                    list_scopes=scopes,
                    base_price=None if placeholder else base,
                    origin=entry.origin or vocabulary.ADDED,
                )
                if placeholder:
                    line = replace(line, problems=(*line.problems, "precio_marcador"))
                lines.append(line)
                continue
            lines.append(
                rules.build_line(
                    entry.position,
                    sku,
                    entry.sale,
                    item=entry.item,
                    nit=context.nit,
                    channel=context.channel,
                    margin_field=_margin_field(context, margin_scope),
                    scope=scope,
                    product=products.get(sku),
                    supplier_name=names.get(supplier or ""),
                    cost=costs.get(sku),
                    list_price=prices.get(sku),
                    tax=taxes.get(sku),
                    agreements=[
                        item
                        for item in agreements
                        if item.supplier_code in (supplier, None)
                        and item.product_sku in (sku, None)
                    ],
                    policy=self.policy,
                    day=today,
                    line_id=entry.line_id,
                    price_family=setup.family,
                    regional=setup.regional,
                    increase=increases.get(sku),
                    latest_increase=latest_increases.get(sku),
                    origin=entry.origin,
                )
            )
        # The stock is the consolidated one of the warehouses of the chosen operation centers
        # (every center: Nacional), not the cost's warehouse (2026-11-19).
        lines = [
            replace(
                line,
                stock_on_hand=stock[line.sku].on_hand if line.sku in stock else Decimal(0),
                stock_available=stock[line.sku].available if line.sku in stock else Decimal(0),
                # The latest supplier price increase of the SKU, when it has one (2026-11-23).
                increase_on=increase_dates.get(line.sku),
            )
            for line in lines
        ]
        snapshot = max(
            (cost.snapshot_date for cost in costs.values() if cost.snapshot_date), default=None
        )
        return lines, snapshot

    async def _highest_margin(
        self, context: CustomerContext, scope: CustomerScope
    ) -> CustomerScope:
        """The scope of a whole NIT with the margin list of its highest channel (2026-12-24),
        the one that gave the quotation its list: the master merges the branches by majority.

        The branches are read again (a stored quotation does not keep them), only when their
        margin lists differ. A temporary customer has no list nor branches to read.
        """

        if not context.price_list_id:
            return scope
        margins = await self.supports.branch_margins(context.nit)
        if len(set(margins.values())) < 2:
            return scope
        branches = rules.visible_branches(
            await self.warehouse.branches(context.nit),
            context.seller_scope,
            self.policy.internal_accounts,
        )
        if not branches:
            return scope
        return replace(scope, margin_field=rules.leading_branches(branches, margins)[0])

    async def _window_sales(self, context: CustomerContext, months: int) -> list[LastSale]:
        """The last sale of each product the customer (its group, or the branch quoted)
        bought in the window. A restricted person reads only their own branches (2026-12-04).
        A service is not quoted (2026-12-18)."""

        mine = context.seller_scope
        if context.business_group:
            nits = list(context.group_nits) or await self.masters.group_nits(context.business_group)
            sales = await self.warehouse.group_last_sales(nits, months, seller_scope=mine)
        elif context.customer_branch_id:
            sales = await self.warehouse.last_sales(
                context.nit, months, context.customer_branch_id, seller_scope=mine
            )
        else:
            sales = await self.warehouse.last_sales(context.nit, months, seller_scope=mine)
        return [sale for sale in sales if not rules.is_service(sale.category)]

    async def _build(
        self,
        context: CustomerContext,
        months: int,
        added: Sequence[str] = (),
        reserved: int = 0,
        history: bool = True,
        in_siesa: bool = True,
    ) -> tuple[list[QuotationLine], date | None]:
        """Lines of the sales window plus the SKUs the advisor had added.

        ``reserved`` lines (the local products a refresh keeps) count toward the maximum.
        Without ``history`` (a quotation that started empty) only the added SKUs are priced,
        each with its last sale when the customer bought it in the window (2026-12-22); the
        rest of the sales stay out. A temporary customer (not ``in_siesa``) has none.
        """

        sales: list[LastSale] = []
        if history or (added and in_siesa):
            sales = await self._window_sales(context, months)
        if not history:
            wanted = set(added)
            sales = [sale for sale in sales if sale.sku in wanted]
        sold = {sale.sku for sale in sales}
        extra = [sku for sku in added if sku not in sold]
        total = len(sales) + len(extra) + reserved
        if total > self.max_lines:
            raise InvalidInputError(
                f"El cliente tiene {total} referencias; el máximo es {self.max_lines}"
            )
        items = await self.warehouse.items(extra) if extra else {}
        entries = [
            _Entry(
                sale.sku,
                position,
                uuid4(),
                sale=sale,
                origin=None if history else vocabulary.ADDED,
            )
            for position, sale in enumerate(sales, start=1)
        ]
        entries += [
            _Entry(sku, len(entries) + offset, uuid4(), item=items[sku])
            for offset, sku in enumerate((sku for sku in extra if sku in items), start=1)
        ]
        return await self._price(context, entries)

    @staticmethod
    def _stored_context(quotation: Quotation) -> CustomerContext:
        """The customer as the quotation keeps it, to price SKUs without asking the warehouse."""

        return CustomerContext(
            nit=quotation.customer_nit,
            name=quotation.customer_name,
            channel_code=quotation.channel_code,
            channel=quotation.channel,
            price_list_id=quotation.price_list_id,
            price_list_name=quotation.price_list_name,
            price_list_customers=quotation.price_list_customers,
            billing_center_code=quotation.billing_center_code,
            salesperson_code=quotation.salesperson_code,
            salesperson_name=quotation.salesperson_name,
            warnings=quotation.warnings,
            cost_centers=quotation.cost_centers,
            cost_warehouses=quotation.cost_warehouses,
            promo_warehouses=quotation.promo_warehouses,
            # The group's NITs are read again when it is priced.
            business_group=quotation.business_group,
            customer_branch_id=quotation.customer_branch_id,
            seller_scope=quotation.seller_scope,
        )

    @staticmethod
    def _customer_fields(context: CustomerContext) -> dict[str, object]:
        """Header fields that come from the customer and how it is priced."""

        setup = _setup(context)
        general = context.price_list_id == vocabulary.GENERAL_PRICE_LIST
        return {
            "customer_name": context.name,
            "channel_code": context.channel_code,
            "channel": context.channel,
            "price_list_id": context.price_list_id,
            "price_list_name": context.price_list_name,
            "price_list_customers": context.price_list_customers,
            "billing_center_code": context.billing_center_code,
            "salesperson_code": context.salesperson_code,
            "salesperson_name": context.salesperson_name,
            "warnings": context.warnings,
            "cost_centers": context.cost_centers,
            "cost_warehouses": context.cost_warehouses,
            "promo_warehouses": context.promo_warehouses,
            "regional": setup.regional,
            "price_family": setup.family,
            "stock_source": setup.stock_label,
            # List 1 is never updated from a quotation: its customer gets a new list.
            "list_action": vocabulary.CREATE_LIST if general else vocabulary.UPDATE_LIST,
            "business_group": context.business_group,
            "group_customers": len(context.group_nits) if context.business_group else None,
            "customer_branch_id": context.customer_branch_id,
        }

    async def _seller_contact(self, context: CustomerContext) -> SellerContact | None:
        """The customer's salesperson as the offer shows them; ``None`` without a code."""

        if not context.salesperson_code:
            return None
        return await self.warehouse.seller_contact(context.salesperson_code)

    # ------------------------------------------------------------ billing centers

    async def billing_centers(self, principal: Principal) -> list[BillingCenter]:
        """Active operation centers a quotation can be billed and priced from, by code, each
        with the main and spot-request warehouses that can be chosen inside it (2026-11-20).

        The warehouses are a convenience: when the warehouse master does not answer (its
        views are rebuilt around 07:30) the centers come without them.
        """

        if not (
            await self.can_read(principal, vocabulary.LIST_UPDATE)
            or await self.can_read(principal, vocabulary.MAIN_LIST)
        ):
            await self._require_reader(principal)
        centers = await self.warehouse.billing_centers()
        try:
            found = await self.warehouse.center_warehouses()
        except DependencyUnavailableError as exc:
            logger.warning("quotations: center warehouses not read: %s", exc)
            found = []
        by_center: dict[str, list[CenterWarehouse]] = defaultdict(list)
        for item in found:
            by_center[item.center_code].append(item)
        merged = [
            replace(center, warehouses=tuple(by_center.get(center.code, ()))) for center in centers
        ]
        return sorted(merged, key=lambda item: item.code)

    async def _center(self, code: str | None) -> BillingCenter | None:
        """The active operation center ``code``, or ``None`` without one.

        Raises:
            InvalidInputError: ``code`` is not an active operation center.
        """

        value = (code or "").strip()
        if not value:
            return None
        center = next(
            (item for item in await self.warehouse.billing_centers() if item.code == value), None
        )
        if center is None:
            raise InvalidInputError(f"El centro de operación {value} no existe o está inactivo")
        return center

    async def _center_name(self, code: str | None) -> str | None:
        """Name of a center, for the header; ``None`` when unknown."""

        if not code:
            return None
        try:
            centers = await self.warehouse.billing_centers()
        except Exception as exc:  # noqa: BLE001 - the name is only shown
            logger.warning("quotations: operation center %s not read: %s", code, exc)
            return None
        return next((item.name for item in centers if item.code == code), None)

    async def create(
        self,
        principal: Principal,
        customer_nit: str | None,
        window_months: int,
        validity_days: int = vocabulary.DEFAULT_VALIDITY_DAYS,
        *,
        temporary_customer: TemporaryCustomer | None = None,
        billing_center_code: str | None = None,
        with_history: bool = True,
        business_group: str | None = None,
        customer_branch_id: str | None = None,
        initial_supplier_codes: Sequence[str] = (),
        initial_category: str | None = None,
    ) -> QuotationDetail:
        """Build a quotation of a customer from its last sales in the window, or an empty one
        for a temporary customer. With ``business_group`` (instead of the NIT) it quotes the
        whole group (2026-11-19, :meth:`_group_context`); the offer goes to the group. With
        ``customer_branch_id`` (and the NIT) it quotes that branch alone (2026-11-24).

        ``initial_supplier_codes`` (several since 2026-12-22) or ``initial_category`` (one of
        the two, 2026-12-18) start it with every active product of those commercial suppliers
        or that category that has stock in the customer's warehouses (never a service), added
        to the history if there is one. A supplier with none does not stop the others.
        It does not restrict: the advisor adds or takes out references afterwards.

        A temporary customer (not in SIESA) needs ``billing_center_code``: it has no sales and
        no list, and its lines are priced from that center. For a SIESA customer the center
        is optional: given, it replaces the one of the branches (``manual``). Without
        ``with_history`` a SIESA customer's quotation starts empty too: the advisor adds the
        references, and a refresh revalidates them without bringing the rest of the history.

        Args:
            principal (Principal): The advisor.
            customer_nit (str | None): NIT (punctuation and a separated check digit are
                accepted); none for a temporary customer.
            window_months (int): 6 or 12.
            validity_days (int): Days the offer holds from today (1 to 365).
            temporary_customer (TemporaryCustomer | None): A customer not in SIESA yet.
            billing_center_code (str | None): Operation center to price from.

        Returns:
            QuotationDetail: The new draft with every SKU priced as it was last sold.
        """

        await self._require_manager(principal)
        if window_months not in vocabulary.WINDOWS:
            raise InvalidInputError("La ventana debe ser de 6 o 12 meses")
        _check_validity(validity_days)
        has_nit = bool((customer_nit or "").strip())
        group = (business_group or "").strip() or None
        given = sum((has_nit, group is not None, temporary_customer is not None))
        if given > 1:
            raise InvalidInputError(
                "Envía el NIT de un cliente, un grupo empresarial o un cliente temporal, uno solo"
            )
        if given == 0:
            raise InvalidInputError(
                "Escribe el NIT del cliente, el grupo empresarial o los datos del cliente temporal"
            )
        if temporary_customer is not None and not (billing_center_code or "").strip():
            raise InvalidInputError("Elige el centro de operación del cliente temporal")
        branch = (customer_branch_id or "").strip() or None
        if branch is not None and not has_nit:
            raise InvalidInputError("La cotización por sucursal necesita el NIT del cliente")
        supplier_seeds = tuple(
            dict.fromkeys(code.strip() for code in initial_supplier_codes if code and code.strip())
        )
        category_seed = (initial_category or "").strip() or None
        if supplier_seeds and category_seed:
            raise InvalidInputError(
                "Elige proveedores o una categoría para empezar, uno solo de los dos"
            )
        if len(supplier_seeds) > MAX_START_SUPPLIERS:
            raise InvalidInputError(
                f"La cotización empieza con hasta {MAX_START_SUPPLIERS} proveedores"
            )
        temporary = _temporary(temporary_customer) if temporary_customer else None
        center = await self._center(billing_center_code)
        if temporary is not None:
            nit = temporary.nit or ""
            context = CustomerContext(
                nit=nit,
                name=temporary.name,
                channel_code=None,
                channel=None,
                price_list_id=None,
                price_list_name=None,
                price_list_customers=None,
                billing_center_code=center.code,  # type: ignore[union-attr]
                salesperson_code=None,
                salesperson_name=None,
                cost_centers=(center.code,),  # type: ignore[union-attr]
            )
            lines, snapshot, seller = [], None, None
            if supplier_seeds or category_seed:
                seeds = await self._seed_skus(context, supplier_seeds, category_seed)
                lines, snapshot = await self._build(
                    context, window_months, seeds, history=False, in_siesa=False
                )
        else:
            sales = await self._scope(principal)
            mine = self._seller_scope(sales)
            ended = self._ended(sales)
            if group is not None:
                context = await self._group_context(group, mine, ended)
                nit = context.nit
            else:
                nit = normalize_nit(customer_nit or "")
                context = await self._context(nit, mine, branch, ended=ended)
            if center is not None:
                context = replace(
                    context, billing_center_code=center.code, cost_centers=(center.code,)
                )
            seeds: list[str] = []
            if supplier_seeds or category_seed:
                seeds = await self._seed_skus(context, supplier_seeds, category_seed)
            lines, snapshot = await self._build(context, window_months, seeds, history=with_history)
            seller = await self._seller_contact(context)
            if not lines and with_history:
                # A customer without sales in the window is quoted with the SKUs the advisor
                # adds.
                context = replace(context, warnings=(*context.warnings, "sin_ventas"))
        fields = self._customer_fields(context)
        if temporary is not None:
            fields["list_action"] = vocabulary.CREATE_LIST
        name = center.name if center else await self._center_name(context.billing_center_code)
        now = datetime.now(UTC)
        total, changed, below, below_target = rules.counts(lines)
        quotation = Quotation(
            id=uuid4(),
            customer_nit=nit,
            window_months=window_months,
            status=vocabulary.DRAFT,
            activation_date=None,
            export_price_list_id=None,
            built_at=now,
            cost_cut_date=snapshot,
            max_points_below_target=self.policy.max_points_below_target,
            line_count=total,
            changed_count=changed,
            below_rule_count=below,
            below_target_count=below_target,
            version=1,
            created_by_id=principal.user_id,
            created_by=principal.email,
            created_at=now,
            updated_by=principal.email,
            updated_at=now,
            validity_days=validity_days,
            valid_from=self.calendar.today(),
            seller_contact=seller,
            billing_center_source=vocabulary.CENTER_MANUAL if center else vocabulary.CENTER_AUTO,
            billing_center_name=name,
            temporary_customer=temporary,
            with_history=with_history and temporary is None,
            seller_scope=context.seller_scope,
            creator_seller_codes=self._own_codes(await self._scope(principal)),
            # Made by delegation (2026-12-21): the delegated salespeople of its branches.
            delegated_seller_codes=self._by_delegation(
                await self._scope(principal), context.scope_sellers
            )
            if context.seller_scope is not None
            else (),
            **fields,  # type: ignore[arg-type]
        )
        return await self.repository.create(quotation, lines)

    # ------------------------------------------------------------ list updates

    async def price_lists(
        self, principal: Principal, q: str | None, kind: str = vocabulary.LIST_UPDATE
    ) -> list[PriceListInfo]:
        """SIESA lists to update, by code or by part of the name (at most 50).

        The router says of each one whether this module may take it (:meth:`list_allowed`):
        the main lists belong to ``principal`` and the rest to ``lista``. ``principal``
        with no text gives every main list.
        """

        if kind not in vocabulary.LIST_KINDS:
            raise InvalidInputError("Tipo de actualización desconocido: lista o principal")
        await self._require_manager(principal, kind)
        text = (q or "").strip()
        if not text:
            if kind != vocabulary.MAIN_LIST:
                return []
            found = [await self.warehouse.price_list(code) for code in self.main_list_order]
            return [info for info in found if info is not None]
        lists = await self.warehouse.price_lists(text[:80])
        mine = (
            self._seller_scope(await self._scope(principal, kind))
            if kind == vocabulary.LIST_UPDATE
            else None
        )
        if mine is None:
            return lists
        # A restricted person finds only the lists of their own branches (2026-12-04).
        own = await self.warehouse.seller_price_lists(mine) if mine else set()
        return [info for info in lists if info.code in own]

    async def stock_breakdown(
        self, principal: Principal, quotation_id: UUID, skus: Sequence[str] | None = None
    ) -> StockBreakdown:
        """The stock of the quotation's (or list update's) references in the warehouses of
        its operation centers (2026-11-19): consolidated per SKU and warehouse by warehouse,
        to show the detail behind each line's total. Without ``skus``, every SIESA line (at
        most :data:`MAX_STOCK_SKUS`).

        Raises:
            InvalidInputError: Too many references.
        """

        detail = await self.get(principal, quotation_id)
        quotation = detail.quotation
        siesa = [line.sku for line in detail.lines if not line.is_local]
        wanted = list(dict.fromkeys(sku.strip() for sku in skus if sku.strip())) if skus else siesa
        if len(wanted) > MAX_STOCK_SKUS:
            raise InvalidInputError(f"Pide el desglose de hasta {MAX_STOCK_SKUS} referencias")
        scope = pricing.stock_scope(
            quotation.price_list_id,
            quotation.cost_centers,
            quotation.cost_warehouses,
            quotation.promo_warehouses,
        )
        known = set(siesa)
        asked = tuple(sku for sku in wanted if sku in known)
        rows = await self.warehouse.stock(list(asked), scope.warehouses, scope.centers)
        return StockBreakdown(scope=scope, skus=asked, rows=tuple(rows), totals=stock_totals(rows))

    async def _seed_skus(
        self, context: CustomerContext, supplier_codes: Sequence[str], category: str | None
    ) -> list[str]:
        """The products a new quotation starts with: the active ones of the suppliers or the
        category (no services) with stock in the warehouses the customer is priced from.

        Raises:
            InvalidInputError: None of them is active, or none has stock there.
        """

        many = len(supplier_codes) > 1
        if len(supplier_codes) > NAMED_SUPPLIERS:
            what = f"los {len(supplier_codes)} proveedores elegidos"
        elif many:
            what = f"los proveedores {', '.join(supplier_codes)}"
        elif supplier_codes:
            what = f"el proveedor {supplier_codes[0]}"
        else:
            what = f"la categoría {category}"
        skus = await self.masters.catalog_skus(supplier_codes, category)
        if not skus:
            raise InvalidInputError(f"No hay productos activos de {what}")
        scope = pricing.stock_scope(
            context.price_list_id,
            context.cost_centers,
            context.cost_warehouses,
            context.promo_warehouses,
        )
        totals = stock_totals(await self.warehouse.stock(skus, scope.warehouses, scope.centers))
        stocked = [sku for sku in skus if sku in totals and totals[sku].on_hand > 0]
        if not stocked:
            raise InvalidInputError(
                f"Ningún producto de {what} tiene existencia en las bodegas del cliente"
            )
        if len(stocked) > self.max_lines:
            raise InvalidInputError(
                f"{what[0].upper()}{what[1:]} {'tienen' if many else 'tiene'} {len(stocked)} "
                "productos con existencia; la "
                f"cotización admite máximo {self.max_lines}"
            )
        return stocked

    async def stock_check(
        self, principal: Principal, quotation_id: UUID, skus: Sequence[str]
    ) -> dict[str, StockTotal | None]:
        """The stock of references about to be added (2026-12-18), in the warehouses the
        quotation is priced from: the add dialog sets apart the ones without stock. ``None``
        for a reference with no stock there.

        Raises:
            InvalidInputError: No references, or more than :data:`MAX_STOCK_SKUS`.
        """

        detail = await self.get(principal, quotation_id)
        wanted = list(dict.fromkeys(sku.strip() for sku in skus if sku and sku.strip()))
        if not wanted:
            raise InvalidInputError("Envía las referencias a revisar")
        if len(wanted) > MAX_STOCK_SKUS:
            raise InvalidInputError(f"Revisa la existencia de hasta {MAX_STOCK_SKUS} referencias")
        quotation = detail.quotation
        scope = pricing.stock_scope(
            quotation.price_list_id,
            quotation.cost_centers,
            quotation.cost_warehouses,
            quotation.promo_warehouses,
        )
        totals = stock_totals(await self.warehouse.stock(wanted, scope.warehouses, scope.centers))
        return {sku: totals.get(sku) for sku in wanted}

    async def available_list_codes(
        self, principal: Principal, after: str | None, size: int
    ) -> list_codes.FreeCodes:
        """Free codes for a new list (BI, 2026-11-19): the 3-character codes SIESA does not
        have and no validated quotation took, in order, after ``after``.

        Raises:
            ForbiddenError: The caller reads neither the quoter nor the list updates.
            InvalidInputError: A page size out of range.
        """

        if not (
            await self.can_read(principal, vocabulary.QUOTATION)
            or await self.can_read(principal, vocabulary.LIST_UPDATE)
        ):
            raise ForbiddenError("No tienes permiso para consultar las listas de precios")
        if not 1 <= size <= list_codes.MAX_PAGE:
            raise InvalidInputError(f"El tamaño debe estar entre 1 y {list_codes.MAX_PAGE}")
        siesa, reserved = await asyncio.gather(
            self.warehouse.price_list_ids(), self.repository.reserved_list_ids()
        )
        return list_codes.free_codes([*siesa, *reserved], after, size)

    async def _list_branches(
        self, code: str, seller_scope: tuple[str, ...] | None = None
    ) -> list[Branch]:
        """The list's branches; a restricted person's own only (2026-12-04): the context,
        the supports and the last sales of their list update come from them."""

        branches = await self.warehouse.list_branches(code)
        if seller_scope is None:
            return branches
        return rules.visible_branches(branches, seller_scope, self.policy.internal_accounts)

    def _audience(self, branches: Sequence[Branch], customer_nit: str | None = None) -> _Audience:
        """The NITs (supports) and the branch keys (last sale) of a list update.

        Supports count for every active customer of the list. The last sale is the one to
        the customer it started from, or to the list's active branches; a list with more
        than :data:`LIST_SALES_BRANCH_LIMIT` of them reads the whole company's (reading by
        28 thousand branches passed 20 s).
        """

        active = [branch for branch in branches if branch.is_active] or list(branches)
        nits = tuple(sorted({branch.nit for branch in active if branch.nit}))
        if customer_nit:
            keys = tuple(
                branch.customer_key
                for branch in branches
                if branch.nit == customer_nit and branch.customer_key
            )
            return _Audience(nits, keys)
        keys = tuple(branch.customer_key for branch in active if branch.customer_key)
        if len(keys) > LIST_SALES_BRANCH_LIMIT:
            return _Audience(nits, None)
        return _Audience(nits, keys)

    async def _list_sales(
        self, skus: Sequence[str], audience: _Audience
    ) -> tuple[dict[str, LastSale], bool]:
        """The last sale of each SKU to the audience, and whether it could be read.

        The warehouse can take long on this read; the list update is still built without
        it (``ultima_venta_no_leida``) and a refresh tries again.
        """

        if not skus or (audience.sale_keys is not None and not audience.sale_keys):
            return {}, True
        try:
            sales = await self.warehouse.list_last_sales(
                skus,
                vocabulary.LIST_UPDATE_WINDOW,
                audience.sale_keys,
                timeout=self.list_sales_timeout,
            )
        except DependencyUnavailableError as exc:
            logger.warning("quotations: last sales of a list not read: %s", exc)
            return {}, False
        return sales, True

    async def _build_list(
        self,
        context: CustomerContext,
        audience: _Audience,
        added: Sequence[_Entry] = (),
        previous: Mapping[str, LastSale] | None = None,
        items: Sequence[ListItem] | None = None,
    ) -> tuple[list[QuotationLine], date | None, bool]:
        """Every SKU with a price in force on the list, then the SKUs the person had added.

        ``previous`` are the last sales the lines had, kept when the warehouse does not
        answer with the new ones. ``items`` are the list's prices when already read (read
        alongside its branches).

        Returns:
            tuple: The lines, the cost snapshot and whether the last sales were read.
        """

        code = context.price_list_id or ""
        if items is None:
            items = await self.warehouse.list_items(code)
        listed = {item.item.sku for item in items}
        extra = [entry for entry in added if entry.sku not in listed]
        total = len(items) + len(extra)
        if total > self.list_max_lines:
            raise InvalidInputError(
                f"La lista {code} tiene {total} referencias; el máximo es {self.list_max_lines}"
            )
        skus = [item.item.sku for item in items] + [entry.sku for entry in extra]
        sales, read = await self._list_sales(skus, audience)
        if not read and previous:
            sales = dict(previous)
        entries = [
            _Entry(
                item.item.sku,
                position,
                uuid4(),
                sale=sales.get(item.item.sku),
                item=item.item,
                origin=vocabulary.FROM_LIST,
            )
            for position, item in enumerate(items, start=1)
        ]
        entries += [
            replace(
                entry,
                position=len(items) + offset,
                sale=sales.get(entry.sku, entry.sale),
                origin=vocabulary.ADDED,
            )
            for offset, entry in enumerate(extra, start=1)
        ]
        lines, snapshot = await self._price(context, entries, audience)
        return lines, snapshot, read

    async def _resolve_list(
        self,
        customer_nit: str | None,
        price_list_id: str | None,
        seller_scope: tuple[str, ...] | None = None,
        ended: Mapping[str, date] | None = None,
    ) -> tuple[PriceListInfo, str, str | None]:
        """The list a list update starts from, its source and the customer's NIT if any.

        A restricted person (``seller_scope``, 2026-12-04) starts from their own branches of
        the customer: when those carry more than one list, they choose the list. ``ended``
        explains a refusal by a delegation that ended (2026-12-21).

        Raises:
            NotFoundError: No such customer or list.
            ForbiddenError: A customer outside the person's portfolio.
            InvalidInputError: Both or neither were given, the customer has no list, or the
                person's branches carry more than one.
        """

        has_nit = bool((customer_nit or "").strip())
        has_list = bool((price_list_id or "").strip())
        if has_nit == has_list:
            raise InvalidInputError("Elige un cliente o una lista de precios")
        if has_nit:
            nit = normalize_nit(customer_nit or "")
            branches = await self.warehouse.branches(nit)
            if not branches:
                raise NotFoundError(f"No se encontró el cliente con NIT {nit}")
            if seller_scope is not None:
                every = branches
                branches = rules.visible_branches(
                    branches, seller_scope, self.policy.internal_accounts
                )
                if not branches:
                    raise self._outside(f"El cliente {nit}", every, ended)
                active = [item for item in branches if item.is_active] or branches
                lists = sorted({item.price_list_id for item in active if item.price_list_id})
                if len(lists) > 1:
                    raise InvalidInputError(
                        f"Tus sucursales del cliente {nit} tienen distintas listas "
                        f"({', '.join(lists)}): elige la lista que vas a actualizar",
                        {"code": "elige_lista", "price_lists": lists},
                    )
            draft = rules.customer_context(nit, branches)
            if "sin_lista" in draft.warnings or not draft.price_list_id:
                raise InvalidInputError(f"El cliente {nit} no tiene lista de precios asignada")
            info = await self.warehouse.price_list(draft.price_list_id)
            if info is None:
                raise NotFoundError(f"La lista {draft.price_list_id} del cliente no está en SIESA")
            return info, vocabulary.SOURCE_CUSTOMER, nit
        info = await self.warehouse.price_list(price_list_id or "")
        if info is None:
            raise NotFoundError(f"No existe la lista de precios {price_list_id}")
        return info, vocabulary.SOURCE_LIST, None

    async def create_list_update(
        self,
        principal: Principal,
        *,
        customer_nit: str | None = None,
        price_list_id: str | None = None,
        kind: str = vocabulary.LIST_UPDATE,
    ) -> QuotationDetail:
        """Start the update of an existing SIESA price list, chosen by a customer (its
        assigned list), by code or by name (the code of the list picked in the search).

        Every SKU with a price in force on the list becomes a line compared against that
        price, with the same cost, target and rule as a quotation, the last sale of the SKU
        to the customer (or to the list's customers) and every support of the list's
        customers. Its items are reviewed one by one and loaded from the list's staging. The
        main lists are updated only from ``principal`` (module ``listas-principales``).

        Raises:
            ForbiddenError: The caller does not update lists of this kind, or the list is a
                main list asked from ``lista``.
            InvalidInputError: A list that is not a main list asked from ``principal``.
        """

        if kind not in vocabulary.LIST_KINDS:
            raise InvalidInputError("Tipo de actualización desconocido: lista o principal")
        await self._require_manager(principal, kind)
        sales = await self._scope(principal, kind) if kind == vocabulary.LIST_UPDATE else None
        mine = self._seller_scope(sales) if kind == vocabulary.LIST_UPDATE else None
        ended = self._ended(sales)
        info, source, nit = await self._resolve_list(customer_nit, price_list_id, mine, ended)
        self._check_list_kind(kind, info.code)
        # Its branches and its prices do not depend on each other: one wait instead of two.
        every, items = await asyncio.gather(
            self.warehouse.list_branches(info.code), self.warehouse.list_items(info.code)
        )
        branches = every
        if mine is not None:
            # A restricted person (2026-12-04): a list where they have a branch, never a
            # general one; it is priced and its sales read from their branches only. The
            # delegated salespeople's branches count as their own (2026-12-21).
            branches = rules.visible_branches(every, mine, self.policy.internal_accounts)
            if not branches:
                raise self._outside(
                    f"La lista {info.code}",
                    every,
                    ended,
                    default=f"La lista {info.code} no tiene sucursales de tu cartera",
                )
            customers = {item.nit for item in every if item.is_active and item.nit}
            if len(customers) > GROUP_LIST_MAX_CUSTOMERS:
                raise ForbiddenError(
                    f"La lista {info.code} es general ({len(customers)} clientes): solo la "
                    "actualizan BI y los directores"
                )
        customer_name = None
        if nit:
            customer_name = next(
                (
                    branch.legal_name
                    for branch in branches
                    if branch.nit == nit and branch.legal_name
                ),
                None,
            )
            if customer_name is None:
                own = await self.warehouse.branches(nit)
                customer_name = next((item.legal_name for item in own if item.legal_name), None)
        context = rules.list_context(
            info.code, info.name, branches, nit=nit or "", customer_name=customer_name
        )
        audience = self._audience(branches, nit)
        pending = (
            await self._pending_entries(info.code, items) if kind == vocabulary.MAIN_LIST else None
        )
        lines, snapshot, read = await self._build_list(
            context, audience, pending or (), items=items
        )
        warnings = list(context.warnings)
        if not lines:
            warnings.append("lista_sin_precios")
        if not read:
            warnings.append(vocabulary.SALES_NOT_READ)
        context = replace(context, warnings=tuple(warnings))
        fields = self._customer_fields(context)
        fields["list_action"] = vocabulary.UPDATE_LIST
        now = datetime.now(UTC)
        total, changed, below, below_target = rules.counts(lines)
        quotation = Quotation(
            id=uuid4(),
            customer_nit=nit or "",
            window_months=vocabulary.LIST_UPDATE_WINDOW,
            status=vocabulary.DRAFT,
            activation_date=None,
            export_price_list_id=None,
            built_at=now,
            cost_cut_date=snapshot,
            max_points_below_target=self.policy.max_points_below_target,
            line_count=total,
            changed_count=changed,
            below_rule_count=below,
            below_target_count=below_target,
            version=1,
            created_by_id=principal.user_id,
            created_by=principal.email,
            created_at=now,
            updated_by=principal.email,
            updated_at=now,
            valid_from=self.calendar.today(),
            billing_center_source=vocabulary.CENTER_AUTO,
            billing_center_name=await self._center_name(context.billing_center_code),
            kind=kind,
            source=source,
            seller_scope=mine,
            # Made by delegation (2026-12-21): the delegated salespeople of its branches.
            delegated_seller_codes=self._by_delegation(sales, _sellers_of(branches))
            if mine is not None
            else (),
            **fields,  # type: ignore[arg-type]
        )
        created = await self.repository.create(quotation, lines)
        if not read:
            self._retry_sales(created, audience)
        return created

    async def _refresh_list(
        self, principal: Principal, detail: QuotationDetail, version: int
    ) -> QuotationDetail:
        """Rebuild a list update from the list as SIESA has it now, keeping the new prices
        by SKU and the added SKUs; a center chosen by hand stays."""

        quotation = detail.quotation
        code = quotation.price_list_id or ""
        # The creator's portfolio, whoever refreshes it (2026-12-04).
        branches, items = await asyncio.gather(
            self._list_branches(code, quotation.seller_scope), self.warehouse.list_items(code)
        )
        if quotation.excluded_skus:
            # Taken out with the template (2026-11-25): the list does not bring them back.
            excluded = {sku.upper() for sku in quotation.excluded_skus}
            items = [entry for entry in items if entry.item.sku.upper() not in excluded]
        nit = quotation.customer_nit or None
        context = rules.list_context(
            code,
            quotation.price_list_name,
            branches,
            nit=quotation.customer_nit,
            customer_name=quotation.customer_name if nit else None,
        )
        manual = quotation.billing_center_source == vocabulary.CENTER_MANUAL
        if manual:
            context = replace(
                context,
                billing_center_code=quotation.billing_center_code,
                cost_centers=quotation.cost_centers,
                cost_warehouses=quotation.cost_warehouses,
                promo_warehouses=quotation.promo_warehouses,
            )
        added = [_list_entry_of(line) for line in detail.lines if line.origin == vocabulary.ADDED]
        if quotation.kind == vocabulary.MAIN_LIST:
            added = await self._main_list_added(detail, items)
        # If the warehouse does not answer with the last sales, each line keeps the one it had.
        previous = {
            entry.sku: entry.sale
            for entry in map(_list_entry_of, detail.lines)
            if entry.sale is not None
        }
        audience = self._audience(branches, nit)
        lines, snapshot, read = await self._build_list(context, audience, added, previous, items)
        warnings = list(context.warnings)
        if not lines:
            warnings.append("lista_sin_precios")
        if not read:
            warnings.append(vocabulary.SALES_NOT_READ)
        context = replace(context, warnings=tuple(warnings))
        stored = {line.sku: line for line in detail.lines}
        lines = [_kept(line, stored.get(line.sku)) for line in lines]
        fields = self._customer_fields(context)
        fields["list_action"] = vocabulary.UPDATE_LIST
        if not manual:
            fields["billing_center_name"] = await self._center_name(context.billing_center_code)
        refreshed = replace(
            self._touched(quotation, lines, principal.email),
            built_at=datetime.now(UTC),
            cost_cut_date=snapshot,
            max_points_below_target=self.policy.max_points_below_target,
            **fields,  # type: ignore[arg-type]
        )
        saved = await self.repository.save(refreshed, lines, version, replace_lines=True)
        if not read:
            self._retry_sales(saved, audience)
        return saved

    async def _pending_entries(
        self, code: str, items: Sequence[ListItem], excluded: Sequence[str] = ()
    ) -> list[_Entry] | None:
        """The SKUs a main list should carry and does not: active, with stock in one of the
        list's warehouses (:data:`pricing.MAIN_LIST_WAREHOUSES`) and without a price on the
        list (BI, 2026-12-02). They come in as added lines («por asignar»): priced, validated
        and loaded like any other, the load creates their price in SIESA.

        Returns ``None`` when the warehouse did not answer, so the caller keeps what it had.
        """

        warehouses = pricing.MAIN_LIST_WAREHOUSES.get(code, ())
        if not warehouses:
            return []
        skip = {item.item.sku.upper() for item in items} | {sku.upper() for sku in excluded}
        try:
            skus = [
                sku
                for sku in await self.warehouse.stocked_skus(warehouses)
                if sku.upper() not in skip
            ]
            infos = await self.warehouse.items(skus) if skus else {}
        except DependencyUnavailableError as exc:
            logger.warning("quotations: pending items of list %s not read: %s", code, exc)
            return None
        return [
            _Entry(sku, 0, uuid4(), item=infos[sku], origin=vocabulary.ADDED)
            for sku in skus
            if sku in infos and infos[sku].is_active
        ]

    async def _main_list_added(
        self, detail: QuotationDetail, items: Sequence[ListItem]
    ) -> list[_Entry]:
        """The added lines of a main list after a refresh: the SKUs pending today (keeping
        the line they had) and the ones no longer pending that someone already worked on (a
        new price, a review, a note or a load). A pending SKU nobody touched leaves when it
        runs out of stock or gets its price in SIESA. If the warehouse does not answer, the
        added lines stay as they were."""

        quotation = detail.quotation
        before = {line.sku: line for line in detail.lines if line.origin == vocabulary.ADDED}
        pending = await self._pending_entries(
            quotation.price_list_id or "", items, quotation.excluded_skus
        )
        if pending is None:
            return [_list_entry_of(line) for line in before.values()]
        today = {entry.sku for entry in pending}
        kept = [
            _list_entry_of(before[entry.sku]) if entry.sku in before else entry for entry in pending
        ]
        worked = [
            _list_entry_of(line)
            for sku, line in before.items()
            if sku not in today
            and (
                line.new_price is not None
                or line.review_status != vocabulary.UNMARKED
                or line.note
                or line.load_id is not None
            )
        ]
        return kept + worked

    def _retry_sales(self, detail: QuotationDetail, audience: _Audience) -> None:
        """Read the last sales of a list update built without them again, in the background
        (:mod:`sales_backfill`): the warning goes away on its own when the warehouse answers."""

        if self.sales_backfill is None:
            return
        skus = list(dict.fromkeys(line.sku for line in detail.lines if not line.is_local))
        self.sales_backfill.start(detail.quotation.id, skus, audience.sale_keys)

    def retrying_sales(self, quotation_id: UUID) -> bool:
        """Whether the last sales of this list update are being read again right now."""

        return self.sales_backfill is not None and self.sales_backfill.running(quotation_id)

    async def _stored_audience(self, quotation: Quotation) -> _Audience | None:
        """The audience of a stored list update (``None`` for a quotation)."""

        if not quotation.is_list_update:
            return None
        branches = await self._list_branches(quotation.price_list_id or "", quotation.seller_scope)
        return self._audience(branches, quotation.customer_nit or None)

    # ------------------------------------------------------------ read

    async def get(
        self, principal: Principal, quotation_id: UUID, skus: Sequence[str] | None = None
    ) -> QuotationDetail:
        """A quotation or list update; the permission is the one of its module.

        With ``skus``, only those lines come: a few rows of a large list update.
        """

        detail = await (
            self.repository.get(quotation_id)
            if skus is None
            else self.repository.get_lines(quotation_id, skus)
        )
        if detail is None:
            raise NotFoundError("Cotización no encontrada")
        await self._require_reader(principal, detail.quotation.kind)
        await self._check_visible(principal, detail.quotation)
        return await self._with_categories(detail)

    async def _with_categories(self, detail: QuotationDetail) -> QuotationDetail:
        """Fill the category of SIESA lines that never had it looked up (stored before
        ``0050``, or built while the product had no row), in one warehouse read.

        The categories are stored on the lines without touching the header (no new version,
        no status change): it is not an edit. A SKU without a product row or a category is
        stored as :data:`vocabulary.NO_CATEGORY`, so it is not looked up again. When the
        warehouse fails the detail comes back as it was: reading never fails for this.
        """

        missing = [line for line in detail.lines if not line.is_local and line.category is None]
        if not missing:
            return detail
        try:
            items = await self.warehouse.items(sorted({line.sku for line in missing}))
        except Exception as exc:  # noqa: BLE001 - the category is a convenience
            logger.warning("quotations: categories of %s not read: %s", detail.quotation.id, exc)
            return detail
        found = {
            line.id: (items[line.sku].category if line.sku in items else None)
            or vocabulary.NO_CATEGORY
            for line in missing
        }
        try:
            await self.repository.set_categories(detail.quotation.id, found)
        except Exception as exc:  # noqa: BLE001 - shown now, stored on a later read
            logger.warning("quotations: categories of %s not stored: %s", detail.quotation.id, exc)
        lines = tuple(
            replace(line, category=found[line.id]) if line.id in found else line
            for line in detail.lines
        )
        return replace(detail, lines=lines)

    async def _editable(
        self,
        principal: Principal,
        quotation_id: UUID,
        *,
        any_status: bool = False,
        skus: Sequence[str] | None = None,
    ) -> QuotationDetail:
        """The quotation, if the caller may edit it and it is not awaiting validation.

        BI (and admins) has the whole module: it edits any quotation. Anyone else, only theirs.
        ``any_status`` lets through a pending one too: for changes that never touch prices
        (offer settings, quantities). A closed one (validated, loaded or finished) never
        changes: no edit, no refresh (2026-11-19). A customer quotation sent to the customer
        is frozen as they got it, offer included, until it is corrected (2026-12-10). With
        ``skus``, only those lines come.
        """

        detail = await self._owned(principal, quotation_id, skus)
        self._check_editable(detail.quotation, any_status)
        return detail

    def _check_editable(self, quotation: Quotation, any_status: bool = False) -> None:
        """Conflict unless the status lets the quotation be edited (see :meth:`_editable`)."""

        if quotation.status in vocabulary.LOCKED:
            noun = self._noun(quotation.kind)
            raise ConflictError(
                f"{noun[0].upper()}{noun[1:]} ya está cerrada "
                f"({vocabulary.STATUS_LABELS[quotation.status].lower()}): sus datos no "
                "cambian; crea una nueva para cotizar de nuevo"
            )
        if quotation.status in vocabulary.WITH_CUSTOMER:
            raise ConflictError(
                "La cotización ya se envió al cliente "
                f"({vocabulary.STATUS_LABELS[quotation.status].lower()}): "
                + (
                    "corrígela para editarla"
                    if quotation.status == vocabulary.REJECTED
                    else "no se edita"
                )
            )
        # One the customer accepted keeps its offer while it waits for validation.
        sent = quotation.sent_at is not None
        if (not any_status or sent) and quotation.status == vocabulary.PENDING:
            noun = self._noun(quotation.kind)
            raise ConflictError(
                f"{noun[0].upper()}{noun[1:]} está pendiente de validación; "
                + (
                    "el cliente la aceptó así: no se edita"
                    if sent
                    else "devuélvela a borrador para editarla"
                )
            )

    async def _owned(
        self, principal: Principal, quotation_id: UUID, skus: Sequence[str] | None = None
    ) -> QuotationDetail:
        """The quotation, if the caller manages the module and may change this one, in any
        status."""

        detail = await self.get(principal, quotation_id, skus)
        await self._require_manager(principal, detail.quotation.kind)
        await self._require_owner_or_validator(principal, detail.quotation, "editarla")
        await self._check_restricted(principal, detail.quotation)
        return detail

    async def editable(
        self,
        principal: Principal,
        quotation_id: UUID,
        *,
        any_status: bool = False,
        skus: Sequence[str] | None = None,
    ) -> QuotationDetail:
        """:meth:`_editable` for the services built on this one (review, staging)."""

        return await self._editable(principal, quotation_id, any_status=any_status, skus=skus)

    async def audience_of(self, quotation: Quotation) -> _Audience | None:
        """Whose sales count for a stored list update (``None`` for a quotation)."""

        return await self._stored_audience(quotation)

    @staticmethod
    def check_version(quotation: Quotation, version: int) -> None:
        QuotationService._check_version(quotation, version)

    @staticmethod
    def bumped(quotation: Quotation, actor: str) -> Quotation:
        return QuotationService._bumped(quotation, actor)

    @staticmethod
    def _no_offer(quotation: Quotation) -> None:
        """A list update goes to SIESA only: it has no customer offer, quantities or local
        products."""

        if quotation.is_list_update:
            raise InvalidInputError(
                "Una actualización de lista no tiene oferta al cliente, cantidades ni productos "
                "solo para cotización"
            )

    async def list(
        self,
        principal: Principal,
        *,
        mine: bool,
        status: str | None,
        customer_nit: str | None,
        q: str | None,
        page: int,
        size: int,
        kind: str = vocabulary.QUOTATION,
    ) -> QuotationPage:
        await self._require_reader(principal, kind)
        _page(page, size)
        if status is not None and status not in vocabulary.STATUSES:
            raise InvalidInputError("Estado desconocido")
        own_only = mine or not await self._sees_all(principal, kind)
        team: frozenset[UUID] | None = None
        visible_to: tuple[UUID, tuple[str, ...]] | None = None
        if own_only and not mine and kind == vocabulary.QUOTATION:
            # The call center's leader lists the quotations of every member (and its own).
            members = await self._led_members(principal)
            if members is not None:
                team = members | {principal.access_user_id}
            else:
                # A coordinator: their own and those of their sellers' customers. Under a
                # commercial view a seller lists the same way, so the quotations the real user
                # made as them show up (2026-12-18).
                scope = await self._scope(principal)
                if self._coordinates(scope) or (principal.view is not None and scope is not None):
                    visible_to = (principal.access_user_id, self._base_codes(scope))
        # Made by delegation (2026-12-21): the holder lists what was made for their customers,
        # and a coordinator (``mine=false``) what was made for their team's.
        holder: tuple[str, ...] = ()
        if (
            own_only
            and team is None
            and visible_to is None
            and kind
            in (
                vocabulary.QUOTATION,
                vocabulary.LIST_UPDATE,
            )
        ):
            scope = await self._scope(principal, kind)
            if scope is not None:
                holder = (
                    self._base_codes(scope)
                    if not mine and self._coordinates(scope)
                    else tuple(scope.seller_codes)
                )
        return await self.repository.list(
            created_by_id=(
                principal.access_user_id
                if own_only and team is None and visible_to is None
                else None
            ),
            created_by_ids=team,
            visible_to=visible_to,
            delegated_to=holder or None,
            status=status,
            customer_nit=normalize_nit(customer_nit) if customer_nit else None,
            q=q.strip() if q and q.strip() else None,
            page=page,
            size=size,
            kind=kind,
        )

    # ------------------------------------------------------------ change

    def _touched(
        self,
        quotation: Quotation,
        lines: Sequence[QuotationLine],
        actor: str,
        counts: tuple[int, int, int, int] | None = None,
    ) -> Quotation:
        """The header after an edit: back to draft (one in correction stays so), counts again
        (the given ``counts`` when the lines are not all at hand), review stamps cleared."""

        total, changed, below, below_target = counts or rules.counts(lines)
        return replace(
            quotation,
            status=(
                vocabulary.IN_CORRECTION
                if quotation.status == vocabulary.IN_CORRECTION
                else vocabulary.DRAFT
            ),
            line_count=total,
            changed_count=changed,
            below_rule_count=below,
            below_target_count=below_target,
            version=quotation.version + 1,
            updated_by=actor,
            updated_at=datetime.now(UTC),
            confirmed_at=None,
            confirmed_by=None,
            validated_at=None,
            validated_by=None,
            uploaded_at=None,
            uploaded_by=None,
        )

    @staticmethod
    def _check_version(quotation: Quotation, version: int) -> None:
        if quotation.version != version:
            raise ConflictError("La cotización cambió desde que la abriste; recárgala")

    @staticmethod
    def _apply(
        line: QuotationLine, change: LineChange, family: str
    ) -> tuple[QuotationLine | None, Skipped | None]:
        """The line with the change applied, or why it could not be priced."""

        if change.set_quantity:
            if change.margin_pct is not None:
                raise InvalidInputError(
                    f"La referencia {line.sku} lleva margen y cantidad: envíalos por separado"
                )
            line = replace(line, quantity=_quantity(change.quantity, line.sku))
            if not change.set_price:
                return line, None
        if change.margin_pct is not None:
            margin = change.margin_pct
            if line.is_local:
                return None, Skipped(line.sku, _LOCAL_NO_MARGIN)
            if not margin.is_finite() or not Decimal(0) <= margin < 1:
                return None, Skipped(line.sku, "El margen va de 0 a menos de 100 %")
            if line.cost is None:
                return None, Skipped(line.sku, "Sin costo: no se puede calcular el precio")
            price = rules.price_for_margin(line, margin, family)
            if price is None:
                return None, Skipped(line.sku, "El margen no da un precio mayor que cero")
            return rules.reprice(line, price), None
        return rules.reprice(line, _price(change.new_price, line.sku)), None

    async def update_lines(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        changes: Sequence[LineChange],
    ) -> tuple[QuotationDetail, tuple[Skipped, ...]]:
        """Set or clear the advisor's prices, or price SKUs at a margin, and their quantities.

        A price below the rule is kept and marked. A change with ``margin_pct`` prices the
        SKU at that margin (with its support), rounded as the list family does: that is how
        a selection of SKUs gets one standard margin. SKUs that cannot be priced at a margin
        (no cost) are skipped and reported; the rest is saved.

        A batch that only carries quantities never touches prices: it is accepted in every
        status (pending validation too) and keeps the status, though it still checks and
        bumps the version.

        Args:
            principal (Principal): The advisor.
            quotation_id (UUID): Quotation.
            version (int): Version the caller read (409 when it changed).
            changes (Sequence[LineChange]): Prices, margins or quantities by SKU.

        Returns:
            tuple[QuotationDetail, tuple[Skipped, ...]]: The quotation, back to draft (unless
            only quantities changed), and the SKUs that were not priced.
        """

        only_quantities = bool(changes) and not any(change.set_price for change in changes)
        detail = await self._editable(principal, quotation_id, any_status=only_quantities)
        if any(change.set_quantity for change in changes):
            self._no_offer(detail.quotation)
        self._check_version(detail.quotation, version)
        if not changes:
            raise InvalidInputError("No hay precios para guardar")
        if only_quantities:
            return await self._set_quantities(principal, detail, version, changes), ()
        by_sku = {line.sku: line for line in detail.lines}
        updated: dict[str, QuotationLine] = {}
        skipped: list[Skipped] = []
        for change in changes:
            line = by_sku.get(change.sku)
            if line is None:
                raise InvalidInputError(f"La referencia {change.sku} no está en la cotización")
            priced, reason = self._apply(line, change, detail.quotation.price_family)
            if priced is None:
                skipped.append(reason)  # type: ignore[arg-type]
            else:
                if priced.new_price != line.new_price:
                    priced = _unreviewed(priced)
                updated[change.sku] = priced
        if not updated:
            raise InvalidInputError(
                "Ninguna referencia se pudo actualizar: "
                + "; ".join(f"{item.sku} ({item.reason})" for item in skipped[:10])
            )
        lines = [updated.get(line.sku, line) for line in detail.lines]
        quotation = self._touched(detail.quotation, lines, principal.email)
        saved = await self.repository.save(quotation, list(updated.values()), version)
        return saved, tuple(skipped)

    async def price_rows(
        self,
        principal: Principal,
        quotation_id: UUID,
        changes: Sequence[LineChange],
        *,
        ready: bool = False,
        validated: bool = False,
        restage: Collection[str] = (),
    ) -> tuple[QuotationDetail, tuple[Skipped, ...]]:
        """New prices on a few rows of a large list update (the board of the main lists).

        Unlike :meth:`update_lines`, only the header and the rows of ``changes`` are read and
        written, never the whole update (list 1 has thousands of rows): the header's counts
        move by what those rows changed. It writes at the version it read; the caller tries
        again on a conflict.

        With ``ready`` a row whose price changed goes to ``por_validar``, by whoever priced it,
        when it can (active and with a unit); with ``validated`` too, straight to ``validada``
        (the caller checks that the person validates). Without a price it is ``sin_marcar``.
        A SKU in ``restage`` starts a new cycle even with the same price: a loaded row whose
        price SIESA does not have (2026-12-17, ``board.not_applied``).

        Returns:
            tuple[QuotationDetail, tuple[Skipped, ...]]: The header and those rows as stored
            (not the whole update), and the rows that were not priced.

        Raises:
            InvalidInputError: Not a list update, an unknown SKU or nothing could be priced.
            ConflictError: The update changed while it was written.
        """

        if not changes or any(change.set_quantity or not change.set_price for change in changes):
            raise InvalidInputError("Solo se cambian precios")
        detail = await self._editable(
            principal, quotation_id, skus=list(dict.fromkeys(change.sku for change in changes))
        )
        quotation = detail.quotation
        if not quotation.is_list_update:
            raise InvalidInputError("Solo una actualización de lista se edita por filas")
        by_sku = {line.sku: line for line in detail.lines}
        now = datetime.now(UTC)
        updated: dict[str, QuotationLine] = {}
        skipped: list[Skipped] = []
        for change in changes:
            line = by_sku.get(change.sku)
            if line is None:
                raise InvalidInputError(f"La referencia {change.sku} no está en la lista")
            priced, reason = self._apply(line, change, quotation.price_family)
            if priced is None:
                skipped.append(reason)  # type: ignore[arg-type]
                continue
            if priced.new_price != line.new_price or (
                change.sku in restage and priced.new_price is not None
            ):
                priced = _unreviewed(priced)
                if ready and priced.new_price is not None and priced.is_active and priced.unit:
                    priced = replace(
                        priced,
                        review_status=vocabulary.VALIDATED if validated else vocabulary.TO_VALIDATE,
                        reviewed_by=principal.email,
                        reviewed_at=now,
                    )
            updated[change.sku] = priced
        if not updated:
            raise InvalidInputError(
                "Ninguna referencia se pudo actualizar: "
                + "; ".join(f"{item.sku} ({item.reason})" for item in skipped[:10])
            )
        _, changed_before, blocked_before, _ = rules.counts([by_sku[sku] for sku in updated])
        _, changed_after, blocked_after, _ = rules.counts(list(updated.values()))
        header = self._touched(
            quotation,
            (),
            principal.email,
            counts=(
                quotation.line_count,
                quotation.changed_count + changed_after - changed_before,
                quotation.below_rule_count + blocked_after - blocked_before,
                quotation.below_target_count,
            ),
        )
        await self.repository.write(header, list(updated.values()), quotation.version)
        lines = tuple(updated.get(line.sku, line) for line in detail.lines)
        return QuotationDetail(header, lines), tuple(skipped)

    async def _set_quantities(
        self,
        principal: Principal,
        detail: QuotationDetail,
        version: int,
        changes: Sequence[LineChange],
    ) -> QuotationDetail:
        """Store quantities only: the status, the counts and the review stamps stay."""

        by_sku = {line.sku: line for line in detail.lines}
        updated: dict[str, QuotationLine] = {}
        for change in changes:
            line = updated.get(change.sku) or by_sku.get(change.sku)
            if line is None:
                raise InvalidInputError(f"La referencia {change.sku} no está en la cotización")
            updated[change.sku] = replace(line, quantity=_quantity(change.quantity, line.sku))
        return await self.repository.save(
            self._bumped(detail.quotation, principal.email), list(updated.values()), version
        )

    @staticmethod
    def _bumped(quotation: Quotation, actor: str) -> Quotation:
        """The header after a change that keeps its status: only a new version and stamp."""

        return replace(
            quotation,
            version=quotation.version + 1,
            updated_by=actor,
            updated_at=datetime.now(UTC),
        )

    async def refresh(
        self, principal: Principal, quotation_id: UUID, version: int
    ) -> QuotationDetail:
        """Rebuild from the warehouse and the masters, keeping the advisor's prices by SKU.

        Local products do not come from the warehouse: they are kept as they are, after the
        rebuilt lines. A center the advisor chose (``manual``) stays. A temporary customer
        has no sales to read: its lines are priced again as they are. One that started empty
        (``with_history`` false) revalidates its added SKUs, with their last sale if any.
        """

        detail = await self._editable(principal, quotation_id)
        self._check_version(detail.quotation, version)
        if detail.quotation.is_list_update:
            return await self._refresh_list(principal, detail, version)
        if detail.quotation.is_temporary_customer:
            return await self._repriced(
                principal,
                detail,
                version,
                detail.quotation.cost_centers,
                warehouses=detail.quotation.cost_warehouses,
                promos=detail.quotation.promo_warehouses,
            )
        # The creator's portfolio, whoever refreshes it (2026-12-04).
        mine = detail.quotation.seller_scope
        context = (
            await self._group_context(detail.quotation.business_group, mine)
            if detail.quotation.business_group
            else await self._context(
                detail.quotation.customer_nit, mine, detail.quotation.customer_branch_id
            )
        )
        return await self._rebuilt(principal, detail, version, context)

    async def assign_customer(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        customer_nit: str,
        customer_branch_id: str | None = None,
    ) -> QuotationDetail:
        """Give a temporary customer's quotation its SIESA customer (2026-12-10), once the
        customer master has it.

        The quotation takes the customer as a new one would (its list, channel, seller,
        warnings and list action; ``customer_branch_id`` quotes one branch) and its lines are
        priced again for it, like a refresh of one that started empty: the added SKUs are
        revalidated with the customer's last sale of each (2026-12-22), the advisor's prices,
        quantities and local products stay, and a center chosen by hand stays. It is no longer
        temporary. A restricted person assigns only a customer of their portfolio, and its
        rebuilds read that portfolio from then on.

        Raises:
            InvalidInputError: Not a temporary customer's quotation, or no NIT.
            NotFoundError: No such customer or branch.
            ForbiddenError: The customer is not in the caller's portfolio.
            ConflictError: Stale version, or not editable (sent to the customer or closed).
        """

        detail = await self._editable(principal, quotation_id)
        quotation = detail.quotation
        if not quotation.is_temporary_customer:
            raise InvalidInputError(
                "Solo a una cotización de cliente temporal se le asigna un cliente"
            )
        self._check_version(quotation, version)
        nit = normalize_nit(customer_nit or "")
        if not nit:
            raise InvalidInputError("Escribe el NIT del cliente")
        branch = (customer_branch_id or "").strip() or None
        sales = await self._scope(principal)
        mine = self._seller_scope(sales)
        context = await self._context(nit, mine, branch, ended=self._ended(sales))
        assigned = replace(
            quotation,
            customer_nit=nit,
            customer_branch_id=branch,
            temporary_customer=None,
            seller_scope=mine,
            with_history=False,
            # A customer of a delegated salesperson makes it one made by delegation.
            delegated_seller_codes=self._by_delegation(sales, context.scope_sellers)
            if mine is not None
            else (),
        )
        return await self._rebuilt(principal, replace(detail, quotation=assigned), version, context)

    async def _rebuilt(
        self,
        principal: Principal,
        detail: QuotationDetail,
        version: int,
        context: CustomerContext,
    ) -> QuotationDetail:
        """The customer quotation built again for ``context``, keeping the advisor's prices
        by SKU, its local products, a center chosen by hand and the references taken out."""

        manual = detail.quotation.billing_center_source == vocabulary.CENTER_MANUAL
        if manual:
            context = replace(
                context,
                billing_center_code=detail.quotation.billing_center_code,
                cost_centers=detail.quotation.cost_centers,
                cost_warehouses=detail.quotation.cost_warehouses,
                promo_warehouses=detail.quotation.promo_warehouses,
            )
        added = [line.sku for line in detail.lines if line.origin == vocabulary.ADDED]
        local = [line for line in detail.lines if line.is_local]
        history = detail.quotation.with_history
        lines, snapshot = await self._build(
            context, detail.quotation.window_months, added, reserved=len(local), history=history
        )
        if not lines and not local and history:
            context = replace(context, warnings=(*context.warnings, "sin_ventas"))
        if detail.quotation.excluded_skus:
            # Taken out by hand (2026-12-07): the sales window does not bring them back.
            excluded = {sku.upper() for sku in detail.quotation.excluded_skus}
            lines = [
                replace(line, position=position)
                for position, line in enumerate(
                    (line for line in lines if line.sku.upper() not in excluded), start=1
                )
            ]
        stored = {line.sku: line for line in detail.lines}
        lines = [_kept(line, stored.get(line.sku)) for line in lines]
        lines += [
            replace(line, position=len(lines) + offset)
            for offset, line in enumerate(local, start=1)
        ]
        fields = self._customer_fields(context)
        fields["seller_contact"] = await self._seller_contact(context)
        if not manual:
            fields["billing_center_name"] = await self._center_name(context.billing_center_code)
        if (
            detail.quotation.price_list_id == context.price_list_id
            and context.price_list_id != vocabulary.GENERAL_PRICE_LIST
        ):
            # The advisor's choice stands while the customer keeps its list (never list 1).
            fields.pop("list_action")
        quotation = replace(
            self._touched(detail.quotation, lines, principal.email),
            built_at=datetime.now(UTC),
            cost_cut_date=snapshot,
            max_points_below_target=self.policy.max_points_below_target,
            **fields,  # type: ignore[arg-type]
        )
        return await self.repository.save(quotation, lines, version, replace_lines=True)

    async def _repriced(
        self,
        principal: Principal,
        detail: QuotationDetail,
        version: int,
        centers: tuple[str, ...],
        source: str | None = None,
        warehouses: Mapping[str, tuple[str, ...]] | None = None,
        promos: Mapping[str, tuple[str, ...]] | None = None,
        groups: Mapping[str, tuple[str, ...]] | None = None,
    ) -> QuotationDetail:
        """Price every SIESA line again as it is stored, costed from ``centers`` (none is
        *Nacional*), the ``warehouses`` chosen inside them and the promotional ones added.
        ``groups`` are the warehouse groups those come from; ``None`` keeps the stored ones.

        Cost (the stock plans of the centers), liquor tax (their regional), target, minimum,
        optimal price, margins and compliance are recomputed; new prices, quantities and
        local products stay. The quotation goes back to draft.
        """

        quotation = detail.quotation
        chosen = pricing.chosen_warehouses(centers, warehouses)
        added = pricing.chosen_warehouses(centers, promos)
        context = replace(
            self._stored_context(quotation),
            cost_centers=centers,
            cost_warehouses=chosen,
            promo_warehouses=added,
        )
        siesa = [line for line in detail.lines if not line.is_local]
        for_list = quotation.is_list_update
        priced, snapshot = await self._price(
            context,
            [_entry_of(line, for_list) for line in siesa],
            await self._stored_audience(quotation),
        )
        stored = {line.id: line for line in siesa}
        by_id = {line.id: _kept(line, stored.get(line.id)) for line in priced}
        lines = [by_id.get(line.id, line) for line in detail.lines]
        setup = _setup(context)
        values: dict[str, object] = {
            "cost_centers": centers,
            "cost_warehouses": chosen,
            "promo_warehouses": added,
            "regional": setup.regional,
            "price_family": setup.family,
            "stock_source": setup.stock_label,
            "built_at": datetime.now(UTC),
            "max_points_below_target": self.policy.max_points_below_target,
        }
        if snapshot is not None:
            values["cost_cut_date"] = snapshot
        if source is not None:
            values["billing_center_source"] = source
        if groups is not None:
            values["warehouse_groups"] = {
                center: tuple(groups[center]) for center in centers if groups.get(center)
            }
        changed = replace(
            self._touched(quotation, lines, principal.email),
            **values,  # type: ignore[arg-type]
        )
        return await self.repository.save(changed, list(by_id.values()), version)

    async def set_billing_center(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        codes: Sequence[str],
        warehouses: Sequence[str] = (),
        groups: Sequence[tuple[str, str]] = (),
    ) -> QuotationDetail:
        """Cost the quotation from other operation centers (``manual``); none is *Nacional*.

        *Nacional* takes, SKU by SKU, the highest cost among every warehouse. One center
        takes its warehouses; several take, SKU by SKU, the costliest of them, and each line
        says which one it was. Inside a center some of its main or spot-request warehouses
        can be chosen (2026-11-20), by whole groups (2026-11-25, :meth:`_warehouses`): the
        center then costs and shows stock from those only (:func:`pricing.warehouse_plan`);
        a center without any chosen keeps its own. Its promotional warehouses can be added
        too: read for every line, the highest cost with stock wins. Same state and permission
        rules as :meth:`refresh`; the quotation goes back to draft. Lines are priced again
        (stock plans and regional), keeping new prices, quantities and local products. A
        refresh keeps the choice.

        Raises:
            InvalidInputError: A code is not an active operation center, or the warehouses
                are not whole groups of the chosen centers.
        """

        detail = await self._editable(principal, quotation_id)
        self._check_version(detail.quotation, version)
        centers = await self._centers(codes)
        choice = await self._warehouses(centers, warehouses, groups)
        return await self._repriced(
            principal,
            detail,
            version,
            centers,
            vocabulary.CENTER_MANUAL,
            choice.sites,
            choice.promos,
            choice.groups,
        )

    async def _warehouses(
        self,
        centers: Sequence[str],
        codes: Sequence[str],
        groups: Sequence[tuple[str, str]] = (),
    ) -> _WarehouseChoice:
        """The warehouses chosen inside the centers, always by whole groups (2026-11-25):
        the main ones (``BP``), the spot-request ones (``BSP``) or the promotional ones
        (``PROMO``) of a center. The screen shows only the groups; the breakdown is kept.

        ``groups`` are ``(center, class)`` pairs, opened into every warehouse of that class
        in that center. ``codes`` (warehouses one by one, as earlier clients send them) must
        make up whole groups too. Returns the main and spot-request warehouses by center,
        the promotional ones by center, and the groups by center, in the master's order.

        Raises:
            InvalidInputError: Warehouses or groups with *Nacional*; a warehouse that is not
                a main, spot-request or promotional one; one outside the chosen centers; a
                group the center does not have; or warehouses that leave a group half chosen.
        """

        wanted = list(dict.fromkeys(code.strip().upper() for code in codes if code.strip()))
        pairs = list(
            dict.fromkeys((center.strip(), kind.strip().upper()) for center, kind in groups)
        )
        if not wanted and not pairs:
            return _WarehouseChoice()
        if not centers:
            raise InvalidInputError(
                "Las bodegas se eligen dentro de un centro de operación, no con Nacional"
            )
        found = await self.warehouse.center_warehouses()
        known = {item.code.upper(): item for item in found}
        members: dict[tuple[str, str], list[str]] = defaultdict(list)
        for item in found:
            members[(item.center_code, item.classification)].append(item.code.upper())
        unknown = [code for code in wanted if code not in known]
        if unknown:
            raise InvalidInputError(
                f"La bodega {', '.join(unknown)} no es principal, de solicitudes puntuales "
                "ni promocional"
            )
        outside = [code for code in wanted if known[code].center_code not in centers]
        if outside:
            raise InvalidInputError(
                f"La bodega {', '.join(outside)} no pertenece a los centros de operación elegidos"
            )
        for center, kind in pairs:
            label = pricing.WAREHOUSE_CLASSES.get(kind)
            if label is None:
                raise InvalidInputError(
                    f"Grupo de bodegas desconocido: {kind} (válidos: "
                    f"{', '.join(pricing.WAREHOUSE_CLASSES)})"
                )
            if center not in centers:
                raise InvalidInputError(
                    f"Las {label.lower()} del C.O. {center} no pertenecen a los centros de "
                    "operación elegidos"
                )
            if not members.get((center, kind)):
                raise InvalidInputError(f"El C.O. {center} no tiene {label.lower()}")
        chosen = set(wanted)
        for code in wanted:
            item = known[code]
            group = members[(item.center_code, item.classification)]
            missing = [other for other in group if other not in chosen]
            if missing:
                label = pricing.WAREHOUSE_CLASSES[item.classification].lower()
                raise InvalidInputError(
                    f"Las bodegas se eligen por grupo: las {label} del C.O. "
                    f"{item.center_code} son {', '.join(group)}"
                )
        picked = {(known[code].center_code, known[code].classification) for code in wanted}
        picked.update(pairs)
        sites: dict[str, list[str]] = defaultdict(list)
        promos: dict[str, list[str]] = defaultdict(list)
        for item in found:
            if (item.center_code, item.classification) in picked:
                promo = item.classification == pricing.PROMO_WAREHOUSES
                (promos if promo else sites)[item.center_code].append(item.code)
        return _WarehouseChoice(
            sites={center: tuple(sites[center]) for center in centers if sites.get(center)},
            promos={center: tuple(promos[center]) for center in centers if promos.get(center)},
            groups={
                center: kinds
                for center in centers
                if (
                    kinds := tuple(
                        kind for kind in pricing.WAREHOUSE_CLASSES if (center, kind) in picked
                    )
                )
            },
        )

    async def compare_centers(
        self,
        principal: Principal,
        quotation_id: UUID,
        codes: Sequence[str],
        warehouses: Sequence[str] = (),
        groups: Sequence[tuple[str, str]] = (),
    ) -> str | None:
        """Which of two or more centers costs the most for the quotation's SIESA references,
        before choosing them (see :func:`pricing.costliest_center`).

        Anyone who reads the quotation may ask: only the center comes back, no amount.
        ``None`` when they cost the same, or the list has its own warehouses (the centers
        do not change the cost).

        Raises:
            InvalidInputError: Fewer than two centers, or one that is not active.
        """

        detail = await self.get(principal, quotation_id)
        centers = await self._centers(codes)
        if len(centers) < 2:
            raise InvalidInputError("Elige al menos dos centros de operación para compararlos")
        choice = await self._warehouses(centers, warehouses, groups)
        chosen, promos = choice.sites, choice.promos
        price_list_id = detail.quotation.price_list_id
        skus = sorted({line.sku for line in detail.lines if not line.is_local})
        if not skus or not (chosen or promos or pricing.centers_set_cost(price_list_id)):
            return None
        plans = pricing.stock_plans(price_list_id, centers, chosen, promos)
        rows = await asyncio.gather(*(self.warehouse.costs(skus, plan) for plan in plans.values()))
        return pricing.costliest_center(dict(zip(plans, rows, strict=True)))

    async def _centers(self, codes: Sequence[str]) -> tuple[str, ...]:
        """Distinct active operation centers, by code; none is *Nacional*.

        Raises:
            InvalidInputError: A code is not an active operation center.
        """

        wanted = sorted({code.strip() for code in codes if code.strip()})
        if not wanted:
            return ()
        active = {item.code for item in await self.warehouse.billing_centers()}
        unknown = [code for code in wanted if code not in active]
        if unknown:
            raise InvalidInputError(
                f"El centro de operación {', '.join(unknown)} no existe o está inactivo"
            )
        return tuple(wanted)

    async def _new_skus(
        self, detail: QuotationDetail, skus: Sequence[str]
    ) -> tuple[list[_Entry], list[str], list[str]]:
        """Entries for SKUs not in the quotation yet, and the unknown and inactive ones."""

        items = await self.warehouse.items(skus) if skus else {}
        not_found = [sku for sku in skus if sku not in items]
        inactive = [sku for sku in skus if sku in items and not items[sku].is_active]
        valid = [sku for sku in skus if sku in items and items[sku].is_active]
        quotation = detail.quotation
        most = self.list_max_lines if quotation.is_list_update else self.max_lines
        if len(detail.lines) + len(valid) > most:
            raise InvalidInputError(
                f"{self._noun(quotation.kind).capitalize()} admite máximo {most} referencias"
            )
        sales: dict[str, LastSale] = {}
        if quotation.is_list_update and valid:
            # A SKU added to a list update still shows its last sale to the list's customers.
            audience = await self._stored_audience(quotation)
            if audience is not None:
                sales, _ = await self._list_sales(valid, audience)
        elif valid and not quotation.is_temporary_customer:
            # What the customer already bought in the window comes with its last sale
            # (2026-12-22).
            context = self._stored_context(quotation)
            found = await self._window_sales(context, quotation.window_months)
            sales = {sale.sku: sale for sale in found if sale.sku in valid}
        start = max((line.position for line in detail.lines), default=0) + 1
        origin = vocabulary.ADDED
        entries = [
            _Entry(
                sku, start + offset, uuid4(), sale=sales.get(sku), item=items[sku], origin=origin
            )
            for offset, sku in enumerate(valid)
        ]
        return entries, not_found, inactive

    async def add_lines(
        self, principal: Principal, quotation_id: UUID, version: int, values: Sequence[str]
    ) -> tuple[QuotationDetail, ImportResult]:
        """Add or revalidate the SKUs of a pasted list or a multiple selection.

        ``values`` may be SKUs or whole pasted text (an Excel column, or SKUs separated by
        commas, semicolons, tabs or spaces). SKUs already in the quotation are revalidated:
        cost, target, supports and liquor tax as they are now, keeping their new price. New
        ones are priced and added at the end (``agregado``). Unknown and inactive SKUs are
        reported and skipped; the rest still goes in.

        Returns:
            tuple[QuotationDetail, ImportResult]: The quotation (back to draft) and what was
            done with each SKU.
        """

        detail = await self._editable(principal, quotation_id)
        self._check_version(detail.quotation, version)
        wanted, repeated = parse_skus(values)
        if not wanted:
            raise InvalidInputError("Pega o escribe las referencias a agregar")
        if len(wanted) > MAX_PASTED_SKUS:
            raise InvalidInputError(f"Se admiten máximo {MAX_PASTED_SKUS} referencias por vez")
        # A local product (``LOC-<n>``) is not in SIESA: it is never looked up nor repriced.
        local = [sku for sku in wanted if rules.is_local_sku(sku)]
        wanted = [sku for sku in wanted if not rules.is_local_sku(sku)]
        present = {line.sku: line for line in detail.lines if not line.is_local}
        existing = [sku for sku in wanted if sku in present]
        new = [sku for sku in wanted if sku not in present]
        fresh, not_found, inactive = await self._new_skus(detail, new)
        not_found = local + not_found
        if not existing and not fresh:
            raise InvalidInputError(
                "Ninguna referencia se pudo agregar"
                + (f"; no existen: {', '.join(not_found[:10])}" if not_found else "")
                + (f"; inactivas en SIESA: {', '.join(inactive[:10])}" if inactive else "")
            )
        for_list = detail.quotation.is_list_update
        entries = [_entry_of(present[sku], for_list) for sku in existing] + fresh
        priced, _ = await self._price(
            self._stored_context(detail.quotation),
            entries,
            await self._stored_audience(detail.quotation),
        )
        by_sku = {line.sku: _kept(line, present.get(line.sku)) for line in priced}
        valid = [entry.sku for entry in fresh]
        lines = [by_sku.get(line.sku, line) for line in detail.lines]
        lines += [by_sku[sku] for sku in valid]
        quotation = self._touched(detail.quotation, lines, principal.email)
        if quotation.excluded_skus and valid:
            # A reference taken out with the template and added again comes back for good.
            back = {sku.upper() for sku in valid}
            quotation = replace(
                quotation,
                excluded_skus=tuple(
                    sku for sku in quotation.excluded_skus if sku.upper() not in back
                ),
            )
        saved = await self.repository.save(
            quotation,
            [by_sku[sku] for sku in existing],
            version,
            inserted=[by_sku[sku] for sku in valid],
        )
        return saved, ImportResult(
            added=tuple(valid),
            revalidated=tuple(existing),
            not_found=tuple(not_found),
            inactive=tuple(inactive),
            repeated=repeated,
        )

    async def add_local_line(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        *,
        description: str | None,
        supplier_name: str | None,
        price: Decimal | str | None,
        vat_pct: Decimal | str | None,
    ) -> QuotationDetail:
        """Quote a product SIESA does not have (``origin: local``).

        It gets the next ``LOC-<n>`` of the quotation and goes at the end. It has no cost, so
        the rule does not judge it: it is not counted as changed or below the rule, it does
        not block the confirmation, and it never reaches the workbook or the SIESA files. It
        lives only in this quotation.

        Args:
            principal (Principal): The advisor.
            quotation_id (UUID): Quotation.
            version (int): Version the caller read (409 when it changed).
            description (str | None): What the product is (1 to 120 characters).
            supplier_name (str | None): Who supplies it, optional (up to 120).
            price (Decimal | str | None): Price before VAT, whole pesos above zero.
            vat_pct (Decimal | str | None): VAT in points: 19, 5 or 0.

        Returns:
            QuotationDetail: The quotation, back to draft, with the new line.

        Raises:
            InvalidInputError: A field is missing or out of range, or the quotation is full.
        """

        detail = await self._editable(principal, quotation_id)
        self._no_offer(detail.quotation)
        self._check_version(detail.quotation, version)
        amount = _decimal_input(price, "El precio debe ser un número en pesos")
        text = " ".join((description or "").split())
        if not text:
            raise InvalidInputError("Escribe la descripción del producto")
        if len(text) > LOCAL_TEXT_LENGTH:
            raise InvalidInputError(f"La descripción admite máximo {LOCAL_TEXT_LENGTH} caracteres")
        supplier = " ".join((supplier_name or "").split()) or None
        if supplier is not None and len(supplier) > LOCAL_TEXT_LENGTH:
            raise InvalidInputError(f"El proveedor admite máximo {LOCAL_TEXT_LENGTH} caracteres")
        vat = _decimal_input(vat_pct, "El IVA es 19, 5 o 0 %")
        if vat is None or vat not in vocabulary.LOCAL_VAT_POINTS:
            raise InvalidInputError("El IVA es 19, 5 o 0 %")
        if amount is None:
            raise InvalidInputError("Escribe el precio del producto, antes de IVA")
        amount = _price(amount, text)
        if len(detail.lines) + 1 > self.max_lines:
            raise InvalidInputError(f"La cotización admite máximo {self.max_lines} referencias")
        line = rules.local_line(
            max((item.position for item in detail.lines), default=0) + 1,
            rules.local_sku(detail.lines),
            description=text,
            supplier_name=supplier,
            vat_pct=Decimal(int(vat)) if vat == vat.to_integral_value() else vat,
            new_price=amount,  # type: ignore[arg-type]
            line_id=uuid4(),
        )
        quotation = self._touched(detail.quotation, [*detail.lines, line], principal.email)
        return await self.repository.save(quotation, [], version, inserted=[line])

    async def remove_line(
        self, principal: Principal, quotation_id: UUID, version: int, sku: str
    ) -> QuotationDetail:
        """Take out a SKU the advisor added, a local product, or one inactive in SIESA (to
        replace it).

        Active sales-window SKUs stay: leave their price empty.
        """

        detail = await self._editable(principal, quotation_id)
        self._check_version(detail.quotation, version)
        line = next((item for item in detail.lines if item.sku == sku), None)
        if line is None:
            raise NotFoundError(f"La referencia {sku} no está en la cotización")
        if line.origin == vocabulary.FROM_LIST and line.is_active:
            raise InvalidInputError(
                "Solo se quitan referencias agregadas o inactivas; para no actualizar una de la "
                "lista, deja vacío su precio nuevo"
            )
        if line.origin == vocabulary.HISTORY and line.is_active:
            raise InvalidInputError(
                "Solo se quitan referencias agregadas, inactivas o solo para cotización; para no "
                "actualizar una del histórico, deja vacío su precio nuevo"
            )
        lines = [item for item in detail.lines if item.sku != sku]
        quotation = self._touched(detail.quotation, lines, principal.email)
        return await self.repository.save(quotation, [], version, removed=[line.id])

    async def remove_lines(
        self, principal: Principal, quotation_id: UUID, version: int, skus: Sequence[str]
    ) -> QuotationDetail:
        """Take out the chosen references, whatever their origin (2026-12-07): one that will
        no longer be sold, one without stock.

        Unlike :meth:`remove_line`, active references of the sales window or of the list go
        too. The SIESA ones are kept in ``excluded_skus``, so a refresh does not bring them
        back (adding one again lifts that); local products just go. References the
        quotation does not have are ignored.

        Returns:
            QuotationDetail: The quotation, back to draft.

        Raises:
            InvalidInputError: No reference given, none of them in the quotation, or a list
                update left without references.
            ConflictError: ``version`` is not the current one, or it is not editable.
        """

        detail = await self._editable(principal, quotation_id)
        quotation = detail.quotation
        self._check_version(quotation, version)
        wanted = {sku.strip().upper() for sku in skus if sku and sku.strip()}
        if not wanted:
            raise InvalidInputError("Elige las referencias que quieres quitar")
        gone = [line for line in detail.lines if line.sku.upper() in wanted]
        if not gone:
            raise InvalidInputError("Ninguna de esas referencias está en la cotización")
        lines = [line for line in detail.lines if line.sku.upper() not in wanted]
        if quotation.is_list_update and not lines:
            raise InvalidInputError(
                "No puedes quitar todas las referencias; para no actualizar la lista, retira "
                "la actualización"
            )
        excluded = tuple(
            dict.fromkeys(
                [*quotation.excluded_skus, *(line.sku for line in gone if not line.is_local)]
            )
        )
        changed = replace(self._touched(quotation, lines, principal.email), excluded_skus=excluded)
        return await self.repository.save(changed, [], version, removed=[line.id for line in gone])

    # ------------------------------------------------------------ offer

    async def update_offer(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        *,
        validity_days: int | None = None,
        conditions: Sequence[str] | None = None,
        include_seller: bool | None = None,
        quote_quantities: bool | None = None,
        offer_scope: str | None = None,
        include_variation: bool | None = None,
    ) -> QuotationDetail:
        """Change how the customer offer reads; ``None`` leaves a setting as it is.

        Allowed in every status and never changes it (the prices are not touched), but it
        checks and bumps the version. A new validity starts today.

        Raises:
            InvalidInputError: A value out of range.
        """

        detail = await self._editable(principal, quotation_id, any_status=True)
        quotation = detail.quotation
        self._no_offer(quotation)
        self._check_version(quotation, version)
        values: dict[str, object] = {}
        if validity_days is not None:
            _check_validity(validity_days)
            values["validity_days"] = validity_days
            values["valid_from"] = self.calendar.today()
        if conditions is not None:
            cleaned = offer.clean_conditions(conditions)
            if len(cleaned) > vocabulary.MAX_CONDITIONS:
                raise InvalidInputError(
                    f"La oferta admite máximo {vocabulary.MAX_CONDITIONS} condiciones"
                )
            for index, text in enumerate(cleaned, start=1):
                if len(text) > vocabulary.CONDITION_LENGTH:
                    raise InvalidInputError(
                        f"La condición {index} pasa de {vocabulary.CONDITION_LENGTH} caracteres"
                    )
            values["conditions"] = cleaned
        if include_seller is not None:
            values["include_seller"] = include_seller
        if quote_quantities is not None:
            values["quote_quantities"] = quote_quantities
        if include_variation is not None:
            values["include_variation"] = include_variation
        if offer_scope is not None:
            if offer_scope not in vocabulary.OFFER_SCOPES:
                raise InvalidInputError("Las líneas de la oferta son changed o all")
            values["offer_scope"] = offer_scope
        changed = replace(self._bumped(quotation, principal.email), **values)  # type: ignore[arg-type]
        return await self.repository.save(changed, [], version)

    async def unpriced_lines(self, principal: Principal, quotation_id: UUID) -> list[QuotationLine]:
        """The references the offer would leave out for having no price at all (2026-12-18):
        before the Excel or the PDF, the advisor gives them the optimal price or corrects
        them (:meth:`apply_optimal`)."""

        detail = await self.get(principal, quotation_id)
        self._no_offer(detail.quotation)
        return offer.unpriced(detail.lines)

    async def apply_optimal(
        self, principal: Principal, quotation_id: UUID, version: int
    ) -> tuple[QuotationDetail, tuple[Skipped, ...]]:
        """Give every unpriced reference (:func:`offer.unpriced`) its optimal price, else
        its minimum, so it stays in the offer. One with neither (no cost) is reported and
        left as it is; the advisor prices it by hand.

        Raises:
            InvalidInputError: A list update, no unpriced reference, or none that could be
                priced.
            ConflictError: ``version`` is not the current one, or the quotation is locked.
        """

        detail = await self._editable(principal, quotation_id)
        self._no_offer(detail.quotation)
        self._check_version(detail.quotation, version)
        pending = offer.unpriced(detail.lines)
        if not pending:
            raise InvalidInputError("Todas las referencias tienen precio")
        changes = [
            LineChange(line.sku, new_price=price)
            for line in pending
            if (price := offer.fallback_price(line)) is not None
        ]
        missing = tuple(
            Skipped(line.sku, "Sin precio óptimo ni mínimo (no tiene costo): ponle el precio")
            for line in pending
            if offer.fallback_price(line) is None
        )
        if not changes:
            raise InvalidInputError(
                "Ninguna referencia sin precio tiene precio óptimo: ponles el precio a mano"
            )
        saved, skipped = await self.update_lines(principal, quotation_id, version, changes)
        return saved, (*skipped, *missing)

    async def offer_file(self, principal: Principal, quotation_id: UUID) -> ExportFile:
        """The offer for the customer as a workbook, in any status, for whoever reads it."""

        if self.offer_writer is None:
            raise InvalidInputError("La oferta en Excel no está disponible")
        detail = await self.get(principal, quotation_id)
        self._no_offer(detail.quotation)
        today = self.calendar.today()
        document = offer.offer_document(detail, today)
        quotation = detail.quotation
        name = _file_name(quotation.customer_name or quotation.customer_nit)
        return ExportFile(
            await asyncio.to_thread(self.offer_writer.write, document),
            f"Cotizacion {name} {today.isoformat()}.xlsx",
            _XLSX,
        )

    async def lines_file(self, principal: Principal, quotation_id: UUID) -> ExportFile:
        """Every line with what the platform knows and its costs, for BI to cross-check.

        Only validators get it: it carries the costs (the supplier's quotation, the
        inventory cost and the center that set each one), which the advisors do not see.
        The workbook is written in a worker thread, so a large quotation never holds up the
        API while it is written.
        """

        if self.lines_writer is None:
            raise InvalidInputError("La plantilla en Excel no está disponible")
        detail = await self.get(principal, quotation_id)
        quotation = detail.quotation
        if not await self.can_validate(principal, quotation.kind):
            raise ForbiddenError("Solo quien valida las cotizaciones descarga la plantilla")
        names = {}
        try:
            names = {item.code: item.name for item in await self.warehouse.billing_centers()}
        except Exception as exc:  # noqa: BLE001 - the names only label the codes
            logger.warning("quotations: centers for the template not read: %s", exc)
        name = _file_name(quotation.customer_name or quotation.customer_nit)
        today = self.calendar.today()
        return ExportFile(
            await asyncio.to_thread(self.lines_writer.write, detail, names),
            f"Plantilla {name} {today.isoformat()}.xlsx",
            _XLSX,
        )

    # ------------------------------------------------------------ list update template

    @staticmethod
    def _template_kind(quotation: Quotation) -> None:
        if quotation.kind != vocabulary.LIST_UPDATE:
            raise InvalidInputError("La plantilla es solo de Actualización de listas")

    async def list_template_file(self, principal: Principal, quotation_id: UUID) -> ExportFile:
        """The list update template (2026-11-25): every line with what the advisors see and
        no costs, with a filter on the header. Whoever reads the update downloads it; they
        delete the rows of the references to leave out and upload it back
        (:meth:`upload_list_template`). Written in a worker thread, so a list of thousands of
        references never holds up the API.

        Raises:
            InvalidInputError: Not a list update of ``actualizacion-listas``.
        """

        if self.lines_writer is None:
            raise InvalidInputError("La plantilla en Excel no está disponible")
        detail = await self.get(principal, quotation_id)
        self._template_kind(detail.quotation)
        names = {}
        try:
            names = {item.code: item.name for item in await self.warehouse.billing_centers()}
        except Exception as exc:  # noqa: BLE001 - the names only label the codes
            logger.warning("quotations: centers for the list template not read: %s", exc)
        quotation = detail.quotation
        name = _file_name(quotation.price_list_name or quotation.price_list_id or "lista")
        return ExportFile(
            await asyncio.to_thread(self.lines_writer.write, detail, names, True),
            f"Plantilla {name} {self.calendar.today().isoformat()}.xlsx",
            _XLSX,
        )

    async def list_notice_file(self, principal: Principal, quotation_id: UUID) -> ExportFile:
        """«Actualización de lista de precios» (2026-12-18): the references whose price
        changes and the ones that keep it, to tell the list's customers. Whoever reads the
        update downloads it, in any status (also once it is loaded in SIESA).

        Raises:
            InvalidInputError: Not a list update of ``actualizacion-listas``.
        """

        if self.notice_writer is None:
            raise InvalidInputError("La actualización de lista en Excel no está disponible")
        detail = await self.get(principal, quotation_id)
        self._template_kind(detail.quotation)
        today = self.calendar.today()
        notice = list_notice(detail, today)
        quotation = detail.quotation
        name = _file_name(quotation.price_list_name or quotation.price_list_id or "lista")
        return ExportFile(
            await asyncio.to_thread(self.notice_writer.write, notice),
            f"Actualizacion lista de precios {name} {today.isoformat()}.xlsx",
            _XLSX,
        )

    async def upload_list_template(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        content: bytes,
        apply: bool = False,
    ) -> tuple[QuotationDetail, TemplateRemoval]:
        """Take out of a list update the references deleted from its template.

        Every reference of the update that is not in the file's ``Referencia`` column is
        removed; references of the file the update does not have are reported and ignored,
        and so are prices or any other column. Without ``apply`` it only says what would be
        removed (nothing changes); with it the lines go, the quotation goes back to draft and
        the removed references are kept in ``excluded_skus``, so a refresh does not bring
        them back from the list (adding one again lifts that). The workbook is read in a
        worker thread.

        Raises:
            InvalidInputError: Not a list update, a file too large or not the template, one
                of another list, no references in it, or one that would leave the update
                empty; with ``apply``, nothing to remove.
            ConflictError: ``version`` is not the current one, or the update is not editable.
        """

        if self.template_reader is None:
            raise InvalidInputError("La carga de la plantilla no está disponible")
        detail = await self._editable(principal, quotation_id)
        quotation = detail.quotation
        self._template_kind(quotation)
        self._check_version(quotation, version)
        if len(content) > self.template_max_bytes:
            megas = self.template_max_bytes // (1024 * 1024)
            raise InvalidInputError(f"El archivo pasa de {megas} MB")
        if not content:
            raise InvalidInputError("El archivo está vacío")
        read = await asyncio.to_thread(self.template_reader.read, content)
        own = (quotation.price_list_id or "").strip().upper()
        if read.price_list_id and read.price_list_id.strip().upper() != own:
            raise InvalidInputError(
                f"La plantilla es de la lista {read.price_list_id}; esta actualización es de "
                f"la lista {quotation.price_list_id}"
            )
        if not read.skus:
            raise InvalidInputError("La plantilla no trae referencias")
        in_file = {sku.upper() for sku in read.skus}
        present = {line.sku.upper() for line in detail.lines}
        gone = [line for line in detail.lines if line.sku.upper() not in in_file]
        kept = len(detail.lines) - len(gone)
        unknown = tuple(sku for sku in read.skus if sku.upper() not in present)
        if gone and kept == 0:
            raise InvalidInputError(
                "La plantilla no deja ninguna referencia de la actualización; para no "
                "actualizar la lista, retira la actualización"
            )
        removal = TemplateRemoval(
            removed=tuple((line.sku, line.description) for line in gone),
            unknown=unknown,
            kept=kept,
            applied=False,
        )
        if not apply:
            return detail, removal
        if not gone:
            raise InvalidInputError(
                "La plantilla trae todas las referencias: no hay nada que quitar"
            )
        lines = [line for line in detail.lines if line.sku.upper() in in_file]
        excluded = tuple(dict.fromkeys([*quotation.excluded_skus, *(line.sku for line in gone)]))
        changed = replace(self._touched(quotation, lines, principal.email), excluded_skus=excluded)
        saved = await self.repository.save(changed, [], version, removed=[line.id for line in gone])
        return saved, replace(removal, applied=True)

    # ------------------------------------------------------------ review

    def _check_rule(self, lines: Sequence[QuotationLine]) -> list[QuotationLine]:
        """Lines that go to the files, checked for a unit and whole pesos.

        The rule no longer blocks: a price under the minimum, without target or without cost
        goes to the validator marked (``below_rule_count``). There must be at least one
        priced active line, from SIESA or a local product (a temporary customer may only
        have local products).
        """

        changed = rules.exported(lines)
        priced = [
            line
            for line in lines
            if line.is_active and line.new_price is not None and line.new_price > 0
        ]
        if not priced:
            raise InvalidInputError("No hay referencias activas con precio nuevo para confirmar")
        for line in changed:
            if not line.unit:
                raise InvalidInputError(f"La referencia {line.sku} no tiene unidad de medida")
            if line.new_price is not None and line.new_price != line.new_price.to_integral():
                raise InvalidInputError(f"El precio de {line.sku} va en pesos enteros")
        return changed

    # ------------------------------------------------------------ customer

    async def _customer_step(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        allowed: Sequence[str],
        action: str,
    ) -> QuotationDetail:
        """A customer quotation the caller may change, at ``version`` and in ``allowed``."""

        detail = await self._owned(principal, quotation_id)
        quotation = detail.quotation
        if quotation.kind != vocabulary.QUOTATION:
            raise InvalidInputError("Solo una cotización de cliente pasa por el cliente")
        self._check_version(quotation, version)
        if quotation.status not in allowed:
            raise ConflictError(
                f"La cotización está {vocabulary.STATUS_LABELS[quotation.status].lower()}: "
                f"no se puede {action}"
            )
        return detail

    async def send_to_customer(
        self, principal: Principal, quotation_id: UUID, version: int
    ) -> QuotationDetail:
        """The advisor says the offer went to the customer (2026-12-10): a draft or one in
        correction becomes ``enviada``. Nothing is sent from the platform: the advisor
        downloads the PDF or Excel and sends it. From then on its prices and offer are frozen
        until it is corrected; ``sent_at`` is where the follow-up counts from.

        Raises:
            InvalidInputError: Not a customer quotation, or an empty offer.
            ConflictError: Stale version, or not a draft nor in correction.
        """

        detail = await self._customer_step(
            principal, quotation_id, version, vocabulary.EDITABLE, "marcar como enviada"
        )
        quotation = detail.quotation
        if not offer.offer_lines(detail):
            raise InvalidInputError("La oferta no tiene referencias con precio para el cliente")
        now = datetime.now(UTC)
        sent = replace(
            quotation,
            status=vocabulary.SENT,
            sent_at=now,
            sent_by=principal.email,
            send_count=quotation.send_count + 1,
            customer_response=None,
            responded_at=None,
            responded_by=None,
            response_note=None,
            version=quotation.version + 1,
            updated_by=principal.email,
            updated_at=now,
        )
        return await self.repository.save(sent, [], version)

    async def record_answer(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        answer: str,
        note: str | None = None,
    ) -> QuotationDetail:
        """The customer's answer to a sent quotation: ``aceptada`` or ``rechazada``. A wrong
        answer is changed the same way while the quotation is still with the customer.

        Raises:
            InvalidInputError: Not ``aceptada``/``rechazada``, or a note too long.
            ConflictError: Stale version, or not with the customer.
        """

        if answer not in vocabulary.ANSWERS:
            raise InvalidInputError("La respuesta del cliente es aceptada o rechazada")
        detail = await self._customer_step(
            principal,
            quotation_id,
            version,
            vocabulary.WITH_CUSTOMER,
            "registrar la respuesta del cliente",
        )
        now = datetime.now(UTC)
        answered = replace(
            detail.quotation,
            status=answer,
            customer_response=answer,
            responded_at=now,
            responded_by=principal.email,
            response_note=_outcome_note(note),
            version=detail.quotation.version + 1,
            updated_by=principal.email,
            updated_at=now,
        )
        return await self.repository.save(answered, [], version)

    async def correct(
        self, principal: Principal, quotation_id: UUID, version: int
    ) -> QuotationDetail:
        """Open a rejected quotation to edit it again: ``en_correccion``. It is edited like a
        draft (the customer's answer stays on record) and sent again. Only a rejected one
        (Daniel, 2026-12-10): one sent is answered first, and one accepted is not corrected.

        Raises:
            ConflictError: Stale version, or not rejected.
        """

        detail = await self._customer_step(
            principal, quotation_id, version, (vocabulary.REJECTED,), "corregir"
        )
        now = datetime.now(UTC)
        corrected = replace(
            detail.quotation,
            status=vocabulary.IN_CORRECTION,
            version=detail.quotation.version + 1,
            updated_by=principal.email,
            updated_at=now,
        )
        return await self.repository.save(corrected, [], version)

    async def finish(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        note: str | None = None,
    ) -> QuotationDetail:
        """Close a quotation for good: ``finalizada``. It stays to be read and downloaded and
        never changes, is reopened or deleted again. From ``aceptada`` or ``rechazada`` it
        keeps that answer and its note; from ``enviada`` it closes ``sin_respuesta`` and
        ``note`` says why (the only case a note is taken).

        Raises:
            InvalidInputError: A note when it already has the customer's answer.
            ConflictError: Stale version, or not with the customer.
        """

        detail = await self._customer_step(
            principal, quotation_id, version, vocabulary.WITH_CUSTOMER, "finalizar"
        )
        quotation = detail.quotation
        now = datetime.now(UTC)
        values: dict[str, Any] = {}
        if quotation.status == vocabulary.SENT:
            values = {
                "customer_response": vocabulary.NO_ANSWER,
                "responded_at": now,
                "responded_by": principal.email,
                "response_note": _outcome_note(note),
            }
        elif note is not None and note.strip():
            raise InvalidInputError(
                "La cotización ya tiene la respuesta del cliente: la nota va con la respuesta"
            )
        finished = replace(
            quotation,
            status=vocabulary.FINISHED,
            finished_at=now,
            finished_by=principal.email,
            version=quotation.version + 1,
            updated_by=principal.email,
            updated_at=now,
            **values,
        )
        return await self.repository.save(finished, [], version)

    async def confirm(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        *,
        list_action: str | None,
        new_list_name: str | None,
        activation_date: date | None,
        price_list_id: str | None = None,
    ) -> QuotationDetail:
        """The advisor closes the draft and sends it to validation.

        - It needs at least one priced active line; the rule does not block (the validator
          sees the lines that break it).
        - ``actualizacion`` writes to the customer's own list; ``creacion`` creates a list
          whose code the validator gives. A customer on list 1 always gets a new list (list 1
          is not updated from here), and so does a temporary customer (no list in SIESA).

        Args:
            principal (Principal): The advisor.
            quotation_id (UUID): Quotation.
            version (int): Version the caller read.
            list_action (str | None): ``actualizacion`` or ``creacion`` (default: what the
                quotation says).
            new_list_name (str | None): Description of a new list (optional; the validator
                may change it).
            activation_date (date | None): When SIESA activates the prices (default
                tomorrow); never in the past.
            price_list_id (str | None): The list to update when the NIT's branches carry
                several (2026-12-24); without it that case is refused with ``elige_lista``.

        Returns:
            QuotationDetail: The quotation, ``pendiente_validacion``.

        A customer quotation goes only once the customer accepted it (``aceptada``,
        2026-12-10); a list update, from its draft.
        """

        detail = await self._owned(principal, quotation_id)
        quotation = detail.quotation
        if quotation.kind == vocabulary.QUOTATION:
            if quotation.status in vocabulary.LOCKED:
                self._check_editable(quotation)
            if quotation.status != vocabulary.ACCEPTED:
                raise ConflictError(
                    "La cotización está "
                    f"{vocabulary.STATUS_LABELS[quotation.status].lower()}: solo se lleva a "
                    "la lista de precios cuando el cliente la acepta"
                )
        else:
            self._check_editable(quotation)
        _whole_review(quotation)
        self._check_version(quotation, version)
        lines = list(detail.lines)
        repriced: list[QuotationLine] = []
        if quotation.kind == vocabulary.QUOTATION:
            # A new reference nobody priced went in the offer at its optimal price: the list
            # takes that price too (2026-12-18), so it is never lost on the way.
            repriced = [
                rules.reprice(line, price)
                for line in offer.unpriced(lines)
                if (price := offer.fallback_price(line)) is not None
            ]
            by_id = {line.id: line for line in repriced}
            lines = [by_id.get(line.id, line) for line in lines]
        self._check_rule(lines)
        action = list_action or quotation.list_action
        if action not in vocabulary.LIST_ACTIONS:
            raise InvalidInputError("La acción de lista es actualizacion o creacion")
        if quotation.is_list_update and action != vocabulary.UPDATE_LIST:
            raise InvalidInputError("Una actualización de lista escribe en la misma lista")
        name: str | None = None
        if action == vocabulary.UPDATE_LIST and quotation.is_temporary_customer:
            raise InvalidInputError(
                "Un cliente temporal no tiene lista en SIESA: solo se crea una lista nueva"
            )
        target = (
            await self._list_to_update(quotation, price_list_id)
            if action == vocabulary.UPDATE_LIST
            else None
        )
        if (
            not quotation.is_list_update
            and (target or quotation.price_list_id) == vocabulary.GENERAL_PRICE_LIST
            and action == vocabulary.UPDATE_LIST
        ):
            raise InvalidInputError(
                "El cliente está en la lista 1, que no se actualiza por este medio: "
                "crea una lista nueva"
            )
        if action == vocabulary.CREATE_LIST and (new_list_name or "").strip():
            name = list_name(new_list_name or "")
            if not name:
                raise InvalidInputError("Escribe la descripción de la lista nueva")
        today = self.calendar.today()
        activation = activation_date or today + timedelta(days=1)
        if activation < today:
            raise InvalidInputError("La fecha de activación no puede ser anterior a hoy")
        now = datetime.now(UTC)
        if repriced:
            total, changed, below, below_target = rules.counts(lines)
            quotation = replace(
                quotation,
                line_count=total,
                changed_count=changed,
                below_rule_count=below,
                below_target_count=below_target,
            )
        confirmed = replace(
            quotation,
            status=vocabulary.PENDING,
            list_action=action,
            export_price_list_id=target,
            new_list_name=name,
            activation_date=activation,
            confirmed_at=now,
            confirmed_by=principal.email,
            validated_at=None,
            validated_by=None,
            review_note=None,
            version=quotation.version + 1,
            updated_by=principal.email,
            updated_at=now,
        )
        saved = await self.repository.save(confirmed, repriced, version)
        await self._notify_request(saved.quotation, principal)
        return saved

    async def _list_to_update(self, quotation: Quotation, chosen: str | None) -> str | None:
        """The list a customer quotation updates when it is not simply its own (2026-12-24).

        A whole NIT whose branches carry several lists is quoted with the highest one, but
        which list SIESA updates is chosen here. List 1 is never one of them. A business
        group keeps its own list (the majority), as before.

        Returns:
            str | None: The chosen list; ``None`` to update the quotation's.

        Raises:
            InvalidInputError: Several lists and none chosen (``elige_lista``, with
                ``price_lists``), or one that is not of the customer's branches.
        """

        code = (chosen or "").strip()
        lists = [quotation.price_list_id] if quotation.price_list_id else []
        if (
            quotation.kind == vocabulary.QUOTATION
            and not quotation.business_group
            and not quotation.customer_branch_id
            and "listas_distintas" in quotation.warnings
        ):
            branches = rules.visible_branches(
                await self.warehouse.branches(quotation.customer_nit),
                quotation.seller_scope,
                self.policy.internal_accounts,
            )
            lists = [
                item
                for item in rules.price_lists_of(branches)
                if item != vocabulary.GENERAL_PRICE_LIST
            ]
            if not code and lists and lists != [quotation.price_list_id]:
                raise InvalidInputError(
                    "Las sucursales del cliente tienen distintas listas "
                    f"({', '.join(lists)}): elige la lista que vas a actualizar",
                    {"code": "elige_lista", "price_lists": lists},
                )
        if not code:
            return None
        # The codes are matched in any case, as typed: some real lists are lower case.
        found = next((item for item in lists if item == code), None) or next(
            (item for item in lists if item.upper() == code.upper()), None
        )
        if found is None:
            raise InvalidInputError(f"La lista {code} no es de las sucursales del cliente")
        return found

    async def _notify_request(self, quotation: Quotation, principal: Principal) -> None:
        """Tell BI that a quotation or a list update waits for validation (2026-12-18).

        The notice never undoes the confirmation: a failure is only logged.
        """

        # A main list's update is BI's own: nobody else asks for it.
        if self.notifier is None or (
            quotation.is_list_update and self.is_main_list(quotation.price_list_id)
        ):
            return
        if quotation.is_list_update:
            type_key = "listas.solicitud-actualizacion"
            list_label = quotation.price_list_name or quotation.price_list_id or ""
            title = f"Actualización de lista por validar: {list_label}".rstrip(": ")
        else:
            type_key = "cotizaciones.solicitud-lista"
            customer = quotation.customer_name or quotation.customer_nit
            action = "crear" if quotation.list_action == vocabulary.CREATE_LIST else "actualizar"
            title = f"Cotización por validar: {customer}"
            list_label = action
        lines = (
            "1 referencia"
            if quotation.changed_count == 1
            else (f"{quotation.changed_count} referencias")
        )
        summary = (
            f"{lines} para {list_label} la lista"
            if not quotation.is_list_update
            else f"{lines} con precio nuevo"
        )
        try:
            await self.notifier.notify(
                type_key,
                key=f"{type_key}:{quotation.id}:{quotation.version}",
                title=title,
                summary=summary,
                params={"quotation_id": str(quotation.id)},
                data={
                    "cotizacion_id": str(quotation.id),
                    "accion": quotation.list_action,
                    "lista": quotation.export_price_list_id or quotation.price_list_id,
                    "referencias": quotation.changed_count,
                },
                actor=principal,
            )
        except Exception as exc:  # noqa: BLE001 - the notice never blocks the request
            logger.warning("quotations: notice of %s not sent: %s", quotation.id, exc)

    async def return_to_draft(
        self, principal: Principal, quotation_id: UUID, version: int, note: str | None
    ) -> QuotationDetail:
        """Send a pending quotation back to draft: the approver rejects it with a note, or
        an advisor withdraws it to keep editing. One the customer accepted goes back to
        ``aceptada`` (its offer stays as the customer got it; to change prices it is
        corrected and sent again)."""

        detail = await self.get(principal, quotation_id)
        quotation = detail.quotation
        _whole_review(quotation)
        self._check_version(quotation, version)
        if quotation.status != vocabulary.PENDING:
            raise ConflictError("Solo se devuelve una cotización pendiente de validación")
        approver = await self.can_validate(principal, quotation.kind)
        if not approver and not await self.can_manage(principal, quotation.kind):
            raise ForbiddenError("No tienes permiso para devolver la cotización")
        text = (note or "").strip() or None
        if approver and quotation.created_by_id != principal.access_user_id and text is None:
            raise InvalidInputError("Escribe por qué devuelves la cotización")
        now = datetime.now(UTC)
        accepted = (
            quotation.kind == vocabulary.QUOTATION
            and quotation.customer_response == vocabulary.ACCEPTED
        )
        returned = replace(
            quotation,
            status=vocabulary.ACCEPTED if accepted else vocabulary.DRAFT,
            review_note=text,
            # The list to update is chosen again when it is asked for again (2026-12-24).
            export_price_list_id=None,
            confirmed_at=None,
            confirmed_by=None,
            version=quotation.version + 1,
            updated_by=principal.email,
            updated_at=now,
        )
        return await self.repository.save(returned, [], version)

    async def validate(
        self,
        principal: Principal,
        quotation_id: UUID,
        version: int,
        *,
        price_list_id: str | None = None,
        new_list_name: str | None = None,
        activation_date: date | None = None,
    ) -> QuotationDetail:
        """The approver validates a pending quotation: the files are released and it waits
        to be loaded in SIESA (``pendiente_carga``).

        For ``creacion`` the approver gives the code of the new list (1 to 3 letters or
        digits, free in SIESA) and may change its description (default the one the advisor
        wrote, else the customer's name). For ``actualizacion`` the files write to the
        customer's list.

        ``activation_date`` (BI, 2026-12-16) lets the approver set when SIESA activates the
        prices, today or later; without it the advisor's date stays (today if it passed).

        Raises:
            ForbiddenError: The caller does not validate.
            ConflictError: Stale version, or not pending validation.
            InvalidInputError: A missing, malformed or existing list code, or an activation
                date before today.
        """

        detail = await self.get(principal, quotation_id)
        quotation = detail.quotation
        _whole_review(quotation)
        if not await self.can_validate(principal, quotation.kind):
            raise ForbiddenError("No tienes permiso para validar cotizaciones")
        self._check_version(quotation, version)
        if quotation.status != vocabulary.PENDING:
            raise ConflictError("La cotización no está pendiente de validación")
        self._check_rule(detail.lines)
        today = self.calendar.today()
        if activation_date is not None and activation_date < today:
            raise InvalidInputError("La fecha de activación no puede ser anterior a hoy")
        code = (price_list_id or "").strip().upper() or None
        name = quotation.new_list_name
        if quotation.list_action == vocabulary.CREATE_LIST:
            if code is None:
                raise InvalidInputError("Escribe el código de la lista nueva")
            if not _LIST_ID.fullmatch(code):
                raise InvalidInputError("El código de la lista es de 1 a 3 letras o números")
            if code == vocabulary.GENERAL_PRICE_LIST or code == quotation.price_list_id:
                raise InvalidInputError("La lista nueva debe tener un código distinto")
            if await self.warehouse.price_list_exists(code):
                raise InvalidInputError(f"La lista {code} ya existe en SIESA; usa otro código")
            if code in await self.repository.reserved_list_ids():
                raise InvalidInputError(
                    f"El código {code} ya lo tomó otra lista validada; usa otro código"
                )
            if (new_list_name or "").strip():
                name = list_name(new_list_name or "")
            name = name or list_name(quotation.customer_name or "")
            if not name:
                raise InvalidInputError("Escribe la descripción de la lista nueva")
        else:
            # The one chosen when it was asked for, if the customer has several (2026-12-24).
            target = quotation.export_price_list_id or quotation.price_list_id
            if code is not None and code != target:
                raise InvalidInputError(
                    f"La actualización escribe en la lista del cliente ({target})"
                )
            code, name = target, None
        now = datetime.now(UTC)
        # SIESA does not load a date in the past: one that passed while it waited for the
        # validation becomes the day it is validated (2026-11-20).
        activation = activation_date or quotation.activation_date
        if activation is not None:
            activation = loadable_date(activation, today)
        validated = replace(
            quotation,
            status=vocabulary.UPLOAD_PENDING,
            activation_date=activation,
            export_price_list_id=code,
            new_list_name=name,
            validated_at=now,
            validated_by=principal.email,
            version=quotation.version + 1,
            updated_by=principal.email,
            updated_at=now,
        )
        return await self.repository.save(validated, [], version)

    async def mark_uploaded(
        self, principal: Principal, quotation_id: UUID, version: int
    ) -> QuotationDetail:
        """The approver says the files were loaded in SIESA: ``pendiente_carga`` → ``cargada``.

        Raises:
            ForbiddenError: The caller does not validate.
            ConflictError: Stale version, or not pending upload.
        """

        detail = await self.get(principal, quotation_id)
        quotation = detail.quotation
        _whole_review(quotation)
        if not await self.can_validate(principal, quotation.kind):
            raise ForbiddenError("Solo quien valida marca la cotización como cargada")
        self._check_version(quotation, version)
        if quotation.status != vocabulary.UPLOAD_PENDING:
            raise ConflictError("Solo se marca como cargada una cotización pendiente de carga")
        saved = await self.repository.save(_uploaded(quotation, principal), [], version)
        await self._notify_uploaded([saved.quotation], principal)
        return saved

    async def mark_all_uploaded(
        self, principal: Principal, items: Sequence[tuple[UUID, int]]
    ) -> list[Quotation]:
        """Mark every update of a combined file as loaded in SIESA (2026-12-23), all or none.

        Args:
            principal (Principal): Who loaded the file; validates each kind.
            items (Sequence[tuple[UUID, int]]): Each update with the version the caller saw.

        Returns:
            list[Quotation]: Their headers, in the order given.

        Raises:
            ForbiddenError: The caller does not validate one of them.
            ConflictError: One changed, or does not wait to be loaded any more.
        """

        versions = dict(items)
        details = await self._to_load(principal, list(versions), skus=())
        for detail in details:
            self._check_version(detail.quotation, versions[detail.quotation.id])
        uploaded = [_uploaded(detail.quotation, principal) for detail in details]
        await self.repository.write_headers([(item, versions[item.id]) for item in uploaded])
        await self._notify_uploaded(uploaded, principal)
        return uploaded

    async def _to_load(
        self,
        principal: Principal,
        quotation_ids: Sequence[UUID],
        skus: Sequence[str] | None = None,
    ) -> list[QuotationDetail]:
        """The updates of a combined file, in the order given: the caller validates each one
        and all of them wait to be loaded. ``skus`` as in :meth:`get` (none: the headers)."""

        wanted = list(dict.fromkeys(quotation_ids))
        if not wanted:
            raise InvalidInputError("Elige las listas que van en el archivo")
        if len(wanted) > MAX_COMBINED:
            raise InvalidInputError(f"Un archivo lleva máximo {MAX_COMBINED} listas")
        details = []
        for quotation_id in wanted:
            detail = await self.get(principal, quotation_id, skus)
            quotation = detail.quotation
            _whole_review(quotation)
            if not await self.can_validate(principal, quotation.kind):
                raise ForbiddenError("Solo quien valida las listas las descarga y las carga juntas")
            if quotation.status != vocabulary.UPLOAD_PENDING:
                raise ConflictError(
                    f"La lista {quotation.export_price_list_id or quotation.price_list_id or ''} "
                    "ya no está por cargar: recarga la página y descarga el archivo de nuevo"
                )
            details.append(detail)
        return details

    async def _notify_uploaded(self, quotations: Sequence[Quotation], principal: Principal) -> None:
        """Tell whoever created each update, and whoever sent it to validation, that its prices
        are in SIESA (2026-12-23). Never the person who loaded it.

        The notice never undoes the load: a failure is only logged.
        """

        if self.notifier is None:
            return
        for quotation in quotations:
            try:
                await self._notify_loaded(self.notifier, quotation, principal)
            except Exception as exc:  # noqa: BLE001 - the notice never blocks the load
                logger.warning("quotations: load notice of %s not sent: %s", quotation.id, exc)

    async def _notify_loaded(
        self, notifier: Notifier, quotation: Quotation, principal: Principal
    ) -> None:
        code = quotation.export_price_list_id or quotation.price_list_id or ""
        if quotation.is_list_update:
            type_key = "listas.actualizacion-cargada"
            name = quotation.price_list_name
        else:
            type_key = "cotizaciones.lista-cargada"
            name = quotation.customer_name or quotation.customer_nit
        count = quotation.changed_count
        summary = f"{count} {'referencia' if count == 1 else 'referencias'} con precio nuevo"
        activation = quotation.activation_date
        # A past date went to the file as the day it was downloaded: it is not said.
        if activation is not None and activation >= self.calendar.today():
            summary += f", vigencia desde {activation.strftime('%d/%m/%Y')}"
        await notifier.notify(
            type_key,
            key=f"{type_key}:{quotation.id}",
            title=f"Lista {code} cargada en SIESA" + (f": {name}" if name else ""),
            summary=summary,
            params={"quotation_id": str(quotation.id)},
            data={
                "cotizacion_id": str(quotation.id),
                "accion": quotation.list_action,
                "lista": code,
                "referencias": count,
            },
            actor=principal,
            only=await self._requesters(quotation),
        )

    async def _requesters(self, quotation: Quotation) -> list[UUID]:
        """Who created the update and, when it was another person, who sent it to validation."""

        found = [quotation.created_by_id]
        sender = (quotation.confirmed_by or "").strip().lower()
        if self.people is not None and sender and sender != quotation.created_by.strip().lower():
            user_id = (await self.people.active_emails()).get(sender)
            if user_id is not None and user_id not in found:
                found.append(user_id)
        return found

    async def delete(self, principal: Principal, quotation_id: UUID) -> None:
        """Delete a quotation: its creator, or BI and admins. A finished one stays for good."""

        detail = await self.get(principal, quotation_id)
        await self._require_owner_or_validator(principal, detail.quotation, "borrarla")
        if detail.quotation.status == vocabulary.FINISHED:
            raise ConflictError("Una cotización finalizada se conserva: no se borra")
        await self.repository.delete(quotation_id)

    async def purge_stale_drafts(self) -> dict[str, Any]:
        """Delete for good the customer quotations still in draft that were never sent to
        validation, :data:`vocabulary.STALE_DRAFT_DAYS` days after they were created (job
        ``quotations-stale-drafts``, 2026-11-23). One sent and returned to draft stays.
        """

        before = datetime.now(UTC) - timedelta(days=vocabulary.STALE_DRAFT_DAYS)
        deleted = await self.repository.delete_stale_drafts(before)
        if deleted:
            logger.info("quotations: %s stale drafts deleted", len(deleted))
        return {"deleted": len(deleted), "created_before": before.isoformat(), "errors": []}

    # ------------------------------------------------------------ export

    def _file_date(self, quotation: Quotation) -> date | None:
        """The activation date the files write: the stored one, or today if it passed while
        the files waited to be loaded (``pendiente_carga``). A loaded one keeps its own."""

        activation = quotation.activation_date
        if activation is None or quotation.status != vocabulary.UPLOAD_PENDING:
            return activation
        return loadable_date(activation, self.calendar.today())

    def _export(self, detail: QuotationDetail) -> PriceListExport:
        quotation = detail.quotation
        activation = self._file_date(quotation)
        if quotation.status not in vocabulary.CLOSED or activation is None:
            raise ConflictError("Los archivos se generan cuando la cotización está validada")
        list_id = quotation.export_price_list_id or quotation.price_list_id
        rows: list[ExportRow] = []
        taxes: list[ExportTaxRow] = []
        for line in rules.exported(detail.lines):
            unit = line.unit or ""
            rows.append(
                ExportRow(
                    list_id,
                    line.sku,
                    activation,
                    unit,
                    line.new_price,  # type: ignore[arg-type]
                )
            )
            if line.value_tax_key and line.value_tax_amount:
                taxes.append(
                    ExportTaxRow(
                        list_id,
                        line.sku,
                        activation,
                        unit,
                        line.value_tax_key,
                        line.value_tax_amount,
                    )
                )
        new_lists: tuple[NewPriceList, ...] = ()
        if quotation.list_action == vocabulary.CREATE_LIST:
            new_lists = (NewPriceList(list_id, quotation.new_list_name or list_name(list_id)),)
        return PriceListExport(tuple(rows), tuple(taxes), new_lists)

    async def export_to_load(
        self, principal: Principal, quotation_ids: Sequence[UUID], fmt: str
    ) -> ExportFile:
        """Several updates waiting to be loaded as one SIESA workbook (``xlsx``) or import file
        (``txt``) (2026-12-23). Each keeps its activation date; a reference repeated on the
        same list and date takes the price validated last.

        Raises:
            ForbiddenError: The caller does not validate one of them.
            ConflictError: One does not wait to be loaded any more.
        """

        if fmt not in ("xlsx", "txt"):
            raise InvalidInputError("Formato desconocido: xlsx o txt")
        details = await self._to_load(principal, quotation_ids)
        oldest = datetime.min.replace(tzinfo=UTC)
        details.sort(key=lambda item: item.quotation.validated_at or oldest)
        export = combined([self._export(detail) for detail in details])
        stamp = self.calendar.today().strftime("%Y%m%d")
        if fmt == "xlsx":
            return ExportFile(
                await asyncio.to_thread(self.workbook.write, export),
                f"ACTUALIZACION LISTAS_{stamp}.xlsx",
                _XLSX,
            )
        return ExportFile(
            await asyncio.to_thread(self.flat_file.write, export),
            f"precios-listas-{stamp}.txt",
            "text/plain; charset=us-ascii",
        )

    async def export(self, principal: Principal, quotation_id: UUID, fmt: str) -> ExportFile:
        """The update as the SIESA workbook (``xlsx``) or import file (``txt``)."""

        detail = await self.get(principal, quotation_id)
        export = self._export(detail)
        quotation = detail.quotation
        activation = self._file_date(quotation)
        stamp = activation.strftime("%Y%m%d") if activation else ""
        list_id = quotation.export_price_list_id or quotation.price_list_id
        if fmt == "xlsx":
            return ExportFile(
                await asyncio.to_thread(self.workbook.write, export),
                f"ACTUALIZACION LISTAS PRECIOS_{principal.email}.xlsx",
                _XLSX,
            )
        owner = quotation.customer_nit or ("actualizacion" if quotation.is_list_update else "")
        return ExportFile(
            await asyncio.to_thread(self.flat_file.write, export),
            f"precios-lista{list_id}-{owner}-{stamp}.txt",
            "text/plain; charset=us-ascii",
        )


def _page(page: int, size: int) -> None:
    if page < 1 or not 1 <= size <= MAX_PAGE_SIZE:
        raise InvalidInputError(f"Página inválida; el tamaño máximo es {MAX_PAGE_SIZE}")


def _price(value: Decimal | None, sku: str) -> Decimal | None:
    """A new price: above zero, in whole pesos (SIESA's list takes no cents)."""

    if value is None:
        return None
    if not value.is_finite() or value <= 0:
        raise InvalidInputError(f"El precio de {sku} debe ser mayor que cero")
    if value >= MAX_PRICE:
        raise InvalidInputError(f"El precio de {sku} es demasiado alto")
    try:
        whole = value == value.to_integral_value()
    except InvalidOperation as exc:  # pragma: no cover - finite values compare
        raise InvalidInputError(f"Precio inválido para {sku}") from exc
    if not whole:
        raise InvalidInputError(f"El precio de {sku} va en pesos enteros")
    return value


def _temporary(value: TemporaryCustomer) -> TemporaryCustomer:
    """A temporary customer with its texts trimmed and checked, and its NIT cleaned.

    Raises:
        InvalidInputError: A required text is missing, a text is too long, or the NIT has no
            digits.
    """

    limit = vocabulary.TEMPORARY_TEXT_LENGTH

    def text(raw: str | None, label: str, required: bool) -> str | None:
        cleaned = " ".join((raw or "").split()) or None
        if cleaned is None and required:
            raise InvalidInputError(f"Escribe {label} del cliente temporal")
        if cleaned is not None and len(cleaned) > limit:
            raise InvalidInputError(f"{label.capitalize()} admite máximo {limit} caracteres")
        return cleaned

    nit = (value.nit or "").strip()
    return TemporaryCustomer(
        name=text(value.name, "el nombre", True),  # type: ignore[arg-type]
        legal_name=text(value.legal_name, "la razón social", True),  # type: ignore[arg-type]
        trade_name=text(value.trade_name, "el nombre comercial", False),
        nit=normalize_nit(nit) if nit else None,
    )


def _kept(line: QuotationLine, stored: QuotationLine | None) -> QuotationLine:
    """A repriced line with the advisor's price and quantity it had stored, and the review,
    observation and load of a list update's item (the price did not change)."""

    priced = rules.reprice(line, stored.new_price if stored else None)
    if stored is None:
        return replace(priced, quantity=None)
    return replace(
        priced,
        quantity=stored.quantity,
        review_status=stored.review_status,
        reviewed_by=stored.reviewed_by,
        reviewed_at=stored.reviewed_at,
        note=stored.note,
        load_id=stored.load_id,
    )


def _whole_review(quotation: Quotation) -> None:
    """A main list is reviewed item by item and loaded from its list's staging: it is never
    confirmed, validated or marked loaded as a whole. A list update (``lista``) is, like a
    quotation, since 2026-11-19."""

    if quotation.kind == vocabulary.MAIN_LIST:
        raise InvalidInputError(
            "Una lista principal se valida por ítem y se carga desde «Por cargar»"
        )


def _uploaded(quotation: Quotation, principal: Principal) -> Quotation:
    """The header once its prices were loaded in SIESA."""

    now = datetime.now(UTC)
    return replace(
        quotation,
        status=vocabulary.UPLOADED,
        uploaded_at=now,
        uploaded_by=principal.email,
        version=quotation.version + 1,
        updated_by=principal.email,
        updated_at=now,
    )


def _unreviewed(line: QuotationLine) -> QuotationLine:
    """An item whose price changed: unmarked again and out of any load (a new cycle)."""

    return replace(
        line,
        review_status=vocabulary.UNMARKED,
        reviewed_by=None,
        reviewed_at=None,
        load_id=None,
    )


def _quantity(value: Decimal | str | None, sku: str) -> Decimal | None:
    """A quantity in inventory units: above zero, at most two decimals and 10,000,000.

    Raises:
        InvalidInputError: Not a number, or out of range.
    """

    number = _decimal_input(value, f"La cantidad de {sku} debe ser un número")
    if number is None:
        return None
    if number <= 0:
        raise InvalidInputError(f"La cantidad de {sku} debe ser mayor que cero")
    if number > vocabulary.MAX_QUANTITY:
        raise InvalidInputError(
            f"La cantidad de {sku} pasa del máximo de {vocabulary.MAX_QUANTITY:,}".replace(",", ".")
        )
    if number != number.quantize(_QUANTITY_STEP):
        raise InvalidInputError(f"La cantidad de {sku} admite máximo dos decimales")
    return number.quantize(_QUANTITY_STEP)


def _check_validity(days: int) -> None:
    if isinstance(days, bool) or not 1 <= days <= vocabulary.MAX_VALIDITY_DAYS:
        raise InvalidInputError(f"La vigencia va de 1 a {vocabulary.MAX_VALIDITY_DAYS} días")


def _outcome_note(note: str | None) -> str | None:
    """A note on the customer's answer, trimmed; ``None`` when blank."""

    text = (note or "").strip() or None
    if text is not None and len(text) > vocabulary.OUTCOME_NOTE_LENGTH:
        raise InvalidInputError(f"La nota pasa de {vocabulary.OUTCOME_NOTE_LENGTH} caracteres")
    return text


def _file_name(value: str) -> str:
    """Plain ASCII without the characters a file name cannot carry."""

    text = unicodedata.normalize("NFKD", value)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = "".join(char if char.isascii() and char.isprintable() else " " for char in text)
    return " ".join(_FILE_UNSAFE.sub(" ", text).split()) or "cliente"


def _decimal_input(value: Decimal | str | int | None, message: str) -> Decimal | None:
    """A number the client sent as JSON number or text; blank is ``None``.

    Raises:
        InvalidInputError: ``message`` when it is not a finite number.
    """

    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise InvalidInputError(message)
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise InvalidInputError(message) from exc
    if not number.is_finite():
        raise InvalidInputError(message)
    return number


__all__ = [
    "MAX_PAGE_SIZE",
    "MAX_PASTED_SKUS",
    "ExportFile",
    "ImportResult",
    "LineChange",
    "Permissions",
    "QuotationService",
    "Skipped",
    "list_name",
    "normalize_nit",
    "parse_skus",
]
