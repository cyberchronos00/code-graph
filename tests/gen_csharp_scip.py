"""Write the synthetic scip-dotnet index for tests/csharp_exact_fixture.

The fixture is not built with scip-dotnet. Occurrences use the same symbol shape a C# SCIP
indexer writes (`scip-dotnet nuget . . Demo/Calc#Add().`) and sit on the source line of the name.
Later.cs is omitted so that file stays heuristic. Regenerate with
`python tests/gen_csharp_scip.py` from the repo root.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "cg_code_graph" / "plugins" / "scip"))
import scip_pb2  # noqa: E402

FIX = ROOT / "tests" / "csharp_exact_fixture"

# (relative path, (line 0-based, symbol, definition))
DOCS = [
    ("Calc.cs", [
        (0, "scip-dotnet nuget . . Demo/", True),
        (2, "scip-dotnet nuget . . Demo/Calc#", True),
        (4, "scip-dotnet nuget . . Demo/Calc#Value.", True),
        (6, "scip-dotnet nuget . . Demo/Calc#Add().", True),
    ]),
    ("Use.cs", [
        (2, "scip-dotnet nuget . . Demo/Use#", True),
        (4, "scip-dotnet nuget . . Demo/Use#Go().", True),
        (6, "scip-dotnet nuget . . Demo/Calc#", False),
        (6, "scip-dotnet nuget . . Demo/Calc#.ctor().", False),
        (7, "scip-dotnet nuget . . Demo/Calc#Add().", False),
    ]),
]


def add_occ(doc, line: int, symbol: str, definition: bool) -> None:
    o = doc.occurrences.add()
    o.range.extend([line, 0, line, 1])
    o.enclosing_range.extend([line, 0, line, 1])
    o.symbol = symbol
    if definition:
        o.symbol_roles = scip_pb2.SymbolRole.Definition


def write_index(path: Path) -> None:
    idx = scip_pb2.Index()
    idx.metadata.tool_info.name = "scip-dotnet"
    idx.metadata.tool_info.version = "synthetic"
    idx.metadata.project_root = "."
    for rel, occs in DOCS:
        doc = idx.documents.add()
        doc.relative_path = rel
        doc.language = "csharp"
        for line, symbol, definition in occs:
            add_occ(doc, line, symbol, definition)
    path.write_bytes(idx.SerializeToString())


def main() -> None:
    write_index(FIX / "index.scip")
    print(f"wrote {FIX / 'index.scip'}")


if __name__ == "__main__":
    main()
