"""Regenerate what the frontend consumes: contracts/api.ts and contracts/mock_results.json.

    python -m scripts.export_contracts

The mock is a real disk_full run made with the LLM switched off, so it needs the dataset in data/.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel

from app import orchestrator
from app.config import get_settings
from contracts import schemas

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"


def ts_type(node: dict) -> str:
    if "$ref" in node:
        return node["$ref"].rsplit("/", 1)[-1]
    if "anyOf" in node:
        return " | ".join(ts_type(part) for part in node["anyOf"])
    if "const" in node:
        return json.dumps(node["const"])
    if "enum" in node:
        return " | ".join(json.dumps(v) for v in node["enum"])
    kind = node.get("type")
    if kind == "array":
        inner = ts_type(node["items"])
        return f"({inner})[]" if "|" in inner else f"{inner}[]"
    if kind == "object":
        values = node.get("additionalProperties")
        return f"Record<string, {ts_type(values) if isinstance(values, dict) else 'unknown'}>"
    return {"string": "string", "integer": "number", "number": "number", "boolean": "boolean", "null": "null"}.get(kind, "unknown")


def typescript() -> str:
    definitions: dict[str, dict] = {}
    for name in dir(schemas):
        model = getattr(schemas, name)
        if isinstance(model, type) and issubclass(model, BaseModel) and model.__module__ == schemas.__name__:
            schema = model.model_json_schema(mode="serialization", ref_template="#/$defs/{model}")
            definitions.update(schema.pop("$defs", {}))
            definitions[name] = schema
    lines = ["// GENERATED from contracts/schemas.py by scripts/export_contracts.py. Do not edit by hand.", ""]
    for name, schema in sorted(definitions.items()):
        lines.append(f"export interface {name} {{")
        lines += [f"  {field}: {ts_type(node)};" for field, node in schema["properties"].items()]
        lines += ["}", ""]
    return "\n".join(lines)


async def mock_result() -> dict:
    settings = get_settings()
    with TemporaryDirectory() as temporary:  # keep the real cache untouched
        data = Path(temporary) / "data"
        data.mkdir()
        for name in ("raw", "hadoop_loghub"):
            _link_or_copy(settings.data_dir / name, data / name)
        offline = replace(settings, data_dir=data, llm_api_key="", ollama_base_url="")
        result, _ = await orchestrator.run_pipeline("0" * 32, "disk_full", None, "benchmark", False, offline,
                                                    lambda event: None)
    return result


def _link_or_copy(source: Path, target: Path) -> None:
    import shutil

    app = "application_1445182159119_0004"
    if source.name == "raw":  # only the demo application is needed
        shutil.copytree(source / "Hadoop" / app, target / "Hadoop" / app)
    else:
        shutil.copytree(source, target)


def main() -> None:
    (CONTRACTS / "api.ts").write_text(typescript(), encoding="utf-8")
    result = asyncio.run(mock_result())
    (CONTRACTS / "mock_results.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("wrote contracts/api.ts and contracts/mock_results.json")


if __name__ == "__main__":
    main()
