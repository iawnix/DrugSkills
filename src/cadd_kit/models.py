"""Core Pydantic v2 data models for tools, jobs, and cluster execution profiles."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SSHConfig(BaseModel):
    host: str
    user: str | None = None
    port: int | None = None
    identity_file: str | None = None
    remote_workdir: str = "~/cadd_runs"
    remote_scheduler: Literal["local", "pbs", "slurm"] = "pbs"
    extra_ssh_args: list[str] = Field(default_factory=list)


class ResourceSpec(BaseModel):
    ncpus: int = 4
    ngpus: int = 0
    mem: str = "16GB"
    walltime: str = "24:00:00"
    nodes: int = 1
    queue: str | None = None
    partition: str | None = None
    account: str | None = None
    host: str | None = None
    extra_directives: list[str] = Field(default_factory=list)


class ClusterProfile(BaseModel):
    """Declarative execution profile supporting local, PBS, Slurm, and SSH-remote HPC."""

    name: str
    description: str = ""
    scheduler: Literal["local", "pbs", "slurm", "ssh"] = "local"
    resources: ResourceSpec = Field(default_factory=ResourceSpec)
    modules: list[str] = Field(default_factory=list)
    conda_sh: str | None = None
    conda_env: str | None = None
    setup_commands: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    scratch_dir: str | None = None
    fallback_scratch_dir: str | None = None
    stage_to_scratch: bool = False
    auto_select_gpu_uuid: bool = False
    tool_paths: dict[str, str] = Field(default_factory=dict)
    ssh: SSHConfig | None = None

    def resolve_tool(self, tool_name: str, default: str | None = None) -> str:
        return self.tool_paths.get(tool_name, default or tool_name)


class JobSpec(BaseModel):
    """Engine-agnostic specification for a single or sharded compute job."""

    name: str
    kind: Literal["structure_prediction", "ligand_prep", "docking", "md", "mmgbsa", "custom"]
    backend: str
    workdir: str
    commands: list[str]
    profile_name: str = "local"
    resources_override: dict[str, Any] = Field(default_factory=dict)
    inputs: list[str] = Field(default_factory=list)
    expected_outputs: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class JobRecord(BaseModel):
    """Persistent state of a submitted or dry-run compute job."""

    job_id: str
    name: str
    kind: str
    backend: str
    profile_name: str
    scheduler: str
    status: Literal[
        "rendered",
        "submitted",
        "queued",
        "running",
        "completed",
        "failed",
        "cancelled",
        "unknown",
    ]
    workdir: str
    script_path: str
    log_path: str
    external_id: str | None = None
    pid: int | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    exit_code: int | None = None
    expected_outputs: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    """Context-safe standardized envelope returned by both CLI and MCP tools."""

    ok: bool = True
    tool: str
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
    artifacts: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
