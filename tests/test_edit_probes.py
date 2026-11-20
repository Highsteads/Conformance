#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_edit_probes.py
# Description: Tests for the Conformance plugin's edit probes (edit_probes.py) with no Indigo:
#              every probe has a function and a mode and says what it settles, the fixture
#              table is consistent, cleanup deletes every kind the probes make, every name a
#              probe makes is a probe name, every indigo name the probes use exists, P-S2's
#              times are always a minute or more ahead, a folder list that arrived late is
#              flagged, and the pure helpers pick a run's own records out of the journal and
#              the feed. Runs against tests/fake_indigo.py, which only carries names Indigo has.
#              Public copy: the tests that need the capture tools (the saved-database reader
#              and the feed recorder) are kept with them, not here. A run given no feed
#              recorder folder says so and reads nothing, and a lock plugin's log line is
#              masked in the results. P-T9's restart with Record off (a new install's
#              default) runs against the stand-in, a stand-in feed recorder and no saved
#              database, and says what it could not keep.
# Author:      CliveS & Claude Opus 5.5
# Date:        07-10-2026 17:09 BST; 07-10-2026 18:15 BST; 20-11-2026 17:00 GMT;
#              20-11-2026 17:30 GMT a probe that ran only in part is a problem;
#              20-11-2026 17:50 GMT P-T9 with Record off
# Version:     1.2

import ast
import datetime
import json
import os
import re
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SERVER_PLUGIN = os.path.join(REPO, "Conformance.indigoPlugin", "Contents", "Server Plugin")
sys.path.insert(0, SERVER_PLUGIN)
sys.path.insert(0, HERE)

import edit_probes as ep        # noqa: E402
import fake_indigo              # noqa: E402
import indigo_surface           # noqa: E402
import recorder_core as rc      # noqa: E402

PLUGIN_ID = "com.clives.indigoplugin.conformance"
EXPECTED_IDS = ["P-T1", "P-T2", "P-T3", "P-T4", "P-T5", "P-T6", "P-T7", "P-T8", "P-T9", "P-T10",
                "P-S1", "P-S2", "P-S3", "P-S4", "P-S5", "P-S6", "P-V1", "P-V2", "P-V3",
                "P-D1", "P-D2", "P-D3", "P-AG1", "P-AG2", "P-F1"]


# ------------------------------------------------------------------------------------------
# The table
# ------------------------------------------------------------------------------------------


def test_every_probe_has_a_function_a_mode_and_says_what_it_settles():
    assert len({e.pid for e in ep.PROBE_TABLE}) == len(ep.PROBE_TABLE)
    for entry in ep.PROBE_TABLE:
        assert callable(entry.func), entry.pid
        assert entry.mode in ("auto", "auto+fixture", "fixture", "restart"), entry.pid
        assert entry.settles.strip(), entry.pid
    assert [e.pid for e in ep.PROBE_TABLE if e.mode == "restart"] == ["P-T9"]
    fixture_probes = {e.pid for e in ep.PROBE_TABLE if "fixture" in e.mode}
    assert fixture_probes == set(ep.FIXTURE_SETS)


def test_fixture_table_is_consistent():
    keys = [k for k, _kind, _via, _text in ep.FIXTURES]
    assert len(keys) == len(set(keys))
    for key, kind, via, text in ep.FIXTURES:
        assert kind in ep.KINDS, key
        assert via in (None, "step", "condition", "timing"), key
        assert (via is None) == (text is None), key
        assert ep.fixture_name(key).startswith("zzConformanceProbe_fixture_")
    for pid, (ref, holders) in ep.FIXTURE_SETS.items():
        assert ref in ep.FIXTURE_KIND and all(h in ep.FIXTURE_KIND for h in holders), pid
    # every hand-built instruction names only real fixtures
    for line in ep.fixture_instructions():
        assert "{" not in line and "}" not in line, line


# ------------------------------------------------------------------------------------------
# Names and cleanup, read from the source
# ------------------------------------------------------------------------------------------

def _source_tree():
    with open(os.path.join(SERVER_PLUGIN, "edit_probes.py"), encoding="utf-8") as fh:
        return ast.parse(fh.read())


