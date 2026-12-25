from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    # Die Integration aus diesem Repo statt der Beispiel-Integrationen des Testpakets laden
    import custom_components

    ours = str(Path(__file__).resolve().parents[2] / "custom_components")
    if ours not in custom_components.__path__:
        custom_components.__path__.insert(0, ours)
    yield
