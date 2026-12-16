"""Unified tool registry powering both the CLI and the MCP server from a single schema source."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel

from cadd_kit.models import ToolResult


@dataclass
class RegisteredTool:
    name: str
    category: str
    description: str
    input_model: type[BaseModel]
    handler: Callable[[BaseModel], ToolResult]

    def mcp_definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_model.model_json_schema(),
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(
        self,
        name: str,
        category: str,
        description: str,
        input_model: type[BaseModel],
    ) -> Callable[[Callable[[Any], ToolResult]], Callable[[Any], ToolResult]]:
        def decorator(fn: Callable[[Any], ToolResult]) -> Callable[[Any], ToolResult]:
            self._tools[name] = RegisteredTool(
                name=name,
                category=category,
                description=description,
                input_model=input_model,
                handler=fn,
            )
            return fn

        return decorator

    def list_tools(self) -> list[RegisteredTool]:
        return list(self._tools.values())

    def get(self, name: str) -> RegisteredTool:
        if name not in self._tools:
            raise KeyError(f"Unknown tool '{name}'. Available: {sorted(self._tools.keys())}")
        return self._tools[name]

    def invoke(self, name: str, raw_args: dict[str, Any] | None = None) -> ToolResult:
        tool = self.get(name)
        try:
            validated = tool.input_model.model_validate(raw_args or {})
            return tool.handler(validated)
        except Exception as exc:
            return ToolResult(
                ok=False,
                tool=name,
                summary=f"Tool '{name}' failed: {exc}",
                error=f"{type(exc).__name__}: {exc}",
            )


REGISTRY = ToolRegistry()
