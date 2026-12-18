"""New in this PR versus already on base: marks the warnings of `cg diff-impact` and `cg verify`.

The PR's own changes are merge-base(base, head)..head. A two-dot `base..head` also shows what changed on the base
after the branch point (stale-base drift), and those changes are not the PR's. A warning is "already on base" when it
comes only from that drift, or when the same warning is already reported for the base side (merge-base against base).
Otherwise it is "new in this PR". On a linked graph the diff runs in the member checkout, as for the rest of the review.
"""
from __future__ import annotations

from pathlib import Path

NEW = "new in this PR"
OLD = "already on base"


def merge_base(root, base: str, head: str | None) -> str | None:
    from .affected import _git
    try:
        return _git(root, ["merge-base", base, head or "HEAD"]).strip() or None
    except ValueError:
        return None


def _ids_between(st, root, a: str, b: str | None, prefix: str) -> tuple[set[str], set[str]]:
    from . import diff_impact as DI
    changes = DI.diff_changes(root, a, b)
    if prefix:
        changes = [dict(ch, path=prefix + ch["path"],
                        **({"old_path": prefix + ch["old_path"]} if ch.get("old_path") else {})) for ch in changes]
    ids_new, _, _ = DI.map_changes(st, changes, "new")
    ids_old, _, _ = DI.map_changes(st, changes, "old")
    files = {ch["path"] for ch in changes} | {ch["old_path"] for ch in changes if ch.get("old_path")}
    return set(ids_new) | set(ids_old), files


class PrBase:
    """What the PR changed (merge-base..head) and what the base side changed since the branch point."""

    def __init__(self, st, root, base: str, head: str | None, prefix: str = ""):
        from . import diff_impact as DI
        self.ok = False
        self.mb = merge_base(root, base, head)
        if not self.mb:
            return
        try:
            base_sha = DI.rev_sha(root, base)
        except ValueError:
            return
        self.drift = self.mb != base_sha
        self.pr_ids, self.pr_files = _ids_between(st, root, self.mb, head, prefix)
        if self.drift:
            # the base side: what base has that the branch point does not
            self.base_ids, self.base_files = _ids_between(st, root, self.mb, base, prefix)
        else:
            self.base_ids, self.base_files = set(), set()
        self.ok = True

    def since_changed(self, nid: str | None, file: str | None) -> str:
        """A changed symbol (or an unplanned change): already on base when only the base side changed it."""
        if not self.ok or not self.drift:
            return NEW
        if nid in self.pr_ids or (file and file in self.pr_files):
            return NEW
        if nid in self.base_ids or (file and file in self.base_files):
            return OLD
        return NEW

    def since_sibling(self, of_short: list[str], short_of: dict[str, str]) -> str:
        """A sibling left unchanged: new when the PR changed a symbol it is a sibling of; already on base when only
        the base side (drift since the branch point) changed such a symbol."""
        if not self.ok or not self.drift:
            return NEW
        ids = {i for i, s in short_of.items() if s in set(of_short)}
        if not ids or ids & self.pr_ids:
            return NEW
        return OLD if ids & self.base_ids else NEW


def _short(i: str) -> str:
    from . import query as Q
    return Q.short_id(i)


