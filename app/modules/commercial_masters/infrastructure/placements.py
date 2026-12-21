"""Where each reference is set up, read from the data warehouse's inventory.

``consumo.inventario_fecha`` has one row per reference and warehouse with the warehouse's
operation center (``co_bodega``) and SIESA's installation (``instalacion``, where the average
cost is kept); ``consumo.bodegas`` names the installation. A reference counts where it and the
warehouse are active: about 25,000 (reference, center, installation) in 0.2 s (2026-11-24).
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence

from app.core.errors import DependencyUnavailableError
from app.infrastructure.data_provider import DataProviderConnection, DataProviderUnavailable
from app.modules.commercial_masters.domain.price_increases import Placement
from app.modules.commercial_masters.domain.sites import SiteCenter, SiteWarehouse

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# The inventory snapshot is taken a few times a day: an hour per process is fresh enough.
TTL_SECONDS = 3600.0
_cache: dict[str, tuple[float, list[Placement]]] = {}

_QUERY = """
select distinct trim(i.referencia) as referencia, trim(i.co_bodega) as co,
       nullif(trim(i.instalacion), '') as instalacion,
       nullif(trim(i.desc_co_bodega), '') as desc_co,
       nullif(trim(b.desc_instalacion), '') as desc_instalacion
from {schema}.inventario_fecha i
left join {schema}.bodegas b on b.bodega_key = i.bodega_key
where i.producto_activo and i.bodega_activa
  and i.referencia is not null and i.co_bodega is not null
"""

# The regional and warehouse filter of «Cambios de precio» (2026-12-21): the quoter's centers
# and warehouse groups, and the references active in some of them.
_MAIN_CLASSES = ("BP", "BSP")
_SITE_CACHE_SIZE = 64
_site_cache: dict[tuple[str, tuple[str, ...], tuple[str, ...]], tuple[float, frozenset[str]]] = {}

_CENTERS = """
select distinct on (trim(codigo)) trim(codigo) as codigo,
       nullif(trim(descripcion), '') as descripcion,
       nullif(trim(cod_regional), '') as cod_regional,
       nullif(trim(desc_regional), '') as desc_regional
from {schema}.centros_operacion
where estado = 'A' and nullif(trim(codigo), '') is not null
order by trim(codigo), descripcion
"""

_WAREHOUSES = """
select trim(codigo) as codigo, nullif(trim(descripcion), '') as descripcion, trim(co) as co,
       case when trim(clasificacion_bodega) = any($1::text[])
            then trim(clasificacion_bodega) else 'PROMO' end as clase
from {schema}.bodegas
where (trim(clasificacion_bodega) = any($1::text[]) or promocional = 'Si')
  and estado = 'Activo'
order by 3, 4, 1
"""

_SITE_SKUS = """
select distinct trim(i.referencia) as referencia
from {schema}.inventario_fecha i
where i.producto_activo and i.bodega_activa and i.referencia is not null
  and (trim(i.co_bodega) = any($1::text[]) or trim(i.bodega) = any($2::text[]))
"""


class WarehousePlacementSource:
    """The active (reference, operation center, installation) of the inventory."""

    def __init__(
        self, connection: DataProviderConnection, schema: str = "consumo", timeout: float = 30.0
    ) -> None:
        """Create the source.

        Args:
            connection (DataProviderConnection): Read-only warehouse connection.
            schema (str): Consumption schema.
            timeout (float): Seconds for the query.

        Raises:
            ValueError: The schema is not a SQL identifier.
        """

        if not _IDENTIFIER.fullmatch(schema):
            raise ValueError(f"Invalid schema: {schema}")
        self.connection = connection
        self.schema = schema
        self.timeout = timeout

    async def placements(self) -> list[Placement]:
        """Every active placement, kept an hour per process.

        Raises:
            DependencyUnavailableError: The warehouse did not answer.
        """

        cached = _cache.get(self.schema)
        now = time.monotonic()
        if cached is not None and now - cached[0] < TTL_SECONDS:
            return cached[1]
        try:
            rows = await self.connection.fetch(
                _QUERY.format(schema=self.schema), timeout=self.timeout
            )
        except DataProviderUnavailable as exc:
            raise DependencyUnavailableError(
                "No se pudo leer el inventario del DWH para filtrar por C.O. o instalación; "
                "intenta de nuevo en un momento"
            ) from exc
        placements = [
            Placement(
                sku=row["referencia"],
                co=row["co"],
                installation=row["instalacion"],
                co_name=row["desc_co"],
                installation_name=row["desc_instalacion"],
            )
            for row in rows
            if row["referencia"] and row["co"]
        ]
        _cache[self.schema] = (now, placements)
        return placements

    async def sites(self) -> list[SiteCenter]:
        """The active operation centers with their regional and the warehouses SIESA
        classifies for the platform, as the quoter offers them (2026-12-21): main (``BP``),
        spot requests (``BSP``) and promotional (``PROMO``). A warehouse with a main or
        spot-request class is in that group even when it is promotional.

        Raises:
            DependencyUnavailableError: The warehouse did not answer.
        """

        try:
            centers = await self.connection.fetch(
                _CENTERS.format(schema=self.schema), timeout=self.timeout
            )
            warehouses = await self.connection.fetch(
                _WAREHOUSES.format(schema=self.schema),
                list(_MAIN_CLASSES),
                timeout=self.timeout,
            )
        except DataProviderUnavailable as exc:
            raise DependencyUnavailableError(
                "No se pudieron leer los C.O. y bodegas del DWH; intenta de nuevo en un momento"
            ) from exc
        by_center: dict[str, list[SiteWarehouse]] = {}
        for row in warehouses:
            if row["codigo"] and row["co"]:
                by_center.setdefault(row["co"], []).append(
                    SiteWarehouse(row["codigo"], row["descripcion"], row["clase"])
                )
        return [
            SiteCenter(
                code=row["codigo"],
                name=row["descripcion"],
                regional_code=row["cod_regional"],
                regional_name=row["desc_regional"],
                warehouses=tuple(by_center.get(row["codigo"], ())),
            )
            for row in centers
            if row["codigo"]
        ]

    async def site_skus(self, centers: Sequence[str], warehouses: Sequence[str]) -> frozenset[str]:
        """The references active in any active warehouse of ``centers`` or in ``warehouses``
        (by code), kept an hour per process.

        Raises:
            DependencyUnavailableError: The warehouse did not answer.
        """

        key = (self.schema, tuple(sorted(centers)), tuple(sorted(warehouses)))
        cached = _site_cache.get(key)
        now = time.monotonic()
        if cached is not None and now - cached[0] < TTL_SECONDS:
            return cached[1]
        if not centers and not warehouses:
            return frozenset()
        try:
            rows = await self.connection.fetch(
                _SITE_SKUS.format(schema=self.schema),
                list(key[1]),
                list(key[2]),
                timeout=self.timeout,
            )
        except DataProviderUnavailable as exc:
            raise DependencyUnavailableError(
                "No se pudo leer el inventario del DWH para filtrar por regional y bodegas; "
                "intenta de nuevo en un momento"
            ) from exc
        skus = frozenset(row["referencia"] for row in rows if row["referencia"])
        if len(_site_cache) >= _SITE_CACHE_SIZE:
            _site_cache.pop(next(iter(_site_cache)))
        _site_cache[key] = (now, skus)
        return skus


__all__ = ["WarehousePlacementSource"]
