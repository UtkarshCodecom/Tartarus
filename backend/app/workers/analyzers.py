"""The small analyzer contract the worker runs against.

The real analyzer interface and registry are a separate issue (#159). Until
it lands, the worker only needs this much from a tool, so this file holds a
stand-in with the same shape. Switching over means replacing the imports
here and deleting ``FileInfoAnalyzer``; ``jobs.py`` does not change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

AnalyzerStatus = Literal["found", "nothing", "error", "timeout", "skipped"]


@dataclass(frozen=True)
class AnalysisContext:
    """Everything one analyzer needs to look at an image."""

    image_path: Path
    mime: str
    deep: bool = False
    password: str | None = None


@dataclass
class AnalyzerResult:
    status: AnalyzerStatus
    summary: str
    output: str = ""
    files: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


class Analyzer(Protocol):
    name: str
    label: str
    supported_mimes: tuple[str, ...]  # empty means "every image type"
    needs_password: bool
    deep_only: bool
    timeout: float | None  # None means "use the default tool timeout"

    def run(self, ctx: AnalysisContext) -> AnalyzerResult: ...


class FileInfoAnalyzer:
    """Placeholder tool: reports the file size and type."""

    name = "file_info"
    label = "File info"
    supported_mimes: tuple[str, ...] = ()
    needs_password = False
    deep_only = False
    timeout: float | None = None

    def run(self, ctx: AnalysisContext) -> AnalyzerResult:
        size = ctx.image_path.stat().st_size
        return AnalyzerResult(
            status="nothing",
            summary=f"{ctx.mime}, {size} bytes",
            output=f"type: {ctx.mime}\nsize: {size} bytes",
            meta={"size": size, "mime": ctx.mime},
        )


def load_analyzers() -> list[Analyzer]:
    """Return the analyzers the worker should run, in order."""
    return [FileInfoAnalyzer()]
