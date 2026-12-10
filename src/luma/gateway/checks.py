"""Registry of approved read-only checks.

Checks read fixed files under the host's ``/proc`` (or a fixture root in tests). They never start
processes, never accept paths, and never read command lines or environments, which can carry
secrets. Each check has a version, a closed parameter model and bounded output.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_FILE_BYTES = 65_536
MAX_PROCESSES_SCANNED = 4_096


class CheckParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NoParams(CheckParams):
    pass


class TopProcessesParams(CheckParams):
    limit: Annotated[int, Field(ge=1, le=20)] = 5
    sort: Literal["cpu", "memory"] = "cpu"


class HostReader:
    """Reads fixed relative paths under ``root`` without following links out of it."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def read(self, relative: str) -> str:
        path = (self._root / relative).resolve()
        if not path.is_relative_to(self._root):
            raise PermissionError("path escapes the host root")
        with path.open("rb") as handle:
            return handle.read(MAX_FILE_BYTES).decode("utf-8", errors="replace")

    def pids(self) -> list[str]:
        proc = self._root / "proc"
        names = sorted((entry for entry in os.listdir(proc) if entry.isdigit()), key=int)
        return names[:MAX_PROCESSES_SCANNED]


def _load_average(host: HostReader, _: CheckParams) -> dict[str, Any]:
    fields = host.read("proc/loadavg").split()
    running, total = fields[3].split("/")
    return {
        "load1": float(fields[0]),
        "load5": float(fields[1]),
        "load15": float(fields[2]),
        "runnable": int(running),
        "processes": int(total),
    }


def _meminfo(host: HostReader) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in host.read("proc/meminfo").splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[key.strip()] = int(parts[0])
    return values


def _memory(host: HostReader, _: CheckParams) -> dict[str, Any]:
    info = _meminfo(host)
    total = info.get("MemTotal")
    available = info.get("MemAvailable")
    used_pct = (
        round(100 * (total - available) / total, 2) if total and available is not None else None
    )
    return {
        "total_kb": total,
        "available_kb": available,
        "used_pct": used_pct,
        "swap_total_kb": info.get("SwapTotal"),
        "swap_free_kb": info.get("SwapFree"),
    }


def _uptime(host: HostReader, _: CheckParams) -> dict[str, Any]:
    return {"uptime_seconds": float(host.read("proc/uptime").split()[0])}


def _safe_name(raw: str) -> str:
    cleaned = "".join(ch for ch in raw.strip() if ch.isprintable())
    return cleaned[:32] or "?"


def _top_processes(host: HostReader, params: CheckParams) -> dict[str, Any]:
    assert isinstance(params, TopProcessesParams)
    rows: list[dict[str, Any]] = []
    for pid in host.pids():
        try:
            stat = host.read(f"proc/{pid}/stat")
            status = host.read(f"proc/{pid}/status")
            name = host.read(f"proc/{pid}/comm")
        except (OSError, PermissionError):
            continue  # process exited or not readable: skip, never fail the check
        after = stat.rpartition(")")[2].split()
        if len(after) < 13:
            continue
        cpu_ticks = int(after[11]) + int(after[12])  # utime + stime
        rss_kb = 0
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                rss_kb = int(line.split()[1])
        rows.append(
            {"pid": int(pid), "name": _safe_name(name), "cpu_ticks": cpu_ticks, "rss_kb": rss_kb}
        )
    key = "cpu_ticks" if params.sort == "cpu" else "rss_kb"
    rows.sort(key=lambda row: (-int(row[key]), int(row["pid"])))
    return {"processes": rows[: params.limit], "scanned": len(rows), "sort": params.sort}


@dataclass(frozen=True)
class CheckSpec:
    name: str
    version: int
    params: type[CheckParams]
    run: Callable[[HostReader, CheckParams], dict[str, Any]]
    timeout_seconds: float = 5.0


DEFAULT_CHECKS: dict[str, CheckSpec] = {
    spec.name: spec
    for spec in (
        CheckSpec("load_average", 1, NoParams, _load_average),
        CheckSpec("memory_info", 1, NoParams, _memory),
        CheckSpec("uptime", 1, NoParams, _uptime),
        CheckSpec("top_processes", 1, TopProcessesParams, _top_processes),
    )
}
