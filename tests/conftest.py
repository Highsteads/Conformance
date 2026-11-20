#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    conftest.py
# Description: Every test runs with HOME pointed at a temporary folder of its own and with no
#              CONFORMANCE_CAPTURE_DIR, so a test that builds the plugin without the home
#              fixture works out its data folder under that folder and cannot write to, or
#              prune, the recordings in the real home. A test that wants another HOME still
#              sets it (monkeypatch); paths a test module works out when it is imported are
#              not affected.
# Author:      CliveS & Claude Opus 5.5
# Date:        20-11-2026 16:20 GMT
# Version:     1.0

import pytest


@pytest.fixture(autouse=True)
def _private_home(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONFORMANCE_CAPTURE_DIR", raising=False)
    return home
