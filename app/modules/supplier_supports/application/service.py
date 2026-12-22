"""Use cases of the supplier supports master."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from app.core.errors import (
    ConflictError,
    DependencyUnavailableError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
)
from app.modules.commercial_masters.domain.entities import (
    CustomerRef,
    ProductRef,
    clean_nit,
    nit_check_digit,
)
from app.modules.identity.domain.principal import Principal
from app.modules.salespeople.domain.entities import RosterEntry
from app.modules.supplier_supports.domain import fields, filters, overlap, scope, vocabulary
from app.modules.supplier_supports.domain.entities import (
    Checked,
    Conflict,
    ImportOutcome,
    Issue,
    LoadPlan,
    LoadResult,
    Support,
    SupportCost,
    SupportData,
    SupportPage,
    SupportRow,
    SupportView,
    Trace,
)
from app.modules.supplier_supports.domain.overlap import Supersede
from app.modules.supplier_supports.domain.ports import (
    Calendar,
    CustomerScopeResolver,
    ManagerPolicy,
    MasterLookup,
    PeopleNames,
    SalespeopleSource,
    ScopeOptionsSource,
    SupplierMinimumSource,
    SupportRepository,
)
from app.modules.supplier_supports.domain.pricing import (
    GUARANTEED_METHOD,
    derive,
    supplier_minimum,
)
from app.modules.supplier_supports.domain.units import infer_value_unit
from app.modules.supplier_supports.domain.validity import (
    is_expiring,
    validity_on,
)

logger = logging.getLogger(__name__)

MAX_PAGE_SIZE = 200
MAX_BATCH = 500
# Supports voided or expired in one mass action.
MAX_RETIRE = 2000
IMPORT_ACTOR = "importacion"
# Fields whose change can make a support cross another (rules v2).
_OVERLAP_FIELDS = (
    "kind",
    "commercial_supplier_id",
    "customer_nit",
    "customer_branch_id",
    "customer_group",
    "product_sku",
    "supplier_sku",
    "warehouse",
    "regionals",
    "channels",
    "business_units",
    "valid_from",
    "valid_to",
    "is_enabled",
)

_PCT_METHODS = ("pct_costo", "pct_precio_lista", "puntos_margen", "precio_neto")
_VALUE_REQUIRED = (
    "pct_costo",
    "pct_precio_lista",
    "valor_unidad",
    "valor_precio_lista",
    "costo_neto",
    # % Margen Garantizado: the value is the guaranteed optimal margin (2026-12-10), kept
    # equal to target_margin_pct (:meth:`SupplierSupportService._normalize`).
    "precio_neto",
    "puntos_margen",
    "pct_ventas",
    vocabulary.PRICE_FLOOR_METHOD,
)
_TEXT_FIELDS = (
    "external_ref",
    "program",
    "settlement_frequency",
    "customer_branch_id",
    "customer_name",
    "customer_group",
    "supplier_sku",
    "brand",
    "product_category",
    "warehouse",
    "conditions",
    "end_condition",
    "authorized_by",
    "supplier_contact",
    "sales_rep",
    "notes",
    "source",
    "source_key",
)
_ARRAY_FIELDS = ("regionals", "business_units", "channels")
# Decimal places of each numeric column of ``supplier_supports``.
_SCALES = {
    **dict.fromkeys(
        (
            "supplier_value",
            "jdh_pct",
            "jdh_net_cost",
            "target_margin_pct",
            "min_margin_pct",
            "list_margin_pct",
            "supported_margin_pct",
            "supplier_min_margin_pct",
        ),
        Decimal("0.000001"),
    ),
    **dict.fromkeys(
        (
            "pack_factor",
            "reference_cost",
            "reference_list_price",
            "min_quantity",
            "committed_volume",
            "budget_units",
            "units_used",
            "stock_quantity",
        ),
        Decimal("0.0001"),
    ),
    "budget_amount": Decimal("0.01"),
}
# Fields a PATCH may change; identity and audit columns are not among them.
EDITABLE_FIELDS = frozenset(
    {
        "kind",
        "calc_method",
        "funding",
        "settlement_method",
        "value_unit",
        "customer_nit",
        "product_sku",
        "product_category",
        "supplier_value",
        "jdh_pct",
        "jdh_net_cost",
        "target_margin_pct",
        "min_margin_pct",
        "list_margin_pct",
        "supported_margin_pct",
        "supplier_min_margin_pct",
        "pack_factor",
        "reference_cost",
        "reference_list_price",
        "reference_date",
        "min_quantity",
        "committed_volume",
        "budget_amount",
        "budget_units",
        "units_used",
        "stock_quantity",
        "valid_from",
        "valid_to",
        "status",
        "is_enabled",
        "promo_warehouses",
        "tiers",
        *_TEXT_FIELDS,
        *_ARRAY_FIELDS,
    }
)


class FieldError(InvalidInputError):
    """An invalid input that belongs to one field of the support (the bulk report names it)."""

    def __init__(self, detail: str, field: str) -> None:
        # ``field`` also goes in the 422 body, so the form marks the input to fix.
        super().__init__(detail, extra={"field": field})
        self.field = field


def _clean(value: str | None) -> str | None:
    return " ".join(value.split()) or None if value else None


def _normalize_scope(values: Sequence[str]) -> tuple[str, ...]:
    """Upper-case, trimmed, de-duplicated scope values; ``TODOS`` means everything."""

    upper = list(dict.fromkeys(item.upper() for value in values if (item := _clean(value))))
    return () if any(item in ("TODOS", "TODAS") for item in upper) else tuple(upper)


def _base_nits(customer_nits: Sequence[str] | None) -> tuple[str, ...]:
    """The base search by client: clean NITs, matched with their business groups' supports
    by the repository (:attr:`filters.SearchSpec.customer_nits`)."""

    nits = tuple(dict.fromkeys(nit for value in customer_nits or () if (nit := clean_nit(value))))
    if len(nits) > filters.MAX_LIST_VALUES:
        raise InvalidInputError(f"Máximo {filters.MAX_LIST_VALUES} valores por filtro base")
    return nits


def _base_branches(
    pairs: Sequence[tuple[str, str] | Mapping[str, str]] | None,
) -> tuple[tuple[str, str], ...]:
    """The ``(nit, branch_id)`` pairs of the base search by NIT-sucursal, cleaned. Each pair
    may come as a tuple or as ``{"nit", "branch_id"}`` (the HTTP body)."""

    raw = [
        (item.get("nit"), item.get("branch_id")) if isinstance(item, Mapping) else tuple(item)
        for item in pairs or ()
    ]
    found = tuple(
        dict.fromkeys(
            (nit, branch.strip())
            for value, branch in raw
            if (nit := clean_nit(value or "")) and branch and branch.strip()
        )
    )
    if len(found) > filters.MAX_LIST_VALUES:
        raise InvalidInputError(f"Máximo {filters.MAX_LIST_VALUES} valores por filtro base")
    if pairs and not found:
        raise InvalidInputError("Para buscar por NIT-sucursal elige el NIT y la sucursal")
    return found


def _with_base_filters(
    group: filters.Group,
    supplier_codes: Sequence[str] | None,
    product_skus: Sequence[str] | None,
) -> filters.Group:
    """AND the base search (supplier, reference) with the free conditions; the client goes
    apart (:func:`_base_nits`)."""

    base: list[filters.Condition | filters.Group] = []
    for field_name, values in (
        ("supplier.code", [code for value in supplier_codes or () if (code := _clean(value))]),
        ("product_sku", [sku for value in product_skus or () if (sku := _clean(value))]),
    ):
        if values:
            if len(values) > filters.MAX_LIST_VALUES:
                raise InvalidInputError(f"Máximo {filters.MAX_LIST_VALUES} valores por filtro base")
            base.append(filters.Condition(field_name, "in", values))
    return filters.Group("all", (*base, group)) if base else group


def _scope_kinds(
    values: Sequence[str] | None, allowed: Sequence[str], name: str
) -> tuple[str, ...]:
    """The scope kinds of a filter, de-duplicated; an unknown one is a 422."""

    kinds = tuple(dict.fromkeys(item for value in values or () if (item := _clean(value))))
    unknown = [kind for kind in kinds if kind not in allowed]
    if unknown:
        raise InvalidInputError(f"{name}: valores no válidos {', '.join(unknown)}")
    return kinds


def _label(name: str) -> str:
    """How the form and the template name a field (its code when the catalog has none)."""

    spec = fields.FIELDS.get(name)
    return spec.label if spec is not None else name


def value_unit_missing() -> FieldError:
    """A new support without its «Unidad valor» (BI, 2026-11-20: required when creating)."""

    units = ", ".join(unit.capitalize() for unit in vocabulary.VALUE_UNITS)
    return FieldError(
        f"La {_label('value_unit')} es obligatoria al crear un apoyo: {units}", "value_unit"
    )


def missing_on_create(data: SupportData) -> FieldError | None:
    """What a support being created lacks, or ``None``.

    - The value unit: it is no longer guessed from the warehouse's cost (2026-11-20). A
      margin exception carries no money, so it needs none.

    A % Margen Garantizado no longer needs the supplier's minimum margin (2026-12-10): without
    it, the general «Mínimo apoyado por proveedor» of the Ajuste de criterios.
    """

    if not data.value_unit and "value_unit" in fields.required_on_create(data.calc_method):
        return value_unit_missing()
    return None


def _require_on_create(data: SupportData) -> None:
    """Stop the creation of a support that lacks a field (:func:`missing_on_create`).

    Raises:
        FieldError: The first field missing.
    """

    problem = missing_on_create(data)
    if problem is not None:
        raise problem


GLOBAL_CONFIRMATION = "confirmar_apoyo_global"


def global_item(position: int, data: SupportData) -> dict[str, Any]:
    """A global support as the 409 and the bulk report list it (``position``: 1-based item
    of the request, or the file row)."""

    whom, what = scope.customer_scope(data), scope.product_scope(data)
    return {
        "position": position,
        "customer_scope": whom.kind,
        "customer_scope_label": whom.label,
        "product_scope": what.kind,
        "product_scope_label": what.label,
        "warning": scope.global_warning(data),
    }


def require_global_confirmation(items: Sequence[SupportData], confirmed: bool) -> None:
    """Stop the creation of a global support nobody confirmed (BI, 2026-12-18).

    A support with no customer or no reference covers every customer of its regional, channel
    or business unit, or the whole portfolio (:func:`scope.is_global`). The person must say
    so (``confirm_global``); otherwise a 409 lists them, and nothing is saved.

    Raises:
        ConflictError: With ``code`` :data:`GLOBAL_CONFIRMATION` and ``global_supports``.
    """

    if confirmed:
        return
    found = [
        global_item(index, data) for index, data in enumerate(items, 1) if scope.is_global(data)
    ]
    if not found:
        return
    first = found[0]["warning"]
    detail = (
        f"{first}. Confirma que quieres crearlo así (confirm_global)."
        if len(found) == 1
        else f"{len(found)} apoyos son globales (sin cliente o sin referencia). Confirma que "
        "quieres crearlos así (confirm_global)."
    )
    raise ConflictError(detail, extra={"code": GLOBAL_CONFIRMATION, "global_supports": found})


def _branch_in(branch: str, branches: Sequence[str]) -> str | None:
    """The master's spelling of a branch id: ``1`` and ``1.0`` (a number in Excel) are ``001``."""

    text = branch.strip()
    if text in branches:
        return text
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    if not text.isdigit():
        return None
    return next((item for item in branches if item.isdigit() and int(item) == int(text)), None)


