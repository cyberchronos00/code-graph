"""Programs a test starts in a subprocess, in languages other than Python (#60; Python: plugins/python/subproc.py).

A source scan over test code (and helpers) finds process starts whose program is the project's own entry point and
adds CALLS (attrs.via = "subprocess", attrs.how) from the enclosing function / test to it; `isolate_tests` turns them
into TEST_CALLS, so `cg tests` counts the test for what the program reaches:

  * Rust: `env!("CARGO_BIN_EXE_x")`, `Command::cargo_bin("x")` / `cargo_bin!("x")` (assert_cmd, escargot) ->
    the `main` of bin target `x` (Cargo.toml, auto-discovered `src/main.rs` / `src/bin/*`); `CARGO_PKG_NAME` -> the
    bin named like the test's package;
  * Node: `spawn / spawnSync / execFile / execFileSync / fork / exec / execSync` (child_process) and
    `execa / execaSync / execaNode / execaCommand` running `node | tsx | ts-node | bun | process.execPath` with a
    project script, `fork(script)`, or a `package.json` `bin` name -> that script's module node;
  * PHP: `new Process(['php', 'artisan', 'x'])`, `Process::run('php artisan x')`, `exec / shell_exec / system /
    passthru('php artisan x')` -> the artisan command node (`$this->artisan()` and `Artisan::call()` are modelled by
    the Laravel plugin);
  * Dart: `Process.run / runSync / start('dart', ['run'?, 'bin/x.dart', ...])`, `TestProcess.start(...)`
    (`Platform.resolvedExecutable` as the program too) -> `main` of that file;
  * Go: `exec.Command` / `exec.CommandContext` of `go run ./cmd/x`, a binary produced by `go build -o … ./cmd/x`,
    or `os.Args[0]` / `os.Executable()` (the test binary of a `package main` test) -> that package's `main`.
Names passed in the call are read from their last assignment earlier in the same function
(`var script = p.join(dir, '../bin/x.dart')`), from a helper that returns the list or the script path
(`makeArgs()` in the same file or an imported helper), and from promisified / renamed starters
(`util.promisify(childProcess.execFile)`, `const run = childProcess.execFile`). Extensionless Node scripts
(`tests/fixtures/pm` with a `node` shebang, or run by `node` / `process.execPath`) resolve like `.js` files.
A program name built at run time (`${name}-${subcommand}`) is counted as `dynamic_program` with a sample.
"""
from __future__ import annotations

import json
import re
import shlex
from bisect import bisect_right
from collections import defaultdict

from .core.model import RESOLVED

JS_EXT = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx")
SCAN_EXT = JS_EXT + (".rs", ".php", ".dart", ".go")
LIT = re.compile(r"""(?P<q>['"`])(?P<s>(?:\\.|(?!(?P=q)).)*?)(?P=q)""", re.S)
RUST_RX = re.compile(r'CARGO_BIN_EXE_([A-Za-z0-9_\-]+)|cargo_bin!?\s*\(\s*(?:"([^"]+)"|env!\s*\(\s*"CARGO_PKG_NAME"\s*\))')
JS_STARTERS = ("spawn", "spawnSync", "execFile", "execFileSync", "fork", "exec", "execSync", "execa", "execaSync",
               "execaNode", "execaCommand", "execaCommandSync")
JS_RX = re.compile(r"\b(" + "|".join(JS_STARTERS) + r")\s*\(")
JS_ALIAS_RX = re.compile(
    r"(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*"
    r"(?:(?:util\.)?promisify\s*\(\s*(?:(?:child_process|childProcess|cp)\.)?(" + "|".join(JS_STARTERS) + r")\s*\)"
    r"|(?:child_process|childProcess|cp)\.(" + "|".join(JS_STARTERS) + r"))")
JS_IMPORT_RX = re.compile(
    r"""(?:require\s*\(\s*['"](\.[^'"]+)['"]\s*\)|from\s+['"](\.[^'"]+)['"]|import\s*\(\s*['"](\.[^'"]+)['"]\s*\))""")
