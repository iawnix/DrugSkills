"""Tests for cluster profiles and Local/PBS/Slurm/SSH executors."""

from __future__ import annotations

import time
from pathlib import Path

from cadd_kit.executors import JobStore, detect_capabilities, get_executor, list_profiles, load_profile
from cadd_kit.models import JobSpec
from cadd_kit.registry import REGISTRY
import cadd_kit.tools  # noqa: F401


def test_builtin_profiles_load():
    profiles = list_profiles()
    for expected in ("local", "pbs_gpu", "slurm_gpu", "ssh_hpc_docking"):
        assert expected in profiles
        prof = load_profile(expected)
        assert prof.name == expected


def test_detect_capabilities():
    caps = detect_capabilities("local")
    assert caps["active_profile"] == "local"
    assert "local" in caps["detected_schedulers"]


def test_local_executor_runs_and_completes(tmp_path: Path):
    prof = load_profile("local")
    ex = get_executor(prof)
    store = JobStore(state_dir=tmp_path / "state")
    jid = store.new_job_id("echo_test")
    out_file = tmp_path / "hello.txt"

    spec = JobSpec(
        name="echo_test",
        kind="custom",
        backend="bash",
        workdir=str(tmp_path),
        commands=[f"echo hello_cadd > {out_file}"],
        expected_outputs=[str(out_file)],
    )
    rec = ex.submit(spec, job_id=jid, dry_run=False)
    store.put(rec)

    for _ in range(30):
        rec = ex.status(rec)
        if rec.status in ("completed", "failed"):
            break
        time.sleep(0.05)

    assert rec.status == "completed"
    assert rec.exit_code == 0
    assert out_file.read_text(encoding="utf-8").strip() == "hello_cadd"


def test_pbs_slurm_ssh_script_rendering(tmp_path: Path):
    spec = JobSpec(
        name="glide_sp_01",
        kind="docking",
        backend="glide",
        workdir=str(tmp_path / "run"),
        commands=["glide job.in -WAIT"],
    )

    pbs_prof = load_profile("pbs_gpu")
    pbs_rec = get_executor(pbs_prof).submit(spec, job_id="pbs_test_1", dry_run=True)
    pbs_txt = Path(pbs_rec.script_path).read_text(encoding="utf-8")
    assert "#PBS -q gpuq" in pbs_txt
    assert "SCRATCH_ROOT=" in pbs_txt
    assert "trap cleanup_scratch EXIT" in pbs_txt
    assert "SCHRODINGER" in pbs_txt

    slurm_prof = load_profile("slurm_gpu")
    slurm_rec = get_executor(slurm_prof).submit(spec, job_id="slurm_test_1", dry_run=True)
    slurm_txt = Path(slurm_rec.script_path).read_text(encoding="utf-8")
    assert "#SBATCH --partition=gpu" in slurm_txt
    assert "#SBATCH --gres=gpu:1" in slurm_txt
    assert "module load cuda/12.1" in slurm_txt

    ssh_prof = load_profile("ssh_hpc_docking")
    ssh_rec = get_executor(ssh_prof).submit(spec, job_id="ssh_test_1", dry_run=True)
    assert ssh_rec.status == "rendered"
    assert "rsync" in ssh_rec.metadata["rsync_command"]
    assert "qsub" in ssh_rec.metadata["remote_submit_command"]

    a2w_prof = load_profile("ssh_hpc_amber")
    a2w_rec = get_executor(a2w_prof).submit(spec, job_id="a2w_gpu_1", dry_run=True)
    a2w_txt = Path(a2w_rec.script_path).read_text(encoding="utf-8")
    assert "#PBS -q gpuq" in a2w_txt
    assert "amber.sh" in a2w_txt
    assert "CUDA_VISIBLE_DEVICES" in a2w_txt

    af3_prof = load_profile("ssh_hpc_af3")
    assert af3_prof.env["AF3_MODEL_DIR"] == "/opt/alphafold3/models"
    assert af3_prof.env["AF3_DB_DIR"] == "/opt/alphafold3/dbs"


def test_register_custom_cluster_profile(tmp_path: Path):
    out_yaml = tmp_path / "custom_a100.yaml"
    res = REGISTRY.invoke("register_cluster_profile", {
        "name": "lab_a100",
        "scheduler": "slurm",
        "out_path": str(out_yaml),
        "partition": "a100",
        "ncpus": 16,
        "ngpus": 2,
        "modules": ["cuda/12.4"],
        "tool_paths": {"boltz": "/opt/boltz/bin/boltz"},
    })
    assert res.ok
    loaded = load_profile(str(out_yaml))
    assert loaded.name == "lab_a100"
    assert loaded.resources.ngpus == 2
    assert loaded.resolve_tool("boltz") == "/opt/boltz/bin/boltz"


def test_probe_cluster_local():
    res = REGISTRY.invoke("probe_cluster", {"profile_name": "local", "tools_to_check": ["obabel", "vina"]})
    assert res.ok
    assert res.data["reachable"] is True
    assert res.data["ready"] is True
    assert res.data["scheduler_status"] == "local_ok"
    assert res.data["ncpus"] >= 1
