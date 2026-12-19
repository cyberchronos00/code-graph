"""Local MCP usage log and `cg stats --session` summary.

Each MCP tool call appends one JSONL line (UTC timestamp, tool, repo, duration_ms,
result_bytes, ok). Logging never raises into the MCP call. Default path is
`<cache root>/usage.jsonl` (`~/.cache/cg/usage.jsonl`, or `$CG_CACHE`). Override
with `CG_USAGE_LOG`. `CG_NO_USAGE_LOG=1` turns logging off.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .core.env import flag, get as cg_env


def enabled() -> bool:
    return not flag("NO_USAGE_LOG")


def log_path() -> Path:
    override = cg_env("USAGE_LOG")
    if override:
        return Path(override).expanduser()
    from .core.cache import root
    return root() / "usage.jsonl"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log_call(*, tool: str, repo: str | None, duration_ms: float, result_bytes: int, ok: bool) -> None:
    """Append one JSONL row. Any failure is swallowed so an MCP call cannot fail from logging."""
    try:
        if not enabled():
            return
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "ts": _now(),
            "tool": tool,
            "repo": repo or None,
            "duration_ms": round(float(duration_ms), 3),
            "result_bytes": int(result_bytes),
            "ok": bool(ok),
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, separators=(",", ":")) + "\n")
    except Exception:  # noqa: BLE001 - logging must never fail the MCP call
        return


def _parse_ts(value: str) -> datetime | None:
    raw = (value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def read_rows(path: Path | None = None, since: str | None = None) -> list[dict]:
    path = path or log_path()
    cutoff = _parse_ts(since) if since else None
    rows: list[dict] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return rows
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        if cutoff is not None:
            ts = _parse_ts(str(row.get("ts") or ""))
            if ts is None or ts < cutoff:
                continue
        rows.append(row)
    return rows


def summarize(since: str | None = None, path: Path | None = None) -> dict:
    rows = read_rows(path=path, since=since)
    by_tool: Counter[str] = Counter()
    by_repo: Counter[str] = Counter()
    total_ms = 0.0
    total_bytes = 0
    errors = 0
    for row in rows:
        by_tool[str(row.get("tool") or "?")] += 1
        repo = row.get("repo")
        by_repo[str(repo) if repo else "(none)"] += 1
        try:
            total_ms += float(row.get("duration_ms") or 0)
        except (TypeError, ValueError):
            pass
        try:
            total_bytes += int(row.get("result_bytes") or 0)
        except (TypeError, ValueError):
            pass
        if row.get("ok") is False:
            errors += 1
    n = len(rows)
    return {
        "path": str(path or log_path()),
        "since": since,
        "calls": n,
        "errors": errors,
        "avg_latency_ms": round(total_ms / n, 3) if n else 0.0,
        "total_bytes": total_bytes,
        "by_tool": dict(sorted(by_tool.items(), key=lambda kv: (-kv[1], kv[0]))),
        "by_repo": dict(sorted(by_repo.items(), key=lambda kv: (-kv[1], kv[0]))),
    }


def render(doc: dict) -> str:
    lines = [
        f"MCP usage  {doc['path']}",
        f"calls {doc['calls']}  errors {doc['errors']}  "
        f"avg latency {doc['avg_latency_ms']} ms  bytes {doc['total_bytes']}",
    ]
    if doc.get("since"):
        lines.insert(1, f"since {doc['since']}")
    if doc["by_tool"]:
        lines.append("by tool:")
        lines += [f"  {k:20} {c}" for k, c in doc["by_tool"].items()]
    if doc["by_repo"]:
        lines.append("by repo:")
        lines += [f"  {k:20} {c}" for k, c in doc["by_repo"].items()]
    if not doc["calls"]:
        lines.append("no MCP tool calls logged")
    return "\n".join(lines)