def test_every_kind_the_source_registers_is_one_cleanup_deletes():
    kinds = set()
    for node in ast.walk(_source_tree()):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                node.func.attr in ("create", "register", "new_folder", "make_folder") and \
                node.args and isinstance(node.args[0], ast.Constant) and \
                isinstance(node.args[0].value, str):
            kinds.add(node.args[0].value)
    assert kinds, "the scan found nothing - it is no longer looking at the right calls"
    assert kinds <= set(ep.CLEANUP_ORDER) | set(ep.FOLDER_KINDS)
    assert set(ep.CLEANUP_ORDER) == set(ep.KINDS) == set(ep.FOLDER_KINDS)
    # holders (triggers, schedules, action groups) go before what they point at
    order = list(ep.CLEANUP_ORDER)
    assert order.index("triggers") < order.index("devices")
    assert order.index("actionGroups") < order.index("variables")


def test_every_string_literal_used_as_a_name_is_a_probe_name():
    for node in ast.walk(_source_tree()):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "name" and isinstance(kw.value, ast.Constant):
                    assert str(kw.value.value).startswith("zzConformanceProbe"), kw.value.value
    for pid in EXPECTED_IDS:
        assert ep.obj_name(pid, "x").startswith("zzConformanceProbe_edit_")
    assert ep.EDIT_PREFIX.startswith(ep.PREFIX) and ep.FIXTURE_PREFIX.startswith(ep.PREFIX)
    assert not ep.FIXTURE_FOLDER.startswith(ep.EDIT_PREFIX)   # a run's sweep leaves fixtures


def test_every_indigo_name_the_probes_use_exists():
    path = os.path.join(SERVER_PLUGIN, "edit_probes.py")
    missing = sorted(c for c in indigo_surface.chains_in_source(path) if not indigo_surface.has(c))
    assert missing == []


def test_fields_the_probes_write_exist_on_the_classes():
    assert {"variableId", "variableChangeType"} <= indigo_surface.class_members("VariableValueChangeTrigger")
    assert {"deviceId", "stateSelector", "stateChangeType"} <= indigo_surface.class_members("DeviceStateChangeTrigger")
    assert {"timeType", "dateType", "absoluteTime", "randomizeBy", "suppressLogging",
            "nextExecution", "enabled", "name"} <= indigo_surface.class_members("Schedule")
    assert {"pluginTypeId", "pluginId", "enabled", "replacePluginPropsOnServer"} <= \
        indigo_surface.class_members("PluginEventTrigger")
    assert {"name", "replaceOnServer", "remoteDisplay"} <= indigo_surface.class_members("Folder")
    assert indigo_surface.has("PluginInfo.restart")


# ------------------------------------------------------------------------------------------
# Review fixes, 07-10-2026
# ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("second", [0, 29, 30, 58, 59])
def test_s2_times_are_always_a_minute_or_more_ahead(second):
    now = datetime.datetime(2026, 10, 7, 23, 58, second, 999000)
    first, sooner = ep.s2_targets(now)
    assert (sooner - now).total_seconds() >= 60
    assert (first - sooner).total_seconds() == 60
    assert first.second == sooner.second == 0


def test_a_begin_folder_list_that_arrived_after_the_first_edit_is_flagged():
    rec = {"t_begin": 100.0, "t_end": 110.0,
           "steps": [{"step": "a read", "ms": 0, "read": True}, {"step": "create", "ms": 500}]}
    feed = {"folders": {"begin": {"variable": {"t": 100.2, "list": []},
                                  "trigger": {"t": 100.7, "list": []},
                                  "device": {"list": []}}}}
    assert ep.first_edit_time(rec) == 100.5
    assert ep.late_begin_feeds(rec, feed) == ["device", "trigger"]


# ------------------------------------------------------------------------------------------
# Pure helpers
# ------------------------------------------------------------------------------------------


