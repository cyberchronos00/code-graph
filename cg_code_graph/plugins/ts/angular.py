"""Angular pages, templates, HttpClient, DI and tests (on the TypeScript plugin).

Detection: ``@angular/core`` in ``package.json``, or ``angular.json``. Pages are
``page:angular:<path>`` (colon form, like ``page:vue:<path>``). Templates are scanned
without extra npm packages. Navigation sites go through ``ts/nav.py`` ``apply_nav``.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..tsweb.common import express_path, module_of, pkg_deps
from .angular_template import scan_file, scan_template

_HTTP = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


def is_angular(root: Path) -> bool:
    root = Path(root)
    deps = pkg_deps(root)
    if "@angular/core" in deps:
        return True
    return (root / "angular.json").is_file()


def extractor_cfg(root: Path) -> dict | None:
    root = Path(root)
    if not is_angular(root):
        return None
    runner = "jasmine"
    deps = pkg_deps(root)
    if "jest-preset-angular" in deps or "jest" in deps:
        runner = "jest"
    elif "vitest" in deps or "@analogjs/vitest-angular" in deps:
        runner = "vitest"
    elif (root / "karma.conf.js").is_file() or (root / "karma.conf.ts").is_file():
        runner = "jasmine"
    return {"test_runner": runner}


def _facts(facts: dict | None) -> dict:
    return (facts or {}).get("angular") or {}


def _class_by_name(builder) -> dict[str, list[str]]:
    by: dict[str, list[str]] = {}
    for n in builder.nodes.values():
        if n.kind in ("class", "function", "constant", "method"):
            by.setdefault(n.name, []).append(n.id)
            if n.fqn:
                by.setdefault(n.fqn.split(".")[-1], []).append(n.id)
    return by


def _one(ids: list[str] | None) -> str | None:
    ids = [i for i in (ids or []) if i]
    return ids[0] if len(ids) == 1 else (ids[0] if ids else None)


def _resolve_name(builder, by_name, name: str | None, nid: str | None = None) -> str | None:
    if nid and builder.has(nid):
        return nid
    if not name:
        return None
    hits = [i for i in by_name.get(name) or [] if builder.has(i)]
    # prefer class / function / constant
    for kind in ("class", "function", "constant", "method"):
        ks = [i for i in hits if i.startswith(kind + ":")]
        if len(ks) == 1:
            return ks[0]
        if ks:
            return ks[0]
    return hits[0] if hits else None


def _method(builder, class_id: str | None, name: str) -> str | None:
    if not class_id or not name:
        return None
    node = builder.nodes.get(class_id)
    file = node.file if node else None
    cname = (node.name if node else None) or class_id.split("#")[-1]
    cand = f"method:{file}#{cname}.{name}" if file else None
    if cand and builder.has(cand):
        return cand
    suffix = f".{name}"
    for n in builder.nodes.values():
        if n.kind == "method" and n.name.endswith(suffix) and (not file or n.file == file):
            if cname and cname in (n.name or ""):
                return n.id
    return None


def _field(builder, class_id: str | None, name: str) -> str | None:
    if not class_id or not name:
        return None
    node = builder.nodes.get(class_id)
    if not node or not node.file:
        return None
    cname = node.name
    for key in (f"field:{node.file}#{cname}.{name}", f"field:{node.file}#{name}"):
        if builder.has(key):
            return key
    return None


def _norm_route(path: str) -> str:
    p = path or "/"
    if not p.startswith("/"):
        p = "/" + p
    if p != "/" and p.endswith("/") and not p.endswith("**/"):
        p = p.rstrip("/")
    return p or "/"


def apply_angular(builder, project, facts: dict | None) -> dict:
    """Component attrs, pages, templates, DI, interceptors, tests. Appends nav sites onto facts."""
    st = {"components": 0, "pages": 0, "templates": 0, "injects": 0, "http": 0, "tests": 0}
    if not is_angular(project.root):
        return st
    af = _facts(facts)
    facts = facts if facts is not None else {}
    by_name = _class_by_name(builder)
    root = Path(project.root)

    # ---- components / modules ----
    selectors: dict[str, str] = {}
    comp_by_id = {}
    for c in af.get("components") or []:
        cid = c.get("id")
        if not cid or not builder.has(cid):
            continue
        node = builder.nodes[cid]
        sel = c.get("selector")
        node.attrs["selector"] = sel
        node.attrs["angular"] = "directive" if c.get("directive") else "component"
        if c.get("templateUrl"):
            node.attrs["templateUrl"] = c["templateUrl"]
        if sel:
            # element selector: first token that looks like a tag
            tag = sel.split(",")[0].strip()
            tag = re.sub(r"[\[\]\(\).:#].*", "", tag) or tag
            if tag and not tag.startswith("["):
                selectors[tag.lower()] = cid
        comp_by_id[cid] = c
        st["components"] += 1
        for imp in c.get("imports") or []:
            if builder.has(imp):
                builder.add_edge(cid, imp, "REFERENCES", file=c.get("file"), line=c.get("line") or 1,
                                 confidence="exact", role="imports")

    for m in af.get("modules") or []:
        mid = m.get("id")
        if not mid or not builder.has(mid):
            continue
        builder.nodes[mid].attrs["angular"] = "module"
        for role, kind in (("declarations", "REFERENCES"), ("imports", "REFERENCES"),
                           ("exports", "REFERENCES"), ("providers", "BINDS"), ("bootstrap", "REFERENCES")):
            for dst in m.get(role) or []:
                if builder.has(dst):
                    builder.add_edge(mid, dst, kind, file=m.get("file"), line=m.get("line") or 1,
                                     confidence="exact", role=role)

    for inj in af.get("injectables") or []:
        iid = inj.get("id")
        if iid and builder.has(iid):
            builder.nodes[iid].attrs["providedIn"] = inj.get("providedIn")
            builder.nodes[iid].attrs["angular"] = builder.nodes[iid].attrs.get("angular") or "injectable"

    # bootstrap shell
    shell = None
    for b in af.get("bootstrap") or []:
        bid = b.get("id")
        if bid and builder.has(bid):
            builder.nodes[bid].entry_kind = "ui_global"
            builder.nodes[bid].attrs["angular"] = builder.nodes[bid].attrs.get("angular") or "component"
            shell = bid
            break

    # ---- DI ----
    token_ids = {}
    for t in af.get("tokens") or []:
        tid = t.get("id")
        if tid and not builder.has(tid) and t.get("name"):
            builder.add_node("constant", tid.split(":", 1)[-1], name=t["name"], fqn=t["name"],
                             file=t.get("file"), line=t.get("line") or 1, lang="ts",
                             attrs={"angular": "injection_token"})
        if tid and builder.has(tid):
            token_ids[t.get("name")] = tid
        elif t.get("name"):
            hit = _resolve_name(builder, by_name, t["name"], t.get("id"))
            if hit:
                token_ids[t["name"]] = hit

    bound = {}
    for p in af.get("providers") or []:
        tok = p.get("token") if p.get("token") and builder.has(p.get("token")) else token_ids.get(p.get("token_name"))
        if not tok:
            tok = _resolve_name(builder, by_name, p.get("token_name"), p.get("token") if isinstance(p.get("token"), str) else None)
        impl = p.get("impl") if p.get("impl") and builder.has(p.get("impl") or "") else None
        if tok and impl and tok != impl:
            builder.add_edge(tok, impl, "BOUND_TO", file=p.get("file"), line=p.get("line") or 1,
                             confidence="exact", via="angular-di", token=p.get("token_name"))
            bound[tok] = impl
            if p.get("token_name"):
                bound[p["token_name"]] = impl
        owner = p.get("owner")
        if owner and builder.has(owner) and impl and builder.has(impl):
            builder.add_edge(owner, impl, "BINDS", file=p.get("file"), line=p.get("line") or 1,
                             confidence="exact", via=p.get("via") or "provider")

    for inj in af.get("injects") or []:
        owner = inj.get("owner")
        if not owner or not builder.has(owner):
            continue
        tok = inj.get("token") if inj.get("token") and builder.has(inj.get("token") or "") else None
        if not tok:
            tok = token_ids.get(inj.get("token_name")) or _resolve_name(builder, by_name, inj.get("token_name"))
        target = bound.get(tok) or bound.get(inj.get("token_name")) or tok
        if target and builder.has(target) and target != owner:
            builder.add_edge(owner, target, "INJECTS", file=inj.get("file"), line=inj.get("line") or 1,
                             confidence="exact" if inj.get("via") == "constructor" else "resolved",
                             via=inj.get("via") or "angular-di", token=inj.get("token_name"))
            st["injects"] += 1

    # ---- pages ----
    pages_by_path = {}
    for r in af.get("routes") or []:
        if r.get("redirect") and not r.get("component"):
            continue
        if r.get("catch_all") and not r.get("component"):
            continue
        path = _norm_route(r.get("path") or "/")
        uri = express_path(path.replace("/**", "/*"))
        if path.endswith("/**") or r.get("catch_all"):
            uri = express_path(path[:-3] + "/*") if path.endswith("/**") else "/{wildcard*?}"
        comp = r.get("component")
        if comp and not builder.has(comp) and r.get("component_file"):
            # loadComponent fallback: class in that file
            for n in builder.nodes.values():
                if n.kind == "class" and n.file == r.get("component_file"):
                    comp = n.id
                    break
        file = r.get("file")
        if comp and builder.has(comp) and builder.nodes[comp].file:
            file = builder.nodes[comp].file
        elif r.get("component_file"):
            file = r.get("component_file")
        key = "angular:" + path
        pid = builder.add_node("page", key, name=uri, fqn=path, file=file, line=r.get("line") or 1,
                               module=module_of(file), lang="ts", entry_kind="ui_page",
                               attrs={"route": path, "uri": uri, "framework": "angular",
                                      "guards": r.get("guards") or [],
                                      "resolvers": r.get("resolvers") or []})
        builder.nodes[pid].entry_kind = "ui_page"
        if comp and builder.has(comp):
            builder.add_edge(pid, comp, "RENDERS", file=r.get("file"), line=r.get("line") or 1, confidence="exact")
        if shell and shell != comp:
            builder.add_edge(pid, shell, "USES_LAYOUT", file=file, line=1, confidence="exact")
        for g in r.get("guard_ids") or []:
            gid = g if builder.has(g) else _resolve_name(builder, by_name, None, g)
            if not gid:
                continue
            fn = gid
            if builder.nodes[gid].kind == "class":
                fn = _method(builder, gid, "canActivate") or gid
            builder.add_edge(pid, fn, "CALLS", file=r.get("file"), line=r.get("line") or 1,
                             confidence="exact", via="guard")
        for gname in r.get("guards") or []:
            gid = _resolve_name(builder, by_name, gname)
            if gid:
                fn = gid
                if builder.nodes[gid].kind == "class":
                    fn = _method(builder, gid, "canActivate") or gid
                builder.add_edge(pid, fn, "CALLS", file=r.get("file"), line=r.get("line") or 1,
                                 confidence="resolved", via="guard")
        for rid in (r.get("resolver_ids") or []):
            if builder.has(rid):
                builder.add_edge(pid, rid, "CALLS", file=r.get("file"), line=r.get("line") or 1,
                                 confidence="exact", via="resolve")
        for rname in r.get("resolvers") or []:
            hit = _resolve_name(builder, by_name, rname)
            if hit:
                builder.add_edge(pid, hit, "CALLS", file=r.get("file"), line=r.get("line") or 1,
                                 confidence="resolved", via="resolve")
        pages_by_path[path] = pid
        st["pages"] += 1

    # ---- templates ----
    nav_sites = list(facts.get("nav_sites") or [])
    for c in af.get("components") or []:
        cid = c.get("id")
        if not cid or not builder.has(cid):
            continue
        scanned = None
        tfile = None
        if c.get("templateUrl"):
            rel = c["templateUrl"]
            p = root / rel
            if not p.is_file():
                p = (root / Path(c["file"]).parent / Path(rel).name)
                rel = str(p.relative_to(root)).replace("\\", "/") if p.is_file() else rel
            if p.is_file():
                scanned = scan_file(p, rel)
                tfile = rel
        elif c.get("inline") is not None:
            scanned = scan_template(c["inline"], c["file"], c.get("line") or 1)
            tfile = c["file"]
        if not scanned:
            continue
        st["templates"] += 1
        for tag in scanned["tags"]:
            dst = selectors.get(tag["tag"].lower())
            if dst and dst != cid:
                builder.add_edge(cid, dst, "RENDERS", file=tag["file"], line=tag["line"], confidence="exact",
                                 selector=tag["tag"])
        for ev in scanned["events"]:
            for meth in ev.get("calls") or []:
                mid = _method(builder, cid, meth)
                if mid:
                    builder.add_edge(cid, mid, "CALLS", file=ev["file"], line=ev["line"], confidence="exact",
                                     template=True, event=ev.get("event"))
        locals_ = set(scanned.get("locals") or [])
        for rd in scanned["reads"]:
            if rd["name"] in locals_:
                continue
            fid = _field(builder, cid, rd["name"])
            if fid:
                builder.add_edge(cid, fid, "READS_PROP", file=rd["file"], line=rd["line"], confidence="exact",
                                 template=True)
        for nv in scanned["nav"]:
            nav_sites.append({"src": cid, "file": nv["file"], "line": nv["line"], "via": "link",
                              "locs": [{"kind": "path", "value": nv["path"], "conf": "exact"}]})

    for site in af.get("nav") or []:
        if site.get("relative"):
            nav_sites.append({**site, "locs": []})  # stays unresolved
            builder.nav_unresolved = list(getattr(builder, "nav_unresolved", []) or [])
            continue
        nav_sites.append(site)
    facts["nav_sites"] = nav_sites

    # ---- interceptors on HttpClient edges ----
    inames = []
    for ic in af.get("interceptors") or []:
        if ic.get("name") and ic["name"] not in inames:
            inames.append(ic["name"])
    if inames:
        for e in builder.edges.values():
            if e.kind != "HTTP_CALLS":
                continue
            src = builder.nodes.get(e.src)
            dst = builder.nodes.get(e.dst)
            client = (e.attrs or {}).get("client") or ((dst.attrs or {}).get("client") if dst else None)
            if client == "angular-http" or (dst and (dst.attrs or {}).get("client") == "angular-http"):
                e.attrs["interceptors"] = inames
                if dst:
                    dst.attrs["interceptors"] = inames

    # HTTP calls were pushed onto api_calls by the extractor; count them
    st["http"] = sum(1 for a in (facts.get("api_calls") or []) if a.get("client") == "angular-http")

    # ---- tests ----
    http_nodes = [n for n in builder.nodes.values() if n.kind == "http"]
    for t in af.get("tests") or []:
        src = t.get("src")
        if t.get("kind") == "createComponent":
            dst = t.get("target") if t.get("target") and builder.has(t.get("target") or "") else \
                _resolve_name(builder, by_name, t.get("name"))
            if src and builder.has(src) and dst:
                builder.add_edge(src, dst, "REFERENCES", file=t.get("file"), line=t.get("line") or 1,
                                 confidence="exact", via="TestBed.createComponent")
                st["tests"] += 1
        elif t.get("kind") == "expectOne" and src and builder.has(src):
            urls = t.get("urls") or []
            builder.nodes[src].attrs.setdefault("http_expects", [])
            for u in urls:
                builder.nodes[src].attrs["http_expects"].append(u)
                path = u.split("?")[0]
                for hn in http_nodes:
                    hp = (hn.attrs or {}).get("path") or ""
                    if hp and (hp == path or path.endswith(hp) or hp.endswith(path.rstrip("/"))
                               or _path_match(path, hp)):
                        builder.add_edge(src, hn.id, "TEST_HTTP", file=t.get("file"), line=t.get("line") or 1,
                                         confidence="resolved", via="HttpTestingController.expectOne",
                                         client_call=True)
            st["tests"] += 1

    return st


def _path_match(client: str, templ: str) -> bool:
    def norm(p):
        p = re.sub(r"\{[^{}]+\}", "{}", p or "")
        p = re.sub(r":\w+", "{}", p)
        return p.rstrip("/") or "/"
    return norm(client) == norm(templ)
