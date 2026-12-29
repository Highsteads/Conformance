#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_probe_faults.py
# Description: The faults of the probe runs mended in Conformance 0.2.1, each shown failing on
#              0.2.0 first. Run Probes deletes only what it makes itself, by exact name, and a
#              folder only when it is empty; what a run that died left is found at the next start
#              and by the next run. The automation results hold no lock plugin's words, whoever
#              brought the line; a command that got no answer, or a call that raised, is a
#              failure; working files that a dead run left are removed at start, and a run
#              stopped while it was being finished says so. C21 1 that fails part way leaves no
#              run open; the meter reset is refused for a device that shares its node, and goes
#              by no other outlet's reading; finishing one run leaves the next one's file alone.
#              No Indigo, no Z-Wave and no house needed.
# Author:      CliveS & Claude Opus 5.6
# Date:        29-12-2026
# Version:     1.0

import importlib
import json
import os
import sys
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SP = os.path.join(os.path.dirname(HERE), "Conformance.indigoPlugin", "Contents", "Server Plugin")
for folder in (SP, HERE):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import fake_indigo                       # noqa: E402
import recorder_core as rc               # noqa: E402
import test_c21 as tc                    # noqa: E402
from test_c21 import open_run, w          # noqa: E402,F401  (w is a fixture)
from test_recording_faults import home, make  # noqa: E402,F401  (home is a fixture)

PLUGIN_ID = "com.clives.indigoplugin.conformance"
P = "zzConformanceProbe"
LOCK_LINE = {"t": 1.0, "typeStr": "Smart Lock Manager", "typeVal": 8,
             "message": "unlocked with PIN 8642"}


# ------------------------------------------------------------------------------------------
# Run Probes: only its own
# ------------------------------------------------------------------------------------------

@pytest.fixture
def pp(monkeypatch):
    """probes_plugin on a fresh fake house (pp.store), with no probes of its own to run."""
    mod, store = fake_indigo.make_module()
    monkeypatch.setitem(sys.modules, "indigo", mod)
    import probes_plugin
    importlib.reload(probes_plugin)
    monkeypatch.setattr(probes_plugin, "PROBES", ())
    probes_plugin.store, probes_plugin.mod = store, mod
    return probes_plugin


def names(store, kind):
    return sorted(o.name for o in store.objs[kind].values())


def folders(store, kind):
    return sorted(f.name for f in store.folders[kind].values())


def host():
    return types.SimpleNamespace(action_mode="obey", pluginId=PLUGIN_ID, journal=[],
                                 last_seq=lambda: 0, journal_since=lambda *a, **k: [])


def test_run_probes_leaves_every_other_jobs_objects_alone(pp, tmp_path):
    s = pp.store
    fd = s.add_folder("devices", f"{P}_fixtures")
    c5 = s.add_folder("triggers", f"{P}_C5", by="person")
    s.add("devices", f"{P}_fixture_D1_dev", fd)
    s.add("devices", f"{P}_dialog")
    s.add("devices", "Somebody's lamp", fd, by="person")
    s.add("triggers", f"{P}_C5_stealth", c5, by="person")
    before = names(s, "devices"), names(s, "triggers"), folders(s, "devices"), folders(s, "triggers")
    out = pp.run(host(), str(tmp_path / "out.json"))
    assert out["cleanup"] == []
    assert (names(s, "devices"), names(s, "triggers"),
            folders(s, "devices"), folders(s, "triggers")) == before


def test_run_probes_keeps_a_folder_somebody_put_something_in(pp, tmp_path):
    s = pp.store

    def visitor(r):
        s.add("devices", "Somebody's lamp", r.dev_folder, by="person")
        return {}
    pp.PROBES = (visitor,)
    out = pp.run(host(), str(tmp_path / "out.json"))
    assert folders(s, "devices") == [f"{P}_devices"] and folders(s, "triggers") == []
    assert "Somebody's lamp" in names(s, "devices")
    assert any("still holds 1" in note for note in out["cleanup"]), out
    # and the next run uses that folder instead of failing on its name
    pp.PROBES = ()
    assert pp.run(host(), str(tmp_path / "out.json"))["failed"] == []


