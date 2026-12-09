"""Costos tests share no values in force: «Ajuste de criterios» keeps them per process."""

from __future__ import annotations

import pytest

from app.modules.cost_settings.application.service import clear_cache as clear_cost_rules
from app.modules.costs.application.settings import clear_cache


@pytest.fixture(autouse=True)
def _no_settings_cache():
    clear_cache()
    clear_cost_rules()
    yield
    clear_cache()
    clear_cost_rules()
