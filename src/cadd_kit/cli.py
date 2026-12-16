"""Unified JSON-first CLI (`cadd-cli`) for Pi Agent, shell scripts, and direct terminal use."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import click

_SRC_DIR = str(Path(__file__).resolve().parents[1])
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import cadd_kit.tools  # noqa: F401
from cadd_kit import __version__
from cadd_kit.registry import REGISTRY


def _emit(payload: Any, ok: bool = True) -> None:
    click.echo(json.dumps(payload, indent=2, ensure_ascii=False))
    if not ok:
        sys.exit(1)


@click.group(help="cadd-cli: Harness-agnostic CADD screening & AlphaFold/docking CLI (JSON output).")
@click.version_option(__version__, prog_name="cadd-cli")
def cli() -> None:
    pass


@cli.command("env")
@click.option("--profile", default="local", help="Cluster profile name or YAML path.")
def cmd_env(profile: str) -> None:
    """Detect installed binaries, chemistry libraries, schedulers, and cluster profiles."""
    res = REGISTRY.invoke("detect_environment", {"profile_name": profile})
    _emit(res.model_dump(mode="json"), ok=res.ok)


@cli.command("tools")
@click.option("--schema", is_flag=True, default=False, help="Include full JSON Schema for every tool.")
def cmd_tools(schema: bool) -> None:
    """List all registered MCP/CLI tools."""
    items = []
    for t in REGISTRY.list_tools():
        entry: dict[str, Any] = {"name": t.name, "category": t.category, "description": t.description}
        if schema:
            entry["inputSchema"] = t.input_model.model_json_schema()
        items.append(entry)
    _emit({"tool_count": len(items), "tools": items})


@cli.command("call")
@click.argument("tool_name")
@click.option("--args-json", default="{}", help="JSON object string of arguments for the tool.")
@click.option("--args-file", type=click.Path(exists=True), default=None, help="Path to JSON file of arguments.")
def cmd_call(tool_name: str, args_json: str, args_file: str | None) -> None:
    """Invoke any registered tool by exact name with JSON arguments (ideal for Pi Agent & scripts)."""
    if args_file:
        raw_args = json.loads(Path(args_file).read_text(encoding="utf-8"))
    else:
        raw_args = json.loads(args_json)
    res = REGISTRY.invoke(tool_name, raw_args)
    _emit(res.model_dump(mode="json"), ok=res.ok)


@cli.group("profiles")
def grp_profiles() -> None:
    """Inspect and manage Local/PBS/Slurm/SSH cluster profiles."""


@grp_profiles.command("list")
@click.option("--extra-dir", default=None)
def cmd_profiles_list(extra_dir: str | None) -> None:
    res = REGISTRY.invoke("list_cluster_profiles", {"extra_dir": extra_dir})
    _emit(res.model_dump(mode="json"), ok=res.ok)


@grp_profiles.command("probe")
@click.argument("profile_name", default="local")
@click.option("--timeout", default=20, type=int)
def cmd_profiles_probe(profile_name: str, timeout: int) -> None:
    """Run a live read-only cluster readiness probe for a Local/PBS/Slurm/SSH profile."""
    res = REGISTRY.invoke("probe_cluster", {"profile_name": profile_name, "timeout_sec": timeout})
    _emit(res.model_dump(mode="json"), ok=res.ok)


@cli.group("structure")
def grp_structure() -> None:
    """PDB audit, pocket box extraction, receptor prep, and AlphaFold3/Boltz/ColabFold."""


@grp_structure.command("audit")
@click.argument("pdb_path")
def cmd_structure_audit(pdb_path: str) -> None:
    res = REGISTRY.invoke("audit_structure", {"pdb_path": pdb_path})
    _emit(res.model_dump(mode="json"), ok=res.ok)


@grp_structure.command("pocket")
@click.argument("pdb_path")
@click.option("--ligand", default=None, help="Reference ligand resname (e.g. JAI).")
@click.option("--padding", default=6.0, type=float)
@click.option("--extract-ligand", default=None, help="Optional output PDB path for extracted ligand.")
def cmd_structure_pocket(pdb_path: str, ligand: str | None, padding: float, extract_ligand: str | None) -> None:
    res = REGISTRY.invoke("extract_pocket_box", {
        "pdb_path": pdb_path,
        "ligand_resname": ligand,
        "padding": padding,
        "extract_ligand_path": extract_ligand,
    })
    _emit(res.model_dump(mode="json"), ok=res.ok)


@cli.group("mollib")
def grp_mollib() -> None:
    """Ultra-large chemical library inspection, curation, sharding, and 3D prep."""


@grp_mollib.command("inspect")
@click.argument("input_path")
def cmd_mollib_inspect(input_path: str) -> None:
    res = REGISTRY.invoke("inspect_library", {"input_path": input_path})
    _emit(res.model_dump(mode="json"), ok=res.ok)


@grp_mollib.command("curate")
@click.argument("input_path")
@click.argument("output_path")
@click.option("--rule", default="agrochemical")
def cmd_mollib_curate(input_path: str, output_path: str, rule: str) -> None:
    res = REGISTRY.invoke("curate_library", {"input_path": input_path, "output_path": output_path, "rule": rule})
    _emit(res.model_dump(mode="json"), ok=res.ok)


@grp_mollib.command("shard")
@click.argument("input_path")
@click.argument("out_dir")
@click.option("--shard-size", default=10000, type=int)
@click.option("--format", "output_format", default="csv")
def cmd_mollib_shard(input_path: str, out_dir: str, shard_size: int, output_format: str) -> None:
    res = REGISTRY.invoke("shard_library", {
        "input_path": input_path,
        "out_dir": out_dir,
        "shard_size": shard_size,
        "output_format": output_format,
    })
    _emit(res.model_dump(mode="json"), ok=res.ok)


@cli.group("docking")
def grp_docking() -> None:
    """Hierarchical docking dispatch, multi-file funnel aggregation, and diversity selection."""


@grp_docking.command("aggregate")
@click.argument("score_files", nargs=-1, required=True)
@click.option("--score-col", default="average_score")
@click.option("--top-k", default=250, type=int)
@click.option("--out", "output_csv", default=None)
@click.option("--xp-csv", default=None)
def cmd_docking_aggregate(score_files: tuple[str, ...], score_col: str, top_k: int, output_csv: str | None, xp_csv: str | None) -> None:
    res = REGISTRY.invoke("aggregate_screening_funnel", {
        "score_files": list(score_files),
        "score_col": score_col,
        "top_k": top_k,
        "output_csv": output_csv,
        "xp_scores_csv": xp_csv,
    })
    _emit(res.model_dump(mode="json"), ok=res.ok)


@grp_docking.command("redock-qc")
@click.argument("reference_ligand_path")
@click.argument("docked_poses_path")
@click.option("--threshold", default=2.0, type=float)
def cmd_docking_redock_qc(reference_ligand_path: str, docked_poses_path: str, threshold: float) -> None:
    """Compute symmetry-aware heavy-atom RMSD for native ligand redocking QC."""
    res = REGISTRY.invoke("evaluate_redocking_rmsd", {
        "reference_ligand_path": reference_ligand_path,
        "docked_poses_path": docked_poses_path,
        "rmsd_threshold_A": threshold,
    })
    _emit(res.model_dump(mode="json"), ok=res.ok)


@cli.group("jobs")
def grp_jobs() -> None:
    """List, poll, and cancel asynchronous cluster/local jobs."""


@grp_jobs.command("list")
@click.option("--limit", default=30, type=int)
def cmd_jobs_list(limit: int) -> None:
    res = REGISTRY.invoke("list_jobs", {"limit": limit})
    _emit(res.model_dump(mode="json"), ok=res.ok)


@grp_jobs.command("status")
@click.argument("job_id")
def cmd_jobs_status(job_id: str) -> None:
    res = REGISTRY.invoke("check_job_status", {"job_id": job_id})
    _emit(res.model_dump(mode="json"), ok=res.ok)


@grp_jobs.command("fetch")
@click.argument("job_id")
@click.option("--dest", default=None, help="Optional local destination directory.")
def cmd_jobs_fetch(job_id: str, dest: str | None) -> None:
    """Pull remote SSH job outputs back to the local workstation via rsync."""
    res = REGISTRY.invoke("fetch_job_outputs", {"job_id": job_id, "local_dest": dest})
    _emit(res.model_dump(mode="json"), ok=res.ok)


@cli.group("md")
def grp_md() -> None:
    """All-atom AMBER MD preparation, Dual MM-GBSA dispatch, log parsing, and ternary mechanism evaluation."""


@grp_md.command("analyze")
@click.option("--mdout", "mdout_path", default=None)
@click.option("--rmsd", "rmsd_dat_path", default=None)
@click.option("--mmpbsa", "mmpbsa_dat_path", default=None)
def cmd_md_analyze(mdout_path: str | None, rmsd_dat_path: str | None, mmpbsa_dat_path: str | None) -> None:
    res = REGISTRY.invoke("analyze_md_output", {
        "mdout_path": mdout_path,
        "rmsd_dat_path": rmsd_dat_path,
        "mmpbsa_dat_path": mmpbsa_dat_path,
    })
    _emit(res.model_dump(mode="json"), ok=res.ok)


@grp_md.command("evaluate")
@click.argument("summary_csv")
@click.option("--decomp-csv", default=None)
@click.option("--apo", default="Apo")
@click.option("--native", default="JA-Ile")
def cmd_md_evaluate(summary_csv: str, decomp_csv: str | None, apo: str, native: str) -> None:
    res = REGISTRY.invoke("evaluate_ternary_mechanism", {
        "summary_csv": summary_csv,
        "residue_decomp_csv": decomp_csv,
        "apo_system_id": apo,
        "native_agonist_id": native,
    })
    _emit(res.model_dump(mode="json"), ok=res.ok)


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
