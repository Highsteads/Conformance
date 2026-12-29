#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_recorder_core.py
# Description: Tests for the Conformance plugin's Indigo-free core.
# Author:      CliveS & Claude Opus 5.5
# Date:        05-10-2026; 07-10-2026 18:40 BST trigger_info, read_day_records,
#              write_private_json
# Version:     1.1

import datetime
import gzip
import json
import os
import stat
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "Conformance.indigoPlugin", "Contents",
                                "Server Plugin"))

import recorder_core as rc  # noqa: E402


class FakeIndigoDict:
    """Shaped like indigo.Dict: keys() and __getitem__, not a dict subclass."""

    def __init__(self, d):
        self._d = d

    def keys(self):
        return sorted(self._d)

    def __getitem__(self, k):
        return self._d[k]


class kStateImageSel:  # noqa: N801 - mirrors Indigo's enum naming
    def __init__(self, v, name):
        self.v, self.n = v, name

    def __int__(self):
        return self.v

    def __str__(self):
        return f"kStateImageSel.{self.n}"


def test_to_plain_handles_indigo_shapes():
    d = FakeIndigoDict({"a": 1, "nested": FakeIndigoDict({"b": [1, 2]}),
                        "when": datetime.datetime(2026, 10, 5, 12, 0),
                        "img": kStateImageSel(3, "SensorOn"), "nan": float("nan")})
    out = rc.to_plain(d)
    assert out == {"a": 1, "nested": {"b": [1, 2]}, "when": "2026-10-05T12:00:00",
                   "img": {"enum": "kStateImageSel", "name": "SensorOn", "value": 3},
                   "nan": "NaN"}
    json.dumps(out)


def test_diff_reports_nested_changes_adds_and_removes():
    old = {"states": {"onOffState": True, "x": 1}, "name": "a", "gone": 1}
    new = {"states": {"onOffState": False, "x": 1, "y": 2}, "name": "a"}
    assert rc.diff(old, new) == [["remove", "gone", 1, None],
                                 ["change", "states.onOffState", True, False],
                                 ["add", "states.y", None, 2]]


def test_diff_treats_type_change_as_change():
    assert rc.diff({"v": 1}, {"v": True}) == [["change", "v", 1, True]]
    assert rc.diff({"v": 1}, {"v": 1}) == []


def test_day_writer_is_private_and_rolls(tmp_path):
    day = {"v": "2026-10-04"}
    w = rc.DayWriter(str(tmp_path / "rec"), today=lambda: day["v"])
    w.write({"a": 1})
    day["v"] = "2026-10-05"
    w.write({"b": 2})
    w.compress_finished()
    w.close()
    folder = tmp_path / "rec"
    assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
    assert sorted(os.listdir(folder)) == ["2026-10-04.jsonl.gz", "2026-10-05.jsonl"]
    for name in os.listdir(folder):
        assert stat.S_IMODE(os.stat(folder / name).st_mode) == 0o600, name
    with gzip.open(folder / "2026-10-04.jsonl.gz", "rt") as fh:
        assert json.loads(fh.read()) == {"a": 1}
    assert json.loads((folder / "2026-10-05.jsonl").read_text()) == {"b": 2}


def test_trigger_info_reads_what_an_owner_decides_on():
    class PluginTrigger:
        name, enabled, configured, folderId = "zz", True, True, 7
        pluginId, pluginTypeId = "com.x", "probeEvent"
        pluginProps = FakeIndigoDict({"note": "a"})

    class VariableTrigger:
        name, enabled, folderId = "v", False, 0

        @property
        def pluginProps(self):
            raise RuntimeError("no props")

    info = rc.trigger_info(PluginTrigger())
    assert info == {"class": "PluginTrigger", "name": "zz", "enabled": True, "configured": True,
                    "folderId": 7, "pluginId": "com.x", "pluginTypeId": "probeEvent",
                    "pluginProps": {"note": "a"}}
    info = rc.trigger_info(VariableTrigger())
    assert "pluginTypeId" not in info and info["pluginProps"] == "raises RuntimeError"


def test_read_day_records_takes_a_time_range_across_plain_and_gzipped_days(tmp_path):
    day1 = datetime.datetime(2026, 10, 6, 23, 59, 50).timestamp()
    day2 = datetime.datetime(2026, 10, 7, 0, 0, 10).timestamp()
    folder = tmp_path / "rec"
    folder.mkdir()
    with gzip.open(folder / "2026-10-06.jsonl.gz", "wt") as fh:
        fh.write(json.dumps({"t": day1 - 100, "n": 0}, separators=(",", ":")) + "\n")
        fh.write(json.dumps({"t": day1, "n": 1}, separators=(",", ":")) + "\n")
    with open(folder / "2026-10-07.jsonl", "w") as fh:
        fh.write(json.dumps({"t": day2, "n": 2}, separators=(",", ":")) + "\n")
        fh.write(json.dumps({"n": 3, "t": day2 + 1}) + "\n")       # "t" not first: still read
        fh.write('{"t":' + str(day2 + 2) + ',"n":4,"cut sho')           # a line still being written
    got = rc.read_day_records(str(folder), day1 - 1, day2 + 5)
    assert [r["n"] for r in got] == [1, 2, 3]
    assert rc.read_day_records(str(folder), day2 + 10, day2 + 20) == []


def test_write_private_json_is_0600_and_stays_so_when_rewritten(tmp_path):
    path = tmp_path / "out" / "results.json"
    rc.write_private_json(str(path), {"a": 1})
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    rc.write_private_json(str(path), {"a": 2, "odd": object()})
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert json.loads(path.read_text())["a"] == 2
    assert sorted(os.listdir(path.parent)) == ["results.json"]       # no temporary file left