class PrefetchedMasters:
    """The masters of a whole file read once, so checking N rows is 3 queries, not 3N.

    A key that was not prefetched falls through to the real lookup.
    """

    def __init__(self, masters: MasterLookup) -> None:
        self.masters = masters
        # Keys asked so far and what was found (a key asked and absent is unknown).
        self._asked: dict[str, set[str]] = {"suppliers": set(), "products": set(), "nits": set()}
        self._suppliers: dict[str, UUID] = {}
        self._products: dict[str, ProductRef] = {}
        self._customers: dict[str, CustomerRef] = {}

    async def load(self, codes: set[str], skus: set[str], nits: set[str]) -> None:
        await self.commercial_suppliers_by_code(sorted(codes))
        await self.products_by_sku(sorted(skus))
        await self.customers(sorted(nits))

    async def commercial_suppliers_by_code(self, codes: Sequence[str]) -> dict[str, UUID]:
        missing = [code for code in codes if code not in self._asked["suppliers"]]
        if missing:
            self._suppliers.update(await self.masters.commercial_suppliers_by_code(missing))
            self._asked["suppliers"].update(missing)
        return {code: self._suppliers[code] for code in codes if code in self._suppliers}

    async def products_by_sku(self, skus: Sequence[str]) -> dict[str, ProductRef]:
        missing = [sku for sku in skus if sku not in self._asked["products"]]
        if missing:
            self._products.update(await self.masters.products_by_sku(missing))
            self._asked["products"].update(missing)
        return {sku: self._products[sku] for sku in skus if sku in self._products}

    async def customers(self, nits: Sequence[str]) -> dict[str, CustomerRef]:
        missing = [nit for nit in nits if nit not in self._asked["nits"]]
        if missing:
            self._customers.update(await self.masters.customers(missing))
            self._asked["nits"].update(missing)
        return {nit: self._customers[nit] for nit in nits if nit in self._customers}

    async def customer_names(self, nits: Sequence[str]) -> dict[str, str]:
        return {nit: item.name for nit, item in (await self.customers(nits)).items()}

    async def commercial_supplier_names(self, ids: Sequence[UUID]) -> dict[UUID, tuple[str, str]]:
        return await self.masters.commercial_supplier_names(ids)

    async def products_by_supplier_sku(
        self, supplier_id: UUID, supplier_skus: Sequence[str]
    ) -> dict[str, list[ProductRef]]:
        return await self.masters.products_by_supplier_sku(supplier_id, supplier_skus)

    async def business_group_members(self, groups: Sequence[str]) -> dict[str, list[tuple]]:
        return await self.masters.business_group_members(groups)

    async def commercial_suppliers_by_name(self, query: str) -> Any:
        return await self.masters.commercial_suppliers_by_name(query)