PHP_RX = re.compile(r"new\s+Process\s*\(|Process::(?:run|start|pipe)\s*\(|\b(?:exec|shell_exec|system|passthru)\s*\(")
DART_RX = re.compile(r"\b(?:Process\.(?:run|runSync|start)|TestProcess\.start)\s*\(")
GO_RX = re.compile(r"\bexec\.(Command|CommandContext)\s*\(")
JS_RUNTIMES = {"node", "nodejs", "tsx", "ts-node", "bun", "deno"}
JS_NODE_SHEBANG = re.compile(r"^#!.*\b(?:node|nodejs|bun|deno)\b")
HELPER_HOPS = 3


def _args_text(src: str, start: int, limit: int = 600) -> str:
    """Text of the call's argument list from the `(` at `start` (balanced parentheses / brackets)."""
    depth, i, n = 0, start, min(len(src), start + limit)
    while i < n:
        c = src[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return src[start + 1:i]
        elif c in "'\"`":
            m = LIT.match(src, i)
            if m:
                i = m.end()
                continue
        i += 1
    return src[start + 1:n]


def _lits(text: str) -> list[str]:
    return [m.group("s") for m in LIT.finditer(text)]


class _Scan:
    def __init__(self, project, b):
        self.root, self.b = project.root, b
        self.st = defaultdict(int)
        self.samples = defaultdict(list)
        self.by_file = defaultdict(list)          # file -> [(line, end_line, nid)] for functions / tests
        self.modules = {}                          # file -> module node id
        self.mains = {}                            # file -> main function id
        self.commands = {}                         # artisan command name -> node id
        for nid, n in b.nodes.items():
            if not n.file:
                continue
            if n.kind == "module":
                self.modules.setdefault(n.file, nid)
            elif n.kind in ("function", "method", "test") and n.line:
                self.by_file[n.file].append((n.line, n.end_line or n.line, nid))
                if n.name == "main" or nid.endswith("#main") or nid.endswith("::main"):
                    if n.kind == "function":
                        self.mains.setdefault(n.file, nid)
            elif n.kind == "command":
                self.commands[n.name] = nid
        for f in self.by_file.values():
            f.sort()
        self.files = sorted(self.modules) + sorted(set(self.mains) - set(self.modules))

    # ---------------------------------------------------------------- shared
    def enclosing(self, file, line):
        best = None
        for ln, end, nid in self.by_file.get(file, ()):
            if ln <= line <= end and (best is None or end - ln < best[0]):
                best = (end - ln, nid)
        return best[1] if best else self.modules.get(file)

    def assigned_lits(self, file, src, pos, args) -> list[str]:
        """Literals assigned to the names the call passes (`var script = p.join(dir, '../bin/x.dart');` earlier in
        the same function, else a module-level constant above it): the last assignment before the call. A name
        assigned from a helper (`args = makeArgs()`) takes the helper's returned literals."""
        line = src.count("\n", 0, pos) + 1
        start = 1
        for ln, end, _nid in self.by_file.get(file, ()):
            if ln <= line <= end and ln > start:
                start = ln
        lo = 0
        for _ in range(start - 1):
            lo = src.find("\n", lo) + 1
        body, out = src[lo:pos], []
        for ident in dict.fromkeys(re.findall(r"(?<![\w.$])([A-Za-z_]\w*)\b(?!\s*[(.])", LIT.sub("", args))):
            rx = re.compile(rf"(?<![\w.$]){re.escape(ident)}\s*:?=(?!=)\s*([^;\n]+);?")
            ms = list(rx.finditer(body)) or list(rx.finditer(src[:lo]))   # else a module-level constant above
            if ms:
                rhs = ms[-1].group(1)
                out += _lits(rhs)
                out += self.helper_lits(file, src, rhs, hops=0)
        return out

    def helper_lits(self, file, src, text, hops=0) -> list[str]:
        """Literals a helper returns: `makeArgs()` / `scriptPath()` in this file or a relative import, up to
        HELPER_HOPS. A helper whose return is itself a call is followed one more hop."""
        if hops >= HELPER_HOPS:
            return []
        out = []
        for name in dict.fromkeys(re.findall(r"(?<![\w.$])([A-Za-z_]\w*)\s*\(", text)):
            body = self._fn_body(src, name)
            owner_src, owner_file = src, file
            if body is None:
                imported = self._imported_helper(file, src, name)
                if imported is None:
                    continue
                owner_file, owner_src = imported
                body = self._fn_body(owner_src, name)
            if not body:
                continue
            ret = self._return_text(body)
            if not ret:
                continue
            out += _lits(ret)
            out += self.helper_lits(owner_file, owner_src, ret, hops + 1)
        return out

    def _fn_body(self, src: str, name: str) -> str | None:
        rx = re.compile(
            rf"(?:function\s+{re.escape(name)}\s*\(|(?:const|let|var)\s+{re.escape(name)}\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_]\w*)\s*=>)"
        )
        m = rx.search(src)
        if not m:
            return None
        i = m.end()
        # skip to the body: `{ ... }` or a concise arrow expression
        while i < len(src) and src[i] in " \t\n":
            i += 1
        if i < len(src) and src[i] == "{":
            depth, j = 0, i
            while j < len(src):
                if src[j] == "{":
                    depth += 1
                elif src[j] == "}":
                    depth -= 1
                    if depth == 0:
                        return src[i + 1:j]
                elif src[j] in "'\"`":
                    lit = LIT.match(src, j)
                    if lit:
                        j = lit.end()
                        continue
                j += 1
            return src[i + 1:]
        # concise arrow: rest of the statement
        end = src.find(";", i)
        return src[i:end if end >= 0 else i + 200]

    def _return_text(self, body: str) -> str:
        m = re.search(r"\breturn\b([^;]+)", body)
        if m:
            return m.group(1)
        return body.strip()

    def _imported_helper(self, file: str, src: str, name: str):
        """(file, source) of a relative import that can define `name`, or None."""
        import posixpath
        specs = []
        for m in JS_IMPORT_RX.finditer(src):
            specs.append(next(g for g in m.groups() if g))
        # named import of `name`
        named = re.search(rf"""(?:\{{[^}}]*\b{re.escape(name)}\b[^}}]*\}}|\b{re.escape(name)}\b)\s*(?:=\s*require\s*\(|from\s+)['"](\.[^'"]+)['"]""", src)
        if named:
            specs.insert(0, named.group(1))
        seen = set()
        for spec in specs:
            if spec in seen:
                continue
            seen.add(spec)
            base = posixpath.normpath(posixpath.join(posixpath.dirname(file), spec))
            cands = [base] + [base + e for e in JS_EXT] + [base + "/index.js", base + "/index.ts"]
            for c in cands:
                if c.startswith("..") or not (self.root / c).is_file():
                    continue
                try:
                    text = (self.root / c).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if re.search(rf"\b(?:function\s+{re.escape(name)}|(?:const|let|var|exports\.{re.escape(name)}|exports)\b)", text) or f"function {name}" in text or f"{name} =" in text or f"{name}:" in text:
                    return c, text
        return None

    def add(self, file, line, dst, how, cmd):
        src = self.enclosing(file, line)
        if src is None or src == dst:
            return
        self.b.add_edge(src, dst, "CALLS", file, line, RESOLVED, via="subprocess", how=how, command=cmd[:120])
        self.st["linked"] += 1
        self.st[f"linked_{how.replace(' ', '_')}"] += 1

    def miss(self, key, text):
        self.st[key] += 1
        if text and len(self.samples[key]) < 5 and text not in self.samples[key]:
            self.samples[key].append(text[:80])

    def resolve_path(self, file: str, text: str, pool) -> str | None:
        """Project file a script path names: `./` / `../` paths relative to the calling file's directory
        (`path.join(__dirname, '../bin/cli.js')`) or the root, other paths root-relative, else a unique suffix match
        among `pool` (files with a node)."""
        import posixpath
        t = text.replace("\\", "/")
        cands = []
        if t.startswith(("./", "../")):
            cands.append(posixpath.normpath(posixpath.join(posixpath.dirname(file), t)))
        cands.append(posixpath.normpath(t.lstrip("/")))
        for c in cands:
            if not c.startswith("..") and (self.root / c).is_file():
                return c
        if t.startswith("../"):
            return None                         # outside the caller's tree: not guessed by suffix
        return self.by_suffix(t, pool)

    def _is_js_script(self, rel: str) -> bool:
        if rel.endswith(JS_EXT):
            return True
        if "." in rel.rsplit("/", 1)[-1]:
            return False
        p = self.root / rel
        if not p.is_file():
            return False
        try:
            head = p.read_text(encoding="utf-8", errors="replace")[:80]
        except OSError:
            return False
        return bool(JS_NODE_SHEBANG.search(head) or rel in self.modules)

    def by_suffix(self, tail: str, pool) -> str | None:
        tail = tail.replace("\\", "/").lstrip("./")
        while tail.startswith("../"):
            tail = tail[3:]
        if not tail:
            return None
        hits = [f for f in pool if f == tail or f.endswith("/" + tail)]
        return hits[0] if len(hits) == 1 else None

    # ---------------------------------------------------------------- Rust
    def rust_bins(self) -> dict:
        try:
            from .plugins.rust.cargo import from_toml
            pkgs = from_toml(self.root)
        except Exception:
            pkgs = []
        bins, pkg_dirs = {}, []
        for p in pkgs:
            pkg_dirs.append((p.dir, p.name))
            for t in p.targets:
                if t.kind == "bin":
                    bins.setdefault(t.name, t.src)
        return bins, sorted(pkg_dirs, key=lambda x: -len(x[0]))

    def rust(self, file, src):
        if not hasattr(self, "_bins"):
            self._bins = self.rust_bins()
        bins, pkg_dirs = self._bins
        for m in RUST_RX.finditer(src):
            name = m.group(1) or m.group(2)
            if name is None:      # env!("CARGO_PKG_NAME"): the package this test belongs to
                name = next((n for d, n in pkg_dirs if not d or file.startswith(d.rstrip("/") + "/")), None)
            line = src.count("\n", 0, m.start()) + 1
            path = bins.get(name or "") or bins.get((name or "").replace("-", "_"))
            dst = self.mains.get(path) if path else None
            if dst is None:
                self.miss("unresolved", f"bin {name}")
                continue
            self.add(file, line, dst, "cargo bin", f"cargo bin {name}")

    # ---------------------------------------------------------------- Node
    def js_bins(self) -> dict:
        out = {}
        for pj in [self.root / "package.json"] + sorted(self.root.glob("packages/*/package.json")):
            try:
                d = json.loads(pj.read_text())
            except Exception:
                continue
            rel = "" if pj.parent == self.root else pj.parent.relative_to(self.root).as_posix() + "/"
            b = d.get("bin")
            if isinstance(b, str) and d.get("name"):
                out[d["name"].split("/")[-1]] = rel + b.lstrip("./")
            elif isinstance(b, dict):
                for k, v in b.items():
                    out[k] = rel + str(v).lstrip("./")
        return out

    def js_script(self, lits, file="") -> str | None:
        """Project script among the call's literals: the first one with a JS extension, or an extensionless Node
        script that exists on disk, with the plain path segments before it
        (`path.join(__dirname, '..', 'bin', 'cli.js')`)."""
        js_files = [f for f in self.modules if self._is_js_script(f)]
        # also consider extensionless files on disk that tests run, even before they have a module node
        for i, s in enumerate(lits):
            if s.startswith("-"):
                continue
            extless = "." not in s.rsplit("/", 1)[-1] and s not in JS_RUNTIMES and s not in ("npx", "node")
            if not (s.endswith(JS_EXT) or extless):
                continue
            segs = [x for x in lits[max(0, i - 3):i] if re.fullmatch(r"[\w.\-/]+", x) and not x.startswith("-")]
            for k in range(len(segs), -1, -1):
                cand = "/".join(segs[len(segs) - k:] + [s])
                got = self.resolve_path(file, cand, js_files)
                if got:
                    return got
                # extensionless: resolve_path checks is_file; accept if the file exists
                if extless:
                    import posixpath
                    t = cand.replace("\\", "/")
                    trials = [posixpath.normpath(posixpath.join(posixpath.dirname(file), t)),
                              posixpath.normpath(t.lstrip("/"))]
                    for c in trials:
                        if c and not c.startswith("..") and (self.root / c).is_file() and self._is_js_script(c):
                            return c
            if s.endswith(JS_EXT):
                return None
            # a path segment such as `fixtures` is not itself a script; keep looking
        return None

    def _dynamic_program(self, file, src, pos, args) -> bool:
        """True when the program is a runtime name: a template / concatenation (`${name}-${sub}`,
        `name + '-' + sub`) as in commander.js `_executeSubCommand`."""
        head = (args.split(",")[0] if args else "").strip()
        if not head:
            return False
        if "${" in head and ("-" in head or "+" in head):
            return True
        if re.search(r"\+\s*['\"]-['\"]\s*\+|['\"]-['\"]\s*\+", head):
            return True
        # `spawn(bin, args)` where `bin` was assigned a template / concat
        ident = re.fullmatch(r"[A-Za-z_]\w*", head)
        if not ident:
            return False
        line = src.count("\n", 0, pos) + 1
        start = 1
        for ln, end, _nid in self.by_file.get(file, ()):
            if ln <= line <= end and ln > start:
                start = ln
        lo = 0
        for _ in range(start - 1):
            lo = src.find("\n", lo) + 1
        body = src[lo:pos]
        rx = re.compile(rf"(?<![\w.$]){re.escape(ident.group(0))}\s*=(?!=)\s*([^;]+);")
        ms = list(rx.finditer(body)) or list(rx.finditer(src[:lo]))
        if not ms:
            return False
        rhs = ms[-1].group(1)
        return ("${" in rhs and "-" in rhs) or bool(re.search(r"\+\s*['\"]-['\"]", rhs))

    def js_aliases(self, src) -> dict[str, str]:
        """Local names bound to a process starter: `promisify(execFile)`, `childProcess.execFile`."""
        out = {}
        for m in JS_ALIAS_RX.finditer(src):
            out[m.group(1)] = m.group(2) or m.group(3)
        return out

    def js(self, file, src):
        if not hasattr(self, "_jsbins"):
            self._jsbins = self.js_bins()
        aliases = self.js_aliases(src)
        rx = JS_RX if not aliases else re.compile(
            r"\b(" + "|".join(JS_STARTERS + tuple(aliases)) + r")\s*\(")
        for m in rx.finditer(src):
            raw = m.group(1)
            fn = aliases.get(raw, raw)
            line = src.count("\n", 0, m.start()) + 1
            args = _args_text(src, m.end() - 1)
            lits = _lits(args)
            if fn in ("exec", "execSync", "execaCommand", "execaCommandSync"):
                if not lits:
                    continue
                try:
                    lits = shlex.split(lits[0]) + lits[1:]
                except ValueError:
                    lits = lits[0].split() + lits[1:]
            prog = "process.execPath" if args.lstrip().startswith("process.execPath") else (lits[0] if lits else "")
            rest = lits if fn in ("fork", "execaNode") else lits[1:] if prog != "process.execPath" else lits
            rest = rest + self.assigned_lits(file, src, m.start(), args) + self.helper_lits(file, src, args)
            base = re.split(r"[/\\]", prog)[-1]
            target = None
            if fn in ("fork", "execaNode") or prog == "process.execPath" or base in JS_RUNTIMES or base == "npx":
                if base == "npx" and rest and rest[0] in self._jsbins:
                    target = self._jsbins[rest[0]]
                else:
                    target = self.js_script([x for x in rest if x not in ("run", "--")], file)
            elif base in self._jsbins:
                target = self._jsbins[base]
            elif prog.endswith(JS_EXT) or (prog and self._is_js_script(self.resolve_path(file, prog, list(self.modules)) or "")):
                target = self.js_script(lits, file) or self.resolve_path(file, prog, list(self.modules))
            elif self._dynamic_program(file, src, m.start(), args):
                self.miss("dynamic_program", f"{fn}({args.strip()[:60]})")
                continue
            else:
                continue                      # git, docker, ...: not a project program
            dst = self.modules.get(target) if target else None
            if dst is None:
                self.miss("script_without_node" if target else "unresolved",
                          target or f"{fn}({' '.join(lits[:3])})")
                continue
            self.add(file, line, dst, "node script" if base not in self._jsbins else "package bin",
                     " ".join((lits or rest)[:6]))

    # ---------------------------------------------------------------- PHP
    def php(self, file, src):
        for m in PHP_RX.finditer(src):
            line = src.count("\n", 0, m.start()) + 1
            lits = _lits(_args_text(src, m.end() - 1))
            if not lits:
                continue
            if len(lits) == 1 and " " in lits[0]:
                try:
                    lits = shlex.split(lits[0])
                except ValueError:
                    lits = lits[0].split()
            words = [re.split(r"[/\\]", x)[-1] for x in lits]
            if "artisan" not in words:
                continue
            i = words.index("artisan")
            name = next((w for w in lits[i + 1:] if not w.startswith("-")), None)
            dst = self.commands.get(name or "")
            if dst is None:
                self.miss("unresolved", f"artisan {name}")
                continue
            self.add(file, line, dst, "artisan", " ".join(lits[:6]))

    # ---------------------------------------------------------------- Go
    def go_pkg_main(self) -> dict:
        """Directory of a `package main` -> `main` function id. Also maps `./cmd/x` paths."""
        if hasattr(self, "_go_mains"):
            return self._go_mains
        by_dir = {}
        for f, nid in self.mains.items():
            if not f.endswith(".go"):
                continue
            d = f.rsplit("/", 1)[0] if "/" in f else ""
            by_dir.setdefault(d, nid)
        self._go_mains = by_dir
        return by_dir

    def go_main_for(self, pkg_path: str) -> str | None:
        """`./cmd/x`, `cmd/x`, `.` -> main of that directory."""
        t = pkg_path.replace("\\", "/").strip()
        if t.startswith("./"):
            t = t[2:]
        t = t.rstrip("/")
        if t in (".", ""):
            t = ""
        mains = self.go_pkg_main()
        if t in mains:
            return mains[t]
        # `go run .` from a package-main test: the caller's directory
        if t == "" and getattr(self, "_go_caller_dir", None) in mains:
            return mains[self._go_caller_dir]
        # unique suffix: `cmd/x` matching `mod/cmd/x`
        hits = [nid for d, nid in mains.items() if d == t or d.endswith("/" + t)]
        return hits[0] if len(hits) == 1 else None

    def go_builds(self, src: str) -> dict[str, str]:
        """Binary path / variable -> package path, from `go build -o OUT PKG` in this file."""
        out = {}
        for m in re.finditer(r"""exec\.Command(?:Context)?\s*\(""", src):
            args = _args_text(src, m.end() - 1)
            lits = _lits(args)
            # CommandContext(ctx, "go", "build", ...)
            words = lits[:]
            if m.group(0).startswith("exec.CommandContext") or "CommandContext" in src[m.start():m.end()]:
                pass
            joined = " ".join(words)
            if "go" not in words or "build" not in words:
                continue
            pkg = next((w for w in words if w.startswith("./") or w.startswith("cmd/")), None)
            if pkg is None:
                # last non-flag literal after build
                try:
                    i = words.index("build")
                except ValueError:
                    continue
                rest = [w for w in words[i + 1:] if not w.startswith("-")]
                pkg = rest[-1] if rest else None
            if not pkg:
                continue
            out_path = None
            if "-o" in words:
                i = words.index("-o")
                if i + 1 < len(words):
                    out_path = words[i + 1]
            # `-o binPath` as identifier
            om = re.search(r"""["']-o["']\s*,\s*([A-Za-z_]\w*)""", args)
            names = [out_path] if out_path else []
            if om:
                names.append(om.group(1))
            for n in names:
                if n:
                    out[n] = pkg
                    out[n.rsplit("/", 1)[-1]] = pkg
        return out

    def go(self, file, src):
        builds = self.go_builds(src)
        file_dir = file.rsplit("/", 1)[0] if "/" in file else ""
        self._go_caller_dir = file_dir
        for m in GO_RX.finditer(src):
            kind = m.group(1)
            line = src.count("\n", 0, m.start()) + 1
            args = _args_text(src, m.end() - 1)
            # CommandContext(ctx, name, args...)
            if kind == "CommandContext":
                comma = args.find(",")
                args = args[comma + 1:] if comma >= 0 else args
            lits = _lits(args)
            assigned = self.assigned_lits(file, src, m.start(), args)
            prog_expr = (args.split(",")[0] if args else "").strip()
            dst = None
            how = "go command"
            cmd = " ".join(lits[:6])
            # go run ./cmd/x
            words = lits[:]
            if words and words[0] in ("go",) and len(words) >= 2 and words[1] == "run":
                pkg = next((w for w in words[2:] if not w.startswith("-")), None)
                dst = self.go_main_for(pkg) if pkg else None
                how = "go run"
                cmd = "go run " + (pkg or "")
            elif words and words[0] in ("go",) and "build" in words:
                continue                      # the build itself is not the CLI under test
            elif "os.Args[0]" in prog_expr or "os.Args[0]" in args[:40] or "os.Executable()" in args[:80]:
                dst = self.go_pkg_main().get(file_dir)
                if dst is None and len(self.go_pkg_main()) == 1:
                    dst = next(iter(self.go_pkg_main().values()))
                how = "go test binary"
                cmd = "os.Args[0]"
            else:
                # binary path literal or variable filled by go build -o
                cand = (lits[0] if lits else "") or (assigned[0] if assigned else "")
                ident = prog_expr if re.fullmatch(r"[A-Za-z_]\w*", prog_expr) else ""
                pkg = builds.get(cand) or builds.get(cand.rsplit("/", 1)[-1] if cand else "") or builds.get(ident)
                if pkg:
                    dst = self.go_main_for(pkg)
                    how = "go binary"
                    cmd = cand or ident
                elif cand.startswith("./") or cand.startswith("cmd/"):
                    dst = self.go_main_for(cand)
                    how = "go run"
            if dst is None:
                if lits and lits[0] in ("git", "go") and (len(lits) < 2 or lits[1] not in ("run",)):
                    continue
                if not lits and "os.Args[0]" not in args and "os.Executable" not in args:
                    self.miss("unresolved", f"exec.Command({prog_expr[:40]})")
                    continue
                if lits and lits[0] not in ("git", "docker", "npm", "bash", "sh"):
                    self.miss("unresolved", " ".join(lits[:4]) or prog_expr[:40])
                continue
            self.add(file, line, dst, how, cmd)

    # ---------------------------------------------------------------- Dart
    def dart(self, file, src):
        dart_files = list(self.mains)
        for m in DART_RX.finditer(src):
            line = src.count("\n", 0, m.start()) + 1
            args = _args_text(src, m.end() - 1)
            lits = _lits(args)
            if not (args.lstrip().startswith("Platform.resolvedExecutable") or (lits and lits[0] in ("dart", "flutter"))):
                continue
            script = next((x for x in lits + self.assigned_lits(file, src, m.start(), args) if x.endswith(".dart")), None)
            path = self.resolve_path(file, script, dart_files) if script else None
            dst = self.mains.get(path) if path else None
            if dst is None:
                self.miss("unresolved", " ".join(lits[:4]))
                continue
            self.add(file, line, dst, "dart script", " ".join(lits[:6]))

    def run(self) -> dict:
        files = set(self.modules) | set(self.by_file)
        for file in sorted(files):
            if not file.endswith(SCAN_EXT):          # files of graph nodes: the walks already skipped presets' dirs
                continue
            try:
                src = (self.root / file).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if file.endswith(".rs"):
                if "cargo_bin" in src or "CARGO_BIN_EXE_" in src:
                    self.rust(file, src)
            elif file.endswith(".php"):
                if "artisan" in src:
                    self.php(file, src)
            elif file.endswith(".dart"):
                if "Process" in src:
                    self.dart(file, src)
            elif file.endswith(".go"):
                if "exec.Command" in src:
                    self.go(file, src)
            elif ("child_process" in src or "execa" in src or "promisify" in src) and (
                    JS_RX.search(src) or JS_ALIAS_RX.search(src)):
                self.js(file, src)
        out = {k: v for k, v in self.st.items() if v}
        if self.samples:
            out["samples"] = dict(self.samples)
        return out


def apply(project, builder) -> dict:
    """Add the subprocess edges; returns stats (empty when nothing was found)."""
    return _Scan(project, builder).run()


# ------------------------------------------------------------------ child processes as endpoints (#38 part 3)
PROGRAM_HOWS = {"-m", "script", "console script", "node script", "package bin", "cargo bin", "artisan", "dart script",
                "copied script", "go run", "go binary", "go test binary", "go command"}


def program_name(n) -> str:
    """The endpoint name of a program a process start runs: its file (a module / script / `main`), else its name
    (console scripts, artisan commands)."""
    a = n.attrs or {}
    if n.kind == "script" and a.get("group") in ("console_scripts", "gui_scripts"):
        return n.name
    if n.kind == "command":
        return f"artisan {n.name}"
    return n.file or n.name


def process_endpoints(builder) -> dict:
    """Process starts in application code (the CALLS with `via: subprocess` that plugins/python/subproc.py and the
    scan above add) as `endpoint:process:<program>`: SENDS_TO from the function that starts it, RECEIVED_BY the
    program's entry (`__main__` block, module, `main`, command). Starts in tests stay TEST_CALLS only (running the CLI
    under test is not a process talking to another); `python -c` snippets are calls, not programs."""
    from .brokers import TEST_FILE
    from .protocols import protocol_receive, protocol_send
    from .tests_index import is_test_node
    st = defaultdict(int)
    done = set()
    for e in list(builder.edges.values()):
        a = e.attrs or {}
        if e.kind != "CALLS" or a.get("via") != "subprocess" or a.get("how") not in PROGRAM_HOWS:
            continue
        src, dst = builder.nodes.get(e.src), builder.nodes.get(e.dst)
        if src is None or dst is None or is_test_node(src) or TEST_FILE.search(e.file or src.file or ""):
            continue
        name = program_name(dst)
        key = (e.src, name, e.line)
        if key in done:
            continue
        done.add(key)
        protocol_send(builder, "process", name, e.src, e.file, e.line, e.confidence, role="spawn", how=a.get("how"),
                      command=a.get("command"))
        st["spawns"] += 1
        if ("r", name) not in done:
            done.add(("r", name))
            protocol_receive(builder, "process", name, e.dst, dst.file, dst.line, e.confidence, how="program entry")
            st["programs"] += 1
    return {k: v for k, v in st.items() if v}
