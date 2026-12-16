"""PBS Pro / Torque HPC cluster executor (`qsub`, `qstat`, `qdel`)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from cadd_kit.executors.base import BaseExecutor
from cadd_kit.models import JobRecord, JobSpec, utc_now_iso


class PBSExecutor(BaseExecutor):
    scheduler_name = "pbs"

    def render_script(self, spec: JobSpec, job_id: str, log_path: str) -> str:
        res = self.merged_resources(spec)
        safe_name = "".join(c if (c.isalnum() or c in "_-") else "_" for c in spec.name)[:15] or "caddjob"
        select_parts = [f"select={res.nodes}", f"ncpus={res.ncpus}"]
        if res.ngpus is not None:
            select_parts.append(f"ngpus={res.ngpus}")
        if res.mem:
            select_parts.append(f"mem={res.mem}")
        if res.host:
            select_parts.append(f"host={res.host}")

        directives = [
            "#!/usr/bin/env bash",
            f"#PBS -N {safe_name}",
            f"#PBS -l {':'.join(select_parts)}",
            f"#PBS -l walltime={res.walltime}",
            f"#PBS -o {log_path}",
            "#PBS -j oe",
        ]
        if res.queue:
            directives.append(f"#PBS -q {res.queue}")
        if res.account:
            directives.append(f"#PBS -A {res.account}")
        for d in res.extra_directives:
            if d not in directives:
                directives.append(d)

        lines = [
            *directives,
            "set -euo pipefail",
            f"# cadd-agent-kit PBS job: {job_id} ({spec.name})",
            'cd "${PBS_O_WORKDIR:-' + spec.workdir + '}"',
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
        script_path = workdir / f"{job_id}.pbs"
        log_path = workdir / f"{job_id}.pbs.log"

        script = self.render_script(spec, job_id, str(log_path))
        self.write_script(script_path, script)

        qsub_bin = shutil.which("qsub")
        if dry_run or qsub_bin is None:
            meta = dict(spec.metadata)
            if qsub_bin is None and not dry_run:
                meta["note"] = "qsub not found on current host; script rendered for cluster submission."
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
            [qsub_bin, str(script_path)],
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
                metadata={**spec.metadata, "qsub_stderr": proc.stderr.strip()},
            )

        ext_id = proc.stdout.strip().splitlines()[-1].strip()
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
        qstat_bin = shutil.which("qstat")
        if not qstat_bin:
            return record
        proc = subprocess.run(
            [qstat_bin, "-f", record.external_id],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            # Job no longer in active queue: check expected outputs
            if record.expected_outputs and all(Path(p).exists() for p in record.expected_outputs):
                record.status = "completed"
            else:
                record.status = "unknown"
            record.updated_at = utc_now_iso()
            return record

        state = None
        for line in proc.stdout.splitlines():
            if "job_state =" in line:
                state = line.split("=")[-1].strip()
                break
        mapping = {"Q": "queued", "W": "queued", "H": "queued", "R": "running", "E": "running", "C": "completed", "F": "completed"}
        record.status = mapping.get(state or "", "unknown")  # type: ignore[assignment]
        record.updated_at = utc_now_iso()
        return record

    def cancel(self, record: JobRecord) -> JobRecord:
        qdel_bin = shutil.which("qdel")
        if qdel_bin and record.external_id:
            subprocess.run([qdel_bin, record.external_id], capture_output=True, text=True, check=False)
        record.status = "cancelled"
        record.updated_at = utc_now_iso()
        return record
