"""`cg how "<question>"` / MCP `how`: map a plain question to the exact cg tool (MCP) and command (CLI) with its
arguments. Deterministic: keyword rules per intent plus the subject pulled out of the question (a backticked name,
`Class::method`, `table.column`, a route, a path, a CamelCase / snake_case word)."""
from __future__ import annotations

import re

# intent: (patterns, weight each, MCP call template, CLI template, what it answers)
# {s} is the subject; {s2} a second subject (path); {q} the question text
INTENTS = [
    ("writers", [r"\bwho (writes|updates|sets|modif\w*|changes)\b", r"\bwrit(e|es|ten|ing|ers?) (to )?\b", r"\bupdat\w+\b",
                 r"\bset(s|ting)?\b.*\b(column|field)\b", r"\bsaves?\b"],
     'writers(table="{s}")', 'cg writers {s} --db DB', "code that writes a table / column / property"),
    ("readers", [r"\bwho (reads|uses|selects|reads from)\b", r"\bread(s|ers?|ing)?\b", r"\bselect\w*\b",
                 r"\b(constant|enum case)\b.*\b(used|read)\b", r"\bwhere is \S+ (read|used)\b"],
     'readers(prop="{s}")', 'cg readers {s} --db DB', "code that reads a table / column / property / constant"),
    ("callers", [r"\bwho calls\b", r"\bcall(ers|ed by|s)\b", r"\bwho uses\b", r"\bwhere is \S+ (used|called)\b",
                 r"\busages?\b", r"\bused (in|by|where)\b"],
     'callers(symbol="{s}")', 'cg impact {s} --db DB', "direct callers / users"),
    ("impact", [r"\bimpact\b", r"\bbreak\b", r"\bblast radius\b", r"\baffect(s|ed)?\b(?!.*\b(pr|diff|branch)\b)",
                r"\bif i (change|edit|rename|remove|delete)\b", r"\bentry points?\b", r"\bdepends? on\b"],
     'impact(method="{s}")', 'cg impact {s} --db DB', "everything that calls it, up to entry points"),
    ("reaches", [r"\b(depends? on|reach(es)?)\b.*\b(table|column|env|config|connection)\b", r"\bdepend\w* on (the )?(table|column|env)\b"],
     'reaches(targets=["{s}"])', 'cg reaches {s} --db DB', "everything depending on data / config"),
    ("tests_covering", [r"\btests?\b", r"\bcover(s|ed|age of)?\b", r"\bspecs?\b(?!.*plan)", r"\bunit tests?\b"],
     'tests_covering(target="{s}")', 'cg tests {s} --db DB', "tests that exercise it"),
    ("diff_impact", [r"\b(this|the|my|a) (pr|diff|branch|change ?set|patch)\b", r"\bpull request\b",
                     r"\breview( scope)?\b", r"\bwhat (does|did) (this|the|my) (pr|diff|change)\b", r"\bchanged files\b"],
     'diff_impact(base="origin/main", siblings=true)', 'cg diff-impact origin/main --db DB --overlay --siblings',
     "what a diff affects: callers, tests, siblings, duplicates"),
    ("siblings", [r"\bsiblings?\b", r"\bparallel\b", r"\bsame (fix|change|bug) (elsewhere|in other)\b",
                  r"\bother (places|implementations|classes) (that|like|with)\b", r"\bmissed (paths?|places?)\b",
                  r"\bsimilar code paths?\b"],
     'siblings(symbol="{s}")', 'cg siblings {s} --db DB', "parallel code that often needs the same change"),
    ("routes", [r"\broutes?\b", r"\bendpoints?\b", r"\bmiddleware\b", r"\bguards?\b", r"\bunauth\w*\b", r"\bauth\b"],
     'routes()', 'cg routes --db DB', "routes with middleware / guards"),
    ("config", [r"\bconfig\b", r"\benv\b", r"\benvironment variables?\b", r"\.env\b", r"\bsettings? key\b", r"\b[A-Z][A-Z0-9]+_[A-Z0-9_]+\b"],
     'readers(prop="{s}")', 'cg readers {s} --db DB', "where a config / env key is read"),
    ("api_calls", [r"\bfrontend\b", r"\bclient\b.*\b(call|request)", r"\bapi calls?\b", r"\b(http|fetch|axios) calls?\b",
                   r"\bwhich (page|component)s? call\b", r"\bfront.?end to back.?end\b"],
     'api_calls(filter="{s}")', 'cg api-calls {s} --db DB', "frontend HTTP calls and the backend routes they hit"),
    ("observed_routes", [r"\bobserved[- ]routes?\b", r"\bproxy (export|history|traffic)\b", r"\bburp\b", r"\bcaido\b",
                         r"\bzap\b.*\b(har|export|traffic)\b", r"\bunlinked routes?\b"],
     'observed_routes()', 'cg observed-routes --db DB',
     "observed proxy routes linked to frontend call sites"),
    ("client_flows", [r"\bdom[- ]xss\b", r"\bopen[- ]redirect\b", r"\btainted[- ]fetch\b", r"\bsource[- ]to[- ]sink\b",
                      r"\bclient[- ]flows?\b", r"\binnerHTML\b"],
     'client_flows()', 'cg client-flows --db DB',
     "client-side source-to-sink paths"),
    ("overlap", [r"\boverlap\b", r"\bconflict preview\b", r"\bbranch(es)? (conflict|overlap|collide)",
                 r"\bparallel branches\b", r"\bmerge order\b", r"\bsame (function|symbol|method) on (two|both) branches\b",
                 r"\bwill (these|the) branches conflict\b"],
     'overlap(branches=["{s}", "{s2}"])', 'cg overlap {s} {s2} --db DB',
     "symbol-level overlap and merge order across git branches"),
    ("primitives", [r"\bprimitives?\b", r"\bshared (helper|utilit|wrapper|component|store|abstraction)s?\b",
                    r"\b(widely[- ]used|high[- ]fan[- ]in|reusable) (helper|utilit|wrapper|component)s?\b",
                    r"\bwhat already wraps\b", r"\bexisting (http|api|auth|db|modal|dialog|format)\w*\b",
                    r"\bwhat (helpers|wrappers|utilities) (does|do) (this|the) (repo|module|codebase)\b"],
     'primitives(query="{q}")', 'cg primitives --query "{q}" --db DB',
     "ranked shared helpers, wrappers, components and stores already reused across files"),
    ("reuse", [r"\balready exists?\b", r"\b(is there|do we have|existing)\b.*\b(component|function|helper|composable|service|method|util)",
               r"\breuse\b", r"\bduplicat\w*\b", r"\bsomething like\b", r"\bbefore (i )?(write|writing|build|building|add|adding)\b"],
     'reuse(text="{q}")', 'cg reuse "{q}" --db DB', "existing code that already does it"),
    ("verify", [r"\bplan\b", r"\bcg-plan\b", r"\bverify\b", r"\b(issue|ticket)\b.*\b(done|implemented|covered|match)",
                r"\bdoes (the|this) pr (do|match|implement)\b"],
     'verify(issue="{n}")', 'cg verify --issue {n} --db DB', "checks the issue's cg-plan block against the PR"),
    ("snippet", [r"\b(show|print|read|see) (me )?(the )?(source|code|body)\b", r"\bsource of\b"],
     'snippet(id_or_symbol="{s}")', 'cg snippet {s} --db DB', "the source of one symbol"),
    ("search", [r"\bwhere is\b(?!.*\b(used|called|read|written)\b)", r"\bfind\b", r"\blocate\b", r"\bwhich file\b", r"\bdefined\b"],
     'search(name="{s}")', 'cg search {s} --db DB', "find a symbol by name"),
    ("downstream", [r"\bwhat does \S+ (call|use|read|touch|hit)\b", r"\bdownstream\b", r"\bforward\b", r"\bends? up\b", r"\bends? up (call|read|us|touch|hit)\w*\b"],
     'downstream(target="{s}")', 'cg downstream {s} --db DB', "what it ends up calling or reading"),
    ("path", [r"\bhow does \S+ reach\b", r"\bpath from\b", r"\bget from \S+ to\b", r"\bchain\b"],
     'path(source="{s}", target="{s2}")', 'cg path {s} {s2} --db DB', "the chain from A to B"),
    ("resolutions", [r"\bresolv\w*\b", r"\b(currency|timezone|locale) (is )?(picked|chosen|decided|computed)\b",
                     r"\bdifferently\b"],
     'resolutions(concept="{s}")', 'cg resolutions {s} --db DB', "every place a concept is resolved"),
    ("explore", [r"\bhow does\b(?!.*\breach\b)", r"\bexplain\b", r"\boverview\b", r"\bwhat is\b", r"\bhow .* works?\b"],
     'explore(query="{q}")', 'cg explore "{q}" --db DB', "a broad first look"),
    ("onboard", [r"\bonboard\b", r"\borientation\b", r"\bunfamiliar (repo|repository|codebase)\b",
                 r"\b(repo|repository|codebase) (map|overview|layout)\b", r"\barchitecture overview\b",
                 r"\bwhat('?s| is) (in )?this (repo|repository|codebase)\b"],
     'onboard()', 'cg onboard --db DB', "a compact architectural map of the repository"),
    ("brief", [r"\bbrief\b", r"\bstarting (scope|points?|pack)\b", r"\bwhere (do|should) i start\b",
               r"\bwhat (files|code) (do i|should i) (edit|change|touch)\b", r"\bscope pack\b"],
     'brief(task="{q}")', 'cg brief "{q}" --db DB', "a budgeted starting-scope pack for a task"),
    ("branches", [r"\bswitch\b", r"\bmatch\b", r"\bwhen\b.*\b(enum|case)\b", r"\bcatch-?all\b",
                  r"\bdefault\b.*\b(enum|case|branch)\b", r"\benum cases?\b", r"\bdiscriminated union\b",
                  r"\bmissing cases?\b", r"\bexhaustive\b"],
     'branches(symbol="{s}")', 'cg branches {s} --db DB',
     "switch / when / match sites over an enum or union, missing cases, catch-all arms"),
]

