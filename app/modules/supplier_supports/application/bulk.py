"""Bulk load of supports from an Excel or CSV file.

Any supplier's layout can be read: headers are matched to fields by the general template's
names and aliases, plus the mapping saved in the supplier's profile and an optional one sent
with the request. Defaults come from the profile. Every row goes through the same checks as a
support created by hand, and the load is all or nothing unless ``skip_invalid`` (2026-12-09):
then the rows without errors load, the others are left out with their reasons and can be
downloaded to fix and upload again.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from app.core.errors import DependencyUnavailableError, ForbiddenError, InvalidInputError
from app.modules.identity.domain.principal import Principal
from app.modules.jobs.application.schedule import next_run_at
from app.modules.supplier_supports.application import cells
from app.modules.supplier_supports.application import normalize as n
from app.modules.supplier_supports.application.costs import CostTarget, SupportCostService
from app.modules.supplier_supports.application.profiles import (
    SupportProfileService,
    normalize_column_map,
    normalize_defaults,
)
from app.modules.supplier_supports.application.service import (
    SupplierSupportService,
    global_item,
    missing_on_create,
)
from app.modules.supplier_supports.domain import fields, overlap, scope, vocabulary
from app.modules.supplier_supports.domain.bulk import (
    CREATE,
    UNCHANGED,
    UPDATE,
    BulkReport,
    GlobalRow,
    MissingSupport,
    PreviewRow,
    RowIssue,
    merge,
    same_support,
    support_key,
)
from app.modules.supplier_supports.domain.entities import (
    LoadPlan,
    Support,
    SupportCost,
    SupportData,
)
from app.modules.supplier_supports.domain.overlap import OVERLAP_ACTIONS, Supersede, overlaps
from app.modules.supplier_supports.domain.ports import SupportFileReader
from app.modules.supplier_supports.domain.profiles import Profile

HEADER_SCAN_ROWS = 15
MIN_HEADER_FIELDS = 2
MAX_REPORTED_ERRORS = 500
PREVIEW_ROWS = 50
# The download of a search (2026-12-18): read by pages of the search's largest size, up to the
# rows a bulk load takes.
EXPORT_PAGE_SIZE = 200
MAX_EXPORT_ROWS = 20_000
# Read first: later fields need to know the calc method (how ``supplier_value`` is typed).
_CHOICE_FIELDS = tuple(spec.name for spec in fields.FIELD_SPECS if spec.type == fields.CHOICE)
# "Tipo de apoyo" written as its label ("% sobre costo") instead of its code.
_CALC_LABELS = {
    **{n.fold(label): code for label, code in vocabulary.CALC_METHOD_ALIASES.items()},
    **{n.fold(label): code for code, label in vocabulary.CALC_METHOD_LABELS.items()},
}


_KIND_LABELS = {
    **vocabulary.KIND_ALIASES,
    **{n.fold(label): code for code, label in vocabulary.KIND_LABELS.items()},
}
# The «Validación» column of a download with data: Sí keeps (and updates) the support, No
# expires it, blank leaves the row alone. Not a field of the support.
VALIDATION = "validation"
_VALIDATION_HEADERS = ("Validación", "Validacion proveedor", "Validado proveedor")
# The «ID apoyo» column of a download to edit (2026-12-22): the stored support the row is, so
# its dates can change. Not a field of the support.
SUPPORT_ID = "support_id"
_SUPPORT_ID_HEADERS = ("ID apoyo", "Id del apoyo")
# What an ID never changes: whose support it is and for which reference.
_IDENTITY = frozenset(
    {
        "customer_nit",
        "customer_name",
        "customer_branch_id",
        "customer_group",
        "product_sku",
        "supplier_sku",
        "brand",
    }
)
# A row with an ID comes from a download, which shows all the support holds: emptying one of
# these cells clears it. In any other file a blank cell keeps what is stored.
_CLEARABLE = (
    "valid_from",
    "valid_to",
    "supported_margin_pct",
    "supplier_min_margin_pct",
    "regionals",
    "business_units",
    "channels",
    "warehouse",
)
_SCOPE_FIELDS = ("regionals", "business_units", "channels")
_YES = {"si", "s", "x", "ok", "yes"}
_NO = {"no", "n"}
# Fields whose change makes an updated row check crossings again.
_SCOPE = (
    "kind",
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


# (header row as it came, [(row cells as they came, «Errores» text)]) -> .xlsx bytes.
ErrorsWriter = Callable[[Sequence[Any], Sequence[tuple[Sequence[Any], str]]], bytes]


class _BadCell(ValueError):
    """A cell that cannot be read as what its column holds."""


@dataclass(frozen=True)
class _Row:
    """A support read from the file: its sheet row, supplier, the fields it gives and its
    «Validación» (``si``/``no``; ``None`` without the column). A business group's row
    becomes one per customer (``from_group``)."""

    number: int
    data: SupportData
    supplier: str | None
    given: frozenset[str]
    verdict: str | None = None
    from_group: bool = False
    # The stored support the row is («ID apoyo»).
    support_id: UUID | None = None


def _verdict(raw: Any) -> tuple[str | None, str | None]:
    """``(si | no | None, problem)`` of a «Validación» cell."""

    if _blank(raw):
        return None, None
    text = n.fold(raw)
    if text in _YES:
        return "si", None
    if text in _NO:
        return "no", None
    return None, f"Validación: escribe Sí o No (o déjala vacía), no {raw!r}"


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _header_lookup(*column_maps: Mapping[str, Sequence[str]]) -> dict[str, str]:
    """Folded header -> field. The template's names first; each saved mapping overrides."""

    lookup: dict[str, str] = {n.fold(text): VALIDATION for text in _VALIDATION_HEADERS}
    lookup.update({n.fold(text): SUPPORT_ID for text in _SUPPORT_ID_HEADERS})
    for spec in fields.FIELD_SPECS:
        for text in (spec.label, spec.name, *spec.aliases):
            lookup.setdefault(n.fold(text), spec.name)
    for column_map in column_maps:
        for name, headers in column_map.items():
            for header in headers:
                lookup[n.fold(header)] = name
    # «Margen garantizado (%)» and «% Margen garantizado» are «Margen garantizado».
    for key, name in list(lookup.items()):
        lookup.setdefault(_loose(key), name)
    return lookup


def _loose(folded: str) -> str:
    """A folded header without its percent signs."""

    return " ".join(folded.replace("%", " ").split())


def _header_field(cell: Any, lookup: Mapping[str, str]) -> str | None:
    key = n.fold(cell)
    return lookup.get(key) or lookup.get(_loose(key))


def _find_header(
    rows: Sequence[Sequence[Any]], lookup: Mapping[str, str]
) -> tuple[int, dict[str, list[int]]] | None:
    """The row (among the first ones) with the most recognized headers."""

    best: tuple[int, dict[str, list[int]]] | None = None
    for index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        positions: dict[str, list[int]] = {}
        for column, cell in enumerate(row):
            if not _blank(cell) and (name := _header_field(cell, lookup)):
                positions.setdefault(name, []).append(column)
        if len(positions) >= MIN_HEADER_FIELDS and (best is None or len(positions) > len(best[1])):
            best = (index, positions)
    return best