def test_with_no_feed_recorder_folder_the_run_says_so_and_reads_nothing(monkeypatch, tmp_path):
    """A run given no feed recorder folder (none is set up) reads nothing and says why, which
    problems() turns into a warning; it never falls back to a folder of its own choosing."""
    mod, _store = fake_indigo.make_module()
    monkeypatch.setattr(ep, "indigo", mod)
    monkeypatch.setattr(ep, "_sleep", lambda secs: None)
    plugin = type("P", (), {"pluginVersion": "0.2.0"})()
    r = ep.EditRunner(plugin, str(tmp_path / "plugin-recordings"), "")
    r.attach_feed()
    assert r.results["feed_records_read"] == 0
    assert r.results["feed_note"] == "no feed recorder folder was given, so no feed was read"
    assert any("no feed recorder folder" in p for p in ep.problems(r.results))


def test_a_lock_plugins_line_is_masked_in_the_results():
    """The results keep every log line logged during a run, Record ticked or not, so a line
    from a lock plugin has its words masked, as a recording does."""
    made_up = "zz-made-up-code-4821"
    lock = {"t": 1.0, "cb": "eventLogLineReceived",
            "args": [{"TypeStr": "Z-Wave Lock Manager", "TypeVal": 0,
                      "Message": f"user 2 unlocked with {made_up}"}]}
    plain = {"t": 2.0, "cb": "eventLogLineReceived",
             "args": [{"TypeStr": "Z-Wave", "TypeVal": 0, "Message": "sent on"}]}
    _journal, log = ep.keep_journal([lock, plain], set())
    assert made_up not in json.dumps(log)
    assert log[0]["type"] == "Z-Wave Lock Manager" and log[0]["message"]
    assert log[1] == {"t": 2.0, "type": "Z-Wave", "typeVal": 0, "message": "sent on"}
    assert made_up not in json.dumps(ep.log_line(lock))


def test_a_probe_that_ran_only_in_part_is_a_problem():
    note = "Record is off: the old process's callbacks after the restart were not kept"
    assert ep.problems({"incomplete": {"P-T9": note}}) == [f"incomplete: P-T9 ({note})"]
    assert ep.problems({"incomplete": {}}) == []


def test_keep_journal_keeps_the_runs_records_and_log_lines_only():
    records = [
        {"cb": "triggerCreated", "id": 1, "obj": {"name": "zzConformanceProbe_edit_PT1_pe"}},
        {"cb": "deviceUpdated", "id": 77, "diff": []},                       # house
        {"cb": "variableUpdated", "id": 78, "obj": {"name": "Lux"}},         # house
        {"cb": "scheduleCreated", "id": 5, "obj": {"name": "_delayed_action_3"}},
        {"cb": "scheduleDeleted", "id": 5},
        {"cb": "attr_miss", "name": "folderCreated"},
        {"cb": "snapshot", "id": 1},
        {"cb": "eventLogLineReceived", "t": 1.0,
         "args": [{"Message": "x", "TypeStr": "Trigger", "TypeVal": 20}]},
        {"cb": "triggerStartProcessing", "id": 1, "enabled": True},
    ]
    journal, log = ep.keep_journal(records, {1})
    assert [r["cb"] for r in journal] == ["triggerCreated", "scheduleCreated", "scheduleDeleted",
                                          "attr_miss", "triggerStartProcessing"]
    assert log == [{"t": 1.0, "type": "Trigger", "typeVal": 20, "message": "x"}]


