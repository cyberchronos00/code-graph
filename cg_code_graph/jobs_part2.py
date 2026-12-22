"""Job queues part 2 (#135): remaining frameworks, project wrappers, and gaps in covered frameworks.

Same endpoint model as jobs.py: `endpoint:job:<fw>:<name>`, `endpoint:queue:<fw>/<q>`, SENDS_TO / RECEIVED_BY /
QUEUE_ROUTES. Scan mixes this class in.
"""
from __future__ import annotations

import re
from collections import defaultdict

from .core.model import HEURISTIC, RESOLVED

JS_EXT = (".ts", ".tsx", ".js", ".mjs", ".cjs", ".mts", ".cts")
JSSTR = r"""(?:'([^'\\\n]*)'|"([^"\\\n]*)"|`([^`$\\]*)`)"""
STR = r"""(?:[rbuRBU]?(?:"([^"\\\n]*)"|'([^'\\\n]*)'))"""

HUEY_DECO = re.compile(r"^[ \t]*@((?:[\w.]+\.)?(?:task|periodic_task))\b", re.M)


class Part2:
    # -------------------------------------------------------------- Celery canvas
    def _celery_set_queue(self, file, src, open_paren):
        """`.s(...).set(queue=)` / `.si(...).set(queue='x')` after a signature call."""
        from .sockets import _args_text
        from .jobs import _kw
        args = _args_text(src, open_paren, 2000)
        after = src[open_paren + len(args) + 2: open_paren + len(args) + 80]
        m = re.match(r"\s*\.\s*set\s*\(", after)
        if not m:
            return None
        sat = open_paren + len(args) + 2 + m.end() - 1
        q, _c = self.const(file, _kw(_args_text(src, sat, 800), "queue"))
        return q

    def celery_canvas(self, file, src):
        """`group` / `chain` / `chord` of signatures: each `.s` / `.si` is already a send; this records
        `signature('name', queue=)` inside the canvas and `.set(queue=)` on those signatures."""
        if not re.search(r"\b(?:group|chain|chord)\s*\(", src):
            return
        from .sockets import _args_text
        from .jobs import _kw
        for m in re.finditer(r"\b(?:group|chain|chord)\s*\(", src):
            if self.s.masked(file, m.start()):
                continue
            body = _args_text(src, m.end() - 1, 4000)
            for s in re.finditer(r"\bsignature\s*\(\s*" + STR, body):
                name = s.group(1) if s.group(1) is not None else s.group(2)
                args = _args_text(body, body.index("(", s.start()), 1500)
                q, _c = self.const(file, _kw(args, "queue"))
                q = q or self.route_for(name)
                self.send("celery", name, file, m.start() + s.start(), RESOLVED, "canvas signature", queue=q)

    # -------------------------------------------------------------- Huey
    def huey(self):
        from .jobs import _kw, decorated
        files = [f for f in self.pyfiles() if re.search(r"^\s*(?:from\s+huey\b|import\s+huey\b)", self.s.text(f), re.M)
                 or re.search(r"\bhuey\b", self.s.text(f)) and re.search(r"@(?:[\w.]+\.)?(?:task|periodic_task)\b", self.s.text(f))]
        if not files and not any(re.search(r"^\s*(?:from\s+huey\b|import\s+huey\b)", self.s.text(f), re.M) for f in self.pyfiles()):
            return
        if not any(re.search(r"^\s*(?:from\s+huey(?:\.[\w.]+)?\b|import\s+huey\b)", self.s.text(f), re.M) for f in self.pyfiles()):
            return
        self.uses.add("huey")
        for f in self.pyfiles():
            src = self.s.text(f)
            if "task" not in src:
                continue
            if not re.search(r"\bhuey\b", src):
                continue
            for dn, args, fname, at in decorated(src, HUEY_DECO):
                if self.s.masked(f, at):
                    continue
                if dn.split(".")[-1] not in ("task", "periodic_task"):
                    continue
                # skip celery / invoke / pytest @task
                head = dn.split(".")[0]
                if head in ("pytest", "invoke", "nox", "celery", "app"):
                    continue
                if dn in ("task", "periodic_task") and "huey" not in src:
                    continue
                line = self.s.line_of(f, at)
                h = self.handler_at(f, line, fname)
                if not h:
                    continue
                name, _c = self.const(f, _kw(args, "name"))
                name = name or fname
                q, _qc = self.const(f, _kw(args, "queue"))
                self.job_ep("huey", name, h, f, line, RESOLVED, f"@{dn}", queue=q)
        for f in self.pyfiles():
            src = self.s.text(f)
            names = {}
            for (fw, name), t in self.tasks.items():
                if fw != "huey":
                    continue
                names[name.split(".")[-1]] = name
                names[(self.b.nodes[t["handler"]].name or "").split(".")[-1]] = name
            for ident, name in names.items():
                t = self.tasks[("huey", name)]
                for m in re.finditer(rf"(?<![\w.]){re.escape(ident)}\s*\(", src):
                    if self.s.masked(f, m.start()):
                        continue
                    key, conf = self.resolve_ref("huey", f, ident)
                    if not key or conf != RESOLVED:
                        continue
                    line = self.s.line_of(f, m.start())
                    ln = src.split("\n")[line - 1]
                    if re.search(rf"\bdef\s+{re.escape(ident)}\s*\(", ln) or ln.lstrip().startswith("@"):
                        continue
                    fn, _lo, _hi = self.s.fn_bounds(f, m.start())
                    if fn == t["handler"]:
                        continue                      # the task body calling itself is not an enqueue
                    self.send("huey", key[1], f, m.start(), conf or RESOLVED, "task()", queue=self.tasks[key]["queue"])
                for m in re.finditer(rf"\b{re.escape(ident)}\.(schedule|s)\s*\(", src):
                    if self.s.masked(f, m.start()):
                        continue
                    key, conf = self.resolve_ref("huey", f, ident)
                    if key and conf == RESOLVED:
                        self.send("huey", key[1], f, m.start(), conf or RESOLVED, f".{m.group(1)}()",
                                  queue=self.tasks[key]["queue"],
                                  role="schedule" if m.group(1) == "schedule" else "enqueue")

    # -------------------------------------------------------------- arq
    def arq(self):
        if not any(re.search(r"^\s*(?:from\s+arq\b|import\s+arq\b)", self.s.text(f), re.M) for f in self.pyfiles()):
            return
        self.uses.add("arq")
        funcs = {}
        for nid, n in self.b.nodes.items():
            if n.kind in ("function", "method") and n.file and str(n.file).endswith(".py"):
                funcs.setdefault(self.qual(nid) or n.name, nid)
                funcs.setdefault(n.name, nid)
        for f in self.pyfiles():
            src = self.s.text(f)
            m = re.search(r"class\s+WorkerSettings\b[\s\S]{0,2000}?functions\s*=\s*\[([^\]]*)\]", src)
            if not m:
                continue
            for ident in re.findall(r"(?:cron\s*\(\s*)?([A-Za-z_][\w.]*)", m.group(1)):
                if ident in ("cron",):
                    continue
                h, conf = self._py_func(f, ident, {k: v for k, v in funcs.items() if k})
                if not h:
                    short = ident.split(".")[-1]
                    h = funcs.get(short)
                    conf = HEURISTIC
                if not h:
                    self.miss("arq_function_unresolved", f"{f} {ident}")
                    continue
                name = (self.b.nodes[h].name or ident).split(".")[-1]
                self.job_ep("arq", name, h, self.b.nodes[h].file, self.b.nodes[h].line, conf or RESOLVED,
                            "WorkerSettings.functions")
        for f in self.pyfiles():
            src = self.s.text(f)
            if "enqueue_job" not in src:
                continue
            from .sockets import _args_text, split_args
            from .jobs import _kw
            for m in re.finditer(r"\b(?:[\w.]+\.)?enqueue_job\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                args = _args_text(src, m.end() - 1, 2000)
                a = split_args(args)
                if not a:
                    continue
                name, conf = self.const(f, a[0])
                if not name:
                    self.miss("arq_job_name_unresolved", f"{f}:{self.s.line_of(f, m.start())}")
                    continue
                q, _c = self.const(f, _kw(args, "_queue_name") or _kw(args, "queue"))
                self.send("arq", name, f, m.start(), conf or RESOLVED, "enqueue_job", queue=q)

    # -------------------------------------------------------------- Nest producers (cross-repo)
    def nest_producers(self):
        files = [f for f in sorted(self.s.files) if f.endswith(JS_EXT) and not f.endswith(".d.ts")]
        binds = defaultdict(set)          # property / param name -> queue
        found = False
        for f in files:
            src = self.s.text(f)
            if "InjectQueue" not in src:
                continue
            found = True
            for m in re.finditer(r"@InjectQueue\s*\(\s*([^)]+)\)\s*(?:(?:private|public|protected|readonly|override)\s+)*(\w+)", src):
                q, _c = self.js_name(f, m.group(1).strip())
                if q:
                    binds[m.group(2)].add(q)
            for m in re.finditer(r"@InjectQueue\s*\(\s*([^)]+)\)[^\n]*\n[^\n]*?(?:(?:private|public|protected|readonly)\s+)?(\w+)\s*[;=]", src):
                q, _c = self.js_name(f, m.group(1).strip())
                if q:
                    binds[m.group(2)].add(q)
        if not found:
            return
        self.uses.add("bull")
        binds = {k: next(iter(v)) for k, v in binds.items() if len(v) == 1}
        if not binds:
            return
        from .process_runs import _args_text
        from .sockets import split_args
        rx = re.compile(r"(?:\bthis\.)?\b(" + "|".join(map(re.escape, sorted(binds))) + r")\s*\.\s*(add|addBulk)\s*\(")
        for f in files:
            src = self.s.text(f)
            if ".add" not in src:
                continue
            for m in rx.finditer(src):
                if self.s.masked(f, m.start()):
                    continue
                q = binds[m.group(1)]
                a = split_args(_args_text(src, m.end() - 1, 3000))
                name, _c = self.js_name(f, a[0]) if m.group(2) == "add" and len(a) >= 2 else (None, None)
                # skip when the Nest plugin already DISPATCHES this line to a local job node
                fn, _lo, _hi = self.s.fn_bounds(f, m.start())
                line = self.s.line_of(f, m.start())
                if fn and any(s == fn and ln == line for s, ln, _j in self.dispatched):
                    self.send_queue("bull", q, f, m.start(), RESOLVED, "@InjectQueue add", task=f"{q}:{name}" if name else None)
                    continue
                self.bull_send(f, m.start(), q, name, "@InjectQueue add")

    # -------------------------------------------------------------- graphile-worker
    def graphile(self):
        files = [f for f in sorted(self.s.files) if f.endswith(JS_EXT)]
        libs = [f for f in files if re.search(r"""(?:from\s+|require\(\s*)['"]graphile-worker['"]""", self.s.text(f))
                or "graphile-worker" in self.s.text(f)]
        if not libs:
            return
        self.uses.add("graphile")
        from .process_runs import _args_text
        from .sockets import split_args
        scan = [f for f in files if f in libs or "taskList" in self.s.text(f) or "addJob" in self.s.text(f)
                or "quickAddJob" in self.s.text(f)]
        for f in scan:
            src = self.s.text(f)
            # taskList: { name: handler } / { "name": handler }
            for m in re.finditer(r"(?:taskList|tasks)\s*[:=]\s*\{", src):
                from .rpc import _block
                lo, hi = _block(src, m.end() - 1)
                body = src[lo:hi]
                for e in re.finditer(r"(?:(?:['\"]([^'\"]+)['\"])|(\w+))\s*:\s*([A-Za-z_][\w.]*)", body):
                    name = e.group(1) or e.group(2)
                    h = self.s.handler(e.group(3), f)
                    if not h:
                        fn, _a, _b = self.s.fn_bounds(f, lo + e.start())
                        h = fn
                    if h:
                        self.job_ep("graphile", name, h, f, self.s.line_of(f, lo + e.start()), RESOLVED, "taskList",
                                    queue="jobs")
            # inline { send_email: async (payload) => ... } passed as taskList
            for m in re.finditer(r"taskList\s*:\s*\{", src):
                from .rpc import _block
                lo, hi = _block(src, m.end() - 1)
                for e in re.finditer(r"(?:(?:['\"]([^'\"]+)['\"])|(\w+))\s*:\s*(?:async\s*)?(?:\(|function\b|[A-Za-z_])", src[lo:hi]):
                    name = e.group(1) or e.group(2)
                    if ("graphile", name) in self.tasks:
                        continue
                    fn, _a, _b = self.s.fn_bounds(f, lo + e.start())
                    h = fn or self.module_of(f)
                    if h:
                        self.job_ep("graphile", name, h, f, self.s.line_of(f, lo + e.start()), RESOLVED, "taskList",
                                    queue="jobs")
        for f in scan:
            src = self.s.text(f)
            if "addJob" not in src and "quickAddJob" not in src:
                continue
            for m in re.finditer(r"\b(?:[\w.]+\.)?addJob\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                a = split_args(_args_text(src, m.end() - 1, 2000))
                name, conf = self.js_name(f, a[0]) if a else (None, None)
                if name:
                    self.send("graphile", name, f, m.start(), conf or RESOLVED, "addJob", queue="jobs")
            for m in re.finditer(r"\bquickAddJob\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                a = split_args(_args_text(src, m.end() - 1, 2000))
                name, conf = self.js_name(f, a[1]) if len(a) >= 2 else (None, None)
                if name:
                    self.send("graphile", name, f, m.start(), conf or RESOLVED, "quickAddJob", queue="jobs")

    # -------------------------------------------------------------- Agenda
    def agenda(self):
        files = [f for f in sorted(self.s.files) if f.endswith(JS_EXT)]
        libs = [f for f in files if re.search(r"""(?:from\s+|require\(\s*)['"]agenda['"]""", self.s.text(f))
                or re.search(r"\bnew\s+Agenda\s*\(", self.s.text(f))]
        if not libs:
            return
        self.uses.add("agenda")
        from .process_runs import _args_text
        from .sockets import split_args
        scan = [f for f in files if f in libs or re.search(r"\bagenda\b", self.s.text(f))]
        for f in scan:
            src = self.s.text(f)
            if ".define" not in src:
                continue
            for m in re.finditer(r"\b(?:agenda|[\w]*[Aa]genda)\s*\.\s*define\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                a = split_args(_args_text(src, m.end() - 1, 3000))
                if len(a) < 2:
                    continue
                name, conf = self.js_name(f, a[0])
                if not name:
                    continue
                h = self.s.handler(a[-1], f)
                if h is None:
                    h, _lo, _hi = self.s.fn_bounds(f, m.start())
                if h is None:
                    h = self.module_of(f)
                if h:
                    self.job_ep("agenda", name, h, f, self.s.line_of(f, m.start()), conf or RESOLVED, "agenda.define",
                                queue="agenda")
        for f in scan:
            src = self.s.text(f)
            if not re.search(r"\.(?:now|schedule|every)\s*\(", src):
                continue
            for m in re.finditer(r"\b(?:agenda|[\w]*[Aa]genda)\s*\.\s*(now|schedule|every)\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                a = split_args(_args_text(src, m.end() - 1, 2000))
                idx = 0 if m.group(1) == "now" else 1
                name, conf = self.js_name(f, a[idx]) if len(a) > idx else (None, None)
                if name:
                    self.send("agenda", name, f, m.start(), conf or RESOLVED, f"agenda.{m.group(1)}",
                              queue="agenda", role="schedule" if m.group(1) != "now" else "enqueue")

    # -------------------------------------------------------------- Bee-Queue
    def bee(self):
        files = [f for f in sorted(self.s.files) if f.endswith(JS_EXT)]
        libs = [f for f in files if re.search(r"""(?:from\s+|require\(\s*)['"]bee-queue['"]""", self.s.text(f))]
        if not libs:
            return
        self.uses.add("bee")
        from .process_runs import _args_text
        from .sockets import split_args
        binds = {}
        bee_files = [f for f in files if f in libs or "bee-queue" in self.s.text(f)]
        for f in bee_files:
            src = self.s.text(f)
            for m in re.finditer(r"\bnew\s+(?:BeeQueue|Queue)\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                a = split_args(_args_text(src, m.end() - 1, 2000))
                q, conf = self.js_name(f, a[0]) if a else (None, None)
                if not q:
                    continue
                v = re.search(r"(?:(?:const|let|var)\s+|this\.)(\w+)\s*=\s*$", src[max(0, m.start() - 80):m.start()])
                if v:
                    binds[v.group(1)] = q
        if not binds:
            return
        rx = re.compile(r"(?:\bthis\.)?\b(" + "|".join(map(re.escape, sorted(binds))) + r")\s*\.\s*(createJob|process)\s*\(")
        for f in bee_files:
            src = self.s.text(f)
            for m in rx.finditer(src):
                if self.s.masked(f, m.start()):
                    continue
                q = binds[m.group(1)]
                if m.group(2) == "process":
                    a = split_args(_args_text(src, m.end() - 1, 2000))
                    h = self.s.handler(a[-1], f) if a else None
                    if h is None:
                        h, _lo, _hi = self.s.fn_bounds(f, m.start())
                    if h:
                        self.job_ep("bee", f"{q}:{{name}}", h, f, self.s.line_of(f, m.start()), RESOLVED,
                                    "queue.process", queue=q)
                else:
                    # createJob(...).save()
                    tail = src[m.end(): m.end() + 200]
                    if ".save" not in tail and ".save" not in src[m.start(): m.start() + 400]:
                        # still a send if chained later on the same statement
                        stmt = src[m.start(): src.find(";", m.start()) if ";" in src[m.start():] else m.start() + 300]
                        if ".save" not in stmt:
                            continue
                    self.job_ep_send_bee(f, m.start(), q)

    def job_ep_send_bee(self, file, pos, q):
        self.send("bee", f"{q}:{{name}}", file, pos, RESOLVED, "createJob().save()", queue=q)

    # -------------------------------------------------------------- apalis
    def apalis(self):
        files = [f for f in sorted(self.s.files) if f.endswith(".rs")]
        uses = any("apalis" in self.s.text(f) for f in files) or (self.root / "Cargo.toml").is_file() and \
            "apalis" in (self.root / "Cargo.toml").read_text(encoding="utf-8", errors="replace")
        if not uses:
            return
        self.uses.add("apalis")
        handlers = {}          # payload type or worker name -> handler nid
        for f in files:
            src = self.s.text(f)
            if "WorkerBuilder" not in src and "build_fn" not in src:
                continue
            for m in re.finditer(r"WorkerBuilder(?:::<[^>]+>)?::new\s*\(\s*([^)]*)\)([\s\S]{0,400}?)\.build_fn\s*\(\s*([A-Za-z_][\w:]*)", src):
                wname, _chain, handler = m.group(1), m.group(2), m.group(3)
                wlit = None
                wm = re.fullmatch(JSSTR, wname.strip()) or re.fullmatch(r'"([^"]*)"', wname.strip())
                if wm:
                    wlit = next((g for g in wm.groups() if g), None) if wm.lastindex else wm.group(1)
                h = self.s.handler(handler.split("::")[-1], f)
                if not h:
                    continue
                payload = self._rust_payload(h)
                name = payload or wlit or handler.split("::")[-1]
                handlers[name] = h
                if wlit:
                    handlers[wlit] = h
                self.job_ep("apalis", name, h, f, self.s.line_of(f, m.start()), RESOLVED, "WorkerBuilder.build_fn",
                            queue=wlit or "default")
        for f in files:
            src = self.s.text(f)
            if ".push" not in src and "Storage::push" not in src:
                continue
            for m in re.finditer(r"(?:Storage::push|(?:[\w]+)\.push)\s*\(\s*([A-Za-z_][\w:]*)", src):
                if self.s.masked(f, m.start()):
                    continue
                payload = m.group(1).split("::")[-1]
                name = payload if ("apalis", payload) in self.tasks else next(
                    (n for n, h in handlers.items() if n == payload or True), payload)
                # prefer a registered payload type
                if ("apalis", payload) in self.tasks:
                    name = payload
                elif handlers:
                    # match handler whose payload equals this type
                    hit = next((n for (fw, n) in self.tasks if fw == "apalis" and n == payload), None)
                    name = hit or payload
                self.send("apalis", name, f, m.start(), RESOLVED if ("apalis", name) in self.tasks else HEURISTIC,
                          "storage.push", queue=self.tasks.get(("apalis", name), {}).get("queue"))

    def _rust_payload(self, handler):
        n = self.b.nodes.get(handler)
        if not n or not n.file:
            return None
        src = self.s.text(n.file)
        m = re.search(rf"fn\s+{re.escape((n.name or '').split('::')[-1])}\s*(?:<[^>]*>)?\s*\(([^)]*)\)", src)
        if not m:
            return None
        args = m.group(1)
        # first typed arg that is not a storage / worker context
        for part in args.split(","):
            if ":" not in part:
                continue
            ty = part.split(":", 1)[1].strip()
            ty = re.sub(r"^(?:mut\s+|&\s*)", "", ty)
            ty = ty.split("<")[0].split("::")[-1].strip()
            if ty and ty[0].isupper() and ty not in ("Data", "Worker", "Storage", "Context"):
                return ty
        return None

    # -------------------------------------------------------------- Spring JMS
    def jms(self):
        files = [f for f in sorted(self.s.files) if f.endswith((".java", ".kt", ".kts"))]
        if not any(re.search(r"JmsListener|JmsTemplate|jmsTemplate", self.s.text(f)) for f in files):
            return
        self.uses.add("jms")
        from .process_runs import _args_text
        from .sockets import split_args
        for f in files:
            src = self.s.text(f)
            for m in re.finditer(r"@JmsListener\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                args = _args_text(src, m.end() - 1, 1500)
                dest = None
                dm = re.search(r"(?:destination|value)\s*=\s*" + JSSTR, args) or re.search(JSSTR, args)
                if dm:
                    dest = next((g for g in dm.groups() if g is not None), None)
                if not dest:
                    self.miss("jms_destination_unresolved", f"{f}:{self.s.line_of(f, m.start())}")
                    continue
                # handler: next method
                rest = src[m.end(): m.end() + 400]
                hm = re.search(r"(?:public|protected|private|fun|void|suspend)?[^{;\n]*\b(\w+)\s*\(", rest)
                h = None
                if hm:
                    line = self.s.line_of(f, m.end() + hm.start(1))
                    h = self.handler_at(f, line, hm.group(1))
                if h is None:
                    h, _lo, _hi = self.s.fn_bounds(f, m.end())
                if h:
                    self.job_ep("jms", dest, h, f, self.s.line_of(f, m.start()), RESOLVED, "@JmsListener", queue=dest)
        for f in files:
            src = self.s.text(f)
            if "convertAndSend" not in src and not re.search(r"\bjmsTemplate\s*\.\s*send\s*\(", src):
                continue
            for m in re.finditer(r"\b(?:[\w.]+\.)?(?:jmsTemplate|JmsTemplate|jms)\s*\.\s*(convertAndSend|send)\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                a = split_args(_args_text(src, m.end() - 1, 2000))
                dest, conf = self.js_name(f, a[0]) if a else (None, None)
                if dest is None and a:
                    lit = re.fullmatch(r'"([^"]*)"', a[0].strip()) or re.fullmatch(JSSTR, a[0].strip())
                    dest = (lit.group(1) if lit and lit.lastindex else None)
                    conf = RESOLVED
                if dest:
                    self.send("jms", dest, f, m.start(), conf or RESOLVED, f"jmsTemplate.{m.group(1)}", queue=dest)

    # -------------------------------------------------------------- Laravel gaps
    def php_queue_name(self, file, expr):
        """Queue name: literal, config('file.key'), env('KEY', 'default'), or a constant."""
        expr = (expr or "").strip().rstrip(",")
        m = re.fullmatch(r"""['"]([\w.:-]+)['"]""", expr)
        if m:
            return m.group(1), RESOLVED
        m = re.fullmatch(r"""config\(\s*['"]([\w.]+)['"]\s*(?:,\s*['"]([^'"]+)['"])?\s*\)""", expr)
        if m:
            v = self._laravel_config(m.group(1))
            if v:
                return v, RESOLVED
            if m.group(2):
                return m.group(2), HEURISTIC
            return None, None
        m = re.fullmatch(r"""env\(\s*['"](\w+)['"]\s*(?:,\s*['"]([^'"]+)['"])?\s*\)""", expr)
        if m:
            v = self._env_example(m.group(1))
            if v:
                return v, HEURISTIC
            if m.group(2):
                return m.group(2), HEURISTIC
            return None, None
        return None, None

    def _laravel_config(self, key):
        parts = key.split(".")
        if len(parts) < 2:
            return None
        f = self.root / "config" / f"{parts[0]}.php"
        if not f.is_file():
            return None
        t = f.read_text(encoding="utf-8", errors="replace")
        # last key
        m = re.search(rf"""['"]{re.escape(parts[-1])}['"]\s*=>\s*['"]([^'"]+)['"]""", t)
        return m.group(1) if m else None

    def _env_example(self, key):
        for name in (".env.example", ".env.sample"):
            p = self.root / name
            if not p.is_file():
                continue
            m = re.search(rf"^{re.escape(key)}=(.*)$", p.read_text(encoding="utf-8", errors="replace"), re.M)
            if m:
                return m.group(1).strip().strip("'\"")
        return None

    def laravel_push(self):
        php = [f for f in sorted(self.s.files) if f.endswith(".php")]
        short = defaultdict(list)
        for (fw, name), t in self.tasks.items():
            if fw == "laravel":
                short[name.split("\\")[-1]].append(t)
        for f in php:
            src = self.s.text(f)
            if "Queue::" not in src:
                continue
            for m in re.finditer(r"\bQueue::(pushOn|push|laterOn|later)\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                from .sockets import _args_text, split_args
                a = split_args(_args_text(src, m.end() - 1, 2000))
                q = None
                job_expr = None
                if m.group(1) in ("pushOn", "laterOn") and a:
                    q, _c = self.php_queue_name(f, a[0])
                    job_expr = a[1] if len(a) > 1 else None
                elif a:
                    job_expr = a[0] if m.group(1) == "push" else (a[1] if len(a) > 1 else a[0])
                if not job_expr:
                    continue
                cm = re.search(r"new\s+\\?([\w\\]+)", job_expr)
                if not cm:
                    continue
                cls = cm.group(1)
                fq = self.php_fqcn(src, cls.split("\\")[-1] if "\\" not in cls else cls)
                if "\\" in cls:
                    fq = cls.lstrip("\\")
                t = next((x for x in short.get(cls.split("\\")[-1], []) if x), None)
                name = (self.b.nodes[t["nid"]].attrs.get("task") if t else None) or fq
                queue = q or (t["queue"] if t else None)
                # Queue::push is not a plugin DISPATCHES: emit the job endpoint too
                self.send("laravel", name, f, m.start(), RESOLVED if t else HEURISTIC, f"Queue::{m.group(1)}",
                          queue=queue)
                if not t:
                    # producer-only: still a job endpoint so cg link can match the worker repo
                    from .protocols import protocol_send
                    pass

    def laravel_connection(self):
        php = [f for f in sorted(self.s.files) if f.endswith(".php")]
        for f in php:
            src = self.s.text(f)
            if "onConnection" not in src:
                continue
            for m in re.finditer(r"->\s*onConnection\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                from .sockets import _args_text, split_args
                a = split_args(_args_text(src, m.end() - 1, 400))
                conn, conf = self.php_queue_name(f, a[0]) if a else (None, None)
                if not conn:
                    continue
                fn, _lo, _hi = self.s.fn_bounds(f, m.start())
                if not fn:
                    continue
                # stamp connection on queue sends from this function
                line = self.s.line_of(f, m.start())
                for e in self.b.edges.values():
                    if e.src == fn and e.kind in ("SENDS_TO", "DISPATCHES") and e.line and abs(e.line - line) <= 3:
                        e.attrs["connection"] = conn
                self.st["laravel_on_connection"] += 1

    def _horizon_blocks(self, t):
        """({supervisor: [queues]}, {env: {supervisor: [queues]}}) from config/horizon.php."""
        def supers_in(block):
            out = {}
            for m in re.finditer(r"['\"]([\w.-]+)['\"]\s*=>\s*\[(?:[^\[\]]|\[[^\[\]]*\])*?['\"]queue['\"]\s*=>\s*(\[[^\]]*\]|['\"][^'\"]+['\"])", block):
                out[m.group(1)] = re.findall(r"['\"]([\w.:-]+)['\"]", m.group(2))
            return out

        def php_block(src, at):
            i = src.find("[", at)
            if i < 0:
                return at, at
            depth, j, q = 0, i, None
            while j < len(src):
                c = src[j]
                if q:
                    if c == "\\":
                        j += 2
                        continue
                    if c == q:
                        q = None
                elif c in "\"'":
                    q = c
                elif c == "[":
                    depth += 1
                elif c == "]":
                    depth -= 1
                    if depth == 0:
                        return i, j + 1
                j += 1
            return i, len(src)

        defaults, envs = {}, {}
        dm = re.search(r"['\"]defaults['\"]\s*=>\s*\[", t)
        em = re.search(r"['\"]environments['\"]\s*=>\s*\[", t)
        if dm:
            lo, hi = php_block(t, dm.end() - 1)
            defaults = supers_in(t[lo:hi])
        if em:
            lo, hi = php_block(t, em.end() - 1)
            body = t[lo:hi]
            for env in re.finditer(r"['\"]([\w.-]+)['\"]\s*=>\s*\[", body):
                elo, ehi = php_block(body, env.end() - 1)
                envs[env.group(1)] = supers_in(body[elo:ehi])
        return defaults, envs

    # -------------------------------------------------------------- Messenger gaps
    def messenger_as_message(self):
        php = [f for f in sorted(self.s.files) if f.endswith(".php")]
        for f in php:
            src = self.s.text(f)
            m = re.search(r"#\[\s*(?:\\?[\w\\]*\\)?AsMessage\(\s*['\"]([\w.-]+)['\"]", src)
            if not m:
                continue
            cls = re.search(r"^\s*(?:final\s+|abstract\s+|readonly\s+)*class\s+(\w+)", src, re.M)
            if not cls:
                continue
            msg = self.php_fqcn(src, cls.group(1))
            tr = m.group(1)
            t = self.tasks.get(("messenger", msg))
            if t:
                if not t["queue"]:
                    t["queue"] = tr
                    self.b.nodes[t["nid"]].attrs["queue"] = tr
                self.queue_recv("messenger", tr, t["handler"], f, self.s.line_of(f, m.start()), RESOLVED, "#[AsMessage]")
            else:
                self.queues_used.add(("messenger", tr))

    def messenger_yaml_handlers(self):
        """[(class FQCN, method, message FQCN, file, line)] from messenger.message_handler tags."""
        out = []
        roots = list(self.root.glob("config/services.yaml")) + list(self.root.glob("config/services.yml")) + \
            list(self.root.glob("config/**/services.yaml"))
        for f in roots:
            try:
                t = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "messenger.message_handler" not in t:
                continue
            rel = str(f.relative_to(self.root))
            lines = t.split("\n")
            current = None
            for i, ln in enumerate(lines):
                cm = re.match(r"^(\s*)([\w\\]+):\s*$", ln)
                if cm and "\\" in cm.group(2):
                    current = cm.group(2)
                if current and "messenger.message_handler" in ln:
                    handles = None
                    hm = re.search(r"handles:\s*['\"]?\\?([\w\\]+)", ln)
                    if not hm:
                        for j in range(i, min(i + 6, len(lines))):
                            hm = re.search(r"handles:\s*['\"]?\\?([\w\\]+)", lines[j])
                            if hm:
                                break
                    meth = "___invoke"
                    mm = re.search(r"method:\s*(\w+)", ln)
                    if hm:
                        handles = hm.group(1).replace("\\\\", "\\")
                    if not handles:
                        # infer from __invoke type in the class file
                        handles = self._handler_message(current)
                    if handles:
                        # method
                        mm = re.search(r"method:\s*(\w+)", "\n".join(lines[i:i + 6]))
                        meth = mm.group(1) if mm else "__invoke"
                        out.append((current, meth, handles, rel, i + 1))
        return out

    def _handler_message(self, fqcn):
        short = fqcn.split("\\")[-1]
        for nid, n in self.b.nodes.items():
            if n.kind == "class" and (n.fqn == fqcn or n.name == short) and n.file:
                src = self.s.text(n.file)
                sig = re.search(r"function\s+__invoke\s*\(\s*(?:[\w\\]+\s*\|\s*)?\\?([\w\\]+)\s+\$", src)
                if sig:
                    return self.php_fqcn(src, sig.group(1))
        return None

    def _transport_stamp(self, src, pos):
        window = src[pos: pos + 400]
        m = re.search(r"TransportNamesStamp\s*\(\s*\[([^\]]+)\]", window)
        if not m:
            return []
        return re.findall(r"['\"]([\w.-]+)['\"]", m.group(1))

    # -------------------------------------------------------------- wrappers
    def wrappers(self):
        self.dramatiq_attrs()
        self.rq_class_wrappers()
        self.onjob_wrappers()
        self.basetask_wrappers()
        self.cfg_wrappers()

    def dramatiq_attrs(self):
        if "dramatiq" not in self.uses:
            return
        alias = {}          # attr short name -> actor task key
        for f in self.pyfiles():
            src = self.s.text(f)
            for m in re.finditer(r"(?:self\.)?([A-Za-z_]\w*)\s*=\s*([A-Za-z_][\w.]*)\s*$", src, re.M):
                key, conf = self.resolve_ref("dramatiq", f, m.group(2))
                if key:
                    alias[m.group(1)] = (key, conf)
        if not alias:
            return
        for f in self.pyfiles():
            src = self.s.text(f)
            for m in re.finditer(r"\b(?:self\.)?([A-Za-z_]\w*)\.(send|send_with_options)\s*\(", src):
                hit = alias.get(m.group(1))
                if not hit:
                    continue
                key, conf = hit
                from .sockets import _args_text
                from .jobs import _kw
                q, _c = self.const(f, _kw(_args_text(src, m.end() - 1, 1500), "queue_name")) if m.group(2) == "send_with_options" else (None, None)
                self.send("dramatiq", key[1], f, m.start(), conf or HEURISTIC, f"attr .{m.group(2)}()",
                          queue=q or self.tasks[key]["queue"])
                self.st["dramatiq_attr_sends"] += 1

    def rq_class_wrappers(self):
        """Class-level wrappers whose method body enqueues an argument (`JobRunner.enqueue(func)`)."""
        wrappers = []          # (class, method, arg index)
        for f in self.pyfiles():
            src = self.s.text(f)
            if ".enqueue" not in src and ".delay" not in src and ".apply_async" not in src:
                continue
            for m in re.finditer(r"class\s+(\w+)\b[\s\S]{0,4000}?(?:def\s+(\w+)\s*\(([^)]*)\))", src):
                pass
            cls = None
            for m in re.finditer(r"^class\s+(\w+)\b|^[ \t]+def\s+(\w+)\s*\(([^)]*)\)", src, re.M):
                if m.group(1):
                    cls = m.group(1)
                    continue
                if not cls:
                    continue
                meth, params = m.group(2), m.group(3)
                # body until next def at same indent - cheap: next 800 chars
                body = src[m.end(): m.end() + 800]
                if not re.search(r"\.(?:enqueue|delay|apply_async)\s*\(", body):
                    continue
                fw = "celery" if re.search(r"\.(?:delay|apply_async)\s*\(", body) and "enqueue" not in body else "rq"
                names = [p.split("=")[0].strip().split(":")[0].strip() for p in params.split(",") if p.strip()]
                names = [n for n in names if n not in ("self", "cls")]
                idx = next((i for i, n in enumerate(names) if n in ("func", "job", "task", "fn", "handler")), None)
                if idx is None:
                    idx = 1 if len(names) > 1 and names[0] in ("instance", "obj", "model", "item") else 0
                wrappers.append((cls, meth, idx, fw))
        if not wrappers:
            return
        funcs = {}
        for nid, n in self.b.nodes.items():
            if n.kind == "function" and n.file and str(n.file).endswith(".py"):
                funcs.setdefault(self.qual(nid), nid)
        for f in self.pyfiles():
            src = self.s.text(f)
            for cls, meth, idx, fw in wrappers:
                for m in re.finditer(rf"\b{re.escape(cls)}\.{re.escape(meth)}\s*\(", src):
                    if self.s.masked(f, m.start()):
                        continue
                    from .sockets import _args_text, split_args
                    a = split_args(_args_text(src, m.end() - 1, 2000))
                    if idx >= len(a):
                        continue
                    target = a[idx].strip()
                    if fw == "rq":
                        self._rq_target(f, m.start(), target, None, funcs)
                    else:
                        key, conf = self.resolve_ref(fw, f, target)
                        if key:
                            self.send(fw, key[1], f, m.start(), conf, f"{cls}.{meth}",
                                      queue=self.tasks[key]["queue"])
                    self.st["wrapper_sends"] += 1

    def onjob_wrappers(self):
        files = [f for f in sorted(self.s.files) if f.endswith(JS_EXT)]
        jobs = {}          # name -> (handler, queue)
        for f in files:
            src = self.s.text(f)
            if "OnJob" not in src:
                continue
            for m in re.finditer(r"@OnJob\s*\(\s*\{([^}]*)\}\s*\)\s*(?:public\s+|async\s+|private\s+)*(\w+)", src):
                body, meth = m.group(1), m.group(2)
                nm = re.search(r"\bname\s*:\s*([^,}\n]+)", body)
                qm = re.search(r"\bqueue\s*:\s*([^,}\n]+)", body)
                name, _c = self.js_name(f, nm.group(1).strip()) if nm else (None, None)
                queue, _q = self.js_name(f, qm.group(1).strip()) if qm else (None, None)
                if not name:
                    continue
                line = self.s.line_of(f, m.start())
                h = self.handler_at(f, line, meth) or self.s.handler(meth, f)
                if not h:
                    # method line may be after decorator
                    h = self.s.handler(meth, f)
                if h:
                    qn = queue or "default"
                    self.job_ep("bull", f"{qn}:{name}", h, f, line, RESOLVED, "@OnJob", queue=qn)
                    jobs[name] = (h, qn)
                    self.st["onjob_handlers"] += 1
        if not jobs and not any("OnJob" in self.s.text(f) for f in files):
            # still allow .queue({name}) when wrappers config says so; handled in cfg_wrappers
            pass
        from .process_runs import _args_text
        from .sockets import split_args
        for f in files:
            src = self.s.text(f)
            if ".queue" not in src:
                continue
            for m in re.finditer(r"\b(?:[\w.]+\.)?queue\s*\(\s*\{", src):
                if self.s.masked(f, m.start()):
                    continue
                body = _args_text(src, src.index("{", m.start()), 1500)
                nm = re.search(r"\bname\s*:\s*([^,}\n]+)", body)
                if not nm:
                    continue
                name, conf = self.js_name(f, nm.group(1).strip())
                if not name:
                    continue
                if name not in jobs and not jobs:
                    continue
                qn = jobs.get(name, (None, None))[1]
                qm = re.search(r"\bqueue\s*:\s*([^,}\n]+)", body)
                if qm:
                    qn = self.js_name(f, qm.group(1).strip())[0] or qn
                qn = qn or "default"
                self.send("bull", f"{qn}:{name}", f, m.start(), conf or RESOLVED, "jobRepository.queue", queue=qn)
                self.st["onjob_sends"] += 1

    def basetask_wrappers(self):
        files = [f for f in sorted(self.s.files) if f.endswith(JS_EXT)]
        base = None
        queue_name = None
        for f in files:
            src = self.s.text(f)
            if "this.constructor.name" not in src:
                continue
            if not re.search(r"\.add\s*\(", src):
                continue
            cm = re.search(r"class\s+(\w+)", src)
            if cm:
                base = cm.group(1)
            # taskQueue().add({ name: this.constructor.name })  -- queue from new Queue / factory already in bull binds;
            # look for a nearby Queue name
            qm = re.search(r"""(?:new\s+(?:Bull\.)?Queue|Queue)\s*\(\s*""" + JSSTR, src)
            if qm:
                queue_name = next(g for g in qm.groups() if g is not None)
        if not base:
            return
        qn = queue_name or "tasks"
        subclasses = []
        for f in files:
            src = self.s.text(f)
            for m in re.finditer(rf"class\s+(\w+)\s+extends\s+{re.escape(base)}\b", src):
                subclasses.append((m.group(1), f, self.s.line_of(f, m.start())))
                # receiver: process / handle / run method
                h = None
                for meth in ("process", "handle", "run", "handler"):
                    h = self.s.handler(meth, f)
                    if h:
                        break
                if h is None:
                    h = self.s.handler(m.group(1), f) or self.module_of(f)
                if h:
                    self.job_ep("bull", f"{qn}:{m.group(1)}", h, f, self.s.line_of(f, m.start()), RESOLVED,
                                f"{base} class name", queue=qn)
        names = {c for c, _f, _l in subclasses}
        if not names:
            return
        for f in files:
            src = self.s.text(f)
            for m in re.finditer(r"\b(?:new\s+)?([A-Z]\w+)(?:\s*\(\s*\))?\s*\.\s*schedule\s*\(", src):
                if m.group(1) in names or m.group(1) == base:
                    cls = m.group(1)
                    if cls == base:
                        continue
                    self.send("bull", f"{qn}:{cls}", f, m.start(), RESOLVED, f"{base}.schedule", queue=qn)
                    self.st["basetask_sends"] += 1
            for m in re.finditer(r"\bnew\s+([A-Z]\w+)\s*\([^)]*\)\s*\.\s*schedule\s*\(", src):
                if m.group(1) in names:
                    self.send("bull", f"{qn}:{m.group(1)}", f, m.start(), RESOLVED, f"{base}.schedule", queue=qn)

    def cfg_wrappers(self):
        cfg = {}
        try:
            from .config import load
            cfg = (load(self.root) or {}).get("jobs") or {}
        except Exception:  # noqa: BLE001
            cfg = {}
        wrappers = cfg.get("wrappers") if isinstance(cfg, dict) else cfg
        if not wrappers:
            return
        from .sockets import _args_text, split_args
        from .jobs import _kw
        for w in wrappers:
            if not isinstance(w, dict):
                continue
            fw = w.get("framework") or "bull"
            if w.get("decorator"):
                self._cfg_decorator(w, fw)
            if w.get("call"):
                self._cfg_call(w, fw)

    def _cfg_decorator(self, w, fw):
        deco = w["decorator"]
        name_key = w.get("name") or w.get("name_key") or "name"
        queue_key = w.get("queue") or w.get("queue_key") or "queue"
        files = [f for f in sorted(self.s.files) if f.endswith(JS_EXT + (".py", ".php"))]
        for f in files:
            src = self.s.text(f)
            if deco not in src:
                continue
            for m in re.finditer(rf"@{re.escape(deco)}\s*\(\s*\{{?([^)}}]*)\}}?\s*\)", src):
                body = m.group(1)
                nm = re.search(rf"\b{re.escape(name_key)}\s*[:=]\s*([^,}}\n]+)", body)
                qm = re.search(rf"\b{re.escape(queue_key)}\s*[:=]\s*([^,}}\n]+)", body)
                name = None
                queue = None
                if nm:
                    name = self.js_name(f, nm.group(1).strip())[0] or (self.const(f, nm.group(1).strip())[0] if f.endswith(".py") else None)
                    if name is None:
                        lit = re.search(r"""['"]([^'"]+)['"]""", nm.group(1))
                        name = lit.group(1) if lit else None
                if qm:
                    queue = self.js_name(f, qm.group(1).strip())[0]
                    if queue is None:
                        lit = re.search(r"""['"]([^'"]+)['"]""", qm.group(1))
                        queue = lit.group(1) if lit else None
                if not name:
                    continue
                rest = src[m.end(): m.end() + 200]
                hm = re.search(r"(?:async\s+)?(?:function\s+)?(\w+)\s*\(", rest)
                h = self.s.handler(hm.group(1), f) if hm else None
                if h:
                    jn = f"{queue}:{name}" if fw == "bull" and queue else name
                    self.job_ep(fw, jn, h, f, self.s.line_of(f, m.start()), RESOLVED, f"@{deco}", queue=queue)

    def _cfg_call(self, w, fw):
        call = w["call"]
        name_key = w.get("name") or w.get("name_key")
        queue_key = w.get("queue") or w.get("queue_key")
        arg = w.get("arg")
        files = [f for f in sorted(self.s.files) if f.endswith(JS_EXT + (".py", ".php", ".rs", ".java", ".kt"))]
        from .sockets import _args_text, split_args
        rx = re.compile(rf"\b{re.escape(call)}\s*\(")
        for f in files:
            src = self.s.text(f)
            if call.split(".")[-1] not in src:
                continue
            for m in rx.finditer(src):
                if self.s.masked(f, m.start()):
                    continue
                args = _args_text(src, m.end() - 1, 2000)
                a = split_args(args)
                name = queue = None
                if name_key:
                    body = args
                    nm = re.search(rf"\b{re.escape(str(name_key))}\s*[:=]\s*([^,}}\n]+)", body)
                    if nm:
                        name = self.js_name(f, nm.group(1).strip())[0]
                        if name is None:
                            lit = re.search(r"""['"]([^'"]+)['"]""", nm.group(1))
                            name = lit.group(1) if lit else None
                    if queue_key:
                        qm = re.search(rf"\b{re.escape(str(queue_key))}\s*[:=]\s*([^,}}\n]+)", body)
                        if qm:
                            queue = self.js_name(f, qm.group(1).strip())[0]
                elif arg is not None and isinstance(arg, int) and arg < len(a):
                    name = self.js_name(f, a[arg])[0] or (self.const(f, a[arg])[0] if f.endswith(".py") else None)
                    if name is None:
                        # function ref
                        ident = a[arg].strip()
                        key, conf = self.resolve_ref(fw, f, ident) if f.endswith(".py") else (None, None)
                        if key:
                            name = key[1]
                        else:
                            name = ident.split(".")[-1]
                elif a:
                    name = self.js_name(f, a[0])[0]
                if not name:
                    continue
                jn = f"{queue}:{name}" if fw == "bull" and queue else name
                self.send(fw, jn, f, m.start(), RESOLVED, f"wrapper {call}", queue=queue)
                self.st["cfg_wrapper_sends"] += 1
