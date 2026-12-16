"""All 18 domain tools registered once for both MCP and CLI execution."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from cadd_kit.core import docking, md, mollib, structure
from cadd_kit.executors import (
    JobStore,
    detect_capabilities,
    get_executor,
    list_profiles,
    load_profile,
    probe_cluster,
    save_profile,
)
from cadd_kit.models import ClusterProfile, ResourceSpec, SSHConfig, ToolResult
from cadd_kit.registry import REGISTRY


# ---------------------------------------------------------------------------
# 1. Environment, Cluster Profiles & Asynchronous Job Control
# ---------------------------------------------------------------------------

class DetectEnvArgs(BaseModel):
    profile_name: str = Field(default="local", description="Cluster profile name to inspect.")


@REGISTRY.register(
    name="detect_environment",
    category="cluster",
    description="Detect installed CADD binaries (obabel, vina, gnina, glide, boltz, etc.), Python chemistry libs, schedulers, and registered cluster profiles.",
    input_model=DetectEnvArgs,
)
def _tool_detect_environment(args: DetectEnvArgs) -> ToolResult:
    info = detect_capabilities(profile_name=args.profile_name)
    return ToolResult(
        tool="detect_environment",
        summary=(
            f"Profile={info['active_profile']} ({info['active_scheduler']}), "
            f"chem_backend={info['chemistry_backend']}, "
            f"schedulers={info['detected_schedulers']}, "
            f"found_binaries={sorted(info['binaries'].keys())}"
        ),
        data=info,
    )


class ProbeClusterArgs(BaseModel):
    profile_name: str = Field(default="local", description="Cluster profile name or YAML path to probe.")
    tools_to_check: list[str] | None = Field(default=None, description="Optional subset of tool_paths keys to check.")
    timeout_sec: int = Field(default=20, ge=3, le=120)


@REGISTRY.register(
    name="probe_cluster",
    category="cluster",
    description="Run a live read-only readiness probe against a Local, PBS, Slurm, or SSH-remote cluster profile (checks reachability, CPUs/GPUs, scheduler, scratch dir, and configured CADD tools).",
    input_model=ProbeClusterArgs,
)
def _tool_probe_cluster(args: ProbeClusterArgs) -> ToolResult:
    res = probe_cluster(
        profile_name=args.profile_name,
        tools_to_check=args.tools_to_check,
        timeout_sec=args.timeout_sec,
    )
    return ToolResult(
        tool="probe_cluster",
        summary=(
            f"Probe '{res['profile']}' ({res['scheduler']}): reachable={res['reachable']}, "
            f"ready={res['ready']}, host={res.get('host')}, cpus={res.get('ncpus')}, gpus={res.get('ngpus')}, "
            f"sched={res.get('scheduler_status')}, found_tools={res.get('found_tools', [])}"
        ),
        data=res,
    )


class ListProfilesArgs(BaseModel):
    extra_dir: str | None = Field(default=None, description="Optional additional directory containing profile YAMLs.")


@REGISTRY.register(
    name="list_cluster_profiles",
    category="cluster",
    description="List all registered Local, PBS, Slurm, and SSH-remote cluster execution profiles.",
    input_model=ListProfilesArgs,
)
def _tool_list_profiles(args: ListProfilesArgs) -> ToolResult:
    found = list_profiles(extra_dir=args.extra_dir)
    details = []
    for name, fp in sorted(found.items()):
        prof = load_profile(str(fp))
        details.append({
            "name": prof.name,
            "scheduler": prof.scheduler,
            "description": prof.description,
            "ncpus": prof.resources.ncpus,
            "ngpus": prof.resources.ngpus,
            "queue_or_partition": prof.resources.queue or prof.resources.partition,
            "stage_to_scratch": prof.stage_to_scratch,
            "path": str(fp),
        })
    return ToolResult(
        tool="list_cluster_profiles",
        summary=f"Found {len(details)} cluster profile(s): {[d['name'] for d in details]}",
        data={"profiles": details},
    )


class RegisterProfileArgs(BaseModel):
    name: str = Field(description="Unique profile name (e.g. 'lab_slurm_a100').")
    scheduler: Literal["local", "pbs", "slurm", "ssh"] = Field(description="Scheduler type.")
    out_path: str = Field(description="Destination YAML file path to save the profile.")
    description: str = Field(default="", description="Human-readable description.")
    ncpus: int = Field(default=8)
    ngpus: int = Field(default=0)
    mem: str = Field(default="32GB")
    walltime: str = Field(default="24:00:00")
    queue: str | None = Field(default=None, description="PBS queue name.")
    partition: str | None = Field(default=None, description="Slurm partition name.")
    account: str | None = Field(default=None)
    host: str | None = Field(default=None, description="Specific PBS node host if needed.")
    modules: list[str] = Field(default_factory=list)
    conda_sh: str | None = Field(default=None)
    conda_env: str | None = Field(default=None)
    setup_commands: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    scratch_dir: str | None = Field(default=None)
    fallback_scratch_dir: str | None = Field(default=None)
    stage_to_scratch: bool = Field(default=False)
    tool_paths: dict[str, str] = Field(default_factory=dict)
    ssh_host: str | None = Field(default=None)
    ssh_user: str | None = Field(default=None)
    ssh_port: int | None = Field(default=None)
    ssh_identity_file: str | None = Field(default=None)
    ssh_remote_workdir: str = Field(default="~/cadd_runs")
    ssh_remote_scheduler: Literal["local", "pbs", "slurm"] = Field(default="pbs")


@REGISTRY.register(
    name="register_cluster_profile",
    category="cluster",
    description="Create or update a declarative YAML cluster execution profile (Local, PBS, Slurm, or SSH-remote).",
    input_model=RegisterProfileArgs,
)
def _tool_register_profile(args: RegisterProfileArgs) -> ToolResult:
    ssh_cfg = None
    if args.scheduler == "ssh":
        if not args.ssh_host:
            raise ValueError("ssh_host is required when scheduler='ssh'.")
        ssh_cfg = SSHConfig(
            host=args.ssh_host,
            user=args.ssh_user,
            port=args.ssh_port,
            identity_file=args.ssh_identity_file,
            remote_workdir=args.ssh_remote_workdir,
            remote_scheduler=args.ssh_remote_scheduler,
        )
    profile = ClusterProfile(
        name=args.name,
        description=args.description,
        scheduler=args.scheduler,
        resources=ResourceSpec(
            ncpus=args.ncpus,
            ngpus=args.ngpus,
            mem=args.mem,
            walltime=args.walltime,
            queue=args.queue,
            partition=args.partition,
            account=args.account,
            host=args.host,
        ),
        modules=args.modules,
        conda_sh=args.conda_sh,
        conda_env=args.conda_env,
        setup_commands=args.setup_commands,
        env=args.env,
        scratch_dir=args.scratch_dir,
        fallback_scratch_dir=args.fallback_scratch_dir,
        stage_to_scratch=args.stage_to_scratch,
        tool_paths=args.tool_paths,
        ssh=ssh_cfg,
    )
    saved = save_profile(profile, args.out_path)
    return ToolResult(
        tool="register_cluster_profile",
        summary=f"Saved cluster profile '{profile.name}' ({profile.scheduler}) to {saved}",
        data=profile.model_dump(mode="json"),
        artifacts={"profile_yaml": str(saved.resolve())},
    )


class ListJobsArgs(BaseModel):
    limit: int = Field(default=30, ge=1, le=500)
    kind: str | None = Field(default=None, description="Filter by job kind: structure_prediction, ligand_prep, docking.")
    state_dir: str | None = Field(default=None)


@REGISTRY.register(
    name="list_jobs",
    category="cluster",
    description="List tracked asynchronous CADD compute jobs from the persistent job store.",
    input_model=ListJobsArgs,
)
def _tool_list_jobs(args: ListJobsArgs) -> ToolResult:
    store = JobStore(state_dir=args.state_dir)
    jobs = store.list_jobs(limit=args.limit, kind=args.kind)
    return ToolResult(
        tool="list_jobs",
        summary=f"Listed {len(jobs)} tracked job(s).",
        data={"jobs": [j.model_dump(mode="json") for j in jobs]},
    )


class CheckJobStatusArgs(BaseModel):
    job_id: str | None = Field(default=None, description="Single job_id to poll.")
    batch_manifest_path: str | None = Field(default=None, description="Or poll all jobs in a docking_batch_manifest.json.")
    tail_lines: int = Field(default=20, ge=0, le=200)
    state_dir: str | None = Field(default=None)


@REGISTRY.register(
    name="check_job_status",
    category="cluster",
    description="Refresh live scheduler status (Local/PBS/Slurm/SSH) and tail logs for a job_id or batch manifest.",
    input_model=CheckJobStatusArgs,
)
def _tool_check_job_status(args: CheckJobStatusArgs) -> ToolResult:
    store = JobStore(state_dir=args.state_dir)
    job_ids: list[str] = []
    if args.job_id:
        job_ids.append(args.job_id)
    if args.batch_manifest_path:
        manifest = json.loads(Path(args.batch_manifest_path).read_text(encoding="utf-8"))
        for j in manifest.get("jobs", []):
            if j.get("job_id"):
                job_ids.append(j["job_id"])
    if not job_ids:
        raise ValueError("Provide either job_id or batch_manifest_path.")

    results = []
    status_counts: dict[str, int] = {}
    for jid in job_ids:
        rec = store.get(jid)
        if not rec:
            results.append({"job_id": jid, "status": "not_found"})
            continue
        prof = load_profile(rec.profile_name)
        updated = get_executor(prof).status(rec)
        store.put(updated)
        status_counts[updated.status] = status_counts.get(updated.status, 0) + 1
        log_tail = ""
        lp = Path(updated.log_path)
        if args.tail_lines > 0 and lp.exists():
            lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()
            log_tail = "\n".join(lines[-args.tail_lines:])
        results.append({**updated.model_dump(mode="json"), "log_tail": log_tail})

    return ToolResult(
        tool="check_job_status",
        summary=f"Checked {len(results)} job(s): {status_counts}",
        data={"status_counts": status_counts, "jobs": results},
    )


class CancelJobArgs(BaseModel):
    job_id: str = Field(description="Job ID to cancel.")
    state_dir: str | None = Field(default=None)


@REGISTRY.register(
    name="cancel_job",
    category="cluster",
    description="Cancel a running or queued compute job via its scheduler (Local/PBS/Slurm/SSH).",
    input_model=CancelJobArgs,
)
def _tool_cancel_job(args: CancelJobArgs) -> ToolResult:
    store = JobStore(state_dir=args.state_dir)
    rec = store.get(args.job_id)
    if not rec:
        raise FileNotFoundError(f"Job '{args.job_id}' not found in store.")
    prof = load_profile(rec.profile_name)
    cancelled = get_executor(prof).cancel(rec)
    store.put(cancelled)
    return ToolResult(
        tool="cancel_job",
        summary=f"Cancelled job '{args.job_id}' ({cancelled.scheduler}).",
        data=cancelled.model_dump(mode="json"),
    )


class FetchJobOutputsArgs(BaseModel):
    job_id: str = Field(description="Remote SSH job_id whose outputs to pull back via rsync.")
    local_dest: str | None = Field(default=None, description="Optional local destination directory (defaults to original job workdir).")
    state_dir: str | None = Field(default=None)


@REGISTRY.register(
    name="fetch_job_outputs",
    category="cluster",
    description="Sync completed remote SSH job outputs (poses, docking_scores.csv, logs, trajectories) back to the local workstation via rsync.",
    input_model=FetchJobOutputsArgs,
)
def _tool_fetch_job_outputs(args: FetchJobOutputsArgs) -> ToolResult:
    store = JobStore(state_dir=args.state_dir)
    rec = store.get(args.job_id)
    if not rec:
        raise FileNotFoundError(f"Job '{args.job_id}' not found in store.")
    prof = load_profile(rec.profile_name)
    ex = get_executor(prof)
    if not hasattr(ex, "fetch_outputs"):
        return ToolResult(
            tool="fetch_job_outputs",
            summary=f"Job '{args.job_id}' ran locally ({rec.scheduler}); outputs are already at {rec.workdir}.",
            data={"job_id": args.job_id, "local_dest": rec.workdir},
        )
    res = ex.fetch_outputs(rec, local_dest=args.local_dest)
    return ToolResult(
        tool="fetch_job_outputs",
        summary=f"Fetched remote outputs for '{args.job_id}' -> {res['local_dest']}",
        data=res,
        artifacts={"local_dest": str(res["local_dest"])},
    )


# ---------------------------------------------------------------------------
# 2. Structure Preparation & AlphaFold3 / Boltz / ColabFold Dispatch
# ---------------------------------------------------------------------------

class FetchPDBArgs(BaseModel):
    pdb_id: str = Field(description="4-character RCSB PDB ID (e.g. '3OGL').")
    out_dir: str = Field(description="Output directory to save downloaded structure.")
    fmt: Literal["pdb", "cif"] = Field(default="pdb")
    overwrite: bool = Field(default=False)


@REGISTRY.register(
    name="fetch_pdb",
    category="structure",
    description="Download an experimental structure (PDB or mmCIF) from RCSB PDB with local caching.",
    input_model=FetchPDBArgs,
)
def _tool_fetch_pdb(args: FetchPDBArgs) -> ToolResult:
    res = structure.fetch_pdb(args.pdb_id, args.out_dir, fmt=args.fmt, overwrite=args.overwrite)
    return ToolResult(
        tool="fetch_pdb",
        summary=f"Fetched {res['pdb_id']} -> {res['path']} (cached={res['cached']})",
        data=res,
        artifacts={"structure": res["path"]},
    )


class AuditStructureArgs(BaseModel):
    pdb_path: str = Field(description="Path to PDB or PDBQT structure file.")
    peptide_bond_cutoff: float = Field(default=2.5, description="C-N distance threshold (A) for flagging backbone breaks.")


@REGISTRY.register(
    name="audit_structure",
    category="structure",
    description="Audit a PDB/PDBQT structure for protein chains, missing loops, backbone breaks, endogenous cofactors (e.g. InsP5), bound ligands, waters, and hydrogens.",
    input_model=AuditStructureArgs,
)
def _tool_audit_structure(args: AuditStructureArgs) -> ToolResult:
    res = structure.audit_structure(args.pdb_path, peptide_bond_cutoff=args.peptide_bond_cutoff)
    return ToolResult(
        tool="audit_structure",
        summary=(
            f"Audited {Path(args.pdb_path).name}: {len(res['protein_chains'])} chain(s), "
            f"{len(res['missing_loops'])} missing loop(s), {len(res['ligands_and_heteroatoms'])} ligand/hetero group(s), "
            f"has_H={res['has_hydrogens']}."
        ),
        data=res,
        warnings=res["warnings"],
    )


class ExtractPocketBoxArgs(BaseModel):
    pdb_path: str = Field(description="Path to holo receptor-ligand PDB file.")
    ligand_resname: str | None = Field(default=None, description="3-letter ligand residue name (e.g. 'JAI'). Auto-detected if omitted.")
    chain: str | None = Field(default=None)
    residue_ids: list[int] | None = Field(default=None, description="Alternative: list of pocket residue numbers.")
    padding: float = Field(default=6.0, description="Padding (A) added on each side of the ligand bounding box.")
    min_size: float = Field(default=20.0, description="Minimum box edge length (A).")
    glide_inner_size: float = Field(default=10.0, description="Glide inner box dimension (A).")
    contact_cutoff: float = Field(default=5.0, description="Distance cutoff (A) to list pocket lining residues.")
    extract_ligand_path: str | None = Field(default=None, description="Optional path to save the extracted reference ligand PDB for redocking QC.")


@REGISTRY.register(
    name="extract_pocket_box",
    category="structure",
    description="Compute docking box center & dimensions (for Vina/GNINA and Glide) from a bound ligand or residue selection, plus pocket residues and optional ligand extraction.",
    input_model=ExtractPocketBoxArgs,
)
def _tool_extract_pocket_box(args: ExtractPocketBoxArgs) -> ToolResult:
    res = structure.extract_pocket_box(**args.model_dump())
    c, s = res["center"], res["size"]
    artifacts = {"extracted_ligand": res["extracted_ligand_path"]} if res.get("extracted_ligand_path") else {}
    return ToolResult(
        tool="extract_pocket_box",
        summary=(
            f"Pocket box centered at ({c['x']}, {c['y']}, {c['z']}) with size ({s['x']}, {s['y']}, {s['z']}) A "
            f"({res['pocket_residue_count']} lining residues)."
        ),
        data=res,
        artifacts=artifacts,
    )


class PrepareReceptorArgs(BaseModel):
    pdb_path: str = Field(description="Input receptor PDB path.")
    out_path: str = Field(description="Output cleaned PDB or PDBQT path.")
    keep_chains: list[str] | None = Field(default=None, description="Chains to keep (e.g. ['B', 'Q'] for COI1-JAZ1).")
    keep_resnames: list[str] | None = Field(default=None, description="Non-protein cofactors to retain (e.g. ['IHP', 'IP5', 'MG']).")
    exclude_resnames: list[str] | None = Field(default=None, description="Specific ligand resnames to strip (e.g. ['JAI']).")
    remove_waters: bool = Field(default=True)
    add_hydrogens_ph: float | None = Field(default=7.0, description="Target pH for OpenBabel protonation (null to skip).")
    output_format: Literal["pdbqt", "pdb"] = Field(default="pdbqt")


@REGISTRY.register(
    name="prepare_receptor",
    category="structure",
    description="Clean a receptor PDB (optionally keeping degron chains and endogenous cofactors such as InsP5) and convert to protonated PDB or PDBQT.",
    input_model=PrepareReceptorArgs,
)
def _tool_prepare_receptor(args: PrepareReceptorArgs) -> ToolResult:
    res = structure.prepare_receptor(**args.model_dump())
    return ToolResult(
        tool="prepare_receptor",
        summary=f"Prepared receptor -> {res['output_path']} ({res['kept_atoms']} atoms, backend={res['backend_used']}).",
        data=res,
        artifacts={"receptor": res["output_path"], "cleaned_pdb": res["cleaned_pdb"]},
        warnings=res.get("warnings", []),
    )


class SubmitStructurePredictionArgs(BaseModel):
    backend: Literal["alphafold3", "boltz", "colabfold"] = Field(description="Structure prediction engine.")
    name: str = Field(description="Job/target name (e.g. 'SlCOI1_JAZ1_E216').")
    protein_sequences: list[dict[str, str]] = Field(description="List of {'id': 'A', 'sequence': 'MKT...'} protein chains.")
    out_dir: str = Field(description="Output directory.")
    ligands: list[dict[str, str]] | None = Field(default=None, description="Optional ligands: {'id': 'L', 'smiles': '...'} or {'id': 'C', 'ccd': 'IHP'}.")
    profile_name: str = Field(default="local", description="ClusterProfile name or YAML path.")
    dry_run: bool = Field(default=False, description="Render official inputs & submission script without submitting.")
    num_seeds: int = Field(default=1, ge=1, le=20)
    use_msa_server: bool = Field(default=True)
    extra_args: list[str] | None = Field(default=None)
    resources_override: dict[str, Any] | None = Field(default=None)
    state_dir: str | None = Field(default=None)


@REGISTRY.register(
    name="submit_structure_prediction",
    category="structure",
    description="Generate official AlphaFold3 JSON / Boltz YAML / ColabFold FASTA inputs and dispatch structure/complex prediction via any ClusterProfile.",
    input_model=SubmitStructurePredictionArgs,
)
def _tool_submit_structure_prediction(args: SubmitStructurePredictionArgs) -> ToolResult:
    res = structure.submit_structure_prediction(**args.model_dump())
    job = res["job"]
    return ToolResult(
        tool="submit_structure_prediction",
        summary=f"{args.backend} job '{job['job_id']}' status={job['status']} on profile='{job['profile_name']}' ({job['scheduler']}).",
        data=res,
        artifacts={"input_spec": res["input_spec_path"], "script": job["script_path"]},
        warnings=res.get("warnings", []),
    )


# ---------------------------------------------------------------------------
# 3. Ultra-Large Chemical Library Curation & Sharding
# ---------------------------------------------------------------------------

class InspectLibraryArgs(BaseModel):
    input_path: str = Field(description="Path to CSV, TSV, SMI, or SDF chemical library or score table.")
    smiles_col: str | None = Field(default=None)
    id_col: str | None = Field(default=None)
    sample_size: int = Field(default=1000, ge=10, le=50000)


@REGISTRY.register(
    name="inspect_library",
    category="mollib",
    description="Stream-inspect a chemical library or docking score table (millions of rows) in O(1) memory, reporting record count, columns, SMILES validity, and score stats.",
    input_model=InspectLibraryArgs,
)
def _tool_inspect_library(args: InspectLibraryArgs) -> ToolResult:
    res = mollib.inspect_library(**args.model_dump())
    return ToolResult(
        tool="inspect_library",
        summary=(
            f"Inspected {Path(args.input_path).name}: {res['total_records']:,} records ({res['size_mb']} MB), "
            f"smiles_col={res.get('detected_smiles_col')}, id_col={res.get('detected_id_col')}."
        ),
        data=res,
    )


class CurateLibraryArgs(BaseModel):
    input_path: str = Field(description="Input SMILES CSV/TSV file.")
    output_path: str = Field(description="Output curated CSV path.")
    smiles_col: str | None = Field(default=None)
    id_col: str | None = Field(default=None)
    rule: Literal["none", "lipinski", "agrochemical", "tice_herbicide", "tice_insecticide", "tice_fungicide"] = Field(default="agrochemical")
    deduplicate: bool = Field(default=True)
    strip_salts: bool = Field(default=True)
    filter_pains: bool = Field(default=False)
    mw_range: list[float] | None = Field(default=None, description="Optional [min_mw, max_mw] override.")
    heavy_atom_range: list[int] | None = Field(default=None, description="Optional [min_heavy, max_heavy] filter.")
    max_rows: int | None = Field(default=None)
    fast_mode: bool = Field(default=False, description="Force pure-Python fast heuristic instead of RDKit/OpenBabel exact descriptors.")


@REGISTRY.register(
    name="curate_library",
    category="mollib",
    description="Standardize, strip salts, deduplicate, and apply Lipinski or Tice agrochemical / PAINS filters to a SMILES library.",
    input_model=CurateLibraryArgs,
)
def _tool_curate_library(args: CurateLibraryArgs) -> ToolResult:
    res = mollib.curate_library(**args.model_dump())
    st = res["stats"]
    return ToolResult(
        tool="curate_library",
        summary=(
            f"Curated {st['input_rows']:,} -> {st['kept_rows']:,} molecules ({res['retention_percent']}%) "
            f"under rule='{res['rule']}' (backend={res['backend_used']})."
        ),
        data=res,
        artifacts={"curated_csv": res["output_path"]},
        warnings=res.get("warnings", []),
    )


class ShardLibraryArgs(BaseModel):
    input_path: str = Field(description="Input CSV/TSV library to shard.")
    out_dir: str = Field(description="Output directory for shards and shard_manifest.json.")
    shard_size: int = Field(default=10000, ge=1)
    max_shards: int | None = Field(default=None)
    prefix: str = Field(default="shard")
    output_format: Literal["csv", "smi"] = Field(default="csv")


@REGISTRY.register(
    name="shard_library",
    category="mollib",
    description="Deterministically shard an ultra-large chemical library in streaming O(1) memory with an exact row-audited shard_manifest.json.",
    input_model=ShardLibraryArgs,
)
def _tool_shard_library(args: ShardLibraryArgs) -> ToolResult:
    res = mollib.shard_library(**args.model_dump())
    return ToolResult(
        tool="shard_library",
        summary=f"Sharded {res['total_rows_written']:,} molecules into {res['shard_count']} shard(s) of size <= {res['shard_size']}.",
        data={k: v for k, v in res.items() if k != "shards"} | {"shards_preview": res["shards"][:10]},
        artifacts={"shard_manifest": res["manifest_path"]},
    )


class PrepareLigands3DArgs(BaseModel):
    input_path: str = Field(description="Input SMILES CSV/TSV file.")
    out_dir: str = Field(description="Output directory for 3D ligands or LigPrep job.")
    backend: Literal["auto", "openbabel", "ligprep"] = Field(default="auto")
    smiles_col: str | None = Field(default=None)
    id_col: str | None = Field(default=None)
    ph: float = Field(default=7.0)
    num_stereoisomers: int = Field(default=1, ge=1, le=32)
    output_format: Literal["pdbqt", "sdf", "mol2"] = Field(default="pdbqt")
    max_ligands: int | None = Field(default=None)
    profile_name: str = Field(default="local")
    dry_run: bool = Field(default=False)
    state_dir: str | None = Field(default=None)


@REGISTRY.register(
    name="prepare_ligands_3d",
    category="mollib",
    description="Generate pH-protonated 3D ligands locally via OpenBabel (SDF/PDBQT/MOL2) or dispatch Schrodinger LigPrep via a ClusterProfile.",
    input_model=PrepareLigands3DArgs,
)
def _tool_prepare_ligands_3d(args: PrepareLigands3DArgs) -> ToolResult:
    res = mollib.prepare_ligands_3d(**args.model_dump())
    artifacts = {}
    if "manifest_path" in res:
        artifacts["ligands_manifest"] = res["manifest_path"]
        summary = f"Prepared {res['prepared_count']} 3D ligands via OpenBabel (failed={res['failed_count']})."
    else:
        job = res["job"]
        artifacts["script"] = job["script_path"]
        summary = f"LigPrep job '{job['job_id']}' status={job['status']} on profile='{job['profile_name']}'."
    return ToolResult(
        tool="prepare_ligands_3d",
        summary=summary,
        data=res,
        artifacts=artifacts,
        warnings=res.get("warnings", []),
    )


# ---------------------------------------------------------------------------
# 4. Hierarchical Docking, Multi-File Funnel Aggregation & Diversity Picking
# ---------------------------------------------------------------------------

class SubmitDockingBatchArgs(BaseModel):
    backend: Literal["glide", "vina", "gnina", "smina"] = Field(description="Docking engine backend.")
    receptor_path: str = Field(description="Path to receptor PDBQT (Vina/GNINA/Smina) or Glide grid .zip.")
    ligands_input: str = Field(description="Path to shard_manifest.json, ligands_3d_manifest.json, directory, file, or glob.")
    out_dir: str = Field(description="Output directory for configs, scripts, poses, and docking_batch_manifest.json.")
    center: list[float] | None = Field(default=None, description="[x, y, z] box center (required for vina/gnina/smina).")
    size: list[float] | None = Field(default=None, description="[sx, sy, sz] box size in Angstroms (required for vina/gnina/smina).")
    precision: Literal["HTVS", "SP", "XP"] = Field(default="SP", description="Glide precision mode.")
    exhaustiveness: int = Field(default=8, ge=1, le=64)
    num_modes: int = Field(default=9, ge=1, le=50)
    ph: float = Field(default=7.0)
    num_stereoisomers: int = Field(default=1, ge=1, le=32)
    run_ligprep: bool = Field(default=False, description="For Glide: prepend LigPrep step before Glide docking.")
    max_ligands_per_job: int | None = Field(default=None, ge=1, description="For Vina/GNINA/Smina: split large batches into parallel sharded jobs of at most this many ligands.")
    resume: bool = Field(default=True, description="For Vina/GNINA/Smina: skip ligands whose docked pose and log already exist.")
    profile_name: str = Field(default="local", description="ClusterProfile name or YAML path.")
    dry_run: bool = Field(default=False)
    resources_override: dict[str, Any] | None = Field(default=None)
    state_dir: str | None = Field(default=None)


@REGISTRY.register(
    name="submit_docking_batch",
    category="docking",
    description="Generate configs and submit a single or sharded molecular docking campaign (Glide HTVS/SP/XP, AutoDock Vina, GNINA, or Smina) via any ClusterProfile.",
    input_model=SubmitDockingBatchArgs,
)
def _tool_submit_docking_batch(args: SubmitDockingBatchArgs) -> ToolResult:
    res = docking.submit_docking_batch(**args.model_dump())
    return ToolResult(
        tool="submit_docking_batch",
        summary=f"Created {res['job_count']} {res['backend']} docking job(s) on profile='{res['profile']}'.",
        data={k: v for k, v in res.items() if k != "jobs"} | {"jobs_preview": res["jobs"][:10]},
        artifacts={"batch_manifest": res["batch_manifest_path"]},
        warnings=res.get("warnings", []),
    )


class AggregateFunnelArgs(BaseModel):
    score_files: list[str] = Field(description="List of docking score CSV paths or glob patterns.")
    id_col: str | None = Field(default=None)
    score_col: str = Field(default="average_score", description="Primary ranking column (prefer mean/ave score over single-pose min).")
    min_score_col: str | None = Field(default="min_score")
    score_cutoffs: list[float] | None = Field(default=None, description="Cutoffs to count enriched hits (default [-8.0, -9.0, -9.5, -10.0]).")
    top_k: int = Field(default=250, ge=1, le=50000)
    bin_width: float = Field(default=0.5, gt=0.0)
    output_csv: str | None = Field(default=None, description="Optional CSV path to write top_k hits.")
    xp_scores_csv: str | None = Field(default=None, description="Optional Stage-2 XP/rescore table to compute SP->XP rank shifts.")
    xp_id_col: str | None = Field(default=None)
    xp_score_col: str | None = Field(default=None)


@REGISTRY.register(
    name="aggregate_screening_funnel",
    category="docking",
    description="Stream-aggregate multi-file virtual screening scores (millions of rows) with enrichment cutoffs, score histogram, Top-K export, and optional SP->XP rank-shift analysis.",
    input_model=AggregateFunnelArgs,
)
def _tool_aggregate_funnel(args: AggregateFunnelArgs) -> ToolResult:
    res = docking.aggregate_screening_funnel(**args.model_dump())
    artifacts = {"top_hits_csv": res["output_csv"]} if res.get("output_csv") else {}
    return ToolResult(
        tool="aggregate_screening_funnel",
        summary=(
            f"Aggregated {res['valid_scored_rows']:,} scored compounds across {len(res['files_processed'])} file(s); "
            f"best={res['score_stats']['min']}, mean={res['score_stats']['mean']}, cutoffs={res['cutoff_counts']}."
        ),
        data=res,
        artifacts=artifacts,
    )


class SelectDiverseArgs(BaseModel):
    candidates_csv: str = Field(description="CSV table of top-ranked candidates containing SMILES and score columns.")
    smiles_col: str | None = Field(default=None)
    id_col: str | None = Field(default=None)
    score_col: str | None = Field(default=None)
    top_n: int = Field(default=16, ge=1, le=1000)
    similarity_threshold: float = Field(default=0.70, ge=0.0, le=1.0)
    output_csv: str | None = Field(default=None)


@REGISTRY.register(
    name="select_diverse_candidates",
    category="docking",
    description="Select chemically diverse, top-scoring candidates (score-prioritized greedy diversity filter using RDKit Morgan Tanimoto or SMILES shingle Jaccard).",
    input_model=SelectDiverseArgs,
)
def _tool_select_diverse(args: SelectDiverseArgs) -> ToolResult:
    res = docking.select_diverse_candidates(**args.model_dump())
    artifacts = {"selected_csv": res["output_csv"]} if res.get("output_csv") else {}
    return ToolResult(
        tool="select_diverse_candidates",
        summary=(
            f"Selected {res['selected_count']}/{res['input_count']} diverse candidates "
            f"(threshold={res['similarity_threshold']}, backend={res['similarity_backend']})."
        ),
        data=res,
        artifacts=artifacts,
    )


class EvaluateRedockingRMSDArgs(BaseModel):
    reference_ligand_path: str = Field(description="Path to native co-crystallized reference ligand (PDB/PDBQT/SDF).")
    docked_poses_path: str = Field(description="Path to multi-pose docked output (PDBQT/PDB/SDF).")
    rmsd_threshold_A: float = Field(default=2.0, gt=0.0, description="QC pass threshold in Angstroms (standard: 2.0 A).")


@REGISTRY.register(
    name="evaluate_redocking_rmsd",
    category="docking",
    description="Evaluate native ligand redocking QC by computing permutation- and symmetry-invariant heavy-atom RMSD across all docked poses (also extracts Vina/GNINA affinity & CNN scores).",
    input_model=EvaluateRedockingRMSDArgs,
)
def _tool_evaluate_redocking_rmsd(args: EvaluateRedockingRMSDArgs) -> ToolResult:
    res = docking.evaluate_redocking_rmsd(**args.model_dump())
    return ToolResult(
        tool="evaluate_redocking_rmsd",
        summary=(
            f"Redocking QC ({res['heavy_atom_count']} heavy atoms, {res['pose_count']} poses): "
            f"top1_RMSD={res['top1_rmsd_A']} A (pass={res['top1_passed']}), "
            f"best_RMSD={res['best_rmsd_A']} A (mode {res['best_rmsd_mode']}, pass={res['any_pose_passed']})."
        ),
        data=res,
    )


# ---------------------------------------------------------------------------
# 5. All-Atom AMBER MD, Dual-Perspective MM-GBSA & Ternary Mechanism Audit
# ---------------------------------------------------------------------------

class PrepareMDSystemArgs(BaseModel):
    name: str = Field(description="Simulation system name (e.g. 'E216_InsP5_NPT').")
    receptor_pdb: str = Field(description="Prepared receptor complex PDB path.")
    out_dir: str = Field(description="Output root directory for MD system files.")
    ligand_pdb: str | None = Field(default=None, description="Optional ligand PDB (omit for Apo control).")
    ligand_resname: str = Field(default="LIG")
    ligand_net_charge: int = Field(default=0, description="Formal charge of ligand (e.g. -1 for JA-Ile, 0 for neutral E216-0810).")
    charge_method: Literal["resp", "bcc"] = Field(default="resp", description="'resp' (Gaussian 16 B3LYP/6-31G* SMD) or 'bcc' (AM1-BCC).")
    cofactor_mol2: str | None = Field(default=None, description="Optional endogenous cofactor mol2 (e.g. InsP5).")
    cofactor_frcmod: str | None = Field(default=None, description="Optional cofactor frcmod file.")
    cofactor_resname: str | None = Field(default=None, description="Cofactor resname (e.g. 'IHP' or 'IP5').")
    protein_res_range: str = Field(default="1-759")
    degron_res_range: str | None = Field(default="742-759")
    ligand_resnum: int | None = Field(default=760)
    water_model: Literal["TIP3P", "OPC"] = Field(default="TIP3P")
    box_buffer: float = Field(default=20.0, ge=8.0, le=40.0)
    production_ns: float = Field(default=200.0, gt=0.0)
    ensemble: Literal["NPT", "NVT"] = Field(default="NPT", description="Production ensemble (NPT recommended).")
    temp_k: float = Field(default=300.0)
    cutoff: float = Field(default=12.0)
    save_ps: float = Field(default=10.0)


@REGISTRY.register(
    name="prepare_md_system",
    category="md",
    description="Generate complete AMBER ff14SB/GAFF2/TIP3P MD input package (Gaussian RESP or AM1-BCC ligand prep, optional InsP5 cofactor, tleap, 4-step min, heat, 4-step NPT dens, NPT/NVT prod, and cpptraj scripts).",
    input_model=PrepareMDSystemArgs,
)
def _tool_prepare_md_system(args: PrepareMDSystemArgs) -> ToolResult:
    res = md.prepare_md_system(**args.model_dump())
    return ToolResult(
        tool="prepare_md_system",
        summary=(
            f"Prepared AMBER MD system '{res['name']}' ({res['production_ns']} ns {res['ensemble']}, "
            f"charge_method={res['charge_method']}, cofactor={res['cofactor_resname']})."
        ),
        data=res,
        artifacts={"manifest": res["manifest_path"], "tleap_in": res["artifacts"]["tleap_in"], "prod_in": res["artifacts"]["prod.in"]},
    )


class SubmitMDPipelineArgs(BaseModel):
    system_dir: str = Field(description="Path to MD system directory created by prepare_md_system.")
    stage: Literal["equilibration", "production", "full"] = Field(default="full")
    prmtop_path: str | None = Field(default=None, description="Optional existing model.prmtop path.")
    restart_path: str | None = Field(default=None, description="Optional restart file for production stage.")
    profile_name: str = Field(default="pbs_amber_gpu", description="ClusterProfile name or YAML path.")
    dry_run: bool = Field(default=False)
    resources_override: dict[str, Any] | None = Field(default=None)
    state_dir: str | None = Field(default=None)


@REGISTRY.register(
    name="submit_md_pipeline",
    category="md",
    description="Submit AMBER pmemd.cuda equilibration, production MD, or full pipeline via any ClusterProfile (Local/PBS/Slurm/SSH).",
    input_model=SubmitMDPipelineArgs,
)
def _tool_submit_md_pipeline(args: SubmitMDPipelineArgs) -> ToolResult:
    res = md.submit_md_pipeline(**args.model_dump())
    job = res["job"]
    return ToolResult(
        tool="submit_md_pipeline",
        summary=f"AMBER MD ({args.stage}) job '{job['job_id']}' status={job['status']} on profile='{job['profile_name']}' ({job['scheduler']}).",
        data=res,
        artifacts={"script": job["script_path"]},
        warnings=res.get("warnings", []),
    )


class SubmitDualMMGBSAArgs(BaseModel):
    name: str = Field(description="System label (e.g. 'E216-0810').")
    solvated_prmtop: str = Field(description="Path to solvated model.prmtop.")
    trajectory_path: str = Field(description="Path to production trajectory (.cdf/.nc).")
    out_dir: str = Field(description="Output directory for Dual MM-GBSA jobs.")
    mode: Literal["dual", "lig", "degron", "apo"] = Field(default="dual", description="'dual' runs both dG_lig and dG_degron; 'apo' runs degron baseline only.")
    receptor_mask_lig: str = Field(default=":1-759")
    ligand_mask_lig: str = Field(default=":760")
    receptor_mask_degron: str = Field(default=":1-741,760")
    degron_mask: str = Field(default=":742-759")
    startframe: int = Field(default=8000, ge=1)
    endframe: int = Field(default=10000, ge=1)
    interval: int = Field(default=10, ge=1)
    igb: int = Field(default=2)
    saltcon: float = Field(default=0.100)
    idecomp: int = Field(default=1)
    mpi_procs: int = Field(default=1, ge=1, le=128)
    profile_name: str = Field(default="pbs_amber_gpu")
    dry_run: bool = Field(default=False)
    resources_override: dict[str, Any] | None = Field(default=None)
    state_dir: str | None = Field(default=None)


@REGISTRY.register(
    name="submit_dual_mmgbsa",
    category="md",
    description="Generate ante-MMPBSA topology splits and dispatch Dual-Perspective MM-GBSA (dG_lig + dG_degron + per-residue decomposition) via any ClusterProfile.",
    input_model=SubmitDualMMGBSAArgs,
)
def _tool_submit_dual_mmgbsa(args: SubmitDualMMGBSAArgs) -> ToolResult:
    res = md.submit_dual_mmgbsa(**args.model_dump())
    return ToolResult(
        tool="submit_dual_mmgbsa",
        summary=f"Created {len(res['jobs'])} MM-GBSA job(s) (mode='{res['mode']}') for '{res['name']}'.",
        data=res,
        artifacts={"manifest": res["manifest_path"]},
        warnings=res.get("warnings", []),
    )


class AnalyzeMDOutputArgs(BaseModel):
    mdout_path: str | None = Field(default=None, description="Path to AMBER .out file (e.g. md200ns.out or dens4out.out).")
    rmsd_dat_path: str | None = Field(default=None, description="Path to cpptraj RMSD .dat file.")
    mmpbsa_dat_path: str | None = Field(default=None, description="Path to MMPBSA.py FINAL_RESULTS_MMPBSA.dat.")


@REGISTRY.register(
    name="analyze_md_output",
    category="md",
    description="Parse real AMBER mdout logs (time, temp, energy, density, completion), cpptraj RMSD tables, and MMPBSA.py FINAL_RESULTS_MMPBSA.dat into compact JSON.",
    input_model=AnalyzeMDOutputArgs,
)
def _tool_analyze_md_output(args: AnalyzeMDOutputArgs) -> ToolResult:
    res = md.analyze_md_output(**args.model_dump())
    parts = []
    if "mdout" in res:
        m = res["mdout"]
        parts.append(f"mdout={m['elapsed_ns']} ns (completed={m['completed']}, T={m['temperature_K'].get('mean')} K)")
    if "rmsd" in res:
        r = res["rmsd"]
        parts.append(f"rmsd_mean={r['all_frames'].get('mean')} A")
    if "mmgbsa" in res:
        dt = res["mmgbsa"]["terms"].get("DELTA TOTAL", {})
        parts.append(f"DELTA_TOTAL={dt.get('mean')} kcal/mol")
    return ToolResult(
        tool="analyze_md_output",
        summary="; ".join(parts) or "Parsed AMBER outputs.",
        data=res,
    )


class EvaluateTernaryMechanismArgs(BaseModel):
    summary_csv: str = Field(description="Path to MD + Dual MM-GBSA summary CSV (e.g. table1_md_mmgbsa_summary.csv).")
    residue_decomp_csv: str | None = Field(default=None, description="Optional per-residue MM-GBSA decomposition CSV across pocket zones.")
    apo_system_id: str = Field(default="Apo")
    native_agonist_id: str = Field(default="JA-Ile")
    agonist_gap_threshold: float = Field(default=10.0, description="Max dG_degron gap (kcal/mol) vs native agonist to qualify as putative full agonist.")
    ligand_rmsd_cutoff: float = Field(default=2.0)
    strong_binder_dg_cutoff: float = Field(default=-25.0)


@REGISTRY.register(
    name="evaluate_ternary_mechanism",
    category="md",
    description="Classify ternary molecular-glue candidates (putative agonist vs orthosteric competitive antagonist/modulator) using Dual MM-GBSA gluing gaps and 3-zone per-residue energy decomposition.",
    input_model=EvaluateTernaryMechanismArgs,
)
def _tool_evaluate_ternary_mechanism(args: EvaluateTernaryMechanismArgs) -> ToolResult:
    res = md.evaluate_ternary_mechanism(**args.model_dump())
    counts: dict[str, int] = {}
    for c in res["candidates"]:
        cls = c["classification"]
        counts[cls] = counts.get(cls, 0) + 1
    return ToolResult(
        tool="evaluate_ternary_mechanism",
        summary=f"Evaluated {len(res['candidates'])} candidate(s) against Apo & {args.native_agonist_id}: {counts}",
        data=res,
    )
