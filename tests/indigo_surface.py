#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    indigo_surface.py
# Description: Test helper (not a test): answers "does Indigo 2025.2 have indigo.a.b.c?" from
#              tests/data/indigo-names-2025.2.json, and lists the indigo.* chains a source file
#              uses. The stand-ins in fake_indigo.py are checked against it, so a stub can
#              never invent a name the real module lacks (the fault that hid three bugs in
#              three plugins).
#              Public copy: the names file holds only the part of the module this plugin and
#              its tests use, names and kinds only. The author's private copy reads the full
#              fingerprint taken from the live module.
# Author:      CliveS & Claude Opus 5.5
# Date:        07-10-2026 17:40 BST; 20-11-2026 public copy, the names file
# Version:     1.1

import ast
import json
import os

HERE    = os.path.dirname(os.path.abspath(__file__))
SURFACE = os.path.join(HERE, "data", "indigo-names-2025.2.json")

_MEMBERS = None


def _top():
    global _MEMBERS
    if _MEMBERS is None:
        with open(SURFACE, encoding="utf-8") as fh:
            _MEMBERS = json.load(fh)["module"]["members"]
    return _MEMBERS


def _child(node, name):
    """The member `name` of a surface node, following a reference to its class."""
    if not isinstance(node, dict):
        return None
    members = node.get("members")
    if isinstance(members, dict) and name in members:
        return members[name]
    enum = node.get("enum")
    if isinstance(enum, dict) and name in enum:
        return {"kind": "enum value", "value": enum[name]}
    cls = _top().get(node.get("type") or "")
    if cls is not None and cls is not node:
        return _child(cls, name)
    return None


_BUILTINS = {"str": str, "int": int, "float": float, "bool": bool}


def has(chain):
    """True when indigo.<chain> exists: has("variables.folder.delete"). Past a plain value
    (server.version is a str) the rest must be an attribute of that Python type."""
    parts = chain.split(".")
    node = _top().get(parts[0])
    for i, part in enumerate(parts[1:], start=1):
        if node is None:
            return False
        builtin = _BUILTINS.get(node.get("type")) if node.get("kind") in ("value", "constant") else None
        if builtin is not None:
            obj = builtin()
            for rest in parts[i:]:
                if not hasattr(obj, rest):
                    return False
                obj = getattr(obj, rest)
            return True
        node = _child(node, part)
    return node is not None


def class_members(class_name):
    node = _top().get(class_name) or {}
    return set((node.get("members") or {}).keys())


def chains_in_source(path):
    """Every indigo.<a>.<b>... attribute chain in a Python file (the longest form of each)."""
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        parts, cur = [], node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name) and cur.id == "indigo":
            found.add(".".join(reversed(parts)))
    longest = {c for c in found if not any(o != c and o.startswith(c + ".") for o in found)}
    return longest