def test_assign_feed_by_window_and_by_reply_id():
    windows = {"P-T1": (100.0, 102.0), "P-T2": (110.0, 112.0)}
    records = [
        {"t": 100.5, "feed": "trigger", "msg": {"message": "add", "objectDict": {"id": 1, "name": "zzConformanceProbe_edit_PT1_pe"}}},
        {"t": 100.6, "feed": "trigger", "msg": {"message": "patch", "objectId": 1, "patch": []}},
        {"t": 100.7, "feed": "device", "msg": {"message": "patch", "objectId": 77, "patch": []}},
        {"t": 111.0, "feed": "schedule", "msg": {"message": "add", "objectDict": {"id": 9, "name": "_delayed_action_1"}}},
        {"t": 111.5, "feed": "schedule", "msg": {"message": "delete", "objectId": 9}},
        {"t": 150.0, "feed": "trigger", "msg": {"message": "delete", "objectId": 1}},      # no window
        {"t": 99.0, "feed": "variable", "event": "sent",
         "msg": {"id": "rec-folders-variable-P-T1-begin-99", "message": "refresh"}},
        {"t": 99.1, "feed": "variable",
         "msg": {"id": "rec-folders-variable-P-T1-begin-99", "message": "refresh", "list": [{"id": 3}]}},
        # a request the server never answered must not read as an answer
        {"t": 99.15, "feed": "page", "event": "sent",
         "msg": {"id": "rec-folders-page-P-T1-begin-99", "message": "refresh"}},
        {"t": 99.2, "feed": "log", "msg": {"message": "add", "objectDict": {"message": "edit probe P-T1 begin"}}},
        {"t": 99.3, "feed": "trigger", "msg": {"message": "refresh", "list": [{"id": 1}]}},  # connect refresh
    ]
    out = ep.assign_feed(records, windows, {1})
    assert [m["msg"]["message"] for m in out["P-T1"]["objects"]] == ["add", "patch"]
    assert [m["msg"]["message"] for m in out["P-T2"]["objects"]] == ["add", "delete"]
    assert out["P-T1"]["folders"] == {"begin": {"variable": {"t": 99.1, "list": [{"id": 3}]}}}


def test_parse_only_and_ids_in():
    assert ep.parse_only("") == set()
    assert ep.parse_only(" p-t1 ,P-S2,,") == {"P-T1", "P-S2"}
    deps = {"actionGroups": [{"ID": 5, "Name": "a"}], "triggers": [{"ID": "7"}], "x": {"id": 9}}
    assert ep.ids_in(deps) == {5, 7, 9}


def test_describe():
    class Obj:
        id = 4
        name = "zzConformanceProbe_x"
    assert ep.describe(Obj()) == {"type": "Obj", "id": 4, "name": "zzConformanceProbe_x"}
    assert ep.describe(None) == {"type": "NoneType", "value": None}
    assert ep.describe({"a": 1}) == {"type": "dict", "value": {"a": 1}}


# ------------------------------------------------------------------------------------------
# P-T9's restart with Record off, against the stand-in: a fake plugin (journal, logger that
# broadcasts as Indigo's does, day-file writer) and a fake feed recorder. No saved database
# is needed: P-T9 does not read one.
# ------------------------------------------------------------------------------------------

class FakeLogger:
    def __init__(self, plugin):
        self.plugin = plugin
        self.lines = []

    def info(self, message):
        self.lines.append(message)
        self.plugin.broadcast(message)

    def warning(self, message):
        self.lines.append(f"WARNING {message}")
        self.plugin.broadcast(message)

    def exception(self, exc):
        self.lines.append(f"EXCEPTION {exc}")


class FakePlugin:
    pluginId = PLUGIN_ID
    pluginVersion = "0.2.0"

    def __init__(self, rec_dir, recorder=None):
        self.journal = []
        self.seq = 0
        self.writer = rc.DayWriter(rec_dir)
        self.logger = FakeLogger(self)
        self.recorder = recorder

    def _j(self, cb, **info):
        self.seq += 1
        rec = {"t": time.time(), "seq": self.seq, "thr": "MainThread", "cb": cb}
        rec.update(info)
        self.journal.append(rec)
        self.writer.write(rec)

    def broadcast(self, message):
        self._j("eventLogLineReceived",
                args=[{"Message": message, "TypeStr": "Conformance", "TypeVal": 8}], kwargs={})
        if self.recorder:
            self.recorder.on_log(message)

    def last_seq(self):
        return self.seq

    def journal_since(self, seq):
        return [r for r in self.journal if r["seq"] > seq]


