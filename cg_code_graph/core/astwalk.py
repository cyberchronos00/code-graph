"""Faster ``ast.walk`` with the same BFS order.

Indexing walks every Python tree many times. The stdlib walker goes through
``iter_child_nodes`` / ``iter_fields``; this one reads ``_fields`` directly.
"""
from __future__ import annotations

import ast
from collections import deque
from contextlib import contextmanager

_ORIG_WALK = ast.walk
_DEPTH = 0


def child_nodes(node):
    """Same children and order as ``ast.iter_child_nodes``."""
    for name in node._fields:
        v = getattr(node, name, None)
        if isinstance(v, ast.AST):
            yield v
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, ast.AST):
                    yield item


def walk(node):
    """BFS over ``node``, matching ``ast.walk``."""
    todo = deque([node])
    while todo:
        node = todo.popleft()
        todo.extend(child_nodes(node))
        yield node


def install() -> None:
    """Point ``ast.walk`` at :func:`walk`. Nested installs share one patch."""
    global _DEPTH
    if _DEPTH == 0:
        ast.walk = walk
    _DEPTH += 1


def uninstall() -> None:
    """Restore stdlib ``ast.walk`` when the outermost install ends."""
    global _DEPTH
    if _DEPTH == 0:
        return
    _DEPTH -= 1
    if _DEPTH == 0:
        ast.walk = _ORIG_WALK


@contextmanager
def patched():
    install()
    try:
        yield
    finally:
        uninstall()
