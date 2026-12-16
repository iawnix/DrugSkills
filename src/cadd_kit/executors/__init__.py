"""Executor factory and profile exports."""

from __future__ import annotations

from cadd_kit.executors.base import BaseExecutor
from cadd_kit.executors.local import LocalExecutor
from cadd_kit.executors.pbs import PBSExecutor
from cadd_kit.executors.profiles import detect_capabilities, list_profiles, load_profile, probe_cluster, save_profile
from cadd_kit.executors.slurm import SlurmExecutor
from cadd_kit.executors.ssh import SSHExecutor
from cadd_kit.executors.store import JobStore
from cadd_kit.models import ClusterProfile


def get_executor(profile: ClusterProfile) -> BaseExecutor:
    if profile.scheduler == "local":
        return LocalExecutor(profile)
    if profile.scheduler == "pbs":
        return PBSExecutor(profile)
    if profile.scheduler == "slurm":
        return SlurmExecutor(profile)
    if profile.scheduler == "ssh":
        return SSHExecutor(profile)
    raise ValueError(f"Unsupported scheduler: {profile.scheduler}")


__all__ = [
    "BaseExecutor",
    "JobStore",
    "LocalExecutor",
    "PBSExecutor",
    "SSHExecutor",
    "SlurmExecutor",
    "detect_capabilities",
    "get_executor",
    "list_profiles",
    "load_profile",
    "probe_cluster",
    "save_profile",
]
