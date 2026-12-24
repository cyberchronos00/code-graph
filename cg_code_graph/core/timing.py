"""Per-stage and per-plugin wall times recorded on ``stats.timings``."""
from __future__ import annotations

import time
from contextlib import contextmanager


STAGES = ("discover", "parse_extract", "resolve", "framework", "db_write",
          "completeness", "starters", "total")


class Timings:
    def __init__(self):
        self.t0 = time.perf_counter()
        self.stages: dict[str, float] = {k: 0.0 for k in STAGES if k != "total"}
        self.plugins: dict[str, dict[str, float]] = {}

    def add(self, stage: str, seconds: float) -> None:
        self.stages[stage] = self.stages.get(stage, 0.0) + seconds

    def add_plugin(self, name: str, **parts: float) -> None:
        row = self.plugins.setdefault(name, {})
        for k, v in parts.items():
            row[k] = round(row.get(k, 0.0) + float(v), 4)

    @contextmanager
    def span(self, stage: str):
        t = time.perf_counter()
        try:
            yield
        finally:
            self.add(stage, time.perf_counter() - t)

    def as_dict(self, jobs: int | None = None) -> dict:
        stages = {k: round(v, 4) for k, v in self.stages.items()}
        stages["total"] = round(time.perf_counter() - self.t0, 4)
        plugins = {name: {k: round(v, 4) for k, v in row.items()}
                   for name, row in sorted(self.plugins.items())}
        # Aliases used by issue #123 wording; existing keys stay for compatibility.
        stages["extract"] = stages.get("parse_extract", 0.0)
        stages["edge_insert"] = stages.get("db_write", 0.0)
        out = {**stages, "plugins": plugins}
        if jobs is not None:
            out["jobs"] = jobs
        return out


def render_timings(timings: dict | None) -> str:
    """Human-readable ``stats.timings`` breakdown."""
    if not timings:
        return "timings: (none)"
    lines = ["timings:"]
    for key in STAGES:
        if key in timings:
            lines.append(f"  {key:14} {timings[key]:.4f} s")
    for key in ("extract", "edge_insert"):
        if key in timings and key not in STAGES:
            lines.append(f"  {key:14} {timings[key]:.4f} s")
    if timings.get("jobs") is not None:
        lines.append(f"  {'jobs':14} {timings['jobs']}")
    plugins = timings.get("plugins") or {}
    if plugins:
        lines.append("  plugins:")
        for name, row in plugins.items():
            bits = ", ".join(f"{k} {v:.4f}s" for k, v in row.items())
            lines.append(f"    {name}: {bits}")
    return "\n".join(lines)


def profile_report(profile, timings: dict | None, *, limit: int = 30) -> str:
    """Top hotspots from a ``cProfile.Profile`` plus the timings breakdown."""
    import io
    import pstats

    buf = io.StringIO()
    buf.write(render_timings(timings))
    buf.write("\n\nprofile hotspots (cumulative):\n")
    stats = pstats.Stats(profile, stream=buf).sort_stats("cumulative")
    stats.print_stats(limit)
    buf.write("\nprofile hotspots (internal time):\n")
    pstats.Stats(profile, stream=buf).sort_stats("tottime").print_stats(limit)
    return buf.getvalue()
