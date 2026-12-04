"""The boxes of the P.06.F.04 V1 on the OM: «Causa de la OM» and «Acción tomada»."""

from types import SimpleNamespace

import pytest

from app.core.errors import InvalidInputError
from app.modules.pqrsf.domain.improvement import (
    CAUSE_OM_CAUSE,
    OM_ACTIONS,
    OM_CAUSES,
    clean_actions,
    clean_om_cause,
    suggested_om_cause,
)


def test_the_format_has_its_eleven_causes_and_three_actions() -> None:
    assert len(OM_CAUSES) == 11
    assert list(OM_ACTIONS) == [
        "rechazo_materia_prima",
        "servicio_no_conforme",
        "comunicacion_ejecutivo",
    ]
    # Every suggestion points at a box of the format.
    assert set(CAUSE_OM_CAUSE.values()) <= OM_CAUSES.keys()


def test_the_case_cause_suggests_the_om_cause() -> None:
    case = SimpleNamespace(cause_ref=SimpleNamespace(code="contaminacion_cruzada"))

    assert suggested_om_cause(case) == "transporte"
    assert suggested_om_cause(SimpleNamespace(cause_ref=None)) is None
    assert suggested_om_cause(SimpleNamespace(cause_ref=SimpleNamespace(code="otro"))) is None


def test_the_boxes_are_validated_and_kept_in_the_format_order() -> None:
    assert clean_om_cause(" normativo ") == "normativo"
    assert clean_om_cause("") is None
    assert clean_actions(["comunicacion_ejecutivo", "rechazo_materia_prima", " "]) == [
        "rechazo_materia_prima",
        "comunicacion_ejecutivo",
    ]
    with pytest.raises(InvalidInputError, match="causa de la OM"):
        clean_om_cause("inventada")
    with pytest.raises(InvalidInputError, match="Acción tomada"):
        clean_actions(["llamar"])