def dead_run(s):
    fd = s.add_folder("devices", f"{P}_devices")
    ft = s.add_folder("triggers", f"{P}_triggers")
    s.add("devices", f"{P}_probeRelay", fd)
    s.add("devices", f"{P}_unconfigured", fd)
    s.add("triggers", f"{P}_int_changes", ft)


def test_what_a_dead_run_left_is_swept_by_the_next_run(pp, tmp_path):
    s = pp.store
    dead_run(s)
    made = []

    def again(r):
        made.append(pp.mod.devStateChange.create(f"{P}_int_changes", folder=r.trig_folder).id)
        r.triggers.append(made[0])
        return {}
    pp.PROBES = (again,)
    out = pp.run(host(), str(tmp_path / "out.json"))
    assert out["failed"] == [] and made
    assert names(s, "devices") == [] and names(s, "triggers") == []
    assert folders(s, "devices") == [] and folders(s, "triggers") == []


def test_what_a_dead_run_left_is_swept_at_start_and_by_the_menu(home, monkeypatch):  # noqa: F811
    p = make(monkeypatch)
    del p._resume_edit_probes               # the real one
    dead_run(p.fake_store)
    p._resume_edit_probes()
    p._edit_thread.join(5)
    assert names(p.fake_store, "devices") == ["Porch Light"]
    assert names(p.fake_store, "triggers") == []
    assert any(f"{P}_int_changes" in m for m in p.logger.of("WARNING")), p.logger.lines
    dead_run(p.fake_store)
    p.cleanupEditProbesMenu()
    p._edit_thread.join(5)
    assert names(p.fake_store, "devices") == ["Porch Light"]


def test_a_device_only_its_id_can_find_is_deleted_all_the_same(pp, tmp_path, monkeypatch):
    """A device not yet configured is not in the list when it is gone through, and that it can
    be found by name is not something Indigo promises."""
    real = type(pp.mod.devices).__getitem__

    def by_id_only(self, key):
        if isinstance(key, str):
            raise KeyError(key)
        return real(self, key)
    monkeypatch.setattr(type(pp.mod.devices), "__getitem__", by_id_only)

    def makes_one(r):
        r.devs["unconfigured"] = pp.store.add("devices", f"{P}_unconfigured", r.dev_folder).id
        return {}
    pp.PROBES = (makes_one,)
    assert pp.run(host(), str(tmp_path / "out.json"))["cleanup"] == []
    assert names(pp.store, "devices") == []


def test_what_the_http_probes_left_is_swept_too(pp):
    s = pp.store
    s.add("variables", f"{P}_http", s.add_folder("variables", f"{P}_http"))
    s.add("variables", "Somebody's")
    assert len(pp.tidy(dry_run=True)) == 2
    pp.tidy()
    assert names(s, "variables") == ["Somebody's"] and folders(s, "variables") == []


def test_the_names_swept_are_the_names_the_probes_make(pp):
    """Every name in the source, so a probe added later cannot be left out of the sweep."""
    with open(os.path.join(SP, "probes_plugin.py"), encoding="utf-8") as fh:
        text = fh.read()
    body = text[text.index("def p_device_triggers"):]
    labels = body[body.index("in ("):body.index("t = indigo.devStateChange.create")]
    import re
    assert set(re.findall(r'\("(\w+)", (?:custom|relay)', labels)) == set(pp.TRIGGER_LABELS)
    assert {f"{P}_{t}" for t in pp.PROPS} <= set(pp.DEVICE_NAMES)
    assert {f"{P}_unconfigured", f"{P}_probeRelay_renamed"} <= set(pp.DEVICE_NAMES)


def test_no_clean_up_deletes_a_device_grouped_with_a_probes(pp, monkeypatch, tmp_path):
    """Indigo's device delete takes every device grouped with it unless told not to."""
    asked = []
    real = pp.mod.device.delete
    monkeypatch.setattr(pp.mod.device, "delete", lambda elem, **kw: (
        asked.append(kw), real(elem))[1], raising=False)
    dead_run(pp.store)
    pp.run(host(), str(tmp_path / "out.json"))
    import edit_probes
    monkeypatch.setattr(edit_probes, "indigo", pp.mod)
    pp.store.add("devices", f"{P}_edit_PD3_dev")
    edit_probes.sweep()
    assert len(asked) == 3 and all(kw == {"autoDeleteSiblingDevices": False} for kw in asked)