def mark_diff_impact(res: dict, st, root, base: str, head: str | None, prefix: str = "", new_only: bool = False) -> dict:
    """Mark siblings and possible duplicates of a diff-impact result; add counts; --new-only drops the rest."""
    pb = PrBase(st, root, base, head, prefix)
    changed = [c for c in res.get("changed") or [] if c.get("id")]
    short_of = {c["id"]: _short(c["id"]) for c in changed}
    pr_changed = set()
    for c in changed:
        c["since"] = pb.since_changed(c.get("id"), c.get("file"))
        if c["since"] == NEW and c.get("id"):
            pr_changed.add(c["id"])
    counts = {NEW: 0, OLD: 0}
    for r in res.get("siblings") or []:
        r["since"] = pb.since_sibling(list(r.get("of") or []), short_of)
        counts[r["since"]] += 1
    dup_new = {c["id"] for c in changed if c.get("new_in_pr")}
    for d in res.get("duplicates") or []:
        nid = d.get("new")
        name = (d.get("new_name") or "").split("::")[-1].split(" ")[0]
        hit = [c for c in changed if c["id"] == nid or (c.get("name") or "").split("::")[-1] == name]
        d["since"] = hit[0]["since"] if hit else NEW
        if not hit and dup_new:
            d["since"] = NEW
        counts[d["since"]] += 1
    res["findings"] = {"new_in_pr": counts[NEW], "already_on_base": counts[OLD],
                       "merge_base": (pb.mb or "")[:8] or None, "base_moved": bool(pb.ok and pb.drift)}
    if new_only:
        for k in ("changed", "siblings", "duplicates"):
            if k in res:
                res[k] = [r for r in res[k] if r.get("since") != OLD]
        res["new_only"] = True
    return res


def header(res: dict) -> str | None:
    f = res.get("findings")
    if not f:
        return None
    s = f"findings: {f['new_in_pr']} {NEW}, {f['already_on_base']} {OLD}"
    if f.get("merge_base"):
        s += f" (merge-base {f['merge_base']}{', base moved on since' if f.get('base_moved') else ''})"
    if res.get("new_only"):
        s += "; showing only new"
    return s


def since_tail(r: dict) -> str:
    return f"  [{r['since']}]" if r.get("since") else ""


def mark_verify(res: dict, st, root, base: str, head: str | None, prefix: str = "", member: str | None = None,
                new_only: bool = False) -> dict:
    """Mark verify warnings: items that are not done, unplanned changes outside the plan, siblings and duplicates."""
    from . import query as Q
    pb = PrBase(st, root, base, head, prefix)
    counts = {NEW: 0, OLD: 0}

    def rel(p: str | None) -> str | None:
        if p and member and p.startswith(member + "/"):
            return p[len(member) + 1:]
        return p

    def at_file(at: str | None) -> str | None:
        if not at:
            return None
        f = at.rsplit(":", 1)[0] if at.rsplit(":", 1)[-1].isdigit() else at
        return rel(f)

    def by_file(f: str | None) -> str:
        if not pb.ok or not pb.drift or not f:
            return NEW
        full = (prefix + f) if prefix and not f.startswith(prefix) else f
        if f in pb.pr_files or full in pb.pr_files:
            return NEW
        return OLD if (f in pb.base_files or full in pb.base_files) else NEW

    for it in res.get("items") or []:
        if it.get("status") == "done":
            continue
        it["since"] = by_file(at_file(it.get("at")))
        counts[it["since"]] += 1
    for u in res.get("unplanned") or []:
        u["since"] = pb.since_changed(u.get("id"), None)
        if u["since"] == NEW:
            u["since"] = by_file(at_file(u.get("at")))
        counts[u["since"]] += 1
    short_changed = {}
    for i in pb.pr_ids | pb.base_ids:
        short_changed[i] = Q.short_id(i)
    for s in res.get("siblings") or []:
        ofs = [x.strip() for x in (s.get("of") or "").split(",") if x.strip()]
        s["since"] = pb.since_sibling(ofs, short_changed)
        counts[s["since"]] += 1
    for d in res.get("duplicates") or []:
        d["since"] = pb.since_changed(d.get("new"), rel(d.get("file")))
        counts[d["since"]] += 1
    res["findings"] = {"new_in_pr": counts[NEW], "already_on_base": counts[OLD],
                       "merge_base": (pb.mb or "")[:8] or None, "base_moved": bool(pb.ok and pb.drift)}
    if new_only:
        res["items"] = [i for i in res["items"] if i.get("since") != OLD]
        res["unplanned"] = [u for u in res["unplanned"] if u.get("since") != OLD]
        res["siblings"] = [s for s in res["siblings"] if s.get("since") != OLD]
        res["duplicates"] = [d for d in res.get("duplicates") or [] if d.get("since") != OLD]
        res["new_only"] = True
    return res
