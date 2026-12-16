"""Cluster execution profiles discovery, validation, and host capability detection."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any

import yaml

from cadd_kit.models import ClusterProfile


def _default_profile_dirs() -> list[Path]:
    dirs: list[Path] = []
    env_dir = os.environ.get("CADD_KIT_PROFILES_DIR")
    if env_dir:
        dirs.append(Path(env_dir))
    # Repo configs/profiles relative to src/cadd_kit/executors/profiles.py
    repo_root = Path(__file__).resolve().parents[3]
    dirs.append(repo_root / "configs" / "profiles")
    dirs.append(Path.cwd() / "configs" / "profiles")
    dirs.append(Path.home() / ".config" / "cadd-kit" / "profiles")
    return [d for d in dirs if d.exists() and d.is_dir()]


def list_profiles(extra_dir: str | None = None) -> dict[str, Path]:
    """Return mapping of profile name -> YAML path (later dirs override earlier ones)."""
    found: dict[str, Path] = {}
    dirs = _default_profile_dirs()
    if extra_dir:
        p = Path(extra_dir)
        if p.exists() and p.is_dir():
            dirs.append(p)
    for d in dirs:
        for fp in sorted(d.glob("*.yaml")) + sorted(d.glob("*.yml")):
            try:
                raw = yaml.safe_load(fp.read_text(encoding="utf-8")) or {}
                name = str(raw.get("name") or fp.stem)
                found[name] = fp
            except Exception:
                continue
    return found


def load_profile(name_or_path: str = "local", extra_dir: str | None = None) -> ClusterProfile:
    """Load a ClusterProfile by registered name or explicit YAML file path."""
    candidate = Path(name_or_path)
    if candidate.exists() and candidate.is_file():
        raw = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
        return ClusterProfile.model_validate(raw)

    profiles = list_profiles(extra_dir=extra_dir)
    if name_or_path in profiles:
        raw = yaml.safe_load(profiles[name_or_path].read_text(encoding="utf-8")) or {}
        return ClusterProfile.model_validate(raw)

    if name_or_path == "local":
        return ClusterProfile(name="local", description="Default built-in local profile")

    raise FileNotFoundError(
        f"Cluster profile '{name_or_path}' not found. Available profiles: {sorted(profiles.keys())}"
    )


def save_profile(profile: ClusterProfile, out_path: str | Path) -> Path:
    """Persist a custom ClusterProfile to YAML so it can be reused across sessions."""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = profile.model_dump(mode="json")
    p.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return p


def detect_capabilities(profile_name: str = "local") -> dict[str, Any]:
    """Inspect local binaries, schedulers, Python chemistry libraries, and active profile."""
    profile = load_profile(profile_name)

    binaries = [
        "obabel",
        "vina",
        "smina",
        "gnina",
        "glide",
        "ligprep",
        "boltz",
        "colabfold_batch",
        "pmemd.cuda",
        "sander",
        "tleap",
        "antechamber",
        "cpptraj",
        "MMPBSA.py",
        "g16",
        "qsub",
        "qstat",
        "sbatch",
        "squeue",
        "ssh",
        "rsync",
        "singularity",
        "apptainer",
        "docker",
    ]
    bin_status = {b: shutil.which(b) for b in binaries}

    py_libs: dict[str, bool] = {}
    for mod in ["rdkit", "pandas", "numpy", "scipy", "pydantic", "yaml", "mcp", "fastmcp"]:
        try:
            __import__(mod)
            py_libs[mod] = True
        except Exception:
            py_libs[mod] = False

    chem_backend = "rdkit" if py_libs["rdkit"] else ("openbabel" if bin_status["obabel"] else "pure_python")
    detected_schedulers = ["local"]
    if bin_status["qsub"]:
        detected_schedulers.append("pbs")
    if bin_status["sbatch"]:
        detected_schedulers.append("slurm")
    if bin_status["ssh"] and bin_status["rsync"]:
        detected_schedulers.append("ssh")

    return {
        "active_profile": profile.name,
        "active_scheduler": profile.scheduler,
        "available_profiles": sorted(list_profiles().keys()),
        "detected_schedulers": detected_schedulers,
        "chemistry_backend": chem_backend,
        "binaries": {k: v for k, v in bin_status.items() if v is not None},
        "missing_binaries": [k for k, v in bin_status.items() if v is None],
        "python_libraries": py_libs,
    }


def probe_cluster(
    profile_name: str = "local",
    tools_to_check: list[str] | None = None,
    timeout_sec: int = 20,
) -> dict[str, Any]:
    """Run a live read-only readiness probe against a Local, PBS, Slurm, or SSH-remote cluster profile."""
    profile = load_profile(profile_name)
    check_keys = tools_to_check or list(profile.tool_paths.keys())

    # Build a small self-contained bash probe that tests env preamble, hardware, scheduler, tools, and scratch
    probe_lines = [
        "echo PROBE_HOST=$(hostname 2>/dev/null || echo unknown)",
        "echo PROBE_CPUS=$(nproc 2>/dev/null || echo 0)",
        "echo PROBE_GPUS=$(nvidia-smi -L 2>/dev/null | wc -l || echo 0)",
    ]
    if profile.modules:
        for mod in profile.modules:
            probe_lines.append(f"module load {shlex.quote(mod)} 2>/dev/null || true")
    if profile.conda_sh:
        probe_lines.append(f"source {shlex.quote(profile.conda_sh)} 2>/dev/null || true")
    if profile.conda_env:
        probe_lines.append(f"conda activate {shlex.quote(profile.conda_env)} 2>/dev/null || true")
    for k, v in profile.env.items():
        probe_lines.append(f"export {k}={shlex.quote(str(v))}")
    for cmd in profile.setup_commands:
        probe_lines.append(f"({cmd}) >/dev/null 2>&1 || true")
        # Also apply export/source directly in current shell
        if cmd.strip().startswith(("export ", "source ", ". ")):
            probe_lines.append(f"{cmd} 2>/dev/null || true")

    sched_check = profile.ssh.remote_scheduler if (profile.scheduler == "ssh" and profile.ssh) else profile.scheduler
    if sched_check == "pbs":
        probe_lines.append(
            'if command -v qsub >/dev/null 2>&1; then '
            '(qstat -Q >/dev/null 2>&1 && echo PROBE_SCHED=pbs_ok || echo PROBE_SCHED=pbs_daemon_unreachable); '
            'else echo PROBE_SCHED=pbs_missing; fi'
        )
    elif sched_check == "slurm":
        probe_lines.append(
            'if command -v sbatch >/dev/null 2>&1; then '
            '(sinfo >/dev/null 2>&1 && echo PROBE_SCHED=slurm_ok || echo PROBE_SCHED=slurm_daemon_unreachable); '
            'else echo PROBE_SCHED=slurm_missing; fi'
        )
    else:
        probe_lines.append("echo PROBE_SCHED=local_ok")

    if profile.scratch_dir:
        probe_lines.append(
            f'if [ -d "$(dirname {shlex.quote(profile.scratch_dir)})" ]; then echo PROBE_SCRATCH=primary_ok; '
            f'elif [ -n "{profile.fallback_scratch_dir or ""}" ] && [ -d "$(dirname {shlex.quote(profile.fallback_scratch_dir or "/tmp")})" ]; then echo PROBE_SCRATCH=fallback_ok; '
            f'else echo PROBE_SCRATCH=missing; fi'
        )
    else:
        probe_lines.append("echo PROBE_SCRATCH=not_configured")

    for tk in check_keys:
        resolved = profile.resolve_tool(tk, tk)
        parts = shlex.split(resolved)
        first_bin = parts[0]
        extra_checks = [f"command -v {shlex.quote(first_bin)} >/dev/null 2>&1"]
        for arg in parts[1:]:
            if not arg.startswith("-") and (arg.endswith((".py", ".sh", ".sif")) or "/" in arg):
                extra_checks.append(f"[ -e {shlex.quote(arg)} ]")
        cond = " && ".join(extra_checks)
        probe_lines.append(
            f'({cond}) && echo "PROBE_TOOL_{tk}=found" || echo "PROBE_TOOL_{tk}=missing"'
        )

    remote_script = "; ".join(probe_lines)

    if profile.scheduler == "ssh":
        if not profile.ssh:
            raise ValueError(f"Profile '{profile.name}' has scheduler='ssh' without ssh config.")
        target = f"{profile.ssh.user}@{profile.ssh.host}" if profile.ssh.user else profile.ssh.host
        cmd = [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", f"ConnectTimeout={min(timeout_sec, 10)}",
        ]
        if profile.ssh.port is not None:
            cmd.extend(["-p", str(profile.ssh.port)])
        if profile.ssh.identity_file:
            cmd.extend(["-i", str(Path(profile.ssh.identity_file).expanduser())])
        cmd.extend(profile.ssh.extra_ssh_args)
        cmd.extend([target, f"bash -lc {shlex.quote(remote_script)}"])
    else:
        cmd = ["bash", "-c", remote_script]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec, check=False)
    except subprocess.TimeoutExpired:
        return {
            "profile": profile.name,
            "scheduler": profile.scheduler,
            "reachable": False,
            "ready": False,
            "error": f"Probe timed out after {timeout_sec}s.",
        }

    parsed_tools: dict[str, str] = {}
    info: dict[str, Any] = {
        "profile": profile.name,
        "scheduler": profile.scheduler,
        "reachable": proc.returncode == 0,
        "host": None,
        "ncpus": None,
        "ngpus": None,
        "scheduler_status": None,
        "scratch_status": None,
        "tools": parsed_tools,
    }

    for line in proc.stdout.splitlines():
        if line.startswith("PROBE_HOST="):
            info["host"] = line.split("=", 1)[1].strip()
        elif line.startswith("PROBE_CPUS="):
            try:
                info["ncpus"] = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("PROBE_GPUS="):
            try:
                info["ngpus"] = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("PROBE_SCHED="):
            info["scheduler_status"] = line.split("=", 1)[1].strip()
        elif line.startswith("PROBE_SCRATCH="):
            info["scratch_status"] = line.split("=", 1)[1].strip()
        elif line.startswith("PROBE_TOOL_"):
            rest = line[len("PROBE_TOOL_"):]
            if "=" in rest:
                k, v = rest.split("=", 1)
                parsed_tools[k] = v.strip()

    if proc.returncode != 0:
        info["stderr"] = proc.stderr.strip()[:400]

    info["found_tools"] = sorted([k for k, v in parsed_tools.items() if v == "found"])
    info["missing_tools"] = sorted([k for k, v in parsed_tools.items() if v != "found"])
    info["ready"] = bool(
        info["reachable"]
        and (info["scheduler_status"] or "").endswith("_ok")
    )
    return info
