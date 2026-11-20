#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_bundle_publishable.py
# Description: Nothing in the plugin bundle is tied to one Mac or one person: no home-folder
#              path, no fixed interpreter path, no network address, hardware address or
#              e-mail address. The data folder versions before 0.2.0 wrote to is named once,
#              in locations.py, where the plugin looks for it. The version is 0.2.0 in
#              Info.plist (PluginVersion only; CFBundleVersion is the bundle layout and stays
#              1.0.0) and in plugin.py's header and constant, and Info.plist points at this
#              repo.
#              Public copy: the author's private copy of this test also checks the bundle
#              against the names of his own house and projects.
# Author:      CliveS & Claude Opus 5.5
# Date:        20-11-2026 15:10 GMT; 20-11-2026 public copy
# Version:     1.1

import ast
import os
import plistlib
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
BUNDLE = os.path.join(REPO, "Conformance.indigoPlugin")
SP = os.path.join(BUNDLE, "Contents", "Server Plugin")
if SP not in sys.path:
    sys.path.insert(0, SP)

import locations  # noqa: E402

VERSION = "0.2.0"

# (pattern, why). Matched against every file of the bundle, case as written unless (?i).
FORBIDDEN = [
    (r"/Users/|/home/\w", "a home-folder path"),
    (r"Frameworks/Python\.framework|/usr/local/bin/python|/opt/homebrew", "a fixed install path"),
    (r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "a network address"),
    (r"(?i)\b[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}\b", "a hardware (MAC) address"),
    (r"[\w.+-]+@[\w-]+\.[\w.-]+", "an e-mail address"),
]
# The shared helper is the same in every one of the author's plugins.
SHARED = {"plugin_utils.py"}
# The data folder 0.1.x wrote to, by the name locations.py gives it.
LEGACY = os.path.basename(locations.OLD_BASE)


def bundle_files():
    for folder, _dirs, files in os.walk(BUNDLE):
        for name in files:
            if name.endswith((".pyc", ".DS_Store")):
                continue
            yield os.path.join(folder, name)


def test_nothing_in_the_bundle_is_tied_to_one_mac_or_one_person():
    found = []
    for path in bundle_files():
        rel = os.path.relpath(path, BUNDLE)
        if os.path.basename(path) in SHARED:
            continue
        with open(path, encoding="utf-8", errors="replace") as fh:
            for number, line in enumerate(fh, 1):
                for pattern, why in FORBIDDEN:
                    if re.search(pattern, line):
                        found.append(f"{rel}:{number}: {why}: {line.strip()[:90]}")
                if LEGACY in line and os.path.basename(path) != "locations.py":
                    found.append(f"{rel}:{number}: the old data folder named outside "
                                 f"locations.py: {line.strip()[:90]}")
    assert found == [], "\n".join(found)


def test_the_patterns_can_fail():
    """A guard is only a guard once it has been seen to fail."""
    samples = {
        "a home-folder path": "/Users/someone/Library",
        "a fixed install path": "/Library/Frameworks/Python.framework/Versions/3.13",
        "a network address": "192.0.2.10",
        "a hardware (MAC) address": "00:00:5e:00:53:01",
        "an e-mail address": "someone@example.com",
    }
    for pattern, why in FORBIDDEN:
        assert re.search(pattern, samples[why]), why


def test_the_old_data_folder_is_named_once():
    with open(os.path.join(SP, "locations.py"), encoding="utf-8") as fh:
        text = fh.read()
    assert LEGACY and LEGACY != "Conformance"
    assert text.count(LEGACY) == 1


def test_the_version_is_0_2_0_and_the_bundle_points_at_this_repo():
    with open(os.path.join(BUNDLE, "Contents", "Info.plist"), "rb") as fh:
        info = plistlib.load(fh)
    assert info["PluginVersion"] == VERSION
    assert info["CFBundleVersion"] == "1.0.0"
    assert info["CFBundleIdentifier"] == "com.clives.indigoplugin.conformance"
    assert info["GithubInfo"] == {"GithubRepo": "Conformance", "GithubUser": "Highsteads"}
    assert [u["CFBundleURLName"] for u in info["CFBundleURLTypes"]] == \
        ["https://github.com/Highsteads/Conformance"]
    with open(os.path.join(SP, "plugin.py"), encoding="utf-8") as fh:
        text = fh.read()
    header = re.search(r"^# Version:\s+(\S+)", text, re.M)
    assert header and header.group(1) == VERSION
    consts = {t.id: n.value.value for n in ast.parse(text).body if isinstance(n, ast.Assign)
              for t in n.targets if isinstance(t, ast.Name) and isinstance(n.value, ast.Constant)}
    assert consts.get("PLUGIN_VERSION") == VERSION
