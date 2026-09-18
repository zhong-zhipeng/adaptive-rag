"""Tool registry and dispatch."""

from __future__ import annotations

from typing import Any

from app.core.exceptions import InvalidRequestError
from app.tools.base import Tool


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise InvalidRequestError(f"unknown tool: {name}") from exc

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def openai_tools(self, allowed: set[str] | None = None) -> list[dict[str, Any]]:
        return [
            tool.openai_schema()
            for tool in self._tools.values()
            if allowed is None or tool.name in allowed
        ]

    def names(self) -> list[str]:
        return list(self._tools)
