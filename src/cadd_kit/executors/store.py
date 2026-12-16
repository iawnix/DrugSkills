"""Persistent JSON store for tracking asynchronous compute jobs."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from cadd_kit.models import JobRecord, utc_now_iso


class JobStore:
    def __init__(self, state_dir: str | Path | None = None) -> None:
        base = state_dir or os.environ.get("CADD_KIT_STATE_DIR") or (Path.cwd() / ".cadd_jobs")
        self.state_dir = Path(base)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.state_dir / "jobs.json"

    def _load_all(self) -> dict[str, dict]:
        if not self.index_path.exists():
            return {}
        try:
            return json.loads(self.index_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_all(self, data: dict[str, dict]) -> None:
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.index_path)

    @staticmethod
    def new_job_id(prefix: str = "job") -> str:
        safe = "".join(ch if ch.isalnum() else "_" for ch in prefix)[:18].strip("_") or "job"
        return f"{safe}_{uuid.uuid4().hex[:8]}"

    def put(self, record: JobRecord) -> JobRecord:
        record.updated_at = utc_now_iso()
        data = self._load_all()
        data[record.job_id] = record.model_dump(mode="json")
        self._save_all(data)
        return record

    def get(self, job_id: str) -> JobRecord | None:
        data = self._load_all()
        raw = data.get(job_id)
        return JobRecord.model_validate(raw) if raw else None

    def list_jobs(self, limit: int = 50, kind: str | None = None) -> list[JobRecord]:
        data = self._load_all()
        records = [JobRecord.model_validate(v) for v in data.values()]
        if kind:
            records = [r for r in records if r.kind == kind]
        records.sort(key=lambda r: r.created_at, reverse=True)
        return records[:limit]
