"""`cg verify --pr N` on the PR's own code: fetch the PR head into a temporary git worktree (read-only on the remote,
never pushes), and let the overlay and the diff read that worktree. The worktree is removed afterwards."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path


class PrHeadError(RuntimeError):
    pass


def pr_number(pr: str | None) -> str | None:
    if not pr:
        return None
    s = pr.strip()
    m = re.fullmatch(r"#?(\d+)", s) or re.search(r"/pull/(\d+)", s)
    return m.group(1) if m else None


def _git(root, *args, check=True):
    p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise PrHeadError((p.stderr or "git failed").strip().splitlines()[-1] if p.stderr else "git failed")
    return p.stdout.strip()


class PrWorktree:
    def __init__(self, root, pr: str):
        self.root = Path(root).resolve()
        self.num = pr_number(pr)
        self.dir: Path | None = None
        self.path: Path | None = None
        self.sha = ""

    def __enter__(self) -> "PrWorktree":
        if not self.num:
            raise PrHeadError("--pr-head needs a PR number or URL")
        top = Path(_git(self.root, "rev-parse", "--show-toplevel"))
        self.top = top
        ref = f"refs/cg/pr-{self.num}"
        remotes = _git(top, "remote").split()
        errs = []
        for remote in (["origin"] if "origin" in remotes else []) + [r for r in remotes if r != "origin"]:
            try:
                _git(top, "fetch", "--quiet", "--no-tags", remote, f"+refs/pull/{self.num}/head:{ref}")
                break
            except PrHeadError as ex:
                errs.append(str(ex))
        else:
            raise PrHeadError(f"could not fetch the head of PR {self.num}" + (f": {errs[-1]}" if errs else " (no remote)"))
        self.sha = _git(top, "rev-parse", ref)
        self.dir = Path(tempfile.mkdtemp(prefix="cg-pr-"))
        # named like the checkout, so a linked graph finds the same member
        self.path = self.dir / top.name
        try:
            _git(top, "worktree", "add", "--quiet", "--detach", str(self.path), self.sha)
        except PrHeadError:
            shutil.rmtree(self.dir, ignore_errors=True)
            raise
        sub = self.root.relative_to(top)
        self.member_root = self.path / sub
        return self

    def __exit__(self, *exc):
        if self.path is not None:
            subprocess.run(["git", "-C", str(self.top), "worktree", "remove", "--force", str(self.path)],
                           capture_output=True)
            subprocess.run(["git", "-C", str(self.top), "worktree", "prune"], capture_output=True)
        if self.dir is not None:
            shutil.rmtree(self.dir, ignore_errors=True)
        return False
