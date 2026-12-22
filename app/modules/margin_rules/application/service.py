"""Ajuste de márgenes (module ``ajuste-margenes``, 2026-12-17).

BI keeps one margin per channel and commercial supplier and the exceptions that replace it.
Every change recomputes the margins of all products and writes them into the product's own
columns, which the quoter, the order validator, the lists, the supports and the settlements
read. The products sync recomputes too (:meth:`MarginRulesService.recompute`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, replace
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID, uuid4

from app.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from app.modules.commercial_masters.domain.margins import normalize, parse_margin
from app.modules.identity.domain.principal import Principal
from app.modules.margin_rules.domain.engine import ExceptionIndex, resolve
from app.modules.margin_rules.domain.entities import (
    CHANNEL_LABELS,
    CHANNELS,
    MAX_SKUS,
    PRODUCT_FIELDS,
    SCOPE_LABELS,
    SCOPES,
    SKU_CREATE,
    SKU_UNCHANGED,
    SKU_UPDATE,
    ExceptionInput,
    MarginException,
    MarginOverview,
    ProductMarginRow,
    RecomputeReport,
    RuleChange,
    SkuExceptionsReport,
    SkuOutcome,
    SupplierChange,
    SupplierImportReport,
    SupplierMargin,
    UnconfiguredSupplier,
)
from app.modules.margin_rules.domain.ports import (
    ManagerPolicy,
    MarginRulesRepository,
    SupplierFileReader,
)

# Supplier margin inputs, in the screen's order, with their labels.
SUPPLIER_INPUTS = {
    "food": "Food Service",
    "mayoristas": "Mayoristas",
    "masivo_food": "Masivo Food",
    "market": "Market Apartadó",
}
_SIX = Decimal("0.000001")
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
_COMPARED = ("food", "mayoristas", "masivo_food", "market", "note")


def _quantize(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(_SIX, ROUND_HALF_UP)


def _text(value: str | None) -> str | None:
    cleaned = (value or "").strip()
    return cleaned or None


def _margin(value: object, label: str, *, required: bool) -> Decimal | None:
    try:
        present, parsed = parse_margin(value)
    except ValueError as exc:
        raise InvalidInputError(
            f"{label}: el margen debe ser un número entre 0 y 100 (18 o 0.18 = 18 %)"
        ) from exc
    if required and (not present or parsed is None):
        raise InvalidInputError(f"{label}: el margen debe ser mayor que 0")
    return _quantize(parsed)


def _channel(value: str | None) -> str | None:
    """A channel of the rules, ``None`` for all.

    Raises:
        InvalidInputError: An unknown channel.
    """

    channel = _text(value)
    if channel is None:
        return None
    channel = channel.lower()
    if channel not in CHANNELS:
        raise InvalidInputError(
            f"Canal desconocido: usa {', '.join(CHANNEL_LABELS.values())} o Todos"
        )
    return channel


def _sku(value: object) -> str | None:
    """A pasted reference; Excel may write a number as ``1128.0``."""

    text = _text(str(value))
    if text is not None and text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def _jsonable(data: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: (str(value) if isinstance(value, Decimal | UUID | datetime) else value)
        for key, value in data.items()
    }


class MarginRulesService:
    """Supplier margins, exceptions and the recompute of every product's margins."""

    def __init__(
        self,
        repository: MarginRulesRepository,
        managers: ManagerPolicy | None,
        reader: SupplierFileReader | None = None,
        max_upload_bytes: int = MAX_UPLOAD_BYTES,
    ) -> None:
        """Create the service.

        Args:
            repository (MarginRulesRepository): Rules and products persistence.
            managers (ManagerPolicy | None): ``read`` and ``manage`` on ``ajuste-margenes``.
            reader (SupplierFileReader | None): Reads a supplier margins file.
            max_upload_bytes (int): Largest file accepted (the whole margin master is ~15 MB).
        """

        self.repository = repository
        self.managers = managers
        self.reader = reader
        self.max_upload_bytes = max_upload_bytes

    # --- access -------------------------------------------------------------------------

    async def can_manage(self, principal: Principal) -> bool:
        return self.managers is not None and await self.managers.is_manager(principal)

    async def can_read(self, principal: Principal) -> bool:
        return self.managers is not None and await self.managers.can_read(principal)

    async def _require(self, principal: Principal, manage: bool = False) -> None:
        if manage and not await self.can_manage(principal):
            raise ForbiddenError("Solo quien gestiona el ajuste de márgenes lo cambia")
        if not manage and not await self.can_read(principal):
            raise ForbiddenError("No tienes acceso al ajuste de márgenes")

    # --- reading ------------------------------------------------------------------------

    async def overview(self, principal: Principal) -> MarginOverview:
        """Suppliers, active exceptions, unconfigured suppliers and the latest changes."""

        await self._require(principal)
        suppliers = await self.repository.suppliers()
        exceptions = [item for item in await self.repository.exceptions() if item.is_active]
        rows = await self.repository.product_rows()
        names = await self.repository.supplier_names()
        configured = {item.supplier_code for item in suppliers if item.is_configured}
        counts = Counter(
            item.key.supplier_code
            for item in rows
            if item.is_active and item.key.supplier_code not in configured
        )
        unconfigured = [
            UnconfiguredSupplier(code, names.get(code) if code else None, count)
            for code, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0] or ""))
        ]
        exceptions.sort(
            key=lambda item: (item.supplier_code or "", SCOPES.index(item.scope), item.value)
        )
        return MarginOverview(
            suppliers=suppliers,
            exceptions=exceptions,
            unconfigured=unconfigured,
            changes=await self.repository.changes(),
            can_manage=await self.can_manage(principal),
            is_live=await self.repository.is_live(),
        )

    async def scope_values(
        self, principal: Principal, scope: str, supplier_code: str | None = None
    ) -> list[str]:
        """The distinct values of a scope among the products (of a supplier, if given)."""

        await self._require(principal)
        if scope not in SCOPES:
            raise InvalidInputError("Tipo de excepción desconocido")
        code = _text(supplier_code)
        found = {
            value
            for item in await self.repository.product_rows()
            if code is None or item.key.supplier_code == code
            if (value := _scope_value(item, scope))
        }
        return sorted(found)

    # --- suppliers ----------------------------------------------------------------------

    async def set_supplier(
        self,
        principal: Principal,
        supplier_code: str,
        values: Mapping[str, object],
        note: str | None,
    ) -> tuple[SupplierMargin, RecomputeReport]:
        """Set a supplier's four margins (blank or 0 clears one) and recompute.

        Every margin blank removes the supplier: its products are left without margin and
        show in «Sin configurar».
        """

        await self._require(principal, manage=True)
        code = _text(supplier_code)
        names = await self.repository.supplier_names()
        if code is None or code not in names:
            raise NotFoundError(f"El proveedor {supplier_code} no está en el maestro comercial")
        unknown = sorted(set(values) - set(SUPPLIER_INPUTS))
        if unknown:
            raise InvalidInputError(f"Canales desconocidos: {', '.join(unknown)}")
        parsed = {
            key: _margin(values.get(key), label, required=False)
            for key, label in SUPPLIER_INPUTS.items()
        }
        now = datetime.now(UTC)
        current = {item.supplier_code: item for item in await self.repository.suppliers()}
        supplier = SupplierMargin(
            supplier_code=code,
            supplier_name=names[code],
            note=_text(note),
            updated_by=principal.email,
            updated_at=now,
            **parsed,
        )
        before = current.get(code)
        change = self._change(
            "proveedor",
            code,
            _supplier_dict(before) if before else None,
            _supplier_dict(supplier) if supplier.is_configured else None,
            principal.email,
            now,
        )
        if supplier.is_configured:
            await self.repository.save_suppliers([supplier], [change])
        else:
            await self.repository.delete_supplier(code, change)
        return supplier, await self.recompute(principal.email)

    async def activate(self, principal: Principal) -> RecomputeReport:
        """Turn the rules on: from now on every recompute writes the products' margins.

        Until then a recompute only reports what would change, so a deploy with no supplier
        margins loaded never wipes the products' margins.
        """

        await self._require(principal, manage=True)
        now = datetime.now(UTC)
        await self.repository.set_live(
            self._change("activacion", "reglas", None, {"is_live": True}, principal.email, now)
        )
        return await self.recompute(principal.email)

    async def import_suppliers(
        self, principal: Principal, filename: str | None, content: bytes, apply: bool
    ) -> SupplierImportReport:
        """Compare a supplier margins file with the stored margins; store them if ``apply``.

        A row of a supplier that is not in the commercial master is reported and skipped.
        """

        await self._require(principal, manage=True)
        if self.reader is None:
            raise InvalidInputError("La lectura de archivos de márgenes no está disponible")
        if not filename or not filename.strip():
            raise InvalidInputError("El archivo no tiene nombre")
        if not content:
            raise InvalidInputError("El archivo está vacío")
        if len(content) > self.max_upload_bytes:
            raise InvalidInputError(
                f"El archivo supera el máximo de {self.max_upload_bytes // (1024 * 1024)} MB"
            )
        result = self.reader(filename.strip(), content)
        names = await self.repository.supplier_names()
        current = {item.supplier_code: item for item in await self.repository.suppliers()}
        changes: list[SupplierChange] = []
        unknown: list[str] = []
        unchanged = 0
        for row in result.rows:
            if row.supplier_code not in names:
                unknown.append(row.supplier_code)
                continue
            if not row.is_configured:
                # The template lists every supplier: a blank row loads nothing.
                continue
            after = replace(
                row,
                supplier_name=names[row.supplier_code],
                **{name: _quantize(getattr(row, name)) for name in _COMPARED[:4]},
            )
            before = current.get(row.supplier_code)
            if before is not None and all(
                getattr(before, name) == getattr(after, name) for name in _COMPARED
            ):
                unchanged += 1
                continue
            changes.append(SupplierChange(row.supplier_code, after.supplier_name, before, after))
        recompute = None
        if apply and changes:
            recompute = await self.save_suppliers([item.after for item in changes], principal.email)
        return SupplierImportReport(
            applied=apply,
            rows_read=result.rows_read,
            changes=changes,
            unchanged=unchanged,
            unknown_codes=unknown,
            conflicts=list(result.conflicts),
            issues=list(result.issues),
            recompute=recompute,
        )

    async def supplier_template(
        self, principal: Principal
    ) -> tuple[list[SupplierMargin], dict[str, str]]:
        """What the template lists: the stored margins and every commercial supplier."""

        await self._require(principal)
        return await self.repository.suppliers(), await self.repository.supplier_names()

    async def save_suppliers(self, rows: Sequence[SupplierMargin], actor: str) -> RecomputeReport:
        """Store many supplier margins at once (the template import) and recompute."""

        now = datetime.now(UTC)
        current = {item.supplier_code: item for item in await self.repository.suppliers()}
        stamped = [replace(item, updated_by=actor, updated_at=now) for item in rows]
        changes = [
            self._change(
                "proveedor",
                item.supplier_code,
                _supplier_dict(current[item.supplier_code])
                if item.supplier_code in current
                else None,
                _supplier_dict(item),
                actor,
                now,
            )
            for item in stamped
        ]
        await self.repository.save_suppliers(stamped, changes)
        return await self.recompute(actor)

    # --- exceptions ---------------------------------------------------------------------

    async def create_exception(
        self, principal: Principal, data: ExceptionInput
    ) -> tuple[MarginException, RecomputeReport]:
        """Add an exception and recompute."""

        await self._require(principal, manage=True)
        now = datetime.now(UTC)
        fields = await self._validated(data)
        exception = MarginException(
            id=uuid4(),
            is_active=True,
            created_by=principal.email,
            created_at=now,
            updated_by=principal.email,
            updated_at=now,
            **fields,
        )
        change = self._change(
            "excepcion", str(exception.id), None, _exception_dict(exception), principal.email, now
        )
        saved = await self.repository.save_exception(exception, change)
        return saved, await self.recompute(principal.email)

    async def save_sku_exceptions(
        self,
        principal: Principal,
        *,
        supplier_code: str,
        skus: Sequence[str],
        channel: str | None,
        margin: object,
        note: str | None,
        apply: bool = False,
    ) -> SkuExceptionsReport:
        """One condition (channel and margin) over many references of a supplier (2026-12-22).

        Each reference is its own exception, as if written one by one: it is created, or
        updated when an active one has the same supplier, reference and channel. A blank note
        keeps the one it had. The references that are not in the products master, or are not
        the supplier's, are left out with their reason; the others are saved together and the
        products are recomputed once.

        Args:
            principal (Principal): A manager of the module.
            supplier_code (str): The commercial supplier of every reference.
            skus (Sequence[str]): The references, repeated or not, up to :data:`MAX_SKUS`.
            channel (str | None): The channel, or ``None`` for all.
            margin (object): As :attr:`ExceptionInput.margin`.
            note (str | None): Why.
            apply (bool): Save; otherwise only say what would happen.

        Returns:
            SkuExceptionsReport: What happens to each reference.

        Raises:
            InvalidInputError: No references, too many, or a wrong channel or margin.
            NotFoundError: The supplier is not in the commercial master.
        """

        await self._require(principal, manage=True)
        wanted = list(dict.fromkeys(text for sku in skus if (text := _sku(sku))))
        if not wanted:
            raise InvalidInputError("Escribe al menos una referencia")
        if len(wanted) > MAX_SKUS:
            raise InvalidInputError(f"Máximo {MAX_SKUS} referencias a la vez: van {len(wanted)}")
        code = _text(supplier_code)
        if code is None:
            raise InvalidInputError("Una excepción por referencia necesita el proveedor")
        if code not in await self.repository.supplier_names():
            raise NotFoundError(f"El proveedor {code} no está en el maestro comercial")
        channel = _channel(channel)
        parsed = _margin(margin, "Excepción", required=True)
        assert parsed is not None  # required
        text = _text(note)
        products = {normalize(row.key.sku): row.key for row in await self.repository.product_rows()}
        stored = {
            normalize(item.value): item
            for item in await self.repository.exceptions()
            if item.is_active
            and item.scope == "sku"
            and item.supplier_code == code
            and item.channel == channel
        }
        now = datetime.now(UTC)
        items: list[SkuOutcome] = []
        rejected: list[SkuOutcome] = []
        writes: list[tuple[MarginException, RuleChange]] = []
        for sku in wanted:
            product = products.get(normalize(sku))
            if product is None:
                rejected.append(SkuOutcome(sku, reason="No está en el maestro de productos"))
                continue
            if product.supplier_code != code:
                rejected.append(SkuOutcome(sku, reason=f"No es del proveedor {code}"))
                continue
            before = stored.get(normalize(sku))
            if before is None:
                after = MarginException(
                    id=uuid4(),
                    supplier_code=code,
                    scope="sku",
                    value=product.sku,
                    channel=channel,
                    margin=parsed,
                    note=text,
                    is_active=True,
                    created_by=principal.email,
                    created_at=now,
                    updated_by=principal.email,
                    updated_at=now,
                )
                action = SKU_CREATE
            else:
                after = replace(before, margin=parsed, note=text or before.note)
                action = SKU_UNCHANGED if after == before else SKU_UPDATE
                after = replace(after, updated_by=principal.email, updated_at=now)
            items.append(SkuOutcome(product.sku, action, before.margin if before else None))
            if action != SKU_UNCHANGED:
                change = self._change(
                    "excepcion",
                    str(after.id),
                    _exception_dict(before) if before else None,
                    _exception_dict(after),
                    principal.email,
                    now,
                )
                writes.append((after, change))
        recompute = None
        if apply and writes:
            await self.repository.save_exceptions(writes)
            recompute = await self.recompute(principal.email)
        return SkuExceptionsReport(
            applied=apply and bool(items), items=items, rejected=rejected, recompute=recompute
        )

    async def update_exception(
        self, principal: Principal, exception_id: UUID, data: ExceptionInput
    ) -> tuple[MarginException, RecomputeReport]:
        """Change an active exception and recompute."""

        await self._require(principal, manage=True)
        current = await self._active(exception_id)
        now = datetime.now(UTC)
        updated = replace(
            current, updated_by=principal.email, updated_at=now, **await self._validated(data)
        )
        change = self._change(
            "excepcion",
            str(exception_id),
            _exception_dict(current),
            _exception_dict(updated),
            principal.email,
            now,
        )
        saved = await self.repository.save_exception(updated, change)
        return saved, await self.recompute(principal.email)

    async def delete_exception(self, principal: Principal, exception_id: UUID) -> RecomputeReport:
        """Deactivate an exception (it stays in the history) and recompute."""

        await self._require(principal, manage=True)
        current = await self._active(exception_id)
        now = datetime.now(UTC)
        removed = replace(current, is_active=False, updated_by=principal.email, updated_at=now)
        change = self._change(
            "excepcion",
            str(exception_id),
            _exception_dict(current),
            _exception_dict(removed),
            principal.email,
            now,
        )
        await self.repository.save_exception(removed, change)
        return await self.recompute(principal.email)

    async def _active(self, exception_id: UUID) -> MarginException:
        current = await self.repository.get_exception(exception_id)
        if current is None or not current.is_active:
            raise NotFoundError("Excepción no encontrada")
        return current

    async def _validated(self, data: ExceptionInput) -> dict[str, Any]:
        scope = (data.scope or "").strip().lower()
        if scope not in SCOPES:
            raise InvalidInputError(
                f"Tipo de excepción desconocido: usa {', '.join(SCOPE_LABELS.values())}"
            )
        channel = _channel(data.channel)
        value = _text(data.value)
        if value is None:
            raise InvalidInputError(f"Falta el valor de {SCOPE_LABELS[scope].lower()}")
        code = _text(data.supplier_code)
        if scope == "sku" and code is None:
            raise InvalidInputError("Una excepción por referencia necesita el proveedor")
        margin = _margin(data.margin, "Excepción", required=True)
        rows = await self.repository.product_rows()
        if code is not None and code not in await self.repository.supplier_names():
            raise NotFoundError(f"El proveedor {code} no está en el maestro comercial")
        _require_products(rows, scope, value, code)
        return {
            "supplier_code": code,
            "scope": scope,
            "value": value,
            "channel": channel,
            "margin": margin,
            "note": _text(data.note),
        }

    # --- recompute ----------------------------------------------------------------------

    async def recompute_now(self, principal: Principal) -> RecomputeReport:
        """A manager asks for a recompute (the sync and every change already run one)."""

        await self._require(principal, manage=True)
        return await self.recompute(principal.email)

    async def recompute(self, actor: str) -> RecomputeReport:
        """Resolve every product's margins and write those that changed.

        One recompute at a time across processes (the API and the jobs worker): each reads the
        rules after the previous one wrote, so an older result never overwrites a newer one.
        Until the rules are live (:meth:`activate`) nothing is written; the report says what
        would change. Only a recompute that changed something is logged.
        """

        async with self.repository.exclusive():
            live = await self.repository.is_live()
            suppliers = {
                item.supplier_code: item
                for item in await self.repository.suppliers()
                if item.is_configured
            }
            index = ExceptionIndex(await self.repository.exceptions())
            rows = await self.repository.product_rows()
            changed = []
            without_supplier = 0
            for item in rows:
                supplier = suppliers.get(item.key.supplier_code or "")
                if supplier is None and item.is_active:
                    without_supplier += 1
                resolved = resolve(item.key, supplier, index.matches(item.key))
                current_rules = item.rules or dict.fromkeys(PRODUCT_FIELDS)
                if resolved.values != item.values or resolved.rules != current_rules:
                    changed.append((item.key.sku, resolved))
            now = datetime.now(UTC)
            report = RecomputeReport(len(rows), len(changed), without_supplier, applied=live)
            if live and changed:
                await self.repository.write_margins(changed, actor, now)
                await self.repository.log(
                    self._change("recalculo", "productos", None, asdict(report), actor, now)
                )
        return report

    @staticmethod
    def _change(
        entity: str,
        ref: str,
        before: Mapping[str, Any] | None,
        after: Mapping[str, Any] | None,
        actor: str,
        at: datetime,
    ) -> RuleChange:
        return RuleChange(
            id=uuid4(),
            entity=entity,
            ref=ref,
            before=_jsonable(before) if before is not None else None,
            after=_jsonable(after) if after is not None else None,
            actor=actor,
            at=at,
        )