class FakeRecorder:
    """Writes what a feed recorder would: a feed message per stored change, and a folder
    refresh reply per feed on every "edit probe <id> begin|end" line."""

    def __init__(self, out_dir, store_ref):
        self.writer = rc.DayWriter(out_dir)
        self.store_ref = store_ref

    def object_msg(self, kind, what, elem):
        feed = fake_indigo.FEED_OF[kind]
        if what == "Created":
            msg = {"message": "add", "objectType": f"indigo.{kind}",
                   "objectDict": {"id": elem.id, "name": elem.name}}
        elif what == "Updated":
            msg = {"message": "patch", "objectType": f"indigo.{kind}", "objectId": elem.id,
                   "patch": []}
        else:
            msg = {"message": "delete", "objectType": f"indigo.{kind}", "objectId": elem.id}
        self.writer.write({"t": time.time(), "feed": feed, "msg": msg})

    def on_log(self, message):
        m = re.search(r"edit probe (P-[A-Z]+\d+) (begin|end)$", message)
        if not m:
            return
        store = self.store_ref[0]
        for kind, feed in fake_indigo.FEED_OF.items():
            ident = f"rec-folders-{feed}-{m.group(1)}-{m.group(2)}-{int(time.time())}"
            request = {"id": ident, "message": "refresh", "objectType": f"x.{kind}.Folder"}
            self.writer.write({"t": time.time(), "feed": feed, "event": "sent", "msg": request})
            folders = [{"id": f.id, "name": f.name} for f in store.folders[kind].values()]
            self.writer.write({"t": time.time(), "feed": feed,
                               "msg": dict(request, list=folders)})
        self.writer.flush()


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A fake Indigo with a house in it, a fake plugin and recorder, and no waiting."""
    store_ref = [None]
    recorder = FakeRecorder(str(tmp_path / "recordings"), store_ref)
    plugin = FakePlugin(str(tmp_path / "plugin-recordings"), recorder)

    def feed(kind, what, elem):
        recorder.object_msg(kind, what, elem)
        recorder.writer.flush()

    mod, store = fake_indigo.make_module(hook=plugin._j, feed=feed)
    store_ref[0] = store
    house_ids = fake_indigo.add_house(store)
    monkeypatch.setattr(ep, "indigo", mod)
    monkeypatch.setattr(ep, "_sleep", lambda secs: None)
    return {"mod": mod, "store": store, "plugin": plugin, "house": house_ids,
            "rec_dir": str(tmp_path / "plugin-recordings"),
            "recorder_dir": str(tmp_path / "recordings")}


def _probe_objects_left(store):
    left = [(k, o.name) for k in fake_indigo.KINDS for o in store.objs[k].values()
            if o.name.startswith("zzConformanceProbe")]
    folders = [(k, f.name) for k in fake_indigo.KINDS for f in store.folders[k].values()
               if f.name.startswith("zzConformanceProbe")]
    return left, folders


def test_with_record_off_the_restart_probe_says_what_it_could_not_keep(house, monkeypatch):
    """With Record unticked nothing reaches the day file, so the old process's callbacks after
    the restart was asked for are gone. The new process's own come from its journal, and the
    probe says what is missing instead of looking like a clean measurement."""
    monkeypatch.setattr(ep, "RESUME_SETTLE", 0)
    old = house["plugin"]
    old.writer = rc.Recording(house["rec_dir"], on=False)
    summary = ep.run(old, house["rec_dir"], recorder_dir=house["recorder_dir"], only="P-T9")
    assert summary["restarting"] is True
    pending = ep.read_pending(house["rec_dir"])
    store = house["store"]
    dev = [i for i in pending["state"]["made"]["devices"] if i in store.objs["devices"]]
    old._j("deviceStopComm", id=dev[0])
    old._j("shutdown")
    new = FakePlugin(house["rec_dir"], old.recorder)
    new.writer = rc.Recording(house["rec_dir"], on=False)
    store.hook = new._j
    for cb in ("__init__", "startup"):
        new._j(cb)
    new._j("deviceStartComm", id=dev[0])
    new._j("runConcurrentThread_start")
    result = ep.resume_pending(new, house["rec_dir"], pending, recorder_dir=house["recorder_dir"])
    with open(result["results"], encoding="utf-8") as fh:
        t9 = json.load(fh)["probes"]["P-T9"]
    assert t9["status"] == "ran"
    assert [x["cb"] for x in t9["across_restart"]] == ["__init__", "startup", "deviceStartComm",
                                                       "runConcurrentThread_start"]
    assert "Record is off" in t9["incomplete"]
    assert result["incomplete"] == {"P-T9": t9["incomplete"]}
    assert any("Record is off" in p for p in ep.problems(result))
    left, folders = _probe_objects_left(store)
    assert left == [] and folders == []
