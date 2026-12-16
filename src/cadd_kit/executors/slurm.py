"""Slurm HPC cluster executor (`sbatch`, `squeue`, `sacct`, `scancel`)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from cadd_kit.executors.base import BaseExecutor
from cadd_kit.models import JobRecord, JobSpec, utc_now_iso


class SlurmExecutor(BaseExecutor):
    scheduler_name = "slurm"

    def render_script(self, spec: JobSpec, job_id: str, log_path: str) -> str:
        res = self.merged_resources(spec)
        safe_name = "".join(c if (c.isalnum() or c in "_-") else "_" for c in spec.name)[:40] or "caddjob"
        directives = [
            "#!/usr/bin/env bash",
            f"#SBATCH --job-name={safe_name}",
            f"#SBATCH --nodes={res.nodes}",
            f"#SBATCH --cpus-per-task={res.ncpus}",
            f"#SBATCH --mem={res.mem}",
            f"#SBATCH --time={res.walltime}",
            f"#SBATCH --output={log_path}",
        ]
        if res.ngpus and res.ngpus > 0:
            directives.append(f"#SBATCH --gres=gpu:{res.ngpus}")
        if res.partition:
            directives.append(f"#SBATCH --partition={res.partition}")
        if res.account:
            directives.append(f"#SBATCH --account={res.account}")
        for d in res.extra_directives:
            if d not in directives:
                directives.append(d)

        lines = [
            *directives,
            "set -euo pipefail",
            f"# cadd-agent-kit Slurm job: {job_id} ({spec.name})",
            "",
            *self.render_env_preamble(ngpus=res.ngpus or 0),
            "",
            *self.render_scratch_wrapper(spec.workdir, spec.commands, job_id),
            "",
        ]
        return "\n".join(lines)

    def submit(self, spec: JobSpec, job_id: str, dry_run: bool = False) -> JobRecord:
        workdir = Path(spec.workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        script_path = workdir / f"{job_id}.slurm"
        log_path = workdir / f"{job_id}.slurm.log"

        script = self.render_script(spec, job_id, str(log_path))
        self.write_script(script_path, script)

        sbatch_bin = shutil.which("sbatch")
        if dry_run or sbatch_bin is None:
            meta = dict(spec.metadata)
            if sbatch_bin is None and not dry_run:
                meta["note"] = "sbatch not found on current host; script rendered for Slurm submission."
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
                metadata=meta,
            )

        proc = subprocess.run(
            [sbatch_bin, "--parsable", str(script_path)],
            cwd=str(workdir),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            return JobRecord(
                job_id=job_id,
                name=spec.name,
                kind=spec.kind,
                backend=spec.backend,
                profile_name=self.profile.name,
                scheduler=self.scheduler_name,
                status="failed",
                workdir=str(workdir),
                script_path=str(script_path),
                log_path=str(log_path),
                exit_code=proc.returncode,
                expected_outputs=spec.expected_outputs,
                metadata={**spec.metadata, "sbatch_stderr": proc.stderr.strip()},
            )

        ext_id = proc.stdout.strip().split(";")[0]
        return JobRecord(
            job_id=job_id,
            name=spec.name,
            kind=spec.kind,
            backend=spec.backend,
            profile_name=self.profile.name,
            scheduler=self.scheduler_name,
            status="queued",
            workdir=str(workdir),
            script_path=str(script_path),
            log_path=str(log_path),
            external_id=ext_id,
            expected_outputs=spec.expected_outputs,
            metadata=spec.metadata,
        )

    def status(self, record: JobRecord) -> JobRecord:
        if record.status in ("rendered", "completed", "failed", "cancelled") or not record.external_id:
            return record
        squeue_bin = shutil.which("squeue")
        if squeue_bin:
            proc = subprocess.run(
                [squeue_bin, "-j", record.external_id, "-h", "-o", "%T"],
                capture_output=True,
                text=True,
                check=False,
            )
            state = proc.stdout.strip().upper()
            if state:
                mapping = {
                    "PENDING": "queued",
                    "CONFIGURING": "queued",
                    "RUNNING": "running",
                    "COMPLETING": "running",
                    "COMPLETED": "completed",
                    "FAILED": "failed",
                    "CANCELLED": "cancelled",
                    "TIMEOUT": "failed",
                }
                record.status = mapping.get(state, "unknown")  # type: ignore[assignment]
                record.updated_at = utc_now_iso()
                return record
        sacct_bin = shutil.which("sacct")
        if sacct_bin:
            proc = subprocess.run(
                [sacct_bin, "-j", record.external_id, "-n", "-X", "-o", "State"],
                capture_output=True,
                text=True,
                check=False,
            )
            state = proc.stdout.strip().split()[0].upper() if proc.stdout.strip() else ""
            if state.startswith("COMPLETED"):
                record.status = "completed"
            elif state.startswith(("FAILED", "TIMEOUT", "OUT_OF_MEMORY")):
                record.status = "failed"
            elif state.startswith("CANCELLED"):
                record.status = "cancelled"
            record.updated_at = utc_now_iso()
        return record

    def cancel(self, record: JobRecord) -> JobRecord:
        scancel_bin = shutil.which("scancel")
        if scancel_bin and record.external_id:
            subprocess.run([scancel_bin, record.external_id], capture_output=True, text=True, check=False)
        record.status = "cancelled"
        record.updated_at = utc_now_iso()
        return record
