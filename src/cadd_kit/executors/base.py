"""Abstract cluster executor base class with shared script rendering & scratch staging."""

from __future__ import annotations

import shlex
from abc import ABC, abstractmethod
from pathlib import Path

from cadd_kit.models import ClusterProfile, JobRecord, JobSpec, ResourceSpec


class BaseExecutor(ABC):
    scheduler_name: str = "base"

    def __init__(self, profile: ClusterProfile) -> None:
        self.profile = profile

    def merged_resources(self, spec: JobSpec) -> ResourceSpec:
        data = self.profile.resources.model_dump()
        for k, v in spec.resources_override.items():
            if v is not None and k in data:
                data[k] = v
        return ResourceSpec.model_validate(data)

    def render_env_preamble(self, ngpus: int = 0) -> list[str]:
        lines: list[str] = []
        if self.profile.modules:
            lines.append("# Load HPC environment modules")
            for mod in self.profile.modules:
                lines.append(f"module load {shlex.quote(mod)}")
        if self.profile.conda_sh:
            lines.append(f"source {shlex.quote(self.profile.conda_sh)}")
        if self.profile.conda_env:
            lines.append(f"conda activate {shlex.quote(self.profile.conda_env)}")
        if self.profile.env:
            lines.append("# Custom environment variables")
            for k, v in self.profile.env.items():
                lines.append(f"export {k}={shlex.quote(str(v))}")
        if self.profile.setup_commands:
            lines.append("# Profile setup commands")
            lines.extend(self.profile.setup_commands)
        if self.profile.auto_select_gpu_uuid and ngpus > 0:
            lines.extend([
                "# Auto-select least-used GPU(s) by UUID (timeout-guarded against wedged drivers)",
                'if [ -z "${CUDA_VISIBLE_DEVICES:-}" ] && command -v nvidia-smi >/dev/null 2>&1; then',
                f'    _gpu_uuids="$(timeout 5 nvidia-smi --query-gpu=memory.used,uuid --format=csv,noheader,nounits 2>/dev/null | sort -n | head -n {ngpus} | awk -F\', *\' \'{{print $2}}\' | paste -sd, - || true)"',
                '    if [ -n "${_gpu_uuids}" ]; then export CUDA_VISIBLE_DEVICES="${_gpu_uuids}"; echo "Auto-bound CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES}"; fi',
                "fi",
            ])
        return lines

    def render_scratch_wrapper(self, workdir: str, commands: list[str], job_tag: str) -> list[str]:
        """Render optional compute-node scratch staging + guaranteed copy-back + exitcode sentinel."""
        quoted_wd = shlex.quote(workdir)
        exit_sentinel = shlex.quote(f"{workdir.rstrip('/')}/.{job_tag}.exitcode")
        if not self.profile.stage_to_scratch or not self.profile.scratch_dir:
            return [
                f"cd {quoted_wd}",
                f'record_exit() {{ rc=$?; echo "$rc" > {exit_sentinel}; exit $rc; }}',
                "trap record_exit EXIT",
                *commands,
            ]

        primary = self.profile.scratch_dir
        fallback = self.profile.fallback_scratch_dir or primary
        lines = [
            f"ORIGIN_WORKDIR={quoted_wd}",
            f'JOB_TAG="${{PBS_JOBID:-${{SLURM_JOB_ID:-{job_tag}}}}}"',
            f'if [ -d "$(dirname {shlex.quote(primary)})" ]; then',
            f'    SCRATCH_ROOT={shlex.quote(primary)}',
            "else",
            f'    SCRATCH_ROOT={shlex.quote(fallback)}',
            "fi",
            'RUN_SCRATCH="${SCRATCH_ROOT}/${JOB_TAG}"',
            'mkdir -p "${RUN_SCRATCH}"',
            'cleanup_scratch() {',
            '    rc=$?',
            '    cp -rf "${RUN_SCRATCH}/." "${ORIGIN_WORKDIR}/" 2>/dev/null || true',
            f'    echo "$rc" > {exit_sentinel}',
            '    rm -rf "${RUN_SCRATCH}" 2>/dev/null || true',
            '    exit $rc',
            '}',
            'trap cleanup_scratch EXIT',
            'cp -r "${ORIGIN_WORKDIR}/." "${RUN_SCRATCH}/"',
            'cd "${RUN_SCRATCH}"',
            *commands,
        ]
        return lines

    @abstractmethod
    def render_script(self, spec: JobSpec, job_id: str, log_path: str) -> str:
        """Return complete executable bash/scheduler script contents."""

    @abstractmethod
    def submit(self, spec: JobSpec, job_id: str, dry_run: bool = False) -> JobRecord:
        """Write job script and submit (or dry-run render) the job."""

    @abstractmethod
    def status(self, record: JobRecord) -> JobRecord:
        """Query live job state and return updated JobRecord."""

    @abstractmethod
    def cancel(self, record: JobRecord) -> JobRecord:
        """Cancel a running/queued job if supported."""

    @staticmethod
    def write_script(path: Path, content: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)
        return path
