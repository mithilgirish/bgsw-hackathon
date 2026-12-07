import json
import re
from pathlib import Path

import yaml

from contracts import schemas

ROOT = Path(__file__).resolve().parent.parent


def test_mock_matches_the_schema_and_the_frontend_copy():
    mock = (ROOT / "contracts/mock_results.json").read_text()
    schemas.ResultPayload.model_validate_json(mock)
    assert (ROOT / "frontend/lib/mock_results.json").read_text() == mock


def test_typescript_mirrors_every_model_field():
    typescript = (ROOT / "frontend/types/contracts.ts").read_text()
    for name, model in vars(schemas).items():
        if not (isinstance(model, type) and issubclass(model, schemas.Model)):
            continue
        if model is schemas.Model or name == "ErrorBody":
            continue
        block = re.search(rf"interface {name} \{{(.*?)\n\}}", typescript, re.S)
        assert block, f"{name} missing from contracts.ts"
        fields = set(re.findall(r"^  (\w+)\??:", block[1], re.M))
        assert fields == set(model.model_fields), name


def test_runbooks_and_demo_split():
    for runbook in yaml.safe_load((ROOT / "contracts/runbooks.yaml").read_text()):
        assert runbook["requires_approval"] is True
    scenarios = json.loads((ROOT / "contracts/scenarios.json").read_text())
    splits = json.loads((ROOT / "contracts/splits.json").read_text())
    assert {s["application_id"] for s in scenarios} == set(splits["demo"])