# ------------------------------------------------------------------------------------------
# The automation probes' results
# ------------------------------------------------------------------------------------------

@pytest.fixture
def ar(monkeypatch, tmp_path):
    mod, store = fake_indigo.make_module()
    monkeypatch.setitem(sys.modules, "indigo", mod)
    import automation_runner
    monkeypatch.setattr(automation_runner, "indigo", mod)
    monkeypatch.setattr(automation_runner, "_sleep", lambda s: None)
    automation_runner.rec_dir = str(tmp_path / "rec")
    automation_runner.store = store
    return automation_runner


def auto_plugin():
    log = types.SimpleNamespace(info=lambda m: None, warning=lambda m: None)
    return types.SimpleNamespace(logger=log, journal=[{"t": 1.0, "cb": "runConcurrentThread_start"}],
                                 pluginId=PLUGIN_ID, pluginVersion="0.2.1",
                                 writer=types.SimpleNamespace(on=False, flush=lambda: None))


def part_file(**probe):
    probe = dict({"status": "ran", "t_sent": 1.0, "t_end": 2.0, "reply": {"status": 200},
                  "log": [LOCK_LINE],
                  "feed_msgs": {"log": [{"t": 1.0, "msg": {
                      "message": "add", "objectDict": {k: LOCK_LINE[k] for k in
                                                       ("typeStr", "typeVal", "message")}}}]}},
                 **probe)
    return {"probe_order": ["one"], "probes": {"one": probe}, "log_all": [LOCK_LINE],
            "feeds": {"log": {"connected": True}}}


def run_with(ar, part):
    r = ar.AutomationRun(auto_plugin(), ar.rec_dir,
                         run_capture=lambda spec, out: rc.write_private_json(out, part) or {"rc": 0})
    r.run_probes()
    return r


def test_a_lock_plugins_words_never_reach_the_automation_results(ar):
    r = run_with(ar, part_file())
    r.results["restart"] = {}
    rc.write_private_json(r.restart_part, {"log": [LOCK_LINE], "reply": {"status": 200}})
    r.take_restart_record({"t_restart": ar.time.time()})
    r.finish()
    with open(r.results_path, encoding="utf-8") as fh:
        text = fh.read()
    assert "8642" not in text and text.count(rc.LOCK_LINE_MASK) == 4
    assert "Smart Lock Manager" in text                     # that there was a line is kept


def test_a_restart_that_never_happened_masks_its_lines_too(ar):
    r = ar.AutomationRun(auto_plugin(), ar.rec_dir)
    r.results["restart"] = {}
    rc.write_private_json(r.restart_part, {"log": [LOCK_LINE]})
    r.restart_not_seen()
    assert "8642" not in json.dumps(r.results)


@pytest.mark.parametrize("probe", [{"reply": {"error": "TimeoutError: timed out"}},
                                   {"send_failed": "ConnectionClosed: gone"}])
def test_a_command_that_got_no_answer_is_a_failure(ar, probe):
    r = run_with(ar, part_file(**probe))
    s = r.summary()
    assert s["failed"] == ["one"] and s["ran"] == 0
    assert ar.problems(s)
    ok = run_with(ar, part_file()).summary()
    assert ok["failed"] == [] and ok["ran"] == 1 and ar.problems(ok) == []
    refused = run_with(ar, part_file(reply={"status": 400, "body": {"error": "bad command"}}))
    assert refused.summary()["failed"] == []                # an answer, and the one expected


def test_a_call_that_raised_is_a_problem(ar):
    r = run_with(ar, part_file())
    r.results["iom"] = {"iom_ag_execute": {"returned": None},
                        "iom_trigger_execute": {"raised": "ValueError", "msg": "nope"}}
    s = r.summary()
    assert s["iom_raised"] == ["iom_trigger_execute"]
    assert any("iom_trigger_execute" in p for p in ar.problems(s))