def _default_value(name: str, value: Any) -> Any:
    """A stored (JSON-safe) default as the typed value the support holds."""

    kind = fields.FIELDS[name].type
    if kind == fields.FRACTION:
        try:
            return Decimal(str(value))
        except InvalidOperation:  # pragma: no cover - validated when the profile is saved
            return None
    if kind == fields.LIST:
        return tuple(value)
    if kind == fields.FLAG:
        return cells.flag(value)
    return value


def _support_id(raw: Any) -> tuple[UUID | None, str | None]:
    """``(id, problem)`` of an «ID apoyo» cell."""

    if _blank(raw):
        return None, None
    try:
        return UUID(str(raw).strip()), None
    except ValueError:
        return None, (
            f"ID apoyo: {str(raw).strip()!r} no es un ID. No lo cambies; vacío crea un apoyo nuevo"
        )


def _scope_values(
    raw: Any, options: Sequence[str], parse: Callable[[object], tuple[str, ...]]
) -> tuple[str, ...]:
    """The scope values of a cell, as the customers master writes them.

    A value of the list is taken whole, even when it holds a comma («PANADERIAS, REPOSTERIAS Y
    HELADERIAS»); the rest is split and read as before. A singular or a shorter form of a value
    is kept (a support matches it: ``order_validation.rules.scope_of``).

    Raises:
        _BadCell: A value no customer has: the support would cover nobody (2026-12-22).
    """

    if not options:
        return parse(raw)
    known = {n.fold(option): option for option in options}
    text = " ".join(str(raw or "").upper().split())
    if (whole := known.get(n.fold(text))) is not None:
        return (whole,)
    found = []
    for option in options:
        if any(mark in option for mark in ",/;") and option.upper() in text:
            found.append(option)
            text = text.replace(option.upper(), ",")
    for value in parse(text):
        key = n.fold(value)
        if key in known:
            found.append(known[key])
        elif any(item.startswith(key) or key.startswith(item) for item in known):
            found.append(value)
        else:
            raise _BadCell(
                f"«{value}» no está en el maestro de clientes (válidos: {', '.join(options)})"
            )
    return tuple(dict.fromkeys(found))


def _convert(
    name: str,
    raw: Any,
    calc: str | None,
    values: dict[str, Any],
    options: Mapping[str, Sequence[str]],
) -> Any:
    """One cell as the value of its field.

    Raises:
        _BadCell: If the cell cannot be read; the message says why.
    """

    spec = fields.FIELDS[name]
    if spec.type == fields.CHOICE:
        chosen = cells.choice(raw, spec.choices)
        if chosen is None and name == "calc_method":
            chosen = _CALC_LABELS.get(n.fold(raw))
        if chosen is None and name == "kind":
            chosen = _KIND_LABELS.get(n.fold(raw))
        if chosen is None:
            shown = {
                "calc_method": vocabulary.CALC_METHOD_LABELS.values(),
                "kind": [vocabulary.KIND_LABELS[kind] for kind in vocabulary.ACTIVE_KINDS],
            }.get(name, spec.choices)
            raise _BadCell(f"valor no válido: {raw!r} (válidos: {', '.join(shown)})")
        return chosen
    if spec.type == fields.FLAG:
        try:
            return cells.flag(raw)
        except ValueError as exc:
            raise _BadCell(str(exc)) from exc
    if spec.type == fields.TEXT:
        text = n.clean_text(raw)
        if text and spec.max_length and len(text) > spec.max_length:
            raise _BadCell(f"supera {spec.max_length} caracteres")
        return text
    if spec.type == fields.SKU:
        if n.is_excel_error(raw):
            raise _BadCell(f"la celda tiene un error de Excel ({str(raw).strip()})")
        return n.clean_sku(raw)
    if spec.type == fields.NIT:
        if n.is_excel_error(raw):
            raise _BadCell(f"la celda tiene un error de Excel ({str(raw).strip()})")
        nit = n.parse_nit(raw)
        if nit is None and n.fold(raw) not in n.OPEN_ENDED:
            raise _BadCell(f"NIT no válido: {raw!r}")
        return nit
    if spec.type == fields.DATE:
        if name == "valid_to" and n.fold(raw).startswith("hasta"):
            values["end_condition"] = n.clean_text(raw)
            return None
        parsed, issues = n.parse_date(cells.date_cell(raw), name)
        if any(issue.code != "fecha_texto" for issue in issues):
            raise _BadCell(f"fecha no válida: {raw!r} (usa dd/mm/aaaa o aaaa-mm-dd)")
        return parsed
    if name in cells.MARGIN_FIELDS:
        try:
            return cells.margin(raw)
        except ValueError as exc:
            raise _BadCell(str(exc)) from exc
    if spec.type == fields.FRACTION or (
        name == "supplier_value" and calc in fields.PERCENT_METHODS
    ):
        try:
            return cells.percent(raw)
        except ValueError as exc:
            raise _BadCell(str(exc)) from exc
    if spec.type == fields.NUMBER:
        number, issues = n.parse_number(raw, name)
        if issues or number is None:
            raise _BadCell(f"no es un número: {raw!r}")
        return number
    if name == "regionals":
        return _scope_values(raw, options.get(name, ()), n.parse_regions)
    if name == "channels":
        return _scope_values(raw, options.get(name, ()), n.parse_channels)
    if (
        unit := {n.fold(item): item for item in options.get(name, ())}.get(n.fold(raw))
    ) is not None:
        return (unit,)
    units, channels = n.parse_units_and_channels(raw)
    if channels:
        # Suppliers write the channel here too; one of neither list covers nobody.
        channels = _scope_values(", ".join(channels), options.get("channels", ()), n.parse_channels)
        values["channels"] = tuple(dict.fromkeys((*values.get("channels", ()), *channels)))
    return units


