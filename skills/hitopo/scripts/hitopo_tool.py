#!/usr/bin/env python3
"""Safe wrapper script for HITopo (Hierarchical Interaction Topology) repository checks and cache-isolated inference."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_REMOTE_HOST = "hpc.example.edu"
DEFAULT_REMOTE_REPO = "/path/to/HITopo"


def _locate_repo(explicit: str | None) -> Path | None:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("HITOPO_REPO"):
        candidates.append(Path(os.environ["HITOPO_REPO"]))
    candidates.extend([Path.cwd(), Path("/path/to/HITopo")])
    for c in candidates:
        if (c / "model" / "build_model.py").exists() and (c / "data" / "dataset.py").exists():
            return c.resolve()
    return None


def cmd_list() -> dict[str, Any]:
    return {
        "skill": "hitopo",
        "default_remote": f"{DEFAULT_REMOTE_HOST}:{DEFAULT_REMOTE_REPO}",
        "commands": [
            {"name": "status", "description": "Locate local HITopo repo, list config/*.json, and check PyTorch/PyG/RDKit/OpenBabel availability."},
            {"name": "infer", "description": "Run cache-isolated single-complex affinity prediction (-logKd/Ki) by copying inputs into a fresh workdir."},
            {"name": "remote-status", "description": "Check HITopo repo & configs on remote host (default hpc.example.edu:/path/to/HITopo) via SSH."},
        ],
    }


def cmd_status(repo_arg: str | None) -> dict[str, Any]:
    repo = _locate_repo(repo_arg)
    libs: dict[str, bool] = {}
    for mod in ("torch", "torch_geometric", "rdkit", "MDAnalysis", "parmed", "openmm"):
        try:
            __import__(mod)
            libs[mod] = True
        except Exception:
            libs[mod] = False
    configs = sorted(p.name for p in (repo / "config").glob("*.json")) if (repo and (repo / "config").exists()) else []
    return {
        "ok": True,
        "local_repo_found": repo is not None,
        "repo_path": str(repo) if repo else None,
        "remote_hint": f"{DEFAULT_REMOTE_HOST}:{DEFAULT_REMOTE_REPO}",
        "configs": configs,
        "obabel": shutil.which("obabel"),
        "python_libs": libs,
    }


def cmd_remote_status(ssh_host: str, remote_repo: str) -> dict[str, Any]:
    proc = subprocess.run(
        [
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", ssh_host,
            f"test -f {remote_repo}/model/build_model.py && ls -1 {remote_repo}/config/*.json 2>/dev/null || echo MISSING",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    ok = proc.returncode == 0 and "MISSING" not in proc.stdout
    configs = [Path(line.strip()).name for line in proc.stdout.splitlines() if line.strip().endswith(".json")]
    return {
        "ok": ok,
        "ssh_host": ssh_host,
        "remote_repo": remote_repo,
        "configs": configs,
        "stderr": proc.stderr.strip()[:300] if not ok else "",
    }


def cmd_infer(
    repo_arg: str | None,
    config_path: str,
    protein_pdb: str,
    ligand_mol2: str,
    model_paths_json: str,
    device: str,
    workdir: str | None,
    dry_run: bool,
) -> dict[str, Any]:
    """Run HITopo inference.py in an isolated workdir so inference_graph.pt cache never collides across ligands."""
    repo = _locate_repo(repo_arg)
    if repo is None:
        raise FileNotFoundError(
            f"Local HITopo repository not found. Pass --repo /path/to/HITopo or set HITOPO_REPO "
            f"(remote repo is at {DEFAULT_REMOTE_HOST}:{DEFAULT_REMOTE_REPO})."
        )
    prot = Path(protein_pdb).resolve()
    lig = Path(ligand_mol2).resolve()
    if not prot.exists() or not lig.exists():
        raise FileNotFoundError(f"Input files must exist: protein={prot}, ligand={lig}")

    iso_dir = Path(workdir).resolve() if workdir else Path(tempfile.mkdtemp(prefix="hitopo_infer_"))
    iso_dir.mkdir(parents=True, exist_ok=True)
    iso_prot = iso_dir / prot.name
    iso_lig = iso_dir / lig.name
    shutil.copy2(prot, iso_prot)
    shutil.copy2(lig, iso_lig)

    cmd = [
        sys.executable,
        str(repo / "inference.py"),
        "--config", str(Path(config_path).resolve()),
        "--protein_pdb", str(iso_prot),
        "--ligand_mol2", str(iso_lig),
        "--model_paths", model_paths_json,
        "--device", device,
    ]
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "isolated_workdir": str(iso_dir),
            "command": cmd,
            "note": "Inputs copied to isolated workdir to avoid stale inference_graph.pt cache reuse.",
        }

    proc = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True, check=False)
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "isolated_workdir": str(iso_dir),
        "stdout": proc.stdout.strip()[-2000:],
        "stderr": proc.stderr.strip()[-1000:],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="HITopo skill helper (status, cache-isolated infer, remote-status).")
    parser.add_argument("action", nargs="?", choices=["status", "infer", "remote-status"], help="Action to run.")
    parser.add_argument("--list", action="store_true", help="List available HITopo helper commands.")
    parser.add_argument("--repo", default=None, help="Local path to HITopo repository (or set HITOPO_REPO).")
    parser.add_argument("--ssh-host", default=DEFAULT_REMOTE_HOST)
    parser.add_argument("--remote-repo", default=DEFAULT_REMOTE_REPO)
    parser.add_argument("--config", dest="config_path", default=None)
    parser.add_argument("--protein-pdb", default=None)
    parser.add_argument("--ligand-mol2", default=None)
    parser.add_argument("--model-paths", default="[]", help="JSON list of checkpoint paths.")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--workdir", default=None)
    parser.add_argument("--dry-run", action="store_true")
    ns = parser.parse_args()

    if ns.list or not ns.action:
        print(json.dumps(cmd_list(), indent=2, ensure_ascii=False))
        return

    try:
        if ns.action == "status":
            res = cmd_status(ns.repo)
        elif ns.action == "remote-status":
            res = cmd_remote_status(ns.ssh_host, ns.remote_repo)
        else:
            if not (ns.config_path and ns.protein_pdb and ns.ligand_mol2):
                raise ValueError("infer requires --config, --protein-pdb, and --ligand-mol2.")
            res = cmd_infer(
                ns.repo, ns.config_path, ns.protein_pdb, ns.ligand_mol2,
                ns.model_paths, ns.device, ns.workdir, ns.dry_run,
            )
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, indent=2, ensure_ascii=False))
        sys.exit(1)

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("ok", False):
        sys.exit(1)


if __name__ == "__main__":
    main()