def test_working_files_a_dead_run_left_are_removed_and_nothing_else(ar):
    os.makedirs(ar.rec_dir)
    keep = ["automation-probes-2026-12-29_223753.json", "edit-probes-2026-12-29_223346.json",
            "2026-12-29.jsonl", "notes.part-run.json", "c21-open.json"]
    gone = [f"automation-probes-2026-12-28_101010.{x}.json" for x in
            ("spec", "part-run", "part-restart")]
    for name in keep + gone:
        with open(os.path.join(ar.rec_dir, name), "w", encoding="utf-8") as fh:
            fh.write("{}")
    assert sorted(ar.remove_working_files(ar.rec_dir)) == sorted(gone)
    assert sorted(os.listdir(ar.rec_dir)) == sorted(keep)
    assert ar.remove_working_files(ar.rec_dir + "-not-there") == []


def test_start_up_removes_them_when_no_run_waits(home, monkeypatch):  # noqa: F811
    p = make(monkeypatch)
    del p._resume_automation_probes
    os.makedirs(p.rec_dir)
    path = os.path.join(p.rec_dir, "automation-probes-2026-12-28_101010.part-run.json")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("{}")
    p._resume_automation_probes()
    assert not os.path.exists(path)


def test_a_run_stopped_while_it_was_being_finished_says_so(ar, monkeypatch):
    r = ar.AutomationRun(auto_plugin(), ar.rec_dir)
    r.results["restart"] = {"status": "restarting"}
    r.write_results()

    def stopped(self, pending):
        raise SystemExit                    # the server stops here
    monkeypatch.setattr(ar.AutomationRun, "take_restart_record", stopped)
    with pytest.raises(SystemExit):
        ar.resume_pending(auto_plugin(), ar.rec_dir, {"state": r.state()})
    with open(r.results_path, encoding="utf-8") as fh:
        assert "stopped before" in json.load(fh)["restart"]["status"]


# ------------------------------------------------------------------------------------------
# C21
# ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("where", ["_open_journal", "_save_state"])
def test_c21_1_that_fails_part_way_leaves_no_run_open(w, where, monkeypatch):  # noqa: F811
    real = getattr(w.runner, where)

    def full():
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(w.runner, where, full)
    res = w.plugin.c21StartAction(tc.choose(w))
    assert res["started"] is False and "No space left" in res["reason"]
    assert w.runner.run is None and not os.path.exists(w.runner._open_path())
    monkeypatch.setattr(w.runner, where, real)
    assert w.plugin.c21StartAction(tc.choose(w))["started"] is True


def test_a_second_c21_1_that_is_refused_leaves_the_open_run_open(w):  # noqa: F811
    open_run(w)
    assert w.plugin.c21StartAction(tc.choose(w))["started"] is False
    assert w.runner.run is not None and os.path.exists(w.runner._open_path())


def test_a_plug_that_shares_its_node_is_refused(w):  # noqa: F811
    w.store.add("devices", "Second Outlet", cls=fake_indigo.RelayDevice, address="70",
                protocol=500, ownerProps={}, states={})
    res = w.plugin.c21StartAction(tc.choose(w))
    assert res["started"] is False and "shares its Z-Wave node" in res["errors"]["c21Plug"]
    assert str(w.ids["plug"]) not in [v for v, _label in w.runner.plug_list()]


def test_another_outlets_reading_never_allows_the_meter_reset(w):  # noqa: F811
    open_run(w)
    w.set_enabled(True)
    w.meter_answer = [0x60, 0x0D, 3, 0, 0x32, 2, 1, 0x41, 0, 0, 0]     # outlet 3 says 0.00 kWh
    w.plugin.c21EnabledAction()
    assert w.calls("resetEnergyAccumTotal") == []


def test_finishing_a_run_leaves_the_next_runs_file_alone(w, monkeypatch):  # noqa: F811
    open_run(w)
    real, opened = rc.write_private_json, []

    def write(path, data):
        real(path, data)
        if os.path.basename(path).startswith("c21-20") and not opened:
            opened.append(1)
            w.now[0] += 2                    # C21 1 again, while the report is written
            assert w.plugin.c21StartAction(tc.choose(w))["started"] is True
    monkeypatch.setattr(tc.c21.rc, "write_private_json", write)
    w.runner.finish(because="the 30 minutes were up")
    assert opened and w.runner.run is not None
    assert os.path.exists(w.runner._open_path())
