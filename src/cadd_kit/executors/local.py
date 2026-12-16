"""Local workstation executor with background PID and exit-code tracking."""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
from pathlib import Path

from cadd_kit.executors.base import BaseExecutor
from cadd_kit.models import JobRecord, JobSpec, utc_now_iso


class LocalExecutor(BaseExecutor):
    scheduler_name = "local"

    def render_script(self, spec: JobSpec, job_id: str, log_path: str) -> str:
        exit_file = str(Path(spec.workdir) / f".{job_id}.exitcode")
        lines = [
            "#!/usr/bin/env bash",
            "set -euo pipefail",
            f"# cadd-agent-kit local job: {job_id} ({spec.name})",
            f"EXIT_FILE={shlex.quote(exit_file)}",
            'record_exit() { echo "$?" > "${EXIT_FILE}"; }',
            "trap record_exit EXIT",
            "",
            *self.render_env_preamble(ngpus=self.merged_resources(spec).ngpus or 0),
            "",
            *self.render_scratch_wrapper(spec.workdir, spec.commands, job_id),
            "",
        ]
        return "\n".join(lines)

    def submit(
        self,
        spec: JobSpec,
        job_id: str,
        dry_run: bool = False,
        wait: bool = False,
    ) -> JobRecord:
        workdir = Path(spec.workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        script_path = workdir / f"{job_id}.sh"
        log_path = workdir / f"{job_id}.log"
        exit_file = workdir / f".{job_id}.exitcode"
        if exit_file.exists():
            exit_file.unlink()

        script = self.render_script(spec, job_id, str(log_path))
        self.write_script(script_path, script)

        if dry_run:
            return JobRecord(
                job_id=job_id,
                name=spec.name,
                kind=spec.kind,
                backend=spec.backend,
                profile_name=self.profile.name,
                scheduler=self.scheduler_name,
                status="rendered",
                workdir=str(workdir),
                script_path=str(script_path),
                log_path=str(log_path),
                expected_outputs=spec.expected_outputs,
                metadata=spec.metadata,
            )

        with open(log_path, "w", encoding="utf-8") as log_f:
            if wait:
                proc = subprocess.run(
                    ["bash", str(script_path)],
                    cwd=str(workdir),
                    stdout=log_f,
                    stderr=subprocess.STDOUT,
                    check=False,
                )
                return JobRecord(
                    job_id=job_id,
                    name=spec.name,
                    kind=spec.kind,
                    backend=spec.backend,
                    profile_name=self.profile.name,
                    scheduler=self.scheduler_name,
                    status="completed" if proc.returncode == 0 else "failed",
                    workdir=str(workdir),
                    script_path=str(script_path),
                    log_path=str(log_path),
                    exit_code=proc.returncode,
                    expected_outputs=spec.expected_outputs,
                    metadata=spec.metadata,
                )

            proc = subprocess.Popen(
                ["bash", str(script_path)],
                cwd=str(workdir),
                stdout=log_f,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

        return JobRecord(
            job_id=job_id,
            name=spec.name,
            kind=spec.kind,
            backend=spec.backend,
            profile_name=self.profile.name,
            scheduler=self.scheduler_name,
            status="running",
            workdir=str(workdir),
            script_path=str(script_path),
            log_path=str(log_path),
            pid=proc.pid,
            expected_outputs=spec.expected_outputs,
            metadata=spec.metadata,
        )

    def status(self, record: JobRecord) -> JobRecord:
        if record.status in ("rendered", "completed", "failed", "cancelled"):
            return record

        exit_file = Path(record.workdir) / f".{record.job_id}.exitcode"
        if exit_file.exists():
            try:
                code = int(exit_file.read_text(encoding="utf-8").strip())
            except Exception:
                code = 1
            record.exit_code = code
            record.status = "completed" if code == 0 else "failed"
            record.updated_at = utc_now_iso()
            return record

        if record.pid is not None:
            try:
                os.kill(record.pid, 0)
                record.status = "running"
            except OSError:
                record.status = "unknown"
            record.updated_at = utc_now_iso()
        return record

    def cancel(self, record: JobRecord) -> JobRecord:
        if record.pid is not None:
            try:
                os.killpg(os.getpgid(record.pid), signal.SIGTERM)
            except OSError:
                pass
        record.status = "cancelled"
        record.updated_at = utc_now_iso()
        return record