class SupplierSupportService:
    """Create, edit, void and search supplier supports."""

    def __init__(
        self,
        repository: SupportRepository,
        masters: MasterLookup,
        managers: ManagerPolicy,
        calendar: Calendar,
        sales: CustomerScopeResolver | None = None,
        minimum: SupplierMinimumSource | None = None,
        scope_options: ScopeOptionsSource | None = None,
        people: PeopleNames | None = None,
        salesforce: SalespeopleSource | None = None,
    ) -> None:
        """Create the service.

        Args:
            repository (SupportRepository): Support persistence port.
            masters (MasterLookup): Resolves suppliers, products and customers.
            managers (ManagerPolicy): Decides who may write.
            calendar (Calendar): Business-day clock.
            sales (CustomerScopeResolver | None): Each person's customers, for what they see
                (``None``: everyone sees every support).
            minimum (SupplierMinimumSource | None): The general «Mínimo apoyado por
                proveedor» (Ajuste de criterios); without it, a % Margen Garantizado without
                its own minimum has none (an open guarantee).
            scope_options (ScopeOptionsSource | None): Regionals, business units, channels
                and warehouses of the masters, for the creation form.
            people (PeopleNames | None): The users' names, for the audit of who created and
                changed each support (``None``: only their emails).
            salesforce (SalespeopleSource | None): The salespeople with their team and
                regional, for the filters of the master.
        """

        self.repository = repository
        self.people = people
        self.salesforce = salesforce
        self.masters = masters
        self.managers = managers
        self.calendar = calendar
        self.sales = sales
        self.minimum = minimum
        self.scope_options = scope_options

    async def general_supplier_minimum(self) -> Decimal | None:
        """The general «Mínimo apoyado por proveedor» in force (``None`` without a source)."""

        return await self.minimum.supplier_minimum() if self.minimum is not None else None

    # ------------------------------------------------------------ who sees what

    async def _scope(self, principal: Principal) -> tuple[str, tuple[str, ...] | None]:
        """The caller's customer scope and its salesperson codes (``None`` = every support).

        2026-11-19: the managers of ``apoyos`` (BI) and whoever sees every customer (BI,
        Comercial's leaders, admins) see every support; a salesperson or supervisor only the
        supports of their customers plus the general ones (no NIT); without customers, none.
        """

        if self.sales is None or await self.managers.is_manager(principal):
            return "all", None
        scope = await self.sales.scope_for(principal)
        if scope.codes is None:
            return scope.scope, None
        return scope.scope, tuple(scope.codes)

    async def salespeople(self, principal: Principal) -> list[RosterEntry]:
        """The salespeople the master may be filtered by (2026-12-22): the ones with active
        customers, each with their team and regional, by name; of the caller's customers when
        they do not see every support.

        Raises:
            DependencyUnavailableError: The data warehouse does not answer.
        """

        if self.salesforce is None:
            return []
        _, allowed = await self._scope(principal)
        codes = await self.repository.seller_codes()
        if allowed is not None:
            codes &= set(allowed)
        if not codes:
            return []
        found = [entry for entry in await self.salesforce.sellers() if entry.code in codes]
        return sorted(found, key=lambda entry: (entry.name or entry.code, entry.code))

    async def customer_scope(self, principal: Principal) -> str:
        """``all``, ``team``, ``mine`` or ``none``: what the caller sees of the supports."""

        return (await self._scope(principal))[0]

    async def _check_visible(self, principal: Principal | None, support: Support) -> None:
        if principal is None:
            return
        _, codes = await self._scope(principal)
        if codes is None:
            return
        data = support.data
        nit, group = data.customer_nit, data.customer_group
        if codes and nit is None and not group:
            return  # a general support
        if nit is not None and data.customer_branch_id:
            # A NIT-sucursal support: only that branch's seller (2026-12-04).
            if await self.repository.branch_of(nit, data.customer_branch_id, codes):
                return
        elif nit is not None and nit in await self.repository.customers_of([nit], codes):
            return
        # A business group's support: seen by whoever has a customer of the group.
        if group and (nit is None or data.group_wide) and codes:
            if await self.repository.in_groups_of(group, codes):
                return
        raise NotFoundError("Apoyo no encontrado")

    # ------------------------------------------------------------ validation

    async def _require_manager(self, principal: Principal) -> None:
        if not await self.managers.is_manager(principal):
            raise ForbiddenError("No tienes permiso para gestionar apoyos de proveedores")

    def _check(self, data: SupportData) -> None:
        """Business rules that need no lookup."""

        for name, value, allowed in (
            ("kind", data.kind, vocabulary.KINDS),
            ("funding", data.funding, vocabulary.FUNDINGS),
            ("calc_method", data.calc_method, vocabulary.CALC_METHODS),
            ("status", data.status, vocabulary.STATUSES),
        ):
            if value not in allowed:
                raise FieldError(
                    f"{_label(name)}: valor no válido {value!r} (válidos: {', '.join(allowed)})",
                    name,
                )
        if data.settlement_method and data.settlement_method not in vocabulary.SETTLEMENTS:
            raise FieldError(
                f"{_label('settlement_method')}: valor no válido {data.settlement_method!r}",
                "settlement_method",
            )
        if data.value_unit and data.value_unit not in vocabulary.VALUE_UNITS:
            raise FieldError(
                f"{_label('value_unit')}: valor no válido {data.value_unit!r}", "value_unit"
            )
        if data.valid_from and data.valid_to and data.valid_to < data.valid_from:
            raise FieldError("La Fecha Fin no puede ser anterior a la Fecha Inicio", "valid_to")
        method = vocabulary.CALC_METHOD_LABELS.get(data.calc_method, data.calc_method)
        if data.calc_method == vocabulary.PRICE_FLOOR_METHOD and data.supplier_value is None:
            raise FieldError(
                f"El precio mínimo autorizado necesita el precio: «{_label('supplier_value')}» "
                f"en el formulario, «{_label(fields.BULK_PRICE_FIELD)}» en la carga masiva",
                "supplier_value",
            )
        if data.calc_method in _VALUE_REQUIRED and data.supplier_value is None:
            raise FieldError(
                f"El tipo «{method}» necesita el «{_label('supplier_value')}»", "supplier_value"
            )
        if data.calc_method in vocabulary.MIN_MARGIN_METHODS and data.min_margin_pct is None:
            # The shown field: _normalize copies it to min_margin_pct.
            raise FieldError(
                "La Excepción JDH necesita el margen mínimo autorizado: escríbelo en "
                f"«{_label('supported_margin_pct')}»",
                "supported_margin_pct",
            )
        if data.calc_method == vocabulary.CATEGORY_METHOD:
            # Always one customer and a category; never a supplier or a SKU (2026-12-16).
            if not data.product_category:
                raise FieldError(
                    "La excepción por categoría necesita la categoría del producto",
                    "product_category",
                )
            if not data.customer_nit:
                raise FieldError(
                    "La excepción por categoría siempre es para un cliente: escribe su NIT",
                    "customer_nit",
                )
            if data.group_wide or (data.customer_group and not data.customer_nit):
                raise FieldError(
                    "La excepción por categoría es para un NIT, no para un grupo empresarial",
                    "customer_group",
                )
            if data.product_sku or data.supplier_sku:
                raise FieldError(
                    "La excepción por categoría cubre toda la categoría: quita la referencia",
                    "product_sku",
                )
            if data.commercial_supplier_id is not None:
                raise FieldError(
                    "La excepción por categoría no va por proveedor: quita el proveedor",
                    "supplier_code",
                )
        elif data.product_category:
            raise FieldError(
                "Solo la excepción de margen por categoría lleva categoría", "product_category"
            )
        if data.calc_method == vocabulary.PRICE_FLOOR_METHOD:
            # A price is for one SKU (2026-12-16).
            if not data.product_sku:
                raise FieldError(
                    "El precio mínimo autorizado es para una referencia: escribe el SKU",
                    "product_sku",
                )
            if data.supplier_value is not None and data.supplier_value <= 0:
                raise FieldError(
                    "El precio mínimo autorizado debe ser mayor que cero", "supplier_value"
                )
            # Price or margin, never both (2026-12-17): the exception is the price.
            if data.supported_margin_pct is not None or data.min_margin_pct is not None:
                raise FieldError(
                    "El precio mínimo autorizado no lleva margen mínimo JDH: la excepción es el "
                    f"precio. Deja vacía la «{_label('supported_margin_pct')}» o usa el tipo "
                    "Margen mínimo autorizado",
                    "supported_margin_pct",
                )
        if data.calc_method in _PCT_METHODS and data.supplier_value is not None:
            if not Decimal(0) <= data.supplier_value <= Decimal(1):
                raise FieldError(
                    f"«{_label('supplier_value')}»: el porcentaje debe estar entre 0 % y 100 %",
                    "supplier_value",
                )
        elif data.supplier_value is not None and data.supplier_value < 0:
            raise FieldError(
                f"«{_label('supplier_value')}» no puede ser negativo", "supplier_value"
            )
        for name in ("target_margin_pct", "list_margin_pct", "supported_margin_pct"):
            value = getattr(data, name)
            if value is not None and not Decimal(0) <= value < Decimal(1):
                raise FieldError(f"«{_label(name)}» debe estar entre 0 % y 100 %", name)
        supplier_min = data.supplier_min_margin_pct
        if supplier_min is not None:
            # The supplier's exception may be 0 or negative (a price under the cost).
            if not Decimal(-1) < supplier_min < Decimal(1):
                raise FieldError(
                    f"«{_label('supplier_min_margin_pct')}» debe estar entre -100 % y 100 %",
                    "supplier_min_margin_pct",
                )
            guaranteed = data.target_margin_pct
            if guaranteed is not None and supplier_min >= guaranteed:
                raise FieldError(
                    f"«{_label('supplier_min_margin_pct')}» debe ser menor que el "
                    f"{_label('target_margin_pct').lower()} («{_label('supplier_value')}»): "
                    "si no, el proveedor no pone nada",
                    "supplier_min_margin_pct",
                )
        if data.jdh_pct is not None and not Decimal(-1) <= data.jdh_pct <= Decimal(1):
            raise FieldError("jdh_pct debe estar entre -1 y 1", "jdh_pct")
        if data.jdh_net_cost is not None:
            if data.calc_method != "costo_neto" or not Decimal(0) <= data.jdh_net_cost < Decimal(
                "1000000000000"
            ):
                raise FieldError(
                    "El costo JDH solo aplica a costo_neto y debe ser no negativo", "jdh_net_cost"
                )
        for name in ("reference_cost", "reference_list_price", "pack_factor"):
            value = getattr(data, name)
            if value is not None and value <= 0:
                raise FieldError(f"{name} debe ser mayor que cero", name)
        for tier in data.tiers:
            if tier.threshold_type not in vocabulary.THRESHOLD_TYPES:
                raise InvalidInputError(f"Tipo de escala inválido: {tier.threshold_type!r}")
            if tier.to_value is not None and tier.to_value < tier.from_value:
                raise InvalidInputError("Una escala termina antes de empezar")
        for issue in data.issues:
            if issue.code not in vocabulary.ISSUE_CODES:
                raise InvalidInputError(f"Inconsistencia desconocida: {issue.code!r}")

    def _normalize(self, data: SupportData) -> SupportData:
        changes: dict[str, Any] = {
            "customer_nit": clean_nit(data.customer_nit),
            "product_sku": _clean(data.product_sku),
        }
        # Rounded to the column's scale, so what is compared is what is stored (an Excel
        # float like 74625.73866666666 is 74625.7387 once saved).
        for name, places in _SCALES.items():
            value = getattr(data, name)
            if isinstance(value, Decimal):
                changes[name] = value.quantize(places)
        for name in _TEXT_FIELDS:
            changes[name] = _clean(getattr(data, name))
        for name in _ARRAY_FIELDS:
            changes[name] = _normalize_scope(getattr(data, name))
        if data.calc_method == vocabulary.CATEGORY_METHOD and changes.get("product_category"):
            # The category is written as the products master writes it (upper case).
            changes["product_category"] = " ".join(changes["product_category"].upper().split())
        if data.calc_method in vocabulary.MIN_MARGIN_METHODS:
            # The form and the template show one JDH margin, «Excepción margen mínimo autorizado
            # JDH» (supported_margin_pct); for a margin exception it is the exception's margin.
            # Either field is accepted and both are kept equal, the shown one winning.
            shown = changes.get("supported_margin_pct", data.supported_margin_pct)
            stored = changes.get("min_margin_pct", data.min_margin_pct)
            if shown is not None:
                changes["min_margin_pct"] = shown
            elif stored is not None:
                changes["supported_margin_pct"] = stored
        if data.calc_method == GUARANTEED_METHOD:
            # The % Margen Garantizado's value is its guaranteed optimal margin (2026-12-10):
            # «Valor apoyo» and target_margin_pct stay equal, the value winning; a file or a
            # caller with only the old field fills the value.
            value = changes.get("supplier_value", data.supplier_value)
            target = changes.get("target_margin_pct", data.target_margin_pct)
            if value is not None:
                changes["target_margin_pct"] = value
            elif target is not None:
                changes["supplier_value"] = target
        return replace(data, **changes)

    async def _resolve(
        self,
        data: SupportData,
        *,
        supplier_code: str | None,
        strict: bool,
        previous: SupportData | None = None,
        masters: MasterLookup | None = None,
    ) -> SupportData:
        """Bind the support to real supplier, product and customer rows.

        With ``strict`` (manual writes) an unknown reference is an error; the
        importer passes ``strict=False`` and gets issues instead, so nothing in
        the workbook is lost. References equal to `previous` are not looked up again,
        so editing a note of a support with a pending SKU does not fail.
        """

        lookup = masters or self.masters
        issues = list(data.issues)
        supplier_id = data.commercial_supplier_id
        if supplier_code is not None:
            found = await lookup.commercial_suppliers_by_code([supplier_code.strip()])
            supplier_id = found.get(supplier_code.strip())
            if supplier_id is None:
                if strict:
                    raise FieldError(
                        f"Proveedor comercial desconocido: {supplier_code}", "supplier_code"
                    )
                issues.append(Issue("proveedor_sin_cruce", supplier_code, "supplier"))
        elif supplier_id is not None and (
            previous is None or previous.commercial_supplier_id != supplier_id
        ):
            if supplier_id not in await lookup.commercial_supplier_names([supplier_id]):
                raise InvalidInputError("El proveedor comercial no existe")

        unchanged = previous is not None and (previous.supplier_sku, previous.product_sku) == (
            data.supplier_sku,
            data.product_sku,
        )
        if not data.product_sku and data.supplier_sku and supplier_id is not None and not unchanged:
            data, issue = await self._jdh_sku_of(data, supplier_id, lookup, strict=strict)
            if issue is not None:
                issues.append(issue)

        product_id, brand = data.product_id, data.brand
        product: ProductRef | None = None
        if previous is not None and previous.product_sku == data.product_sku:
            product_id = previous.product_id
        elif data.product_sku:
            product = await self._product_of(data.product_sku, lookup)
            if product is None:
                if strict:
                    raise FieldError(
                        f"Referencia JDH desconocida: {data.product_sku}", "product_sku"
                    )
                product_id = None
                issues.append(Issue("sku_sin_cruce", data.product_sku, "product_sku"))
            else:
                product_id = product.id
                brand = product.brand or brand
                data = self._fill_unit(replace(data, product_sku=product.sku), product)
        else:
            product_id = None

        if data.customer_branch_id and (not data.customer_nit or data.group_wide):
            # NIT-sucursal is the most specific support (2026-11-24): a branch needs its NIT,
            # and a business group's support covers every branch.
            if strict:
                raise FieldError(
                    "La sucursal va con el NIT del cliente, no con un grupo empresarial",
                    "customer_branch_id",
                )
            # A loaded row stays in review until someone says whose branch it is.
            issues.append(
                Issue("cliente_por_definir", "sucursal sin NIT del cliente", "customer_branch_id")
            )
        if data.customer_nit and (
            previous is None
            or (previous.customer_nit, previous.customer_branch_id)
            != (data.customer_nit, data.customer_branch_id)
        ):
            customer = await self._customer_of(data.customer_nit, lookup)
            if customer is None:
                if strict:
                    raise FieldError(
                        f"NIT de cliente desconocido: {data.customer_nit}", "customer_nit"
                    )
                issues.append(Issue("nit_sin_cruce", data.customer_nit, "customer_nit"))
            else:
                branch = data.customer_branch_id
                if branch is not None:
                    known_branch = _branch_in(branch, customer.branches)
                    if known_branch is None and strict:
                        shown = ", ".join(customer.branches[:10]) or "ninguna"
                        raise FieldError(
                            f"La sucursal {branch} no existe para el NIT {customer.nit} "
                            f"(sucursales: {shown})",
                            "customer_branch_id",
                        )
                    branch = known_branch or branch
                # The customer's name and business group are the master's, not typed.
                data = replace(
                    data,
                    customer_nit=customer.nit,
                    customer_name=customer.name or data.customer_name,
                    customer_group=customer.business_group or data.customer_group,
                    customer_branch_id=branch,
                )

        if (
            data.calc_method == vocabulary.CATEGORY_METHOD
            and data.product_category
            and (previous is None or previous.product_category != data.product_category)
        ):
            known = {
                " ".join(item.upper().split()): item for item in await lookup.product_categories()
            }
            category = known.get(data.product_category)
            if category is None:
                raise FieldError(
                    f"La categoría {data.product_category} no está en el maestro de productos",
                    "product_category",
                )
            data = replace(data, product_category=category)

        status = data.status
        if issues and status == "activo" and not strict:
            status = "pendiente_revision"
        unique = list({(issue.code, issue.field, issue.detail): issue for issue in issues}.values())
        return replace(
            data,
            commercial_supplier_id=supplier_id,
            product_id=product_id,
            brand=brand,
            issues=tuple(unique),
            status=status,
        )

    @staticmethod
    async def _product_of(sku: str, lookup: MasterLookup) -> ProductRef | None:
        """The product of a JDH SKU; ``012014`` is ``12014`` (JDH SKUs have no leading zeros)."""

        bare = sku.lstrip("0") if sku.isdigit() else sku
        found = await lookup.products_by_sku(list(dict.fromkeys([sku, bare])) if bare else [sku])
        return found.get(sku) or (found.get(bare) if bare else None)

    @staticmethod
    async def _customer_of(nit: str, lookup: MasterLookup) -> CustomerRef | None:
        """The customer of a NIT, written with or without its verification digit.

        The master stores NITs without it. A NIT that is not there but whose last digit is the
        DIAN check digit of the rest (``8001162991``, from ``800116299-1``) is read as the rest.
        """

        candidates = [nit]
        if len(nit) > 5 and nit_check_digit(nit[:-1]) == nit[-1]:
            candidates.append(nit[:-1])
        found = await lookup.customers(candidates)
        return next((found[item] for item in candidates if item in found), None)

    @staticmethod
    async def _jdh_sku_of(
        data: SupportData, supplier_id: UUID, lookup: MasterLookup, *, strict: bool
    ) -> tuple[SupportData, Issue | None]:
        """The JDH SKU of a support written only with the supplier's SKU.

        Without it a support would cover every product of the supplier. With ``strict`` an
        unknown or ambiguous code is an error; otherwise it becomes an issue to review.
        """

        code = (data.supplier_sku or "").strip()
        products = (await lookup.products_by_supplier_sku(supplier_id, [code])).get(
            code.upper(), []
        )
        if len(products) == 1:
            return replace(data, product_sku=products[0].sku), None
        problem = (
            f"El SKU de proveedor {code} corresponde a varias referencias JDH "
            f"({', '.join(sorted(product.sku for product in products))}): escribe el SKU JDH"
            if products
            else f"El SKU de proveedor {code} no está en el maestro de productos: "
            "escribe el SKU JDH"
        )
        if strict:
            raise FieldError(problem, "supplier_sku")
        return data, Issue("sku_sin_cruce", code, "supplier_sku")

    @staticmethod
    def _fill_unit(data: SupportData, product: ProductRef) -> SupportData:
        """Complete the supplier's SKU, the pack factor and the unit of the cost from the
        product master.

        The supplier's SKU is the master's whenever it has one (BI, 2026-11-18: it is pulled
        from the master, not typed). The pack factor falls back to the warehouse's. When the
        sheet did not say whether its cost is per box or per unit, it is inferred against the
        warehouse's average unit cost; a person who set the unit keeps it (provenance
        ``manual``).
        """

        pack = data.pack_factor or product.pack_factor
        unit, source = data.value_unit, data.unit_basis_source
        if unit is None:
            guess = infer_value_unit(data.reference_cost, product.avg_unit_cost, pack)
            if guess is not None:
                unit, source = guess, "inferido_dwh"
        elif source == "desconocido":
            source = "manual"
        return replace(
            data,
            supplier_sku=product.supplier_sku or data.supplier_sku,
            pack_factor=pack,
            value_unit=unit,
            unit_basis_source=source,
        )

    async def _prepare(
        self,
        data: SupportData,
        *,
        supplier_code: str | None,
        strict: bool,
        previous: SupportData | None = None,
        masters: MasterLookup | None = None,
        creating: bool = False,
    ) -> SupportData:
        normalized = self._normalize(data)
        if creating:
            _require_on_create(normalized)
        prepared = await self._resolve(
            normalized,
            supplier_code=supplier_code,
            strict=strict,
            previous=previous,
            masters=masters,
        )
        self._check(prepared)
        await self._check_guarantee(prepared)
        if previous is None or (previous.kind, previous.calc_method) != (
            prepared.kind,
            prepared.calc_method,
        ):
            self._check_class(prepared)
        if prepared.kind != "excepcion_margen" and prepared.commercial_supplier_id is None:
            raise InvalidInputError("El apoyo requiere un proveedor comercial")
        return prepared

    async def _check_guarantee(self, data: SupportData) -> None:
        """A % Margen Garantizado without its own minimum works with the general one: its
        guaranteed optimal margin must be above it, or the supplier would pay nothing.

        Raises:
            FieldError: The guaranteed margin is not above the general minimum.
        """

        if data.calc_method != GUARANTEED_METHOD or data.supplier_min_margin_pct is not None:
            return
        general = await self.general_supplier_minimum()
        minimum = supplier_minimum(data.calc_method, None, general)
        guaranteed = data.target_margin_pct
        if minimum is not None and guaranteed is not None and guaranteed <= minimum:
            raise FieldError(
                f"El {_label('target_margin_pct').lower()} ({guaranteed * 100:.2f} %) debe ser "
                f"mayor que el «Mínimo apoyado por proveedor» del Ajuste de criterios "
                f"({minimum * 100:.2f} %), o escribe un «{_label('supplier_min_margin_pct')}» "
                "menor para este apoyo",
                "supplier_value",
            )

    @staticmethod
    def _check_class(data: SupportData) -> None:
        """Rules v2: only three classes, each with its types (a new or reclassified support)."""

        if data.kind not in vocabulary.ACTIVE_KINDS:
            labels = ", ".join(vocabulary.KIND_LABELS[kind] for kind in vocabulary.ACTIVE_KINDS)
            raise FieldError(
                f"La clase {vocabulary.KIND_LABELS.get(data.kind, data.kind)} ya no se crea "
                f"(clases: {labels})",
                "kind",
            )
        allowed = vocabulary.METHODS_BY_KIND[data.kind]
        if data.calc_method not in allowed:
            labels = ", ".join(vocabulary.CALC_METHOD_LABELS[method] for method in allowed)
            raise FieldError(
                f"{vocabulary.KIND_LABELS[data.kind]} admite estos tipos: {labels}",
                "calc_method",
            )

    # --------------------------------------------------------------- queries

    async def _views(self, rows: Sequence[SupportRow]) -> list[SupportView]:
        today = self.calendar.today()
        general = await self.general_supplier_minimum() if rows else None
        views = [self._view(row, today, general) for row in rows]
        return await self._with_names(views)

    async def _with_names(self, views: list[SupportView]) -> list[SupportView]:
        """The audit names of who created and last changed each support. A directory that
        does not answer leaves only the emails: the master still loads."""

        if self.people is None or not views:
            return views
        emails = sorted(
            {
                email
                for view in views
                for email in (view.support.created_by, view.support.updated_by)
            }
        )
        try:
            names = await self.people.names_by_email(emails)
        except Exception as exc:  # noqa: BLE001 - names are a convenience, never a failure
            logger.warning("supplier supports: user names not read: %s", exc)
            return views
        return [
            replace(
                view,
                created_by_name=names.get(view.support.created_by.strip().lower()),
                updated_by_name=names.get(view.support.updated_by.strip().lower()),
            )
            for view in views
        ]

    @staticmethod
    def _view(row: SupportRow, today: date, general: Decimal | None = None) -> SupportView:
        data = row.support.data
        validity = validity_on(data.valid_from, data.valid_to, today)
        voided = data.status == "anulado"
        return SupportView(
            support=row.support,
            supplier_code=row.supplier_code,
            supplier_name=row.supplier_name,
            product_description=row.product_description,
            product_brand=row.product_brand,
            validity=validity,
            # The single state people see; a voided support is no longer in force.
            state="anulado" if voided else ("inactivo" if not data.is_enabled else validity),
            needs_review=data.status == "pendiente_revision",
            has_conflicts=bool(row.conflicts),
            derived=derive(
                data,
                row.dwh_cost.unit_cost if row.dwh_cost else None,
                row.product_margin,
                row.product_pack_factor,
                general,
            ),
            conflicts=row.conflicts,
            doubles=row.doubles,
            attachment_count=row.attachment_count,
            dwh_cost=row.dwh_cost,
            business_group=data.customer_group or row.customer_business_group,
            margin_list=row.margin_field,
            expiring=not voided
            and data.is_enabled
            and is_expiring(data.valid_from, data.valid_to, today),
        )

    async def get(self, support_id: UUID, principal: Principal | None = None) -> SupportView:
        """One support with names, validity, conflicts and derived values.

        With ``principal``, only if it is in the caller's customers (404 otherwise).
        """

        row = await self.repository.get_row(support_id)
        if row is None:
            raise NotFoundError("Apoyo no encontrado")
        await self._check_visible(principal, row.support)
        return (await self._views([row]))[0]

    async def search(
        self,
        principal: Principal | None = None,
        *,
        match: str = "all",
        conditions: Sequence[Mapping[str, Any]] | None = None,
        customer_nits: Sequence[str] | None = None,
        supplier_codes: Sequence[str] | None = None,
        product_skus: Sequence[str] | None = None,
        q: str | None = None,
        active_on: date | None = None,
        validity: str | None = None,
        state: str | None = None,
        needs_review: bool | None = None,
        has_issues: bool | None = None,
        has_conflicts: bool | None = None,
        has_doubles: bool | None = None,
        seller_codes: Sequence[str] | None = None,
        has_attachments: bool | None = None,
        effective_only: bool = False,
        include_voided: bool = False,
        sort: Sequence[str] | None = None,
        page: int = 1,
        size: int = 50,
        business_groups: Sequence[str] | None = None,
        customer_branches: Sequence[tuple[str, str]] | None = None,
        customer_scopes: Sequence[str] | None = None,
        product_scopes: Sequence[str] | None = None,
        is_global: bool | None = None,
    ) -> SupportPage:
        """Filter supports with the dynamic filter language.

        Args:
            principal (Principal | None): The caller: only the supports of their customers
                come (:meth:`_scope`). ``None`` (internal use) sees every support.
            match (str): ``all`` (AND) or ``any`` (OR) for the top-level conditions.
            conditions (Sequence[Mapping[str, Any]] | None): Conditions or nested groups;
                see :mod:`app.modules.supplier_supports.domain.filters`.
            customer_nits (Sequence[str] | None): Base search by client NIT(s), the general
                one: their supports, for the whole NIT or one of its branches, and those of
                their business groups, each once (2026-11-25).
            business_groups (Sequence[str] | None): Base search by business group: the
                supports loaded for the whole group (2026-11-23).
            customer_branches (Sequence[tuple[str, str]] | None): Base search by NIT-sucursal:
                the supports of those ``(nit, branch_id)`` pairs (2026-11-24).
            customer_scopes (Sequence[str] | None): To whom (2026-12-18): any of
                :data:`scope.CUSTOMER_SCOPES` (``regional``, ``canal``, ``unidad_negocio`` and
                ``global`` are the supports without a customer).
            product_scopes (Sequence[str] | None): To what: any of
                :data:`scope.PRODUCT_SCOPES`.
            is_global (bool | None): Only global supports (no customer or no reference), or
                only the others.
            supplier_codes (Sequence[str] | None): Base search by commercial supplier code(s).
            product_skus (Sequence[str] | None): Base search by JDH reference(s). The three base
                filters are independent and optional (any one, two or all); the ones sent are
                ANDed with each other and with ``conditions``.
            q (str | None): Free text over program, client, SKU, brand, supplier and notes.
            active_on (date | None): Day used for ``validity`` (default today).
            validity (str | None): ``vigente``, ``vencido``, ``programado`` or ``por_vencer``
                (in force and ending within a month) on ``active_on``.
            state (str | None): The state people see: a validity, ``por_vencer``,
                ``inactivo`` or ``anulado``. ``anulado`` lists voided supports; any other value
                excludes them.
            needs_review (bool | None): Only supports flagged ``pendiente_revision`` (or not).
            has_issues (bool | None): Only supports with (or without) data issues.
            has_conflicts (bool | None): Only supports that overlap another one.
            has_doubles (bool | None): Only supports in force or programmed whose customer has
                another one of the same reference at another level (group, NIT, branch).
            seller_codes (Sequence[str] | None): Only the supports of the customers of these
                salespeople (their NIT, branch or business group).
            has_attachments (bool | None): Only supports with (or without) a supporting document.
            effective_only (bool): Keep the effective support per supplier x client x SKU.
            include_voided (bool): Include voided supports.
            sort (Sequence[str] | None): Ordering keys, ``-`` prefix for descending.
            page (int): 1-based page.
            size (int): Page size, up to :data:`MAX_PAGE_SIZE`.

        Returns:
            SupportPage: Matching supports.

        Raises:
            InvalidInputError: If a field, operator, value or bound is invalid.
        """

        spec = self._spec(
            match=match,
            conditions=conditions,
            customer_nits=customer_nits,
            supplier_codes=supplier_codes,
            product_skus=product_skus,
            q=q,
            active_on=active_on,
            validity=validity,
            state=state,
            needs_review=needs_review,
            has_issues=has_issues,
            has_conflicts=has_conflicts,
            has_doubles=has_doubles,
            seller_codes=seller_codes,
            has_attachments=has_attachments,
            effective_only=effective_only,
            include_voided=include_voided,
            sort=sort,
            page=page,
            size=size,
            business_groups=business_groups,
            customer_branches=customer_branches,
            customer_scopes=customer_scopes,
            product_scopes=product_scopes,
            is_global=is_global,
        )
        if principal is not None:
            spec = replace(spec, salesperson_codes=(await self._scope(principal))[1])
        rows, total = await self.repository.search(spec)
        return SupportPage(items=await self._views(rows), total=total, page=page, size=size)

    async def summary(self, principal: Principal | None, **criteria: Any) -> dict[str, int]:
        """How many supports of a search are in each state (the KPIs of the master): the
        same criteria and customer scope as :meth:`search`, whatever ``state`` and
        ``validity`` say, so each count is what its filter would list.

        Returns:
            dict[str, int]: ``vigente``, ``por_vencer`` (part of ``vigente``: in force and
            ending within a month), ``programado``, ``vencido``, ``inactivo`` and ``total``
            (voided ones never count).

        Raises:
            InvalidInputError: If a field, operator, value or bound is invalid.
        """

        for name in ("page", "size", "sort"):
            criteria.pop(name, None)
        spec = self._spec(**criteria)
        if principal is not None:
            spec = replace(spec, salesperson_codes=(await self._scope(principal))[1])
        return await self.repository.state_counts(spec)

    async def search_ids(self, limit: int | None, **criteria: Any) -> list[UUID]:
        """Ids of the supports a search matches (same ``criteria`` as :meth:`search`).

        Args:
            limit (int | None): Most ids to return; ``None`` returns all (a deletion).
            **criteria (Any): The keyword arguments of :meth:`search`; paging is ignored.

        Returns:
            list[UUID]: Matching ids, up to ``limit``.

        Raises:
            InvalidInputError: If a field, operator, value or bound is invalid.
        """

        criteria.pop("page", None)
        criteria.pop("size", None)
        return await self.repository.search_ids(self._spec(**criteria), limit)

    async def with_group_copies(self, ids: Sequence[UUID]) -> list[UUID]:
        """``ids`` plus every other copy of the business group's supports among them: the
        table shows a group's support once, so acting on it acts on the whole group."""

        return await self.repository.with_group_copies(list(ids))

    def _spec(
        self,
        *,
        match: str = "all",
        conditions: Sequence[Mapping[str, Any]] | None = None,
        customer_nits: Sequence[str] | None = None,
        supplier_codes: Sequence[str] | None = None,
        product_skus: Sequence[str] | None = None,
        q: str | None = None,
        active_on: date | None = None,
        validity: str | None = None,
        state: str | None = None,
        needs_review: bool | None = None,
        has_issues: bool | None = None,
        has_conflicts: bool | None = None,
        has_doubles: bool | None = None,
        seller_codes: Sequence[str] | None = None,
        has_attachments: bool | None = None,
        effective_only: bool = False,
        include_voided: bool = False,
        sort: Sequence[str] | None = None,
        page: int = 1,
        size: int = 50,
        business_groups: Sequence[str] | None = None,
        customer_branches: Sequence[tuple[str, str]] | None = None,
        customer_scopes: Sequence[str] | None = None,
        product_scopes: Sequence[str] | None = None,
        is_global: bool | None = None,
    ) -> filters.SearchSpec:
        if page < 1:
            raise InvalidInputError("La página debe ser mayor o igual a 1")
        if not 1 <= size <= MAX_PAGE_SIZE:
            raise InvalidInputError(f"El tamaño debe estar entre 1 y {MAX_PAGE_SIZE}")
        if validity is not None and validity not in vocabulary.VALIDITY_FILTERS:
            raise InvalidInputError(
                f"validity debe ser uno de: {', '.join(vocabulary.VALIDITY_FILTERS)}"
            )
        if state is not None and state not in vocabulary.STATE_FILTERS:
            raise InvalidInputError(f"state debe ser uno de: {', '.join(vocabulary.STATE_FILTERS)}")
        nits = _base_nits(customer_nits)
        branches = _base_branches(customer_branches)
        groups = tuple(
            dict.fromkeys(name for value in business_groups or () if (name := _clean(value)))
        )
        if len(groups) > filters.MAX_LIST_VALUES:
            raise InvalidInputError(f"Máximo {filters.MAX_LIST_VALUES} valores por filtro base")
        whom = _scope_kinds(customer_scopes, scope.CUSTOMER_SCOPES, "customer_scopes")
        what = _scope_kinds(product_scopes, scope.PRODUCT_SCOPES, "product_scopes")
        return filters.SearchSpec(
            customer_scopes=whom,
            product_scopes=what,
            is_global=is_global,
            group=_with_base_filters(
                filters.parse_group({"match": match, "conditions": list(conditions or [])}),
                supplier_codes,
                product_skus,
            ),
            customer_nits=nits,
            customer_branches=branches,
            business_groups=groups,
            q=_clean(q),
            active_on=active_on or self.calendar.today(),
            validity=validity,
            state=state,
            needs_review=needs_review,
            has_issues=has_issues,
            has_conflicts=has_conflicts,
            has_doubles=has_doubles,
            seller_codes=(
                None
                if seller_codes is None
                else tuple(dict.fromkeys(code for value in seller_codes if (code := _clean(value))))
            ),
            effective_only=effective_only,
            include_voided=include_voided,
            sort=filters.parse_sort(sort),
            page=page,
            size=size,
            has_attachments=has_attachments,
        )

    async def can_manage(self, principal: Principal) -> bool:
        """Whether the caller may create, edit, switch and void supports (for UI gating)."""

        return await self.managers.is_manager(principal)

    def search_fields(self) -> list[dict[str, Any]]:
        """Catalog of filterable fields, their operators and allowed values."""

        return filters.catalog()

    async def scope_choices(self) -> dict[str, list[str]]:
        """C.O. (``regionals``), business units and channels a support may take: the active
        customers' plus the ones a stored support already uses. Empty without the masters."""

        options = await self.scope_options.scope_options() if self.scope_options else {}
        if not options:
            return {}
        used = await self.repository.scope_values()
        return {
            name: sorted({*used.get(name, ()), *options.get(name, ())}) for name in _ARRAY_FIELDS
        }

    async def catalogs(self) -> dict[str, Any]:
        """Closed vocabularies plus the scope values of the masters.

        ``active_kinds`` are the classes that can be created (rules v2) and
        ``methods_by_kind`` the types each one admits; ``kinds`` keeps every stored class.

        ``regionals``, ``business_units`` and ``channels`` are the values of the active
        customers in the customer master (the ones a support is matched against: C.O. of
        billing, business unit and channel) plus any a stored support already uses, so an old
        value is still offered (2026-12-10; before, only the values already in use).
        ``warehouses`` are the warehouses of the master (``{code, name, co}``).
        ``supplier_minimum`` is the general «Mínimo apoyado por proveedor».
        """

        values = await self.repository.scope_values()
        options = await self.scope_options.scope_options() if self.scope_options else {}
        for name in _ARRAY_FIELDS:
            values[name] = sorted({*values.get(name, ()), *options.get(name, ())})
        values["warehouses"] = list(options.get("warehouses", ()))
        values["supplier_minimum"] = await self.general_supplier_minimum()
        return {
            "active_kinds": list(vocabulary.ACTIVE_KINDS),
            "kind_labels": dict(vocabulary.KIND_LABELS),
            "calc_method_labels": dict(vocabulary.CALC_METHOD_LABELS),
            "methods_by_kind": {kind: list(m) for kind, m in vocabulary.METHODS_BY_KIND.items()},
            "kinds": list(vocabulary.KINDS),
            "fundings": list(vocabulary.FUNDINGS),
            "settlement_methods": list(vocabulary.SETTLEMENTS),
            "calc_methods": list(vocabulary.CALC_METHODS),
            "value_units": list(vocabulary.VALUE_UNITS),
            "statuses": list(vocabulary.STATUSES),
            "validities": list(vocabulary.VALIDITIES),
            "states": list(vocabulary.STATES),
            "issue_codes": list(vocabulary.ISSUE_CODES),
            **values,
        }

    async def conflicts(self, support_id: UUID) -> list[Conflict]:
        """Supports in force at the same time over the same scope."""

        if await self.repository.get(support_id) is None:
            raise NotFoundError("Apoyo no encontrado")
        return await self.repository.conflicts(support_id)

    # ---------------------------------------------------------------- writes

    async def create(
        self,
        principal: Principal,
        data: SupportData,
        *,
        supplier_code: str | None = None,
        on_overlap: str | None = None,
        overlap_reason: str | None = None,
        confirm_global: bool = False,
    ) -> SupportView:
        """Create a support bound to real masters.

        Args:
            principal (Principal): The caller; must be a manager.
            data (SupportData): Support inputs.
            supplier_code (str | None): Commercial supplier code, instead of its id.
            on_overlap (str | None): ``vencer_anterior`` or ``anular_anterior`` when it
                crosses supports of the same class and scope; without it a crossing is a 409.
            overlap_reason (str | None): The observation left on the supports it replaces.
            confirm_global (bool): The person confirmed a global support (no customer or no
                reference); without it such a support is a 409 (:func:`require_global_
                confirmation`).

        Returns:
            SupportView: The created support.

        Raises:
            ForbiddenError: If the caller is not a manager.
            InvalidInputError: If a rule fails or a master reference does not exist.
            ConflictError: If ``source_key`` is already used, or a global support is not
                confirmed.
        """

        await self._require_manager(principal)
        prepared = await self._prepare(
            data, supplier_code=supplier_code, strict=True, creating=True
        )
        require_global_confirmation([prepared], confirm_global)
        plan = await self._overlaps([prepared], on_overlap, overlap_reason)
        saved = await self.repository.create(
            uuid4(), prepared, principal.email, datetime.now(UTC), supersede=plan
        )
        return await self.get(saved.id)

    async def _overlaps(
        self,
        items: Sequence[SupportData],
        on_overlap: str | None,
        reason: str | None,
        exclude: Sequence[UUID] = (),
    ) -> list[Supersede]:
        """Rules v2: no two supports of the same class and scope in force on the same day.

        Without ``on_overlap`` a crossing is a 409 that lists the supports crossed (in
        ``overlaps``), so the person decides; with it, the plan that expires or voids them.

        Raises:
            ConflictError: If a support crosses another and no decision was given.
            InvalidInputError: If two supports of the same request cross each other.
        """

        if on_overlap is not None and on_overlap not in overlap.OVERLAP_ACTIONS:
            raise InvalidInputError(
                f"on_overlap inválido (válidos: {', '.join(overlap.OVERLAP_ACTIONS)})"
            )
        plan: dict[UUID, Supersede] = {}
        crossed: dict[UUID, Support] = {}
        for index, data in enumerate(items):
            if not overlap.is_live(data):
                continue
            if any(overlap.overlaps(data, other) for other in items[:index]):
                raise InvalidInputError(
                    f"El apoyo {index + 1} se cruza con otro del mismo envío (misma clase, "
                    "cliente, referencia y vigencia)"
                )
            found = await self.repository.overlapping(data, exclude)
            if not found:
                continue
            if on_overlap is None:
                crossed.update((support.id, support) for support in found)
                continue
            for item in overlap.supersede(data, found, on_overlap, _clean(reason)):
                plan.setdefault(item.support_id, item)
        if crossed:
            listed = list(crossed.values())
            raise ConflictError(
                f"Se cruza con {len(listed)} apoyo(s) vigente(s) de la misma clase, cliente y "
                "referencia. Indica si se vence o se anula el anterior (on_overlap).",
                extra={"overlaps": [overlap.describe(support) for support in listed]},
            )
        return list(plan.values())

    async def create_many(
        self,
        principal: Principal,
        items: Sequence[tuple[SupportData, str | None]],
        *,
        on_overlap: str | None = None,
        overlap_reason: str | None = None,
        confirm_global: bool = False,
    ) -> list[SupportView]:
        """Create several supports; all are validated before any is written.

        Args:
            principal (Principal): The caller; must be a manager.
            items (Sequence[tuple[SupportData, str | None]]): Inputs with supplier code.
            on_overlap (str | None): What happens to the supports they cross.
            overlap_reason (str | None): The observation left on those supports.
            confirm_global (bool): The person confirmed the global supports among them.

        Returns:
            list[SupportView]: The created supports, in order.
        """

        await self._require_manager(principal)
        if not 1 <= len(items) <= MAX_BATCH:
            raise InvalidInputError(f"Envía entre 1 y {MAX_BATCH} apoyos por lote")
        prepared = [
            await self._prepare(data, supplier_code=code, strict=True, creating=True)
            for data, code in items
        ]
        require_global_confirmation(prepared, confirm_global)
        plan = await self._overlaps(prepared, on_overlap, overlap_reason)
        return await self._save_all(principal, prepared, plan)

    async def _save_all(
        self,
        principal: Principal,
        prepared: Sequence[SupportData],
        supersede: Sequence[Supersede] = (),
    ) -> list[SupportView]:
        created = await self.repository.create_many(
            [(uuid4(), data) for data in prepared],
            principal.email,
            datetime.now(UTC),
            supersede=supersede,
        )
        return [await self.get(support.id) for support in created]

    async def check_many(
        self, principal: Principal, items: Sequence[tuple[SupportData, str | None]]
    ) -> list[Checked]:
        """Run the strict checks of a manual create on every item, collecting each failure.

        Unlike :meth:`create_many`, which stops at the first bad item, this reports them
        all, so a file can be corrected in one pass. Nothing is written.

        Args:
            principal (Principal): The caller; must be a manager.
            items (Sequence[tuple[SupportData, str | None]]): Inputs with supplier code.

        Returns:
            list[Checked]: One per item, in order: the normalized data or the error.
        """

        await self._require_manager(principal)
        masters = PrefetchedMasters(self.masters)
        await masters.load(
            {code.strip() for _, code in items if code and code.strip()},
            {sku for data, _ in items if (sku := _clean(data.product_sku))},
            {nit for data, _ in items if (nit := clean_nit(data.customer_nit))},
        )
        checked: list[Checked] = []
        for data, code in items:
            try:
                checked.append(
                    Checked(
                        data=await self._prepare(
                            data, supplier_code=code, strict=True, masters=masters
                        )
                    )
                )
            except InvalidInputError as exc:
                checked.append(Checked(error=exc.detail, field=getattr(exc, "field", None)))
        return checked

    async def create_for_group(
        self,
        principal: Principal,
        data: SupportData,
        *,
        supplier_code: str | None = None,
        on_overlap: str | None = None,
        overlap_reason: str | None = None,
        confirm_global: bool = False,
    ) -> list[SupportView]:
        """One support per active customer of ``data.customer_group``, all or none, marked
        ``group_wide``: each copy covers the whole group, also a customer that joins later.

        Raises:
            InvalidInputError: Without a group, with a NIT too, or a group with no customers.
        """

        await self._require_manager(principal)
        group = _clean(data.customer_group)
        if not group:
            raise FieldError("Escribe el grupo empresarial", "customer_group")
        if data.customer_nit:
            raise FieldError("Con grupo empresarial deja el NIT vacío", "customer_nit")
        members = (await self.group_members([group])).get(group, [])
        if not members:
            raise FieldError(
                f"El grupo empresarial {group} no tiene clientes activos", "customer_group"
            )
        if len(members) > MAX_BATCH:
            raise InvalidInputError(f"El grupo tiene {len(members)} clientes; máximo {MAX_BATCH}")
        items = [
            (
                replace(
                    data,
                    customer_group=group,
                    customer_nit=nit,
                    customer_name=name,
                    # A group's support covers every branch of its customers.
                    customer_branch_id=None,
                    group_wide=True,
                ),
                supplier_code,
            )
            for nit, name in members
        ]
        # One 409 for the group's support, not one per customer of the group.
        require_global_confirmation([replace(data, customer_group=group)], confirm_global)
        return await self.create_many(
            principal,
            items,
            on_overlap=on_overlap,
            overlap_reason=overlap_reason,
            confirm_global=True,
        )

    async def business_groups(self, query: str) -> list[tuple[str, int]]:
        """Business groups whose name contains ``query``, with their active customers."""

        text = _clean(query)
        if not text or len(text) < 2:
            return []
        return await self.masters.business_groups(text, 20)

    async def preview(
        self,
        principal: Principal,
        data: SupportData,
        *,
        supplier_code: str | None,
        cost: Callable[[str, str | None], Awaitable[SupportCost]] | None = None,
    ) -> SupportView:
        """The figures of a support before saving it (the creation form).

        The same checks as a creation, the DWH cost with the quoter's rule (``cost``; without
        it, or with the DWH down, the reference cost), the optimal margin of the customer's
        list and the product master's pack factor. Nothing is written.
        """

        await self._require_manager(principal)
        prepared = await self._prepare(data, supplier_code=supplier_code, strict=True)
        margins, pack, field, group = await self.repository.pricing_context(
            prepared.product_sku, prepared.customer_nit
        )
        dwh = None
        if cost is not None and prepared.product_sku:
            try:
                dwh = await cost(prepared.product_sku, prepared.customer_nit)
            except DependencyUnavailableError:
                dwh = None
        now = datetime.now(UTC)
        row = SupportRow(
            support=Support(
                id=uuid4(),
                data=prepared,
                void_reason=None,
                voided_at=None,
                created_by=principal.email,
                updated_by=principal.email,
                version=0,
                created_at=now,
                updated_at=now,
            ),
            dwh_cost=dwh,
            product_margins=margins,
            product_pack_factor=pack,
            customer_margin_field=field,
            customer_business_group=group,
        )
        view = self._view(row, self.calendar.today(), await self.general_supplier_minimum())
        return (await self._with_names([view]))[0]

    async def group_members(self, groups: Sequence[str]) -> dict[str, list[tuple]]:
        """Active customers ``(nit, name)`` of each business group (by its name)."""

        return await self.masters.business_group_members(groups)

    def validate(self, data: SupportData) -> None:
        """The rules that need no lookup, on an already resolved support (a merged version).

        Raises:
            FieldError: If a rule fails; ``field`` names the field.
        """

        self._check(data)

    async def create_checked(
        self, principal: Principal, items: Sequence[SupportData]
    ) -> list[SupportView]:
        """Save, in one transaction, supports already accepted by :meth:`check_many`."""

        await self._require_manager(principal)
        return await self._save_all(principal, items)

    async def live_for_suppliers(
        self, principal: Principal, supplier_ids: Sequence[UUID]
    ) -> list[Support]:
        """Supports of these suppliers that are not voided (a bulk load matches against them)."""

        await self._require_manager(principal)
        return await self.repository.live_for_suppliers(supplier_ids)

    async def apply_load(self, principal: Principal, plan: LoadPlan) -> LoadResult:
        """Write a bulk load planned by the bulk service, all or nothing."""

        await self._require_manager(principal)
        return await self.repository.apply_load(plan, principal.email, datetime.now(UTC))

    async def update(
        self,
        principal: Principal,
        support_id: UUID,
        *,
        expected_version: int,
        changes: Mapping[str, Any],
        supplier_code: str | None = None,
        on_overlap: str | None = None,
        overlap_reason: str | None = None,
        confirm_global: bool = False,
    ) -> SupportView:
        """Apply the fields the client sent; the rest stays as it is.

        A change of scope, dates or switch that makes it cross another support of the same
        class is refused like a creation, unless ``on_overlap`` says what to do with it. An
        edit that leaves a support global when it was not (its NIT or SKU cleared) needs
        ``confirm_global``, like a creation; an already global one is edited freely.

        Args:
            principal (Principal): The caller; must be a manager.
            support_id (UUID): Support to change.
            expected_version (int): Version the client edited; a newer one is a conflict.
            changes (Mapping[str, Any]): Field values, limited to :data:`EDITABLE_FIELDS`.
            supplier_code (str | None): Move the support to another commercial supplier.

        Returns:
            SupportView: The updated support.

        Raises:
            ForbiddenError: If the caller is not a manager.
            NotFoundError: If the support does not exist.
            ConflictError: If the support is voided or changed since ``expected_version``.
            InvalidInputError: If a field is not editable or a value breaks a rule.
        """

        await self._require_manager(principal)
        unknown = sorted(set(changes) - EDITABLE_FIELDS)
        if unknown:
            raise InvalidInputError(f"Campos no editables: {', '.join(unknown)}")
        current = await self.repository.get(support_id)
        if current is None:
            raise NotFoundError("Apoyo no encontrado")
        if current.data.status == "anulado":
            raise ConflictError("El apoyo está anulado y no se puede editar")
        if current.version != expected_version:
            raise ConflictError("El apoyo cambió desde que lo abriste; recárgalo")
        values = dict(changes)
        if "status" in values and values["status"] == "anulado":
            raise InvalidInputError("Para anular un apoyo usa su endpoint de anulación")
        if values.get("status") == "activo":
            values["issues"] = ()
        if "value_unit" in values:
            values["unit_basis_source"] = "manual" if values["value_unit"] else "desconocido"
        if "min_margin_pct" in values and "supported_margin_pct" not in values:
            # An exception edited by its other margin field: both stay equal (see _normalize).
            exception = values.get("calc_method", current.data.calc_method) == "margen_minimo"
            if exception:
                values["supported_margin_pct"] = values["min_margin_pct"]
        if "target_margin_pct" in values and "supplier_value" not in values:
            # A % Margen Garantizado edited by its old field: the value follows (_normalize).
            if values.get("calc_method", current.data.calc_method) == GUARANTEED_METHOD:
                values["supplier_value"] = values["target_margin_pct"]
        merged = replace(current.data, **values)
        prepared = await self._prepare(
            merged, supplier_code=supplier_code, strict=True, previous=current.data
        )
        if not scope.is_global(current.data):
            require_global_confirmation([prepared], confirm_global)
        plan: list[Supersede] = []
        if any(getattr(prepared, name) != getattr(current.data, name) for name in _OVERLAP_FIELDS):
            plan = await self._overlaps([prepared], on_overlap, overlap_reason, (support_id,))
        saved = await self.repository.update(
            support_id,
            prepared,
            expected_version,
            principal.email,
            datetime.now(UTC),
            supersede=plan,
        )
        return await self.get(saved.id)

    async def retire_many(
        self,
        principal: Principal,
        action: str,
        reason: str,
        *,
        items: Sequence[tuple[UUID, int | None]] = (),
        criteria: Mapping[str, Any] | None = None,
        last_day: date | None = None,
    ) -> list[Support]:
        """Void or expire several supports at once, with the observation; all or none.

        Args:
            principal (Principal): The caller; must be a manager.
            action (str): ``anular`` or ``vencer``.
            reason (str): Why (``void_reason``; an expiry adds it to the notes).
            items (Sequence[tuple[UUID, int | None]]): The supports chosen, with the version
                the person saw (``None``: the current one).
            criteria (Mapping[str, Any] | None): Or every support a search matches (the
                keyword arguments of :meth:`search`), voided ones excluded.
            last_day (date | None): Last day in force of an expiry (default yesterday). A
                programmed support that starts later is voided instead.

        Returns:
            list[Support]: The supports changed.

        Raises:
            InvalidInputError: If the action, the observation or the selection is invalid.
            ConflictError: If one is already voided or changed since it was seen.
        """

        await self._require_manager(principal)
        if action not in ("anular", "vencer"):
            raise InvalidInputError("La acción debe ser anular o vencer")
        text = _clean(reason)
        if not text:
            raise InvalidInputError("Indica la observación: por qué se anulan o se vencen")
        chosen = dict(items)
        if criteria is not None:
            found = await self.search_ids(MAX_RETIRE + 1, **{**criteria, "include_voided": False})
            chosen.update((support_id, None) for support_id in found if support_id not in chosen)
        # A business group's support is one row for all its copies: they all change.
        for support_id in await self.with_group_copies(list(chosen)):
            chosen.setdefault(support_id, None)
        if not 1 <= len(chosen) <= MAX_RETIRE:
            raise InvalidInputError(f"Selecciona entre 1 y {MAX_RETIRE} apoyos")
        day = None
        if action == "vencer":
            day = last_day or self.calendar.today() - timedelta(days=1)
        plan = [Supersede(support_id, version, day, text) for support_id, version in chosen.items()]
        return await self.repository.supersede(plan, principal.email, datetime.now(UTC))

    async def void(
        self, principal: Principal, support_id: UUID, *, expected_version: int, reason: str
    ) -> SupportView:
        """Void a support; supports are never deleted so history stays auditable."""

        await self._require_manager(principal)
        text = _clean(reason)
        if not text:
            raise InvalidInputError("Indica el motivo de la anulación")
        current = await self.repository.get(support_id)
        if current is None:
            raise NotFoundError("Apoyo no encontrado")
        if current.data.status == "anulado":
            raise ConflictError("El apoyo ya está anulado")
        saved = await self.repository.void(
            support_id, text, expected_version, principal.email, datetime.now(UTC)
        )
        return await self.get(saved.id)

    # ---------------------------------------------------------------- import

    async def import_support(
        self,
        data: SupportData,
        *,
        supplier_code: str | None,
        dry_run: bool = False,
        refresh: bool = False,
    ) -> ImportOutcome:
        """Create one support from the workbook; never fails on unknown references.

        Idempotent by ``source_key``: a support already loaded is skipped, unless
        ``refresh`` is set, which re-reads it from the workbook (new fields, fixed rules).
        A refresh only rewrites supports nobody has touched (``updated_by`` is still the
        importer), so manual edits, switches and voids are never overwritten.
        Unknown suppliers, SKUs or NITs become issues and the support is left
        ``pendiente_revision`` so nothing in the workbook is lost. With ``dry_run``
        nothing is written and the outcome reports what would happen.
        """

        if not data.source_key:
            raise InvalidInputError("La importación requiere source_key")
        existing = await self.repository.get_by_source_key(data.source_key)
        if existing is not None and not refresh:
            return ImportOutcome(created=False, support_id=existing.id)
        if existing is not None and existing.updated_by != IMPORT_ACTOR:
            return ImportOutcome(created=False, support_id=existing.id, skipped_manual=True)
        prepared = await self._resolve(
            self._normalize(data), supplier_code=supplier_code, strict=False
        )
        issues = list(prepared.issues)
        if prepared.commercial_supplier_id is None and prepared.kind != "excepcion_margen":
            # No supplier to attach to: kept as an exception so it is still queryable.
            if not any(issue.code == "proveedor_sin_cruce" for issue in issues):
                issues.append(Issue("proveedor_sin_cruce", supplier_code, "supplier"))
            prepared = replace(prepared, kind="excepcion_margen")
        prepared = replace(
            prepared,
            issues=tuple(issues),
            status="pendiente_revision" if issues else prepared.status,
        )
        if existing is not None:
            if dry_run:
                return ImportOutcome(
                    created=False, support_id=existing.id, issues=issues, updated=True
                )
            saved = await self.repository.update(
                existing.id,
                prepared,
                existing.version,
                IMPORT_ACTOR,
                datetime.now(UTC),
                Trace("importacion"),
            )
            return ImportOutcome(created=False, support_id=saved.id, issues=issues, updated=True)
        if dry_run:
            return ImportOutcome(created=True, support_id=None, issues=issues)
        saved = await self.repository.create(
            uuid4(), prepared, IMPORT_ACTOR, datetime.now(UTC), Trace("importacion")
        )
        return ImportOutcome(created=True, support_id=saved.id, issues=issues)


__all__ = ["EDITABLE_FIELDS", "FieldError", "SupplierSupportService"]
