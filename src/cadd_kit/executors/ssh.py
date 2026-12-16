"""SSH remote HPC executor: stages job directory via rsync and submits to remote PBS/Slurm/local."""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path

from cadd_kit.executors.base import BaseExecutor
from cadd_kit.executors.local import LocalExecutor
from cadd_kit.executors.pbs import PBSExecutor
from cadd_kit.executors.slurm import SlurmExecutor
from cadd_kit.models import ClusterProfile, JobRecord, JobSpec, utc_now_iso


class SSHExecutor(BaseExecutor):
    scheduler_name = "ssh"

    def __init__(self, profile: ClusterProfile) -> None:
        super().__init__(profile)
        if not profile.ssh:
            raise ValueError(f"Profile '{profile.name}' has scheduler='ssh' but no 'ssh' configuration.")
        inner_profile = profile.model_copy(update={"scheduler": profile.ssh.remote_scheduler})
        if profile.ssh.remote_scheduler == "pbs":
            self._inner: BaseExecutor = PBSExecutor(inner_profile)
        elif profile.ssh.remote_scheduler == "slurm":
            self._inner = SlurmExecutor(inner_profile)
        else:
            self._inner = LocalExecutor(inner_profile)

    def _ssh_target(self) -> str:
        assert self.profile.ssh is not None
        if self.profile.ssh.user:
            return f"{self.profile.ssh.user}@{self.profile.ssh.host}"
        return self.profile.ssh.host

    def _ssh_base_cmd(self) -> list[str]:
        assert self.profile.ssh is not None
        cmd = ["ssh"]
        if self.profile.ssh.port is not None:
            cmd.extend(["-p", str(self.profile.ssh.port)])
        if self.profile.ssh.identity_file:
            cmd.extend(["-i", str(Path(self.profile.ssh.identity_file).expanduser())])
        cmd.extend(self.profile.ssh.extra_ssh_args)
        cmd.append(self._ssh_target())
        return cmd

    def render_script(self, spec: JobSpec, job_id: str, log_path: str) -> str:
        return self._inner.render_script(spec, job_id, log_path)

    def submit(self, spec: JobSpec, job_id: str, dry_run: bool = False) -> JobRecord:
        assert self.profile.ssh is not None
        workdir = Path(spec.workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        remote_dir = f"{self.profile.ssh.remote_workdir.rstrip('/')}/{job_id}"
        ext = {"pbs": ".pbs", "slurm": ".slurm", "local": ".sh"}[self.profile.ssh.remote_scheduler]
        script_path = workdir / f"{job_id}{ext}"
        remote_script = f"{remote_dir}/{job_id}{ext}"
        remote_log = f"{remote_dir}/{job_id}.log"

        remote_spec = spec.model_copy(update={"workdir": remote_dir})
        script = self.render_script(remote_spec, job_id, remote_log)
        self.write_script(script_path, script)

        ssh_opts = "ssh"
        if self.profile.ssh.port is not None:
            ssh_opts += f" -p {self.profile.ssh.port}"
        if self.profile.ssh.identity_file:
            ssh_opts += f" -i {shlex.quote(str(Path(self.profile.ssh.identity_file).expanduser()))}"
        rsync_cmd = ["rsync", "-az", "-e", ssh_opts, f"{workdir}/", f"{self._ssh_target()}:{remote_dir}/"]
        submit_remote_cmd = {
            "pbs": f"cd {shlex.quote(remote_dir)} && qsub {shlex.quote(remote_script)}",
            "slurm": f"cd {shlex.quote(remote_dir)} && sbatch --parsable {shlex.quote(remote_script)}",
            "local": f"cd {shlex.quote(remote_dir)} && nohup bash {shlex.quote(remote_script)} > {shlex.quote(remote_log)} 2>&1 & echo $!",
        }[self.profile.ssh.remote_scheduler]

        meta = {
            **spec.metadata,
            "remote_target": self._ssh_target(),
            "remote_workdir": remote_dir,
            "rsync_command": " ".join(shlex.quote(c) for c in rsync_cmd),
            "remote_submit_command": submit_remote_cmd,
        }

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
                log_path=remote_log,
                expected_outputs=spec.expected_outputs,
                metadata=meta,
            )

        # Ensure remote directory, rsync inputs, then submit remotely
        mkdir_proc = subprocess.run(
            [*self._ssh_base_cmd(), f"mkdir -p {shlex.quote(remote_dir)}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if mkdir_proc.returncode != 0:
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
                log_path=remote_log,
                exit_code=mkdir_proc.returncode,
                metadata={**meta, "ssh_error": mkdir_proc.stderr.strip()},
            )

        sync_proc = subprocess.run(rsync_cmd, capture_output=True, text=True, check=False)
        if sync_proc.returncode != 0:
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
                log_path=remote_log,
                exit_code=sync_proc.returncode,
                metadata={**meta, "rsync_error": sync_proc.stderr.strip()},
            )

        sub_proc = subprocess.run(
            [*self._ssh_base_cmd(), submit_remote_cmd],
            capture_output=True,
            text=True,
            check=False,
        )
        if sub_proc.returncode != 0:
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
                log_path=remote_log,
                exit_code=sub_proc.returncode,
                metadata={**meta, "submit_error": sub_proc.stderr.strip()},
            )

        ext_id = sub_proc.stdout.strip().splitlines()[-1].split(";")[0].strip()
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
            log_path=remote_log,
            external_id=ext_id,
            expected_outputs=spec.expected_outputs,
            metadata=meta,
        )

    def status(self, record: JobRecord) -> JobRecord:
        assert self.profile.ssh is not None
        if record.status in ("rendered", "completed", "failed", "cancelled") or not record.external_id:
            return record
        if self.profile.ssh.remote_scheduler == "pbs":
            cmd = f"qstat -f {shlex.quote(record.external_id)}"
        elif self.profile.ssh.remote_scheduler == "slurm":
            cmd = f"squeue -j {shlex.quote(record.external_id)} -h -o %T"
        else:
            cmd = f"kill -0 {shlex.quote(record.external_id)} && echo RUNNING || echo DONE"
        proc = subprocess.run([*self._ssh_base_cmd(), cmd], capture_output=True, text=True, check=False)
        out = proc.stdout.strip().upper()
        err = proc.stderr.strip().upper()
        if self.profile.ssh.remote_scheduler == "pbs":
            if "JOB_STATE = R" in out or "JOB_STATE = E" in out:
                record.status = "running"
            elif "JOB_STATE = Q" in out or "JOB_STATE = H" in out or "JOB_STATE = W" in out:
                record.status = "queued"
            elif "JOB_STATE = C" in out or "JOB_STATE = F" in out:
                record.status = "completed"
            elif "UNKNOWN JOB ID" in err or "FINISHED" in err or proc.returncode != 0:
                # PBS removes finished jobs from active qstat; check exitcode sentinel or log presence
                remote_dir = record.metadata.get("remote_workdir", "")
                sentinel = f"{remote_dir.rstrip('/')}/.{record.job_id}.exitcode"
                check = subprocess.run(
                    [
                        *self._ssh_base_cmd(),
                        f"if [ -f {shlex.quote(sentinel)} ]; then echo RC=$(cat {shlex.quote(sentinel)}); "
                        f"elif [ -e {shlex.quote(record.log_path)} ]; then echo LOG_EXISTS; else echo NO_LOG; fi",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                cout = check.stdout.strip()
                if "RC=" in cout:
                    try:
                        rc = int(cout.split("RC=", 1)[1].splitlines()[0].strip())
                        record.exit_code = rc
                        record.status = "completed" if rc == 0 else "failed"
                    except ValueError:
                        record.status = "completed"
                elif "LOG_EXISTS" in cout:
                    record.status = "completed"
                else:
                    record.status = "unknown"
        else:
            if "RUNNING" in out:
                record.status = "running"
            elif "PENDING" in out:
                record.status = "queued"
            elif "COMPLETED" in out or "DONE" in out:
                record.status = "completed"
        record.updated_at = utc_now_iso()
        return record

    def cancel(self, record: JobRecord) -> JobRecord:
        assert self.profile.ssh is not None
        if record.external_id:
            cancel_cmd = {
                "pbs": f"qdel {shlex.quote(record.external_id)}",
                "slurm": f"scancel {shlex.quote(record.external_id)}",
                "local": f"kill {shlex.quote(record.external_id)}",
            }[self.profile.ssh.remote_scheduler]
            subprocess.run([*self._ssh_base_cmd(), cancel_cmd], capture_output=True, text=True, check=False)
        record.status = "cancelled"
        record.updated_at = utc_now_iso()
        return record

    def fetch_outputs(self, record: JobRecord, local_dest: str | None = None) -> dict[str, str | int]:
        """Pull completed remote job artifacts back to local workstation via rsync."""
        assert self.profile.ssh is not None
        remote_dir = record.metadata.get("remote_workdir")
        if not remote_dir:
            raise ValueError(f"Job '{record.job_id}' has no remote_workdir in metadata.")
        dest = Path(local_dest or record.workdir)
        dest.mkdir(parents=True, exist_ok=True)

        ssh_opts = "ssh"
        if self.profile.ssh.port is not None:
            ssh_opts += f" -p {self.profile.ssh.port}"
        if self.profile.ssh.identity_file:
            ssh_opts += f" -i {shlex.quote(str(Path(self.profile.ssh.identity_file).expanduser()))}"

        rsync_cmd = [
            "rsync",
            "-az",
            "-e",
            ssh_opts,
            f"{self._ssh_target()}:{remote_dir.rstrip('/')}/",
            f"{dest}/",
        ]
        proc = subprocess.run(rsync_cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"rsync fetch failed (rc={proc.returncode}): {proc.stderr.strip()}")
        return {
            "job_id": record.job_id,
            "remote_workdir": remote_dir,
            "local_dest": str(dest.resolve()),
            "returncode": proc.returncode,
        }
