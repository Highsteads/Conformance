#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_zwave_stick_marker.py
# Description: The menu item Mark Z-Wave Stick Session (0.1.8): it exists, names its callback,
#              and writes exactly one line, "zwave stick session started", at INFO and does
#              nothing else. A log watcher matches those words, so they must not change.
# Author:      CliveS & Claude Opus 5.5
# Date:        31-10-2026 12:05 GMT; 20-11-2026 public copy: the checks against the author's
#              own log watcher are kept with it, not here
# Version:     1.2

import ast
import importlib.util
import os
import re
import sys
import xml.etree.ElementTree as ET

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SP = os.path.join(os.path.dirname(HERE), "Conformance.indigoPlugin", "Contents", "Server Plugin")
if SP not in sys.path:
    sys.path.insert(0, SP)                 # plugin.py imports its neighbours by name
sys.path.insert(0, HERE)
import fake_indigo  # noqa: E402

PLUGIN_ID = "com.clives.indigoplugin.conformance"
WORDS = "zwave stick session started"


class Logger:
    def __init__(self):
        self.lines = []

    def info(self, message):
        self.lines.append(("INFO", message))

    def warning(self, message):
        self.lines.append(("WARNING", message))

    def error(self, message):
        self.lines.append(("ERROR", message))

    def debug(self, message):
        pass


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    mod, _store = fake_indigo.make_module()
    monkeypatch.setitem(sys.modules, "indigo", mod)
    spec = importlib.util.spec_from_file_location("conformance_plugin_marker_under_test",
                                                  os.path.join(SP, "plugin.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "REC_DIR", str(tmp_path / "plugin-recordings"))
    p = module.Plugin(PLUGIN_ID, "Conformance", "0.1.8", {"note": ""})
    p.logger = Logger()
    return p


def test_the_menu_item_exists_and_names_its_callback():
    items = {i.get("id"): i for i in ET.parse(os.path.join(SP, "MenuItems.xml")).getroot()}
    item = items["markZWaveStickSession"]
    assert item.findtext("Name") == "Mark Z-Wave Stick Session"
    assert item.findtext("CallbackMethod") == "markZWaveStickSessionMenu"


def test_it_logs_one_line_at_info_and_nothing_else(plugin):
    plugin.markZWaveStickSessionMenu()
    assert plugin.logger.lines == [("INFO", WORDS)]


def test_the_callback_does_nothing_but_log_that_line():
    with open(os.path.join(SP, "plugin.py"), encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and
                  n.name == "markZWaveStickSessionMenu")
    calls = [n for n in ast.walk(method) if isinstance(n, ast.Call)]
    assert len(calls) == 1


def test_plugin_py_makes_no_claim_about_how_far_a_watchers_rule_reaches():
    """How long the marker explains Z-Wave's complaints for is up to whatever log watcher reads
    it, so plugin.py must not state a figure for it (0.1.8 said about 30 minutes, which went
    stale; 0.2.0 removed it)."""
    with open(os.path.join(SP, "plugin.py"), encoding="utf-8") as fh:
        text = " ".join(fh.read().replace("#", " ").split())
    assert not re.findall(r"30 minutes at every phase", text)
