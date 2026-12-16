---
name: cluster-dispatch
description: Adapting CADD screening and AlphaFold/Boltz jobs to any compute environment (Local workstation, PBS Pro, Slurm, or SSH-remote HPC cluster) using declarative YAML ClusterProfiles and asynchronous job monitoring.
---

# Cluster Environment Adaptation & Asynchronous Job Dispatch

Use this skill whenever configuring a new compute cluster, switching between local testing and HPC production runs, or monitoring/cancelling long-running CADD jobs.

## Dual-Surface Tool Invocation
- **Bundled Skill Script (Zero-Setup)**: `python3 skills/cluster-dispatch/scripts/cluster_tool.py <tool_name> --args-json '<json>'` (run with `--list` to inspect tool schemas).
- **MCP**: `detect_environment`, `probe_cluster`, `list_cluster_profiles`, `register_cluster_profile`, `list_jobs`, `check_job_status`, `cancel_job`.
- **CLI (Pi Agent / Bash)**: `cadd-cli env`, `cadd-cli profiles list`, `cadd-cli profiles probe <profile>`, `cadd-cli jobs list`, `cadd-cli jobs status <job_id>`.

## Adapting to Any Cluster Environment

1. **Inspect Available Profiles & Host Capabilities**
   - Run `detect_environment` and `list_cluster_profiles` to verify whether the current host is a local workstation, a PBS/Slurm login node, or a controller pushing jobs over SSH.

2. **Add a New Cluster Without Modifying Code (`register_cluster_profile`)**
   - Every cluster difference—scheduler (`local`, `pbs`, `slurm`, `ssh`), queue/partition, GPU count, `module load`, Conda env, custom environment exports (`SCHRODINGER`, `CUDA_HOME`), binary/container wrappers (`singularity exec --nv ...`), and node-local scratch staging (`stage_to_scratch: true`, `scratch_dir`, `fallback_scratch_dir`)—is configured purely in YAML.
   - To add a new lab cluster, call `register_cluster_profile` to write a new profile YAML under `configs/profiles/` or `~/.config/cadd-kit/profiles/`.

3. **Dry-Run Before Scaling Out**
   - When targeting a remote or newly configured cluster profile, run a small 1-shard batch with `dry_run=true` first and inspect the rendered `.pbs` / `.slurm` / `.sh` script and `rsync` commands before submitting hundreds of shards.

4. **Scratch Staging Safety**
   - Profiles with `stage_to_scratch: true` automatically copy inputs to fast compute-node scratch (with primary → fallback directory resolution) and install a bash `EXIT` trap that syncs outputs back to the shared workdir even on early termination.

5. **Asynchronous Job Lifecycle**
   - All heavy tools (`submit_structure_prediction`, `prepare_ligands_3d` with `ligprep`, `submit_docking_batch`) return immediately with `job_id`s and manifest paths persisted in `.cadd_jobs/jobs.json`.
   - Use `check_job_status` to poll individual jobs or an entire `docking_batch_manifest.json` and inspect log tails; use `cancel_job` to abort runaway runs cleanly.
