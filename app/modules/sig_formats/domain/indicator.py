"""The waste indicator P.34.F.03, out of the weighings of P.34.F.01 and P.34.F.02.

Nobody fills it: each weighed residue adds its kg to its date, site and area of origin, so a new
weighing or a voided one changes the indicator at once. The categories are the sheet's (V1):

- Organics add to «Total Residuos No Aprovechables» and with them to the landfill indicator
  (decision of 2026-12-24, as the sheet).
- Especiales and químicos líquidos add to the total generated but to none of the four indicators;
  their share is given apart, so the difference with 100 % is seen.
- The indicators of a period are over its total kg, not the average of the days the sheet took.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Any

NON_HAZARDOUS = "P.34.F.01"
HAZARDOUS = "P.34.F.02"

RECYCLABLE = "aprovechable"
NOT_RECYCLABLE = "no_aprovechable"
ORGANIC = "organico"
SANITARY = "biosanitario"
SPECIAL = "especiales"
CHEMICAL = "quimicos"
ELECTRONIC = "raee"
CATEGORIES = (RECYCLABLE, NOT_RECYCLABLE, ORGANIC, SANITARY, SPECIAL, CHEMICAL, ELECTRONIC)

# P.34.F.01 says the classification of each residue. Cartuchos and tóner are not recyclable in
# the lists of the indicator's sheet.
_BY_CLASSIFICATION = {
    "Aprovechable (AP)": RECYCLABLE,
    "Orgánico aprovechable (OA)": ORGANIC,
    "No aprovechable (NA)": NOT_RECYCLABLE,
    "Cartucho / tóner (C/T)": NOT_RECYCLABLE,
}
# P.34.F.02 says the residue, and its conventions the category.
_BY_RESIDUE = {
    "Residuos del botiquín (RB)": SANITARY,
    "Acondicionamiento secundario (AS)": SPECIAL,
    "Escombros (ES)": SPECIAL,
    "Gran volumen (GV)": SPECIAL,
    "Madera (MA)": SPECIAL,
    "Aceites (ACE)": CHEMICAL,
    "Ácidos (ACI)": CHEMICAL,
    "ACPM": CHEMICAL,
    "Aerosoles (AE)": CHEMICAL,
    "Disolventes (DI)": CHEMICAL,
    "Pinturas (PI)": CHEMICAL,
    "Aparatos eléctricos y electrónicos (AEE)": ELECTRONIC,
    "Baterías (BA)": ELECTRONIC,
    "Bombillos ahorradores (BA)": ELECTRONIC,
    "Bombillos de mercurio (BM)": ELECTRONIC,
    "Bombillos incandescentes": ELECTRONIC,
    "Lámparas fluorescentes (LF)": ELECTRONIC,
    "Pilas (PI)": ELECTRONIC,
}
_ZERO = Decimal(0)


@dataclass(frozen=True)
class Figures:
    """Kg by category and what the sheet computes from them."""

    kg: Mapping[str, Decimal] = field(default_factory=dict)

    def of(self, *categories: str) -> Decimal:
        return sum((self.kg.get(category, _ZERO) for category in categories), _ZERO)

    @property
    def not_recyclable_total(self) -> Decimal:
        return self.of(NOT_RECYCLABLE, ORGANIC)

    @property
    def non_hazardous_total(self) -> Decimal:
        return self.of(RECYCLABLE, NOT_RECYCLABLE, ORGANIC)

    @property
    def special_chemical_total(self) -> Decimal:
        return self.of(SPECIAL, CHEMICAL)

    @property
    def other_hazardous_total(self) -> Decimal:
        return self.of(SPECIAL, CHEMICAL, ELECTRONIC)

    @property
    def total(self) -> Decimal:
        return self.of(*CATEGORIES)

    def share(self, kg: Decimal) -> Decimal | None:
        """The percentage of ``kg`` over the total generated; ``None`` without any."""

        total = self.total
        return (kg * 100 / total).quantize(Decimal("0.01")) if total else None

    @property
    def incineration(self) -> Decimal | None:
        return self.share(self.of(SANITARY))

    @property
    def recycling(self) -> Decimal | None:
        return self.share(self.of(RECYCLABLE))

    @property
    def landfill(self) -> Decimal | None:
        return self.share(self.not_recyclable_total)

    @property
    def other_system(self) -> Decimal | None:
        return self.share(self.of(ELECTRONIC))

    @property
    def without_indicator(self) -> Decimal | None:
        return self.share(self.special_chemical_total)


@dataclass(frozen=True)
class IndicatorRow:
    """A line of the sheet: a date, a site and an area of origin."""

    day: date
    site: str | None
    area: str | None
    figures: Figures
    # The residues weighed, by category (the sheet names them next to their kg).
    residues: Mapping[str, tuple[str, ...]]


@dataclass(frozen=True)
class Weighing:
    """One residue weighed in an inspection of either format."""

    day: date
    site: str | None
    area: str | None
    residue: str | None
    category: str | None
    kg: Decimal


@dataclass(frozen=True)
class Indicator:
    totals: Figures
    months: tuple[tuple[str, Figures], ...]
    sites: tuple[tuple[str | None, Figures], ...]
    rows: tuple[IndicatorRow, ...]
    # Kg of a historical workbook whose residue could not be told: in no figure until corrected.
    unclassified_kg: Decimal


def weighings(
    code: str, day: date, site: str | None, sections: Mapping[str, Any]
) -> list[Weighing]:
    """The residues of an inspection of P.34.F.01 or P.34.F.02.

    Args:
        code (str): The format it was filled with.
        day (date): When.
        site (str | None): The sede.
        sections (Mapping[str, Any]): Its answers.

    Returns:
        list[Weighing]: One per row with a weight.
    """

    found = []
    for row in sections.get("residuos", []):
        if row.get("peso_kg") is None:
            continue
        category = (
            _BY_CLASSIFICATION.get(row.get("clasificacion"))
            if code == NON_HAZARDOUS
            else _BY_RESIDUE.get(row.get("residuo"))
        )
        found.append(
            Weighing(
                day=day,
                site=site,
                area=row.get("area"),
                residue=row.get("residuo"),
                category=category,
                kg=Decimal(str(row["peso_kg"])),
            )
        )
    return found


def _figures(items: Iterable[Weighing]) -> Figures:
    kg: dict[str, Decimal] = defaultdict(Decimal)
    for item in items:
        if item.category is not None:
            kg[item.category] += item.kg
    return Figures(dict(kg))


def _grouped(items: Iterable[Weighing], key) -> dict[Any, list[Weighing]]:
    groups: dict[Any, list[Weighing]] = defaultdict(list)
    for item in items:
        groups[key(item)].append(item)
    return groups


def _row(day: date, site: str | None, area: str | None, items: list[Weighing]) -> IndicatorRow:
    residues: dict[str, tuple[str, ...]] = {}
    for item in items:
        named = residues.get(item.category, ())
        if item.residue and item.residue not in named:
            residues[item.category] = (*named, item.residue)
    return IndicatorRow(day, site, area, _figures(items), residues)


def build_indicator(items: Iterable[Weighing]) -> Indicator:
    """The indicator of a set of weighings.

    Args:
        items (Iterable[Weighing]): The weighings of the period.

    Returns:
        Indicator: Totals, by month, by site and one row per date, site and area.
    """

    every = list(items)
    known = [item for item in every if item.category is not None]
    rows = [
        _row(day, site, area, group)
        for (day, site, area), group in _grouped(
            known, lambda item: (item.day, item.site, item.area)
        ).items()
    ]
    rows.sort(key=lambda row: (row.day, row.site or "", row.area or ""))
    months = _grouped(known, lambda item: f"{item.day:%Y-%m}")
    sites = _grouped(known, lambda item: item.site)
    return Indicator(
        totals=_figures(known),
        months=tuple((month, _figures(months[month])) for month in sorted(months)),
        sites=tuple((site, _figures(sites[site])) for site in sorted(sites, key=lambda s: s or "")),
        rows=tuple(rows),
        unclassified_kg=sum((item.kg for item in every if item.category is None), _ZERO),
    )


def one_row_per_day(rows: Iterable[IndicatorRow]) -> list[IndicatorRow]:
    """The areas of a date and site in one row, when the sheet has no room for one each."""

    merged: dict[tuple[date, str | None], IndicatorRow] = {}
    for row in rows:
        key = (row.day, row.site)
        before = merged.get(key)
        if before is None:
            merged[key] = row
            continue
        kg = {c: before.figures.of(c) + row.figures.of(c) for c in CATEGORIES}
        residues = {
            c: tuple(dict.fromkeys((*before.residues.get(c, ()), *row.residues.get(c, ()))))
            for c in {*before.residues, *row.residues}
        }
        areas = [area for area in (before.area, row.area) if area]
        merged[key] = replace(
            before, area=", ".join(areas) or None, figures=Figures(kg), residues=residues
        )
    return list(merged.values())
