from importlib import import_module

import pytest
from fastapi.testclient import TestClient

from cashbridge_ml.api.app import app
from cashbridge_ml.model import build_classifier


@pytest.mark.parametrize(
    "module",
    ["pandas", "numpy", "sklearn", "rapidfuzz.fuzz", "matplotlib.pyplot", "joblib"],
)
def test_scientific_dependency_imports(module):
    import_module(module)


def test_classifier_uses_cpu():
    assert build_classifier().get_params()["device"] == "cpu"


def test_health_endpoint():
    with TestClient(app) as client:
        response = client.get("/ml/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
