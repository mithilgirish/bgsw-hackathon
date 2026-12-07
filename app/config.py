import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS = ROOT / "contracts"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    data_dir: Path = ROOT / "data" / "raw" / "hadoop_loghub"
    artifacts_dir: Path = ROOT / "data" / "artifacts"
    processed_dir: Path = ROOT / "data" / "processed"
    cors_origins: str = "http://localhost:3000"
    llm_mode: Literal["auto", "local_only", "template_only"] = "auto"
    use_jev: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def contract(name: str):
    return json.loads((CONTRACTS / name).read_text())