def _scope_value(row: ProductMarginRow, scope: str) -> str | None:
    key = row.key
    return {
        "sku": key.sku,
        "grupo": key.group,
        "subcategoria": key.subcategory,
        "categoria": key.category,
    }[scope]


def _require_products(
    rows: Sequence[ProductMarginRow], scope: str, value: str, supplier_code: str | None
) -> None:
    wanted = normalize(value)
    matching = [item for item in rows if normalize(_scope_value(item, scope)) == wanted]
    if scope == "sku":
        if not matching:
            raise InvalidInputError(f"La referencia {value} no está en el maestro de productos")
        if all(item.key.supplier_code != supplier_code for item in matching):
            raise InvalidInputError(f"La referencia {value} no es del proveedor {supplier_code}")
        return
    label = SCOPE_LABELS[scope].lower()
    if not matching:
        raise InvalidInputError(f"No hay productos con la {label} «{value}»")
    if supplier_code is not None and all(
        item.key.supplier_code != supplier_code for item in matching
    ):
        raise InvalidInputError(
            f"No hay productos del proveedor {supplier_code} con la {label} «{value}»"
        )


def _supplier_dict(item: SupplierMargin) -> dict[str, Any]:
    return {
        "supplier_name": item.supplier_name,
        "food": item.food,
        "mayoristas": item.mayoristas,
        "masivo_food": item.masivo_food,
        "market": item.market,
        "note": item.note,
    }


def _exception_dict(item: MarginException) -> dict[str, Any]:
    return {
        "supplier_code": item.supplier_code,
        "scope": item.scope,
        "value": item.value,
        "channel": item.channel,
        "margin": item.margin,
        "note": item.note,
        "is_active": item.is_active,
    }
