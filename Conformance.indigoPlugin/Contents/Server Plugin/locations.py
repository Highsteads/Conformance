#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    locations.py
# Description: Where the Conformance plugin keeps things, worked out on the Mac it runs on:
#              its data folder (recordings, probe results, the C21 reports), the optional
#              capture tools that some probes run as separate processes, and the Python that
#              runs them. Nothing here is fixed to one Mac or one person: the data folder is
#              under the user's own home, the capture tools are wherever Configure (or the
#              CONFORMANCE_CAPTURE_DIR variable, for test harnesses) says, and the interpreter
#              is the one the plugin itself runs on.
# Author:      CliveS & Claude Opus 5.5
# Date:        20-11-2026 15:10 GMT; 20-11-2026 17:00 GMT a blank or bad retention value
#              deletes nothing
# Version:     1.0

import os
import sys

# The data folder, under the user's home. Versions before 0.2.0 always used the first; an
# install that already has recordings there keeps it, so nothing it holds has to move.
OLD_BASE    = os.path.join("Library", "Application Support", "IndigoConformance")
BASE        = os.path.join("Library", "Application Support", "Conformance")
RECORDINGS  = "plugin-recordings"     # the day journals, probe results and C21 reports
RECORDER    = "recordings"            # where a WebSocket feed recorder, if any, writes

CAPTURE_PREF = "captureDir"
CAPTURE_ENV  = "CONFORMANCE_CAPTURE_DIR"
CAPTURE_HELP = ("set Capture tools folder in Plugins > Conformance > Configure to a folder "
                "holding capture/{name}")


def home():
    return os.path.expanduser("~")


def data_base(home_dir=None):
    """(the data folder's base, True when it is the one versions before 0.2.0 used). The old
    one is kept only where its recordings folder already exists."""
    h = home_dir or home()
    old = os.path.join(h, OLD_BASE)
    if os.path.isdir(os.path.join(old, RECORDINGS)):
        return old, True
    return os.path.join(h, BASE), False


def rec_dir(base):
    return os.path.join(base, RECORDINGS)


def recorder_dir(base):
    return os.path.join(base, RECORDER)


def capture_dir(prefs, environ=None):
    """The capture tools folder: CONFORMANCE_CAPTURE_DIR when set, else Configure's Capture
    tools folder, else "" (none). A leading ~ is the user's home."""
    environ = os.environ if environ is None else environ
    value = str(environ.get(CAPTURE_ENV) or "").strip()
    if not value:
        try:
            value = str(prefs.get(CAPTURE_PREF, "") or "").strip()
        except Exception:
            value = ""
    return os.path.expanduser(value) if value else ""


def capture_file(cap, name):
    """<capture tools>/capture/<name>, or "" when no capture tools folder is set."""
    return os.path.join(cap, "capture", name) if cap else ""


def capture_missing(cap, name):
    """None when <cap>/capture/<name> is there; else a plain sentence saying what is needed."""
    if not cap:
        return f"no capture tools folder is set: {CAPTURE_HELP.format(name=name)}"
    path = capture_file(cap, name)
    if not os.path.isfile(path):
        return f"{path} is not there: {CAPTURE_HELP.format(name=name)}"
    return None


def results_dir(cap, recordings):
    """Where a probe's results file goes: <capture tools>/data/golden when the capture tools
    are set (beside the files they are compared with), else the data folder."""
    return os.path.join(cap, "data", "golden") if cap else recordings


def _runnable(path):
    return bool(path) and os.path.isfile(path) and os.access(path, os.X_OK)


def python_path(executable=None, base_prefix=None, stdlib=None, version=None):
    """The Python to run a capture script with: the interpreter this plugin runs on when that
    is a python, else the python of the same version beside the standard library it uses
    (a plugin host is not itself a python, but its library is). None when there is none."""
    executable = sys.executable if executable is None else executable
    base_prefix = sys.base_prefix if base_prefix is None else base_prefix
    stdlib = os.path.dirname(os.__file__) if stdlib is None else stdlib
    major, minor = (version or sys.version_info)[:2]
    candidates = []
    if os.path.basename(str(executable or "")).startswith("python"):
        candidates.append(executable)
    for prefix in (base_prefix, os.path.dirname(os.path.dirname(stdlib))):
        if prefix:
            candidates += [os.path.join(prefix, "bin", f"python{major}.{minor}"),
                           os.path.join(prefix, "bin", f"python{major}")]
    return next((c for c in candidates if _runnable(c)), None)


def retention_days(value, default=30):
    """(days, None) for a whole number of days 0 or more (0 keeps every day), and (default,
    None) for a setting never made (None). Anything else, a blank included, is (0, why): a bad
    value never stops the plugin, and it deletes nothing, since a deleted day cannot come
    back."""
    if value is None:
        return default, None
    text = str(value).strip()
    if text == "":
        return 0, "no number of days was given"
    try:
        days = int(text)
    except ValueError:
        return 0, f'"{text}" is not a whole number of days'
    if days < 0:
        return 0, f"{days} is less than 0"
    return days, None
