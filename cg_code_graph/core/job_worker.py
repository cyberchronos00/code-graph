"""Subprocess entry for per-file extraction workers.

Started as ``python -m cg_code_graph.core.job_worker``. Does not import the
parent ``__main__``, so pytest, ``python -c``, and a long-lived MCP process
can all launch workers.
"""
from __future__ import annotations

import importlib
import pickle
import sys
from pathlib import Path


def _resolve(mod_name: str, qual: str):
    obj = importlib.import_module(mod_name)
    for part in qual.split("."):
        obj = getattr(obj, part)
    return obj


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    mod_name, qual, inp, outp = args
    fn = _resolve(mod_name, qual)
    items = pickle.loads(Path(inp).read_bytes())
    Path(outp).write_bytes(pickle.dumps([fn(x) for x in items], protocol=pickle.HIGHEST_PROTOCOL))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