class SupportBulkService:
    """Simulate and apply the load of many supports from one file."""

    def __init__(
        self,
        supports: SupplierSupportService,
        profiles: SupportProfileService,
        reader: SupportFileReader,
        max_upload_bytes: int = 10 * 1024 * 1024,
        max_rows: int = 2000,
        quiet_hours: QuietHours | None = None,
        clock: Callable[[], datetime] | None = None,
        costs: SupportCostService | None = None,
        errors_writer: ErrorsWriter | None = None,
    ) -> None:
        """Create the service.

        Args:
            supports (SupplierSupportService): Checks and saves the supports.
            profiles (SupportProfileService): Per-supplier defaults and column mapping.
            reader (SupportFileReader): Reads the uploaded file.
            max_upload_bytes (int): Largest file accepted.
            max_rows (int): Most rows a file may hold.
            quiet_hours (QuietHours | None): When a big load may reach the DWH.
            clock (Callable[[], datetime] | None): Current instant, for tests.
            costs (SupportCostService | None): The DWH cost of each support the load writes,
                saved with the load; ``None`` leaves the cost to the daily job (tests).
            errors_writer (ErrorsWriter | None): Builds the workbook of the rows with errors
                (their header and cells as they came, plus «Errores»).
        """

        self.supports = supports
        self.profiles = profiles
        self.reader = reader
        self.max_upload_bytes = max_upload_bytes
        self.max_rows = max_rows
        self.quiet_hours = quiet_hours
        self._clock = clock or (lambda: datetime.now(UTC))
        self.costs = costs
        self.errors_writer = errors_writer

    async def template_profile(self, supplier_code: str | None) -> Profile | None:
        """The profile whose layout the template should follow, if the supplier has one."""

        return await self.profiles.find(supplier_code) if supplier_code else None

    async def export_rows(self, principal: Principal, supplier_code: str) -> list[dict[str, Any]]:
        """The supports in force or programmed of one supplier, as template rows.

        The download with data: the supplier confirms each one in the «Validación» column and
        the file comes back through :meth:`load`. Voided and expired supports, the classes
        kept apart and the supports born from internal requests are left out.

        Raises:
            ForbiddenError: If the caller is not a manager.
            InvalidInputError: If the supplier does not exist.
        """

        return await self.current_rows(principal, supplier_code)

    async def current_rows(self, principal: Principal, supplier_code: str) -> list[dict[str, Any]]:
        """The supports in force or programmed of one supplier, each with its ``support_id``:
        the template «con los apoyos actuales», to edit and upload again (2026-12-22).

        Raises:
            ForbiddenError: If the caller is not a manager.
            InvalidInputError: If the supplier does not exist.
        """

        if not await self.supports.can_manage(principal):
            raise ForbiddenError("No tienes permiso para gestionar apoyos de proveedores")
        code = n.clean_text(supplier_code)
        found = await self.supports.masters.commercial_suppliers_by_code([code] if code else [])
        if not code or code not in found:
            raise InvalidInputError(f"Proveedor comercial desconocido: {supplier_code}")
        today = self.supports.calendar.today()
        stored = await self.supports.live_for_suppliers(principal, [found[code]])
        chosen = sorted(
            (
                support
                for support in stored
                if support.internal_request_id is None
                and support.data.kind in vocabulary.ACTIVE_KINDS
                and (support.data.valid_to is None or support.data.valid_to >= today)
            ),
            key=lambda support: (
                support.data.customer_nit or "",
                support.data.product_sku or support.data.supplier_sku or "",
                support.data.valid_from or today,
            ),
        )
        return await self._template_rows([(support, code) for support in chosen])

    async def export_filtered(
        self, principal: Principal, criteria: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        """Every support a search of the master matches, as rows of the full template, to fix
        and upload again (2026-12-18): the same filters and customers as the table, all its
        pages, voided ones only when the search asks for them.

        Args:
            principal (Principal): A manager of the supports.
            criteria (Mapping[str, Any]): The body of ``/search`` (paging and sorting ignored).

        Returns:
            list[dict[str, Any]]: ``field -> value`` rows, by supplier, customer, SKU and start.

        Raises:
            ForbiddenError: If the caller is not a manager.
            InvalidInputError: Over :data:`MAX_EXPORT_ROWS` supports, or a bad filter.
        """

        if not await self.supports.can_manage(principal):
            raise ForbiddenError("No tienes permiso para gestionar apoyos de proveedores")
        wanted = {
            key: value for key, value in criteria.items() if key not in ("page", "size", "sort")
        }
        views = []
        page = 1
        while True:
            found = await self.supports.search(
                principal, **wanted, page=page, size=EXPORT_PAGE_SIZE
            )
            if found.total > MAX_EXPORT_ROWS:
                raise InvalidInputError(
                    f"La búsqueda trae {found.total} apoyos: descarga hasta {MAX_EXPORT_ROWS} "
                    "a la vez, afina los filtros"
                )
            views.extend(found.items)
            if not found.items or len(views) >= found.total:
                break
            page += 1
        today = self.supports.calendar.today()
        views.sort(
            key=lambda view: (
                view.supplier_code or "",
                view.support.data.customer_nit or "",
                view.support.data.product_sku or view.support.data.supplier_sku or "",
                view.support.data.valid_from or today,
            )
        )
        return await self._template_rows([(view.support, view.supplier_code) for view in views])

    async def _template_rows(
        self, supports: Sequence[tuple[Support, str | None]]
    ) -> list[dict[str, Any]]:
        """Stored supports as rows of the template, with what the masters say today."""

        chosen = [support for support, _ in supports]
        masters = self.supports.masters
        products = await masters.products_by_sku(
            sorted({item.data.product_sku for item in chosen if item.data.product_sku})
        )
        customers = await masters.customers(
            sorted({item.data.customer_nit for item in chosen if item.data.customer_nit})
        )
        rows = []
        for support, code in supports:
            row = {spec.name: getattr(support.data, spec.name, None) for spec in fields.FIELD_SPECS}
            row["supplier_code"] = code
            row[SUPPORT_ID] = support.id
            if support.data.calc_method == "margen_minimo":
                # The short template shows an exception's margin in this column.
                row["supported_margin_pct"] = (
                    row["supported_margin_pct"]
                    if row["supported_margin_pct"] is not None
                    else row["min_margin_pct"]
                )
            if support.data.calc_method == vocabulary.PRICE_FLOOR_METHOD:
                # The price goes out in its own column, as the template asks it.
                row[fields.BULK_PRICE_FIELD] = row.pop("supplier_value")
            # What comes from the masters is read again, so an old support goes out current.
            product = products.get(support.data.product_sku or "")
            if product is not None:
                row["supplier_sku"] = product.supplier_sku or row["supplier_sku"]
                row["brand"] = product.brand or row["brand"]
            customer = customers.get(support.data.customer_nit or "")
            if customer is not None:
                row["customer_name"] = customer.name or row["customer_name"]
                row["customer_group"] = customer.business_group or row["customer_group"]
            rows.append(row)
        return rows

    async def load(
        self,
        principal: Principal,
        filename: str,
        content: bytes,
        *,
        apply: bool = False,
        supplier_code: str | None = None,
        sheet: str | None = None,
        defaults: Mapping[str, Any] | None = None,
        column_map: Mapping[str, Any] | None = None,
        expire_missing: bool = False,
        on_overlap: str | None = None,
        groups: bool = False,
        skip_invalid: bool = False,
        confirm_global: bool = False,
    ) -> BulkReport:
        """The load's report (see :meth:`load_with_errors`), without the errors workbook: only
        a background load keeps it for download (``has_errors_file`` is false here)."""

        report, _ = await self.load_with_errors(
            principal,
            filename,
            content,
            apply=apply,
            supplier_code=supplier_code,
            sheet=sheet,
            defaults=defaults,
            column_map=column_map,
            expire_missing=expire_missing,
            on_overlap=on_overlap,
            groups=groups,
            skip_invalid=skip_invalid,
            confirm_global=confirm_global,
            errors_file=False,
        )
        return replace(report, has_errors_file=False)

    async def load_with_errors(
        self,
        principal: Principal,
        filename: str,
        content: bytes,
        *,
        apply: bool = False,
        supplier_code: str | None = None,
        sheet: str | None = None,
        defaults: Mapping[str, Any] | None = None,
        column_map: Mapping[str, Any] | None = None,
        expire_missing: bool = False,
        on_overlap: str | None = None,
        groups: bool = False,
        skip_invalid: bool = False,
        confirm_global: bool = False,
        errors_file: bool = True,
    ) -> tuple[BulkReport, bytes | None]:
        """Check every row of the file and, with ``apply``, write them: all of them when none
        has an error, or (``skip_invalid``, 2026-12-09) only the rows without errors.

        Each row is matched to the stored support with its key
        (:func:`~app.modules.supplier_supports.domain.bulk.support_key`): a new key creates a
        support, a known one updates it (only the fields the file brings) or leaves it as it
        is. Stored supports of the same suppliers and classes that the file no longer brings
        are reported as missing and, with ``expire_missing``, closed the day before the load.

        Args:
            principal (Principal): The caller; must be a manager.
            filename (str): Name of the uploaded file.
            content (bytes): The file.
            apply (bool): Save the supports; otherwise only simulate.
            supplier_code (str | None): Commercial supplier of every row without its own code
                column; also selects the profile (defaults, sheet and column mapping).
            sheet (str | None): Sheet to read; the profile's, then the first one with headers.
            defaults (Mapping[str, Any] | None): Defaults for this load, over the profile's.
            column_map (Mapping[str, Any] | None): Field -> headers for this load, over the
                profile's.
            expire_missing (bool): Close the supports in force that the file no longer brings.
            on_overlap (str | None): What happens to a stored support a row crosses
                (``vencer_anterior`` / ``anular_anterior``); without it, a crossing is an error.
            groups (bool): The business-group upload: every row names a group (no NIT) and
                becomes one support per active customer of the group.
            skip_invalid (bool): Leave out the rows with errors and write the rest (a group
                row with one failing customer goes out whole). Without it the load is all or
                nothing. With rows left out, ``expire_missing`` closes nothing: a row that
                could not be read would look missing.
            confirm_global (bool): The person confirmed the rows that create a global support
                (no customer or no reference, 2026-12-18). Without it a file with such rows is
                not written even with ``apply``: the report lists them (``global_rows``,
                ``global_preview``) and says ``global_confirmation_required``.
            errors_file (bool): Also build the workbook of the rows with errors.

        A «Validación» column (the download with data) decides each row: Sí loads it, No
        expires the stored support yesterday with the row's observation, blank skips it.

        Returns:
            tuple[BulkReport, bytes | None]: The simulation or the result, and the rows with
            errors as an ``.xlsx`` (their header and cells as they came plus «Errores», to fix
            and upload again); ``None`` without errors.

        Raises:
            ForbiddenError: If the caller is not a manager.
            InvalidInputError: If the file or the options cannot be used at all.
        """

        if not await self.supports.can_manage(principal):
            raise ForbiddenError("No tienes permiso para gestionar apoyos de proveedores")
        if len(content) > self.max_upload_bytes:
            raise InvalidInputError(
                f"El archivo supera el máximo de {self.max_upload_bytes // (1024 * 1024)} MB"
            )
        code = n.clean_text(supplier_code)
        profile = await self.profiles.find(code) if code else None
        effective_defaults = {
            **(profile.data.defaults if profile else {}),
            **normalize_defaults(defaults or {}),
        }
        saved_map = profile.data.column_map if profile else {}
        sent_map = normalize_column_map(column_map or {})
        lookup = _header_lookup(saved_map, sent_map)

        # Reading a big workbook takes seconds of CPU: in a thread, so the API keeps answering
        # everyone else meanwhile (2026-12-04, 20,000-row loads).
        found = await asyncio.to_thread(
            self._locate,
            filename,
            content,
            sheet or (profile.data.sheet if profile else None),
            lookup,
        )
        title, rows, header_row, positions = found
        built = await asyncio.to_thread(self._rows, rows, header_row, positions)
        if not built:
            raise InvalidInputError("El archivo no tiene filas de apoyos debajo de los encabezados")
        if len(built) > self.max_rows:
            raise InvalidInputError(
                f"El archivo tiene {len(built)} filas; el máximo por carga es {self.max_rows}"
            )

        if on_overlap is not None and on_overlap not in OVERLAP_ACTIONS:
            raise InvalidInputError(f"on_overlap inválido (válidos: {', '.join(OVERLAP_ACTIONS)})")
        if groups and "customer_group" not in positions:
            raise InvalidInputError("La subida por grupo empresarial necesita la columna Grupo")
        has_validation = VALIDATION in positions
        today = self.supports.calendar.today()
        last_day = today - timedelta(days=1)

        options = await self.supports.scope_choices()
        issues: list[RowIssue] = []
        rows_in: list[_Row] = []
        skipped = 0
        for number, row_cells in built:
            verdict = None
            if has_validation:
                verdict, problem = _verdict(row_cells.pop(VALIDATION, None))
                if problem is not None:
                    issues.append(RowIssue(number, VALIDATION, problem))
                    continue
                if verdict is None:
                    skipped += 1  # a blank «Validación» leaves the row alone
                    continue
            support_id, problem = _support_id(row_cells.pop(SUPPORT_ID, None))
            if problem is not None:
                issues.append(RowIssue(number, SUPPORT_ID, problem))
                continue
            support, row_supplier, problems, given = self._support(
                number,
                row_cells,
                effective_defaults,
                code,
                filename,
                "kind" in positions,
                positions.keys(),
                options,
            )
            issues.extend(problems)
            if support is not None and not problems:
                if groups and support.customer_nit:
                    issues.append(
                        RowIssue(number, "customer_nit", "En la subida por grupo deja el NIT vacío")
                    )
                    continue
                if support_id is not None:
                    given |= {name for name in _CLEARABLE if name in positions}
                rows_in.append(
                    _Row(number, support, row_supplier, given, verdict, support_id=support_id)
                )
        rows_in, group_issues = await self._expand_groups(rows_in, groups)
        issues.extend(group_issues)

        checked = await self.supports.check_many(
            principal, [(row.data, row.supplier) for row in rows_in]
        )
        accepted: dict[int, _Row] = {}
        for index, (row, result) in enumerate(zip(rows_in, checked, strict=True)):
            if result.error is not None or result.data is None:
                issues.append(RowIssue(row.number, result.field, result.error or "Apoyo no válido"))
            else:
                accepted[index] = replace(row, data=result.data)
        issues.extend(self._repeated(accepted))
        issues.extend(self._repeated_ids(accepted))

        stored = await self.supports.live_for_suppliers(
            principal,
            sorted(
                {row.data.commercial_supplier_id for row in accepted.values()} - {None},
                key=str,
            ),
        )
        by_key: dict[tuple[Any, ...], Support] = {}
        for support in sorted(stored, key=lambda item: (item.version, item.updated_at)):
            if support.internal_request_id is not None:
                continue  # an internal request's support is never matched by a file
            by_key[support_key(support.data)] = support
        by_id = {support.id: support for support in stored}
        actions: dict[int, tuple[str, Support | None, SupportData]] = {}
        retirements: dict[UUID, Supersede] = {}
        # The file row behind each retirement, so a row left out takes its retirement along.
        retiring_rows: dict[UUID, int] = {}
        # The stored support each row matches, valid or not: a row left out still holds it
        # (it is not missing from the file).
        held: dict[int, UUID] = {}
        for index, row in accepted.items():
            item, number = row.data, row.number
            given = row.given
            if row.support_id is None:
                match = by_key.get(support_key(item))
            else:
                match = by_id.get(row.support_id)
                problem = _wrong_id(row, match, positions.keys())
                if match is None or problem is not None:
                    issues.append(RowIssue(number, SUPPORT_ID, problem or ""))
                    continue
                given -= _IDENTITY
            if match is not None:
                held.setdefault(number, match.id)
            if row.verdict == "no":
                # The supplier did not validate it: the stored support expires yesterday.
                if match is None:
                    issues.append(
                        RowIssue(number, VALIDATION, "Validación No: no hay un apoyo guardado así")
                    )
                else:
                    note = item.notes or "No validado por el proveedor"
                    retirements[match.id] = Supersede(match.id, match.version, last_day, note)
                    retiring_rows[match.id] = number
                continue
            if match is None:
                # A row that creates a support must say its value unit (2026-11-20, as it
                # came: not the one inferred) and, on a % Margen Garantizado, the supplier's
                # minimum margin (2026-11-23); one that updates keeps what is stored.
                unit = rows_in[index].data.value_unit
                problem = missing_on_create(replace(item, value_unit=unit))
                if problem is not None:
                    issues.append(RowIssue(number, problem.field, problem.detail))
                    continue
                actions[index] = (CREATE, None, item)
                continue
            merged = merge(match.data, item, given)
            if row.support_id is not None:
                # The file says nothing about the review of a support it brings back.
                merged = replace(merged, status=match.data.status, issues=match.data.issues)
                if _renews(match.data, merged, today):
                    renewed = by_key.get(support_key(merged))
                    if renewed is None or renewed.id == match.id:
                        problem = missing_on_create(merged)
                        if problem is not None:
                            issues.append(RowIssue(number, problem.field, problem.detail))
                            continue
                        try:
                            self.supports.validate(merged)
                        except InvalidInputError as exc:
                            issues.append(RowIssue(number, getattr(exc, "field", None), exc.detail))
                            continue
                        actions[index] = (CREATE, None, merged)
                        if overlap.dates_cross(merged, match.data):
                            assert merged.valid_from is not None  # _renews needs a start
                            retirements[match.id] = Supersede(
                                match.id,
                                match.version,
                                merged.valid_from - timedelta(days=1),
                                "Renovado con otra vigencia en una carga masiva",
                            )
                            retiring_rows[match.id] = number
                        continue
                    # The file was already loaded: the row is the renewal it created.
                    match = renewed
                    held[number] = match.id
                    merged = merge(match.data, item, given)
                    merged = replace(merged, status=match.data.status, issues=match.data.issues)
            if same_support(merged, match.data):
                actions[index] = (UNCHANGED, match, match.data)
                continue
            try:
                self.supports.validate(merged)
            except InvalidInputError as exc:
                issues.append(RowIssue(number, getattr(exc, "field", None), exc.detail))
                continue
            actions[index] = (UPDATE, match, merged)

        flagged = {issue.row_number for issue in issues}
        crossing_issues, crossed = self._crossings(
            accepted,
            {i: action for i, action in actions.items() if accepted[i].number not in flagged},
            stored,
            set(retirements),
            on_overlap,
        )
        issues.extend(crossing_issues)
        for number, item in crossed:
            if item.support_id not in retirements:
                retirements[item.support_id] = item
                retiring_rows[item.support_id] = number

        bad_rows = {issue.row_number for issue in issues}
        valid = {
            index: action
            for index, action in actions.items()
            if accepted[index].number not in bad_rows
        }
        # A row left out (``skip_invalid``) expires or voids nothing.
        retirements = {
            support_id: item
            for support_id, item in retirements.items()
            if retiring_rows.get(support_id) not in bad_rows
        }
        issues.sort(key=lambda issue: issue.row_number)
        excluding = skip_invalid and bool(bad_rows)

        matched = {support.id for _, support, _ in valid.values() if support is not None}
        matched |= set(retirements)
        matched |= set(held.values())
        classes = {(row.data.commercial_supplier_id, row.data.kind) for row in accepted.values()}
        missing = [
            support
            for support in stored
            if support.id not in matched
            # Supports born from an internal request never come in a supplier's file.
            and support.internal_request_id is None
            and (support.data.commercial_supplier_id, support.data.kind) in classes
            and (support.data.valid_to is None or support.data.valid_to >= today)
        ]
        expirations = (
            [
                support
                for support in missing
                if (support.data.valid_from is None or support.data.valid_from <= last_day)
            ]
            # With rows left out, one that could not be read would look missing: nothing closes.
            if expire_missing and not excluding
            else []
        )
        expiring = {support.id for support in expirations}

        creates = [(uuid4(), item) for action, _, item in valid.values() if action == CREATE]
        updates = [
            (support.id, support.version, item)
            for action, support, item in valid.values()
            if action == UPDATE and support is not None
        ]
        unchanged = sum(1 for action, _, _ in valid.values() if action == UNCHANGED)
        writes = len(creates) + len(updates) + len(expirations) + len(retirements)
        # Rows that create or change a support already ended (2026-12-18): they load, it is
        # valid to keep them for the record, but the UI asks before applying.
        expired_rows = sorted(
            {
                accepted[index].number
                for index, (action, _, item) in valid.items()
                if action in (CREATE, UPDATE)
                and item.valid_to is not None
                and item.valid_to < today
            }
        )

        # The file rows that load (create, update, leave as is or retire what they say).
        loading_rows = {accepted[index].number for index in valid} | {
            retiring_rows[support_id] for support_id in retirements if support_id in retiring_rows
        }
        # All or nothing, unless ``skip_invalid`` and at least one row loads.
        blocked = bool(issues) and not (skip_invalid and bool(loading_rows))
        # The rows that would create a global support (one entry per file row: a group row
        # becomes one support per customer). An update keeps its key (customer and reference),
        # so only a creation can be a new global support.
        global_rows: dict[int, dict[str, Any]] = {}
        for index, (action, _, item) in valid.items():
            number = accepted[index].number
            if action == CREATE and number not in global_rows and scope.is_global(item):
                global_rows[number] = global_item(number, item)
        needs_confirmation = bool(global_rows) and not confirm_global
        created: list[UUID] = []
        updated: list[UUID] = []
        expired: list[UUID] = []
        retired: list[UUID] = []
        load_id = None
        not_before = (
            self.quiet_hours.not_before(writes, self._clock()) if self.quiet_hours else None
        )
        costs: list[SupportCost] = []
        costs_missing = 0
        if apply and not blocked and not needs_confirmation and (writes or unchanged):
            # The cost of every support the file brings (created, updated or unchanged) is
            # part of the load: read from the DWH now and saved with the supports. Without
            # the DWH the load is not saved.
            costs, costs_missing = await self._costs(
                [(support_id, item) for support_id, item in creates]
                + [(support_id, item) for support_id, _, item in updates]
                + [
                    (support.id, support.data)
                    for action, support, _ in valid.values()
                    if action == UNCHANGED and support is not None
                ]
            )
            result = await self.supports.apply_load(
                principal,
                LoadPlan(
                    load_id=uuid4(),
                    file_name=filename.strip(),
                    file_sha256=hashlib.sha256(content).hexdigest(),
                    supplier_code=code,
                    sheet=title,
                    rows_read=len(built),
                    creates=tuple(creates),
                    updates=tuple(updates),
                    expirations=tuple(
                        (support.id, support.version, last_day) for support in expirations
                    ),
                    unchanged=unchanged,
                    missing=len(missing),
                    publish_not_before=not_before,
                    retirements=tuple(retirements.values()),
                    costs=tuple(costs),
                ),
            )
            load_id = result.load_id
            created, updated, expired, retired = (
                list(result.created),
                list(result.updated),
                list(result.expired),
                list(result.retired),
            )
        with_conflicts = 0
        for support_id in created[:PREVIEW_ROWS]:
            if (await self.supports.get(support_id)).has_conflicts:
                with_conflicts += 1

        report = BulkReport(
            applied=load_id is not None,
            blocked=blocked,
            sheet=title,
            header_row=header_row + 1,
            rows_read=len(built),
            valid=len(valid),
            invalid=len(bad_rows),
            errors=issues[:MAX_REPORTED_ERRORS],
            errors_truncated=len(issues) > MAX_REPORTED_ERRORS,
            preview=[
                self._preview(
                    accepted[index].number, item, accepted[index].supplier, action, support
                )
                for index, (action, support, item) in list(valid.items())[:PREVIEW_ROWS]
            ],
            to_create=len(creates),
            to_update=len(updates),
            unchanged=unchanged,
            missing=len(missing),
            to_expire=len(expirations),
            missing_preview=[
                MissingSupport(
                    support_id=support.id,
                    customer_nit=support.data.customer_nit,
                    product_sku=support.data.product_sku,
                    valid_from=support.data.valid_from,
                    valid_to=support.data.valid_to,
                    expires=support.id in expiring,
                )
                for support in missing[:PREVIEW_ROWS]
            ],
            updated=updated,
            expired=expired,
            load_id=load_id,
            publish_not_before=not_before,
            mapped_columns={
                name: [str(rows[header_row][column]).strip() for column in columns]
                for name, columns in positions.items()
            },
            ignored_columns=[
                str(cell).strip()
                for column, cell in enumerate(rows[header_row])
                if not _blank(cell) and all(column not in cols for cols in positions.values())
            ],
            profile_used=profile is not None,
            created=created,
            with_conflicts=with_conflicts,
            to_retire=len(retirements),
            retired=retired,
            expired_rows=len(expired_rows),
            expired_row_numbers=expired_rows[:MAX_REPORTED_ERRORS],
            skipped=skipped,
            group_supports=sum(1 for row in accepted.values() if row.from_group),
            costs_assigned=len(costs) - costs_missing if load_id is not None else 0,
            costs_missing=costs_missing if load_id is not None else 0,
            skip_invalid=skip_invalid,
            rows_to_apply=0 if blocked else len(loading_rows),
            excluded_rows=len(bad_rows) if skip_invalid and not blocked else 0,
            expire_missing_skipped=expire_missing and excluding,
            has_errors_file=bool(issues),
            global_rows=len(global_rows),
            global_preview=[
                GlobalRow(**item) for item in list(global_rows.values())[:PREVIEW_ROWS]
            ],
            global_confirmation_required=needs_confirmation,
        )
        workbook = None
        if errors_file and issues and self.errors_writer is not None:
            workbook = await asyncio.to_thread(
                self._errors_workbook, rows, header_row, issues, positions
            )
        return report, workbook

    def _errors_workbook(
        self,
        rows: Sequence[Sequence[Any]],
        header_row: int,
        issues: Sequence[RowIssue],
        positions: Mapping[str, list[int]],
    ) -> bytes:
        """The rows with errors as they came (their sheet's header, every cell) plus
        «Errores» with all of each row's reasons, to fix and upload again."""

        labels = {spec.name: spec.label for spec in fields.FIELD_SPECS}
        labels[VALIDATION] = "Validación"
        labels[SUPPORT_ID] = None
        header = rows[header_row]
        reasons: dict[int, list[str]] = {}
        for issue in issues:
            column = positions.get(issue.field or "")
            label = (
                str(header[column[0]]).strip()
                if column and column[0] < len(header) and not _blank(header[column[0]])
                else labels.get(issue.field or "")
            )
            text = f"{label}: {issue.message}" if label else issue.message
            found = reasons.setdefault(issue.row_number, [])
            if text not in found:
                found.append(text)
        failed = [
            (rows[number - 1] if 0 < number <= len(rows) else [], " | ".join(texts))
            for number, texts in sorted(reasons.items())
        ]
        assert self.errors_writer is not None
        return self.errors_writer(header, failed)

    async def _costs(
        self, supports: Sequence[tuple[UUID, SupportData]]
    ) -> tuple[list[SupportCost], int]:
        """The DWH cost of each support with a JDH SKU (the quoter's rule, as the daily job),
        and how many have no cost in the DWH.

        Raises:
            DependencyUnavailableError: If the DWH cannot be read; nothing is saved.
        """

        targets = [
            CostTarget(support_id, data.product_sku, data.customer_nit)
            for support_id, data in supports
            if data.product_sku and data.status != "anulado"
        ]
        if self.costs is None or not targets:
            return [], 0
        try:
            costs, missing, *_ = await self.costs.compute(targets)
        except DependencyUnavailableError as exc:
            raise DependencyUnavailableError(
                "No se pudo leer el costo de los apoyos en el datawarehouse: la carga no se "
                "guardó. Intenta de nuevo en unos minutos."
            ) from exc
        return costs, missing

    async def _expand_groups(
        self, rows: Sequence[_Row], required: bool
    ) -> tuple[list[_Row], list[RowIssue]]:
        """A row with a business group and no NIT becomes one support per customer of the
        group (its active NITs in the customer master), each with the group's name and
        marked ``group_wide``: it covers the whole group, also a customer that joins later."""

        names = sorted(
            {row.data.customer_group for row in rows if row.data.customer_group}
            if required
            else {
                row.data.customer_group
                for row in rows
                if row.data.customer_group and not row.data.customer_nit and row.support_id is None
            }
        )
        members = await self.supports.group_members(names) if names else {}
        by_upper = {name.upper(): items for name, items in members.items()}
        expanded: list[_Row] = []
        issues: list[RowIssue] = []
        for row in rows:
            group = row.data.customer_group
            if not group or row.data.customer_nit or row.support_id is not None:
                if required:
                    issues.append(RowIssue(row.number, "customer_group", "Falta el grupo"))
                else:
                    expanded.append(row)
                continue
            customers = by_upper.get(group.upper())
            if not customers:
                issues.append(
                    RowIssue(
                        row.number,
                        "customer_group",
                        f"El grupo empresarial {group} no tiene clientes activos en el maestro",
                    )
                )
                continue
            # Re-uploading a group also marks the copies loaded before the flag existed.
            given = row.given | {"customer_nit", "customer_name", "group_wide"}
            for nit, name in customers:
                data = replace(row.data, customer_nit=nit, customer_name=name, group_wide=True)
                expanded.append(replace(row, data=data, given=given, from_group=True))
        return expanded, issues

    @staticmethod
    def _crossings(
        accepted: Mapping[int, _Row],
        actions: Mapping[int, tuple[str, Support | None, SupportData]],
        stored: Sequence[Support],
        retiring: set[UUID],
        on_overlap: str | None,
    ) -> tuple[list[RowIssue], list[tuple[int, Supersede]]]:
        """Rules v2 in a load: a created support, or an updated one whose scope or dates
        change, cannot cross a live support of the same class and scope.

        Against a stored support: an error, or with ``on_overlap`` the plan that expires or
        voids it (with the file row that asks it). Against another row of the file: always an
        error.
        """

        updated = {support.id for _, support, _ in actions.values() if support is not None}
        index: dict[tuple[Any, ...], list[tuple[str, Any, SupportData]]] = {}

        def bucket(data: SupportData) -> tuple[Any, ...]:
            return (data.kind, data.commercial_supplier_id, data.customer_nit, data.product_sku)

        for support in stored:
            if support.id not in updated and support.id not in retiring:
                index.setdefault(bucket(support.data), []).append(("stored", support, support.data))
        issues: list[RowIssue] = []
        plan: list[tuple[int, Supersede]] = []

        def moves(action: str, match: Support | None, data: SupportData) -> bool:
            return action == CREATE or (
                match is not None
                and any(getattr(data, name) != getattr(match.data, name) for name in _SCOPE)
            )

        # The rows that keep their scope and dates go first: a download brings them all, and a
        # new row that crosses one is a double support (2026-12-22; it used to load).
        for position, (action, match, data) in actions.items():
            if not moves(action, match, data):
                index.setdefault(bucket(data), []).append(("row", accepted[position].number, data))
        for position, (action, match, data) in actions.items():
            checks = moves(action, match, data)
            if not checks:
                continue
            row = accepted[position]
            candidates = index.setdefault(bucket(data), [])
            if checks:
                rows = [
                    other
                    for kind, other, other_data in candidates
                    if kind == "row" and overlaps(data, other_data)
                ]
                if rows:
                    issues.append(
                        RowIssue(
                            row.number,
                            None,
                            f"Se cruza con la fila {rows[0]} (misma clase, cliente, referencia "
                            "y vigencia)",
                        )
                    )
                found = [
                    other
                    for kind, other, other_data in candidates
                    if kind == "stored" and overlaps(data, other_data)
                ]
                if found and on_overlap is None:
                    first = found[0].data
                    issues.append(
                        RowIssue(
                            row.number,
                            "valid_from",
                            f"Se cruza con un apoyo vigente ({first.valid_from or 'sin inicio'} a "
                            f"{first.valid_to or 'indefinido'}): elige vencer o anular el anterior",
                        )
                    )
                elif found:
                    plan.extend(
                        (row.number, item)
                        for item in overlap.supersede(data, found, on_overlap or "", row.data.notes)
                    )
            candidates.append(("row", row.number, data))
        return issues, plan

    # ----------------------------------------------------------------- reading

    def _locate(
        self, filename: str, content: bytes, sheet: str | None, lookup: Mapping[str, str]
    ) -> tuple[str, list[list[Any]], int, dict[str, list[int]]]:
        sheets = self.reader.read(filename.strip(), content, sheet)
        first_row: list[Any] = []
        best: dict[bool, tuple[str, list[list[Any]], int, dict[str, list[int]]]] = {}
        # The Excel table whose header names the most fields (the supports table, not the
        # product lookup beside it); whole sheets only when no table matches. A sheet title
        # cannot hold "/", so "sheet / table" marks a table.
        for title, rows in sheets:
            if not first_row and rows:
                first_row = rows[0]
            is_table = " / " in title
            current = best.get(is_table)
            if (found := _find_header(rows, lookup)) is not None and (
                current is None or len(found[1]) > len(current[3])
            ):
                best[is_table] = (title, rows, found[0], found[1])
        if best:
            return best.get(True) or best[False]
        seen = ", ".join(str(cell).strip() for cell in first_row if not _blank(cell))
        raise InvalidInputError(
            "No se reconocieron las columnas del archivo"
            + (f" (encabezados leídos: {seen})" if seen else "")
            + ". Usa la plantilla, indica el mapeo de columnas o configura el perfil del proveedor"
        )

    @staticmethod
    def _rows(
        rows: Sequence[Sequence[Any]], header_row: int, positions: Mapping[str, list[int]]
    ) -> list[tuple[int, dict[str, Any]]]:
        """Non-empty rows below the header as ``field -> first non-blank cell``."""

        built: list[tuple[int, dict[str, Any]]] = []
        for offset, row in enumerate(rows[header_row + 1 :], start=header_row + 2):
            row_cells: dict[str, Any] = {}
            for name, columns in positions.items():
                for column in columns:
                    value = row[column] if column < len(row) else None
                    if not _blank(value):
                        row_cells[name] = value
                        break
            if row_cells:
                built.append((offset, row_cells))
        return built

    # ------------------------------------------------------------------ a row

    def _support(
        self,
        number: int,
        row_cells: Mapping[str, Any],
        defaults: Mapping[str, Any],
        supplier_code: str | None,
        filename: str,
        kind_column: bool = False,
        columns: Collection[str] = (),
        options: Mapping[str, Sequence[str]] | None = None,
    ) -> tuple[SupportData | None, str | None, list[RowIssue], frozenset[str]]:
        """The support of one row, its supplier, its problems and the fields it gives.

        A cell that reads as "nothing" (``INDEFINIDO`` in the end date) still counts as given:
        it clears that field when the row updates a stored support. The class is deduced only
        when the file has no Clase apoyo column (a supplier's own layout); with the column
        (the template) a blank class is an error, as the template marks it required.
        ``columns`` are the fields the file has a column for (blank or not in this row) and
        ``options`` the scope values of the customers master.
        """

        values: dict[str, Any] = {}
        problems: list[RowIssue] = []

        def read(name: str) -> None:
            # The calc method may come from the profile, not from a column of the file.
            calc = values.get("calc_method") or defaults.get("calc_method")
            try:
                values[name] = _convert(name, row_cells[name], calc, values, options or {})
            except _BadCell as exc:
                problems.append(RowIssue(number, name, f"{fields.FIELDS[name].label}: {exc}"))

        for name in _CHOICE_FIELDS:
            if name in row_cells:
                read(name)
        for name in row_cells:
            if name not in _CHOICE_FIELDS and name != "supplier_code":
                read(name)
        for name, value in defaults.items():
            if values.get(name) in (None, ()) and name not in row_cells:
                values[name] = _default_value(name, value)
        _authorized_price(number, values, problems)

        row_supplier = n.clean_text(row_cells.get("supplier_code")) or supplier_code
        if row_supplier is None:
            problems.append(
                RowIssue(
                    number,
                    "supplier_code",
                    "Falta el proveedor: elígelo en la carga o agrega la columna Cod. Proveedor",
                )
            )
        if not values.get("calc_method") and "calc_method" not in row_cells:
            problems.append(
                RowIssue(
                    number,
                    "calc_method",
                    "Falta el tipo de apoyo: agrégalo como columna o como valor por defecto "
                    "del perfil",
                )
            )
        if (
            values.get("calc_method") == "margen_minimo"
            and values.get("min_margin_pct") is None
            and values.get("supported_margin_pct") is not None
        ):
            # The short template has one margin column: for a minimum margin it is that margin.
            values["min_margin_pct"] = values["supported_margin_pct"]
        # A % Margen Garantizado's guaranteed margin is its «Valor apoyo» (2026-12-10; a file
        # with the 2026-12-07 «Margen garantizado» column still fills it). The Excepción
        # column is always a real JDH exception, which any type may carry: the files from before
        # 2026-12-07, with the guaranteed margin there, are no longer read that way (their
        # headers are the same as today's template's).
        if (
            values.get("calc_method") == "precio_neto"
            and "supplier_min_margin_pct" not in columns
            and values.get("supplier_min_margin_pct") is None
            and values.get("min_margin_pct") is not None
        ):
            # A «Margen mínimo» column in a % Margen Garantizado is the supplier's minimum.
            values["supplier_min_margin_pct"] = values.pop("min_margin_pct")
        if not values.get("kind") and "kind" not in row_cells:
            if kind_column:
                problems.append(
                    RowIssue(
                        number,
                        "kind",
                        "Falta la Clase apoyo: Apoyo táctico, Actividad descuento temporal o "
                        "Excepción JDH",
                    )
                )
            elif values.get("calc_method"):
                values["kind"] = _default_kind(values)
        given = frozenset(name for name in values if name != "supplier_code")
        if problems:
            return None, row_supplier, problems, given
        values = {name: value for name, value in values.items() if value is not None}
        values["source"] = f"carga masiva: {filename.strip()}"[:300]
        return SupportData(**values), row_supplier, problems, given

    @staticmethod
    def _repeated(accepted: Mapping[int, _Row]) -> list[RowIssue]:
        """Rows with the same key as an earlier one of the same file (they would fight over
        the same support)."""

        seen: dict[tuple[Any, ...], int] = {}
        issues: list[RowIssue] = []
        for row in accepted.values():
            key = support_key(row.data)
            if key in seen:
                issues.append(
                    RowIssue(
                        row.number,
                        None,
                        f"Fila repetida: misma llave (proveedor, cliente, SKU, regional, canal, "
                        f"unidad de negocio, bodega y fecha inicio) que la fila {seen[key]}",
                    )
                )
            else:
                seen[key] = row.number
        return issues

    @staticmethod
    def _repeated_ids(accepted: Mapping[int, _Row]) -> list[RowIssue]:
        """Rows with the ID of an earlier one: a copied row that should create a support."""

        seen: dict[UUID, int] = {}
        issues: list[RowIssue] = []
        for row in accepted.values():
            if row.support_id is None:
                continue
            first = seen.setdefault(row.support_id, row.number)
            if first != row.number:
                issues.append(
                    RowIssue(
                        row.number,
                        SUPPORT_ID,
                        f"ID apoyo repetido: ya está en la fila {first}. Para crear otro apoyo, "
                        "borra el ID de esta fila",
                    )
                )
        return issues

    @staticmethod
    def _preview(
        number: int,
        item: SupportData,
        supplier_code: str | None,
        action: str,
        support: Support | None,
    ) -> PreviewRow:
        return PreviewRow(
            row_number=number,
            supplier_code=supplier_code,
            kind=item.kind,
            calc_method=item.calc_method,
            program=item.program,
            customer_nit=item.customer_nit,
            product_sku=item.product_sku,
            supplier_value=item.supplier_value,
            valid_from=item.valid_from,
            valid_to=item.valid_to,
            action=action,
            support_id=support.id if support is not None else None,
        )


def _wrong_id(row: _Row, match: Support | None, columns: Collection[str]) -> str | None:
    """Why a row's «ID apoyo» is not its support, or ``None``. The ID keeps its customer and
    reference: a row with others is another support, so it must come without the ID."""

    if match is None:
        return (
            "ID apoyo: no existe, está anulado o es de otro proveedor. Descarga la plantilla otra "
            "vez, o borra el ID para crear el apoyo"
        )
    if match.internal_request_id is not None:
        return "ID apoyo: nace de una solicitud interna y no se cambia por carga masiva"
    stored, item = match.data, row.data
    if ("customer_nit" in columns and item.customer_nit != stored.customer_nit) or (
        "customer_branch_id" in columns
        and (item.customer_branch_id or "") != (stored.customer_branch_id or "")
    ):
        return "ID apoyo: es de otro cliente. Para crear un apoyo nuevo, borra el ID de la fila"
    if "product_sku" in columns and item.product_sku != stored.product_sku:
        return "ID apoyo: es de otra referencia. Para crear un apoyo nuevo, borra el ID de la fila"
    return None


def _renews(stored: SupportData, item: SupportData, today: date) -> bool:
    """Whether a new start date makes another support (2026-12-22): a later one than a support
    that already started. An earlier start corrects the same support, and so does moving one
    that has not started: closing it the day before would put it in force until then."""

    if item.valid_from is None:
        return False
    if stored.valid_from is None:
        return True
    return stored.valid_from < item.valid_from and stored.valid_from <= today


def _authorized_price(number: int, values: dict[str, Any], problems: list[RowIssue]) -> None:
    """Move the «Precio mínimo autorizado JDH» column to the support's value (2026-12-17).

    Only a «Precio mínimo autorizado» takes it. A file that writes the price in «Valor apoyo»
    (before the column) is still read; the same price in both columns is accepted.
    """

    name = fields.BULK_PRICE_FIELD
    price = values.pop(name, None)
    if price is None:
        return
    label = fields.FIELDS[name].label
    if values.get("calc_method") != vocabulary.PRICE_FLOOR_METHOD:
        problems.append(
            RowIssue(number, name, f"{label}: solo va con Tipo apoyo Precio mínimo autorizado")
        )
    elif values.get("supplier_value") not in (None, price):
        problems.append(
            RowIssue(
                number,
                name,
                f"{label}: la fila trae otro valor en Valor apoyo; escribe el precio solo en "
                f"{label}",
            )
        )
    else:
        values["supplier_value"] = price


def _default_kind(values: Mapping[str, Any]) -> str:
    """The class of a row that does not say it: a minimum margin is a margin exception; with a
    client it is a client tactical support; otherwise an activity for everyone."""

    if values.get("calc_method") in ("margen_minimo", vocabulary.PRICE_FLOOR_METHOD):
        return "excepcion_margen"
    return "tactico_cliente" if values.get("customer_nit") else "actividad_temporal"


@dataclass(frozen=True)
class QuietHours:
    """When the warehouse is quiet (no ETL): big loads are published to it then."""

    start: time
    end: time
    zone: ZoneInfo
    # Loads writing more supports than this wait for the quiet hours.
    defer_over: int

    def not_before(self, writes: int, now: datetime) -> datetime | None:
        """``None`` (publish now) for a small load or inside the window; else its next start."""

        if writes <= self.defer_over:
            return None
        local = now.astimezone(self.zone)
        clock = local.time()
        inside = (
            self.start <= clock < self.end
            if self.start < self.end
            else clock >= self.start or clock < self.end
        )
        if inside:
            return None
        return next_run_at(now, self.start, self.zone)


__all__ = ["QuietHours", "SupportBulkService"]
