"""The definitions of the formats and the check of a filled inspection."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from app.core.errors import InvalidInputError
from app.modules.sig_formats.domain.definition import check, parse_definition, subject_of
from tests.modules.sig_formats.conftest import (
    DEFINITIONS,
    ENVIRONMENTAL_FORMATS,
    FORMATS,
    load_definition,
)
from tests.modules.sig_formats.samples import sample

EVERY_FORMAT = FORMATS + ENVIRONMENTAL_FORMATS


def test_every_shipped_definition_is_well_formed_and_named_after_its_file() -> None:
    files = sorted(path.name for path in DEFINITIONS.glob("*.json"))
    assert files == sorted(f"{code}_v{version}.json" for code, _, _, version in EVERY_FORMAT)
    for path in DEFINITIONS.glob("*.json"):
        raw = json.loads(path.read_text(encoding="utf-8"))
        definition = parse_definition(raw)
        assert path.name == f"{definition.code}_v{definition.version}.json"
        assert definition.sections or definition.sources


@pytest.mark.parametrize(
    ("code", "version"), [(code, v) for code, _, _, v in EVERY_FORMAT if code != "P.34.F.03"]
)
def test_a_complete_filling_passes(code: str, version: str) -> None:
    definition = load_definition(code, version)
    header, sections = sample(definition)
    checked = check(definition, header, sections)
    # The waste sheets weigh, they do not rate: no answer counts for compliance.
    assert checked.stats.answered > 0 or any(checked.sections.values())
    assert checked.header.keys() == header.keys()


def test_a_missing_answer_an_unknown_key_and_a_wrong_value_are_refused() -> None:
    definition = load_definition("P.26.F.06", "02")
    header, sections = sample(definition)
    del sections["locativo"]["pisos"]
    sections["electricas"]["inventado"] = {"value": "SI"}
    sections["emergencias"]["extintor"]["value"] = "TALVEZ"
    with pytest.raises(InvalidInputError) as raised:
        check(definition, header, sections)
    message = str(raised.value)
    assert "Los pisos" in message and "es obligatorio" in message
    assert "inventado" in message
    assert "debe ser SI, NO, NA" in message


def test_answers_are_normalized_and_scored_without_not_applicable() -> None:
    definition = load_definition("P.26.F.07", "02")
    header, sections = sample(definition)
    answers = {item: {"value": "c"} for item in sections["techos"]}
    answers["1_1"] = {"value": "No cumple", "observacion": "  Hongos   en  la  esquina "}
    answers["1_2"] = {"value": "na"}
    checked = check(definition, header, {"techos": answers})
    assert checked.sections["techos"]["1_1"] == {
        "value": "NC",
        "observacion": "Hongos en la esquina",
    }
    assert checked.sections["techos"]["1_2"] == {"value": "NA"}
    # 9 meet, 1 fails, 1 does not apply: 9 / 10.
    assert (checked.stats.ok, checked.stats.bad, checked.stats.na) == (9, 1, 1)
    assert checked.stats.score == Decimal("90.00")


def test_a_table_needs_its_rows_and_a_historical_load_does_not() -> None:
    definition = load_definition("P.26.F.03", "03")
    header, _ = sample(definition)
    with pytest.raises(InvalidInputError, match="al menos 1"):
        check(definition, header, {"personal": []})
    loose = check(definition, {}, {"personal": [{"nombre": "Ana"}]}, strict=False)
    assert loose.sections["personal"] == [{"nombre": "Ana"}]
    assert loose.stats.score is None


def test_dates_months_and_numbers_keep_their_type() -> None:
    definition = load_definition("P.26.F.04", "02")
    header, sections = sample(definition)
    header["mes"] = "2026-13"
    sections["equipos"]["2_1"]["fm"] = "ayer"
    with pytest.raises(InvalidInputError) as raised:
        check(definition, header, sections)
    assert "AAAA-MM" in str(raised.value) and "AAAA-MM-DD" in str(raised.value)

    forklift = load_definition("P.26.F.05", "3")
    header, sections = sample(forklift)
    sections["cabina"]["horometro_final"] = {"value": "1300,5"}
    checked = check(forklift, header, sections)
    assert checked.sections["cabina"]["horometro_final"] == {"value": 1300.5}


def test_the_subject_names_what_was_inspected() -> None:
    definition = load_definition("P.26.F.05", "3")
    assert subject_of(definition, {"serial": "SN-1", "turno": "1er turno"}) == "SN-1 · 1er turno"
    assert subject_of(definition, {}) is None
