from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
import json

import pandas as pd
from pydantic import BaseModel


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def write_json(path: Path, payload: object) -> None:
    ensure_parent(path)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False, default=str)


def read_json(path: Path) -> object:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def write_models_json(path: Path, models: Iterable[BaseModel]) -> None:
    write_json(path, [model.model_dump(mode="json") for model in models])


def append_parquet(path: Path, rows: list[dict]) -> pd.DataFrame:
    ensure_parent(path)
    new_df = pd.DataFrame(rows)
    if path.exists():
        existing = pd.read_parquet(path)
        combined = pd.concat([existing, new_df], ignore_index=True)
    else:
        combined = new_df
    combined.to_parquet(path, index=False)
    return combined