_STOP = {"who", "what", "which", "where", "does", "do", "the", "a", "an", "is", "are", "in", "to", "of", "for", "me",
         "this", "that", "it", "and", "or", "calls", "call", "uses", "use", "writes", "reads", "tests", "test", "cover",
         "covers", "show", "find", "how", "if", "i", "change", "we", "have", "there", "any", "already", "exists",
         "exist", "column", "table", "constant", "route", "routes", "pr", "diff", "my", "our", "code", "with",
         "from", "on", "by", "be", "would", "should", "can", "could", "when", "whats", "affects", "affect", "break",
         "siblings", "source", "something", "like", "existing", "check", "plan", "issue", "used", "called", "set", "sets",
         "api", "differently", "flow", "work", "works", "reading", "end", "up", "ends", "guard", "auth", "frontend",
         "components", "key", "env", "constant", "defined", "depends", "depend", "read", "write", "all", "every",
         "place", "places", "resolved", "resolve", "resolves", "picked", "computed", "where", "already", "helper", "is", "there", "do", "we", "need", "want", "new", "write"}


def subjects(q: str) -> list[str]:
    """Candidate subjects, strongest first."""
    out: list[str] = []
    out += re.findall(r"`([^`]+)`", q)
    out += re.findall(r"\"([^\"]+)\"|'([^']+)'", q) and [a or b for a, b in re.findall(r"\"([^\"]+)\"|'([^']+)'", q)] or []
    out += re.findall(r"\b(?:GET|POST|PUT|PATCH|DELETE) /[\w/{}:.\-*]*", q)
    out += re.findall(r"[\w\\]+::\$?\w+", q)
    out += re.findall(r"\b(?:page|route|table|column|env|config|component|composable):\S+", q)
    out += re.findall(r"(?<![\w/])(?:[\w.-]+/)+[\w.-]+\.\w+", q)
    out += [m for m in re.findall(r"\b[a-z][a-z0-9_]*\.[a-z_][a-z0-9_]*\b", q) if not m.endswith((".php", ".ts", ".vue", ".js"))]
    out += re.findall(r"\b[A-Z][A-Z0-9]+_[A-Z0-9_]+\b", q)
    out += re.findall(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+\b|\b[A-Z][a-z]{2,}(?:Service|Controller|Model)\b", q)
    out += re.findall(r"\b(?:use|get|set|is|has|on)[A-Z]\w+\b|\b[a-z]+[A-Z]\w*\b", q)
    out += [w for w in re.findall(r"\b[a-z]+_[a-z0-9_]+\b", q)]
    seen, res = set(), []
    for s in out:
        s = s.strip().rstrip("?.,")
        if s and s.lower() not in _STOP and s not in seen:
            seen.add(s)
            res.append(s)
    if not res:
        words = [w for w in re.findall(r"[A-Za-z_][\w]*", q) if w.lower() not in _STOP and len(w) > 2]
        if words:
            res.append(words[-1])
    return res


def how(question: str, limit: int = 3) -> dict:
    q = (question or "").strip()
    ql = q.lower()
    subs = subjects(q)
    s = subs[0] if subs else "X"
    s2 = subs[1] if len(subs) > 1 else "Y"
    num = re.search(r"#?(\d+)\b", q)
    scored = []
    for i, (name, pats, mcp, cli, what) in enumerate(INTENTS):
        score = 0.0
        for p in pats:
            if re.search(p, q if any(c.isupper() for c in p if c.isalpha()) and "[A-Z]" in p else ql):
                score += 1
        if not score:
            continue
        # the subject's shape tips close calls
        if name in ("writers", "readers", "reaches") and re.fullmatch(r"[a-z_]+\.[a-z_]+|[a-z_]+", s or ""):
            score += 0.5
        if name in ("readers", "config") and re.fullmatch(r"[A-Z][A-Z0-9_]+", s or ""):
            score += 0.5
        if name in ("callers", "impact", "siblings", "tests_covering") and re.search(r"::|[A-Z][a-z]", s or ""):
            score += 0.3
        if name == "path" and len(subs) < 2:
            score -= 1
        scored.append((score, -i, name, mcp, cli, what))
    scored.sort(reverse=True)
    if not scored:
        scored = [(0, 0, "explore", 'explore(query="{q}")', 'cg explore "{q}" --db DB', "a broad first look")]
    intent_text = " ".join(w for w in re.findall(r"[\w:./-]+", q) if w.lower() not in _STOP) or q
    fill = {"s": s, "s2": s2, "q": intent_text.replace('"', "'"), "n": num.group(1) if num else "N"}
    out, seen = [], set()
    for score, _, name, mcp, cli, what in scored:
        call = mcp.format(**fill)
        if call in seen:
            continue
        seen.add(call)
        out.append({"intent": name, "tool": mcp.split("(", 1)[0], "call": call, "cli": cli.format(**fill),
                    "answers": what, "score": round(score, 2)})
        if len(out) >= limit:
            break
    return {"question": q, "subject": subs[0] if subs else None, "suggestions": out}


def render(res: dict) -> str:
    if not res["suggestions"]:
        return f"how: no suggestion for {res['question']!r}; try explore(query=...)"
    lines = [f"how: {res['question']}"]
    for i, s in enumerate(res["suggestions"], 1):
        lines.append(f" {i}. {s['call']}    # {s['answers']}")
        lines.append(f"    cli: {s['cli']}")
    return "\n".join(lines)
