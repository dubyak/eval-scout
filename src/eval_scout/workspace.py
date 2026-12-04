"""Read and write typed artifacts under <repo>/.eval-scout/."""

from __future__ import annotations

import json
from pathlib import Path

from eval_scout.types import from_dict, to_dict


class Workspace:
    def __init__(self, repo: str | Path):
        self.repo = Path(repo).resolve()
        if not self.repo.is_dir():
            raise ValueError(f"Repository does not exist: {self.repo}")
        self.root = self.repo / ".eval-scout"

    def path(self, name: str) -> Path:
        if Path(name).name != name or name in {"", ".", ".."}:
            raise ValueError("Artifact name must be a plain filename")
        return self.root / name

    def read_json(self, name: str) -> object:
        text = self.path(name).read_text(encoding="utf-8")
        return json.loads(text)

    def read_jsonl(self, name: str) -> list[dict]:
        path = self.path(name)
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def load(self, name: str, model: type):
        path = self.path(name)
        if not path.exists():
            raise FileNotFoundError(path)
        if path.suffix == ".jsonl":
            return [from_dict(model, row) for row in self.read_jsonl(name)]
        data = self.read_json(name)
        if isinstance(data, list):
            return [from_dict(model, row) for row in data]
        return from_dict(model, data)

    def optional(self, name: str, model: type, default=None):
        if not self.path(name).exists():
            return [] if default is None else default
        return self.load(name, model)

    def write(self, name: str, records) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.path(name)
        if name.endswith(".jsonl"):
            if not isinstance(records, list):
                raise ValueError("JSONL artifacts must be a list")
            text = "".join(
                json.dumps(to_dict(item), sort_keys=True, ensure_ascii=True) + "\n"
                for item in records
            )
        else:
            payload = to_dict(records)
            text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
        target.write_text(text, encoding="utf-8")
        return target

    def write_text(self, name: str, text: str) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.path(name)
        target.write_text(text, encoding="utf-8")
        return target

    def exists(self, name: str) -> bool:
        return self.path(name).exists()

    @property
    def cache_dir(self) -> Path:
        return self.root / ".cache"

    def cache_get(self, key: str) -> object | None:
        safe = "".join(ch for ch in key if ch.isalnum() or ch in {"-", "_"})
        if not safe:
            return None
        target = self.cache_dir / f"{safe}.json"
        if not target.exists():
            return None
        try:
            return json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def cache_set(self, key: str, value: object) -> Path:
        safe = "".join(ch for ch in key if ch.isalnum() or ch in {"-", "_"})
        if not safe:
            raise ValueError("Invalid cache key")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        target = self.cache_dir / f"{safe}.json"
        target.write_text(
            json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )
        return target
