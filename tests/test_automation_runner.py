#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_automation_runner.py
# Description: Tests for the Conformance plugin's side of probe C5 (automation_runner.py and
#              the plugin.py jobs around it) with no Indigo: the script a person pastes finds
#              event_data however the host supplies it and logs its contents; the checks of
#              the hand-built group and stealth trigger name each way they can be wrong; a
#              journal window credits an echo call to its own probe only; problems() flags
#              what deserves a warning; the hand-built schedule may not be due within a day;
#              every indigo name the runner uses exists and every name it makes is a probe
#              name; it deletes only schedules and their folder; the automationEcho action
#              returns a dict naming itself, never raises, and journals the event_data it was
#              handed; a run starts with "probes started" and ends on INFO or a WARNING; and
#              start-up tidies or resumes a dead run, waiting for a running edit-probe job.
#              Runs against tests/fake_indigo.py, which only carries names Indigo has.
#              Public copy: the tests that need the capture tools (the saved-database reader
#              and the capture script) are kept with them, not here. The three that read
#              the plugin's journal with Record off (a new install's default) run here against
#              a stand-in for the saved-database reader and the capture: an object changed
#              after the last save is still not run, a journal that starts after the save says
#              so, and the restart record holds the new process and says what is missing.
# Author:      CliveS & Claude Opus 5.5
# Date:        08-10-2026 23:35 BST; 09-10-2026 00:05 BST; 30-10-2026 00:22 GMT;
#              20-11-2026 17:00 GMT a lock plugin's line masked in the results;
#              20-11-2026 17:50 GMT the runs with Record off
# Version:     1.3

import ast
import builtins
import copy
import datetime
import importlib.util
import json
import os
import sys
import threading
import time
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SP = os.path.join(REPO, "Conformance.indigoPlugin", "Contents", "Server Plugin")
sys.path.insert(0, SP)
sys.path.insert(0, HERE)

import automation_runner as ar  # noqa: E402
import fake_indigo              # noqa: E402
import indigo_surface           # noqa: E402
import recorder_core as rc      # noqa: E402

PLUGIN_ID = "com.clives.indigoplugin.conformance"


class EventData(dict):
    """The shape Indigo hands a script: has to_dict, and its repr says nothing."""

    def __repr__(self):
        return "<indigo.Dict object at 0x1>"

    def to_dict(self):
        return dict(self)


def run_script(event_data=None, where="global"):
    """Run SCRIPT_TEXT the way an embedded script step would, with event_data supplied as a
    global, a local, a builtin, or not at all; returns the lines it logged."""
    lines = []
    glb = {"indigo": types.SimpleNamespace(server=types.SimpleNamespace(log=lines.append))}
    loc = None
    if where == "global" and event_data is not None:
        glb["event_data"] = event_data
    elif where == "local":
        loc = {"event_data": event_data}
    elif where == "builtin":
        glb["__builtins__"] = dict(vars(builtins), event_data=event_data)
    exec(ar.SCRIPT_TEXT, glb, loc)
    return lines


# ------------------------------------------------------------------------------------------
# Stand-ins: the plugin's logger and the hand-built objects
# ------------------------------------------------------------------------------------------

class FakeLogger:
    def __init__(self):
        self.lines = []

    def info(self, message):
        self.lines.append(("INFO", message))

    def warning(self, message):
        self.lines.append(("WARNING", message))

    def exception(self, exc):
        self.lines.append(("EXCEPTION", str(exc)))


def build_by_hand(store, script=None, stealth=True, enabled=False, cls=509, steps=None,
                  hand_schedule=False):
    """What CliveS makes in the client, as the stand-in and its saved database hold it."""
    agf = store.add_folder("actionGroups", "zzConformanceProbe_C5", by="person")
    trf = store.add_folder("triggers", "zzConformanceProbe_C5", by="person")
    gid = store.add("actionGroups", ar.GROUP_NAME, agf, by="person").id
    store.structure[("actionGroups", gid)] = {
        "steps": [{"Class": 101, "ScriptType": 0,
                   "ScriptSource": ar.SCRIPT_TEXT if script is None else script}]}
    tid = store.add("triggers", ar.STEALTH_NAME, trf, by="person", enabled=enabled,
                    suppressLogging=stealth).id
    store.structure[("triggers", tid)] = {
        "fields": {"Class": cls, "Stealth": True} if stealth else {"Class": cls},
        "steps": [{"Class": 100, "ActionGroupID": gid}] if steps is None else steps}
    out = {"group": gid, "stealth": tid}
    if hand_schedule:
        sid = store.add("schedules", ar.HAND_SCHEDULE, by="person", enabled=False,
                        suppressLogging=False).id
        store.structure[("schedules", sid)] = {"fields": {"Class": 100},
                                               "steps": [{"Class": 100, "ActionGroupID": gid}]}
        out["hand_schedule"] = sid
    store.ops.clear()
    return out


# ------------------------------------------------------------------------------------------
# The checks on the hand-built objects
# ------------------------------------------------------------------------------------------

def test_the_script_is_one_a_person_can_paste_and_it_logs_the_contents_not_the_object():
    assert ar.SCRIPT_TEXT.isascii() and len(ar.SCRIPT_TEXT.splitlines()) == 3
    assert "to_dict" in ar.SCRIPT_TEXT and ar.SCRIPT_MARK in ar.SCRIPT_TEXT
    compile(ar.SCRIPT_TEXT, "<script step>", "exec")
    given = EventData({"source": "api-http"})
    lines = run_script(given)
    assert lines == [f"{ar.SCRIPT_MARK}EventData {{'source': 'api-http'}}"]
    assert run_script(None) == [f"{ar.SCRIPT_MARK}NoneType None"]


@pytest.mark.parametrize("where", ["global", "local", "builtin"])
def test_the_script_finds_event_data_however_the_host_supplies_it(where):
    """The docs say only that the host supplies event_data; the script reads the bare name, so
    a local or a builtin is found as well as a global (globals().get missed both)."""
    lines = run_script(EventData({"zzProbe": "iom"}), where=where)
    assert lines == [f"{ar.SCRIPT_MARK}EventData {{'zzProbe': 'iom'}}"]


def test_group_check_names_each_way_it_can_be_wrong():
    ok = {"found": True, "steps": [{"Class": 101, "ScriptSource": ar.SCRIPT_TEXT}]}
    assert ar.group_problem(ok) is None
    spaced = {"found": True, "steps": [{"Class": 101, "ScriptSource":
                                        "  " + ar.SCRIPT_TEXT.replace('"', "'") + "\n"}]}
    assert ar.group_problem(spaced) is None
    assert "not in the saved database yet" in ar.group_problem({"found": False})
    assert "could not be read" in ar.group_problem({"unreadable": "OSError"})
    assert "holds 2 actions" in ar.group_problem({"found": True, "steps": [ok["steps"][0]] * 2})
    assert "not Execute Script" in ar.group_problem({"found": True, "steps": [{"Class": 1}]})
    linked = {"found": True, "steps": [dict(ok["steps"][0], ScriptUseLink=True)]}
    assert "linked file" in ar.group_problem(linked)
    other = {"found": True, "steps": [{"Class": 101, "ScriptSource": "indigo.server.log('x')"}]}
    assert "not exactly" in ar.group_problem(other)


def test_stealth_check_wants_a_disabled_hidden_server_startup_trigger_running_the_group():
    def stored(**fields):
        return {"found": True, "fields": dict({"Class": 509, "Stealth": True}, **fields),
                "steps": [{"Class": 100, "ActionGroupID": 7}], "conditions": []}
    live = {"enabled": False, "suppressLogging": True}
    assert ar.stealth_problem(stored(), live, 7) is None
    assert "Indigo Server Startup" in ar.stealth_problem(stored(Class=598), live, 7)
    assert "enabled" in ar.stealth_problem(stored(), dict(live, enabled=True), 7)
    assert "Hide executions" in ar.stealth_problem(stored(Stealth=False), live, 7)
    assert "Hide executions" in ar.stealth_problem(stored(), dict(live, suppressLogging=False), 7)
    assert "not Execute Action Group" in ar.stealth_problem(stored(), live, 8)
    with_cond = dict(stored(), conditions=[{"Type": 5}])
    assert "condition" in ar.stealth_problem(with_cond, live, 7)


def test_journal_window_credits_an_echo_call_to_its_own_probe_only():
    recs = [{"t": 10.0, "cb": "automationEchoAction", "props": {"probe": "a"}},
            {"t": 10.5, "cb": "automationEchoAction", "props": {"probe": "b"}},
            {"t": 10.6, "cb": "automationEchoAction", "props": [1, 2]},
            {"t": 10.7, "cb": "eventLogLineReceived",
             "args": [{"Message": "m", "TypeStr": "Script", "TypeVal": 8}]},
            {"t": 10.8, "cb": "scheduleUpdated", "id": 5},
            {"t": 10.9, "cb": "scheduleUpdated", "id": 999},
            {"t": 12.0, "cb": "automationEchoAction", "props": {"probe": "a"}}]
    w = ar.journal_window(recs, 10.0, 11.0, {5}, label="b")
    assert [ar.echo_label(c) for c in w["action_calls"]] == ["b", None]
    assert w["log_broadcast"] == [{"t": 10.7, "typeStr": "Script", "typeVal": 8, "message": "m"}]
    assert [c["id"] for c in w["callbacks"]] == [5]
    assert len(ar.journal_window(recs, 10.0, 11.0, {5})["action_calls"]) == 3



def test_a_lock_plugins_line_is_masked_in_the_results():
    """The results keep the log lines of each probe's window, Record ticked or not, so a line
    from a lock plugin has its words masked, as a recording does; the probe's own script line
    is untouched."""
    made_up = "zz-made-up-code-4821"
    recs = [{"t": 10.1, "cb": "eventLogLineReceived",
             "args": [{"TypeStr": "Smart Lock Debug", "TypeVal": 0,
                       "Message": f"keypad entry {made_up}"}]},
            {"t": 10.2, "cb": "eventLogLineReceived",
             "args": [{"Message": "m", "TypeStr": "Script", "TypeVal": 8}]}]
    w = ar.journal_window(recs, 10.0, 11.0, set())
    assert made_up not in json.dumps(w)
    assert w["log_broadcast"][0]["typeStr"] == "Smart Lock Debug"
    assert w["log_broadcast"][1] == {"t": 10.2, "typeStr": "Script", "typeVal": 8, "message": "m"}
    assert made_up not in json.dumps(ar.log_line(recs[0]))


def test_problems_flag_what_deserves_a_warning():
    assert ar.problems({"restart": "ran", "needs_client": ["group"], "cleanup": [], "left": []}) == []
    assert ar.problems({"restart": "skipped"}) == []
    msgs = ar.problems({"run_failed": "boom", "failed": ["x"], "feeds_down": ["log"],
                        "restart": "no result from the restart process", "cleanup": ["c"],
                        "left": ["l"], "event_data_control": "no script line"})
    assert len(msgs) == 7 and "feeds not connected: log" in msgs[3]
    assert msgs[1] == "event_data control: no script line"


def test_event_data_control_reads_the_script_line_of_the_control_execute():
    def rec(*messages):
        return {"plugin": {"log_broadcast": [{"message": m} for m in messages]}}
    good = f"{ar.SCRIPT_MARK}Dict {{'zzProbe': 'iom', 'source': 'zz'}}"
    assert ar.event_data_control(rec("other line", good)) is None
    assert "did not run" in ar.event_data_control(rec("other line"))
    blind = ar.event_data_control(rec(f"{ar.SCRIPT_MARK}NoneType None"))
    assert "did not see the event_data" in blind and "NoneType None" in blind
    assert "did not see" in ar.event_data_control(rec(f"{ar.SCRIPT_MARK}Dict {{'source': 'python'}}"))


# ------------------------------------------------------------------------------------------
# The hand-built schedule
# ------------------------------------------------------------------------------------------


def test_the_hand_schedule_must_not_be_due_within_a_day():
    now = 1791500000.0
    soon = (datetime.datetime.fromtimestamp(now) + datetime.timedelta(hours=3)).isoformat()
    later = (datetime.datetime.fromtimestamp(now) + datetime.timedelta(days=200)).isoformat()
    stored = {"found": True, "fields": {"Class": 100}, "steps": [{"Class": 100, "ActionGroupID": 7}],
              "conditions": []}
    live = {"enabled": False}
    assert ar.hand_schedule_problem(stored, dict(live, nextExecution=later), 7, now=now) is None
    assert ar.hand_schedule_problem(stored, dict(live, nextExecution=None), 7, now=now) is None
    assert ar.hand_schedule_problem(stored, dict(live, nextExecution="0001-01-01T00:00:00"), 7, now=now) is None
    problem = ar.hand_schedule_problem(stored, dict(live, nextExecution=soon), 7, now=now)
    assert "within a day" in problem and "next year" in problem


# ------------------------------------------------------------------------------------------
# Source rules
# ------------------------------------------------------------------------------------------

def _tree(name):
    with open(os.path.join(SP, name), encoding="utf-8") as fh:
        return ast.parse(fh.read())


def test_every_indigo_name_the_runner_uses_exists():
    path = os.path.join(SP, "automation_runner.py")
    missing = sorted(c for c in indigo_surface.chains_in_source(path) if not indigo_surface.has(c))
    assert missing == []


def test_every_name_the_runner_makes_or_looks_for_is_a_probe_name():
    for name in list(ar.NAMES.values()) + [ar.AUTO_FOLDER, ar.AUTO_PREFIX]:
        assert name.startswith("zzConformanceProbe_C5")
    assert ar.AUTO_SCHEDULE.startswith(ar.AUTO_PREFIX)
    for hand in ("group", "stealth", "hand_schedule"):    # tidy never deletes hand-built ones
        assert not ar.NAMES[hand].startswith(ar.AUTO_PREFIX)
    for node in ast.walk(_tree("automation_runner.py")):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "name" and isinstance(kw.value, ast.Constant):
                    assert str(kw.value.value).startswith("zzConformanceProbe"), kw.value.value


def test_the_runner_deletes_only_schedules_and_their_folder():
    deletes = set()
    for node in ast.walk(_tree("automation_runner.py")):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                node.func.attr == "delete":
            deletes.add(ast.unparse(node.func.value))
    assert deletes == {"indigo.schedule", "indigo.trigger", "_coll(kind).folder"}


def test_automation_echo_never_raises_on_purpose():
    for node in ast.walk(_tree("plugin.py")):
        if isinstance(node, ast.FunctionDef) and node.name == "automationEchoAction":
            assert not [n for n in ast.walk(node) if isinstance(n, ast.Raise)]
            return
    pytest.fail("automationEchoAction not found")


# ------------------------------------------------------------------------------------------
# plugin.py: the echo action and the jobs
# ------------------------------------------------------------------------------------------

class RecLogger(FakeLogger):
    def debug(self, message):
        pass


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    mod, store = fake_indigo.make_module()
    monkeypatch.setitem(sys.modules, "indigo", mod)
    spec = importlib.util.spec_from_file_location("conformance_plugin_c5_under_test",
                                                  os.path.join(SP, "plugin.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "REC_DIR", str(tmp_path / "plugin-recordings"))
    p = module.Plugin(PLUGIN_ID, "Conformance", "0.1.7", {"note": ""})
    p.fake_store = store
    p.logger = RecLogger()
    monkeypatch.setattr(ar, "indigo", mod)
    monkeypatch.setattr(ar, "_sleep", lambda secs: None)
    monkeypatch.setattr(p, "_automation_module", lambda: ar)
    return p


def echo(plugin, props, event_data=None, waiting=True):
    action = types.SimpleNamespace(props=props)
    return plugin.automationEchoAction(action, None, waiting, event_data)


def test_automation_echo_returns_a_dict_that_names_itself_and_journals_event_data(plugin):
    reply = echo(plugin, {"probe": "http_exec_wait_true"},
                 {"source": "api-http", "unique-id": "u-1", "event-type": "PluginAction"})
    assert reply["zzConformanceProbe"] == "automationEcho"
    assert reply["probe"] == "http_exec_wait_true" and reply["eventDataSource"] == "api-http"
    assert reply["callerWaitingForResult"] is True
    rec = [r for r in plugin.journal if r["cb"] == "automationEchoAction"][-1]
    assert rec["event_data"]["unique-id"] == "u-1" and rec["props"] == {"probe": "http_exec_wait_true"}
    assert rec["seq"] == reply["seq"]
    assert echo(plugin, {"ret": "none"}) is None
    assert echo(plugin, {"ret": "string"}) == "zzConformanceProbe automationEcho"
    assert echo(plugin, {"ret": "indigodict"})["zzConformanceProbe"] == "automationEcho"
    # props that are not an object, and no event_data at all, still answer
    for props in ([1, 2], "zz", None):
        assert echo(plugin, props, None, False)["eventDataSource"] == ""
    rec = [r for r in plugin.journal if r["cb"] == "automationEchoAction"][-1]
    assert rec["event_data_type"] == "NoneType"


def _run_job(plugin, job, **kwargs):
    plugin._start_automation_job(job, **kwargs)
    plugin._automation_thread.join(10)
    assert not plugin._automation_thread.is_alive()


def stub_module(**funcs):
    ns = types.SimpleNamespace(problems=ar.problems, pending_path=ar.pending_path,
                               tidy=lambda dry_run=False: [], read_pending=lambda rec_dir: None)
    ns.__dict__.update(funcs)
    return ns


def test_a_run_starts_with_probes_started_and_ends_on_info_or_a_warning(plugin, monkeypatch, tmp_path):
    results = tmp_path / "automation-probes-x.json"
    results.write_text(json.dumps({"needs_client": {"group": "make it"}}), encoding="utf-8")
    good = {"results": str(results), "ran": 3, "failed": [], "restart": "skipped",
            "cleanup": [], "left": []}
    monkeypatch.setattr(plugin, "_automation_module",
                        lambda: stub_module(run=lambda *a, **k: good))
    _run_job(plugin, "run", restart=False)
    assert plugin.logger.lines[0] == ("INFO", "probes started")
    assert plugin.logger.lines[1] == ("INFO", f"automation probes finished: {good}")
    assert plugin.logger.lines[2] == ("INFO", "  needs client (group): make it")
    plugin.logger.lines.clear()
    bad = dict(good, failed=["http_ag_execute"], feeds_down=["log"])
    monkeypatch.setattr(plugin, "_automation_module",
                        lambda: stub_module(run=lambda *a, **k: bad))
    _run_job(plugin, "run", restart=False)
    assert plugin.logger.lines[1][0] == "WARNING" and "feeds not connected" in plugin.logger.lines[1][1]
    assert plugin.probe_state["running"] is False


def test_the_action_reads_restart_false_and_refuses_a_second_run(plugin, monkeypatch):
    seen = {}

    def run(p, rec_dir, restart=True):
        seen["restart"] = restart
        return {"results": "/nonexistent", "restart": "skipped"}
    monkeypatch.setattr(plugin, "_automation_module", lambda: stub_module(run=run))
    plugin.probe_state = {"running": True}
    assert plugin.runAutomationProbesAction(types.SimpleNamespace(props={}))["started"] is False
    plugin.probe_state = {"running": False, "last": None}
    assert plugin.runAutomationProbesAction(types.SimpleNamespace(props={"restart": "false"})) == \
        {"started": True}
    plugin._automation_thread.join(10)
    assert seen["restart"] is False


def test_startup_tidies_a_dead_run_and_finishes_a_pending_one(plugin, monkeypatch):
    store = plugin.fake_store
    plugin.startup()
    assert plugin._automation_thread is None
    store.add("schedules", ar.AUTO_SCHEDULE)
    plugin.startup()
    plugin._automation_thread.join(10)
    assert ar.find_by_name("schedules", ar.AUTO_SCHEDULE) is None
    assert ("INFO", "probes started") in plugin.logger.lines
    assert [m for level, m in plugin.logger.lines if level == "WARNING" and "tidied" in m]

    calls = {}

    def resume_pending(p, rec_dir, pending):
        raise RuntimeError("results unreadable")

    def abandon_pending(p, rec_dir, pending, reason):
        calls["reason"] = reason
        return {"results": "/nonexistent", "run_failed": f"resume failed: {reason}",
                "restart": "the new process could not finish"}
    monkeypatch.setattr(plugin, "_automation_module", lambda: stub_module(
        read_pending=lambda rec_dir: {"t_restart": 1.0, "state": {}},
        resume_pending=resume_pending, abandon_pending=abandon_pending))
    plugin.logger.lines.clear()
    plugin._resume_automation_probes()
    plugin._automation_thread.join(10)
    assert plugin.logger.lines[0] == ("INFO", "probes started")
    assert calls["reason"] == "RuntimeError: results unreadable"
    assert [m for level, m in plugin.logger.lines if level == "WARNING" and "resume failed" in m]
    assert plugin.probe_state["running"] is False


def _holding_edit_job(plugin, monkeypatch):
    """Start the edit probes' start-up tidy and keep it running until the returned gate is
    set: the case where start-up finds work for both kinds of probe job."""
    gate = threading.Event()
    monkeypatch.setattr(plugin, "_edit_module",
                        lambda: types.SimpleNamespace(tidy=lambda: (gate.wait(10), ["edit tidied"])[1]))
    assert plugin._start_edit_job("tidy") == {"started": True}
    return gate


def test_start_up_tidy_waits_for_an_edit_job_and_disables_the_stealth_trigger_at_once(plugin, monkeypatch):
    store = plugin.fake_store
    ids = build_by_hand(store, enabled=True)
    store.add("schedules", ar.AUTO_SCHEDULE)
    auto = store.add("triggers", ar.AUTO_TRIGGER, enabled=True).id
    gate = _holding_edit_job(plugin, monkeypatch)
    plugin._resume_automation_probes()
    # what cannot wait is safe now; the deletions wait; the edit job's state is untouched
    assert store.objs["triggers"][ids["stealth"]].enabled is False
    assert store.objs["triggers"][auto].enabled is False
    assert ar.find_by_name("schedules", ar.AUTO_SCHEDULE) is not None
    assert [m for lvl, m in plugin.logger.lines if lvl == "WARNING" and "waits for it to end" in m]
    assert plugin.probe_state["job"] == "tidy" and plugin.probe_state["running"] is True
    gate.set()
    plugin._edit_thread.join(10)
    plugin._automation_thread.join(10)
    assert not plugin._automation_thread.is_alive()
    assert ar.find_by_name("schedules", ar.AUTO_SCHEDULE) is None
    assert ar.find_by_name("triggers", ar.AUTO_TRIGGER) is None
    assert ar.find_by_name("triggers", ar.STEALTH_NAME) == ids["stealth"]
    assert plugin.probe_state["running"] is False and plugin.probe_state["job"] == "automation-tidy"


def test_a_pending_resume_waits_for_the_running_job_and_never_overwrites_its_state(plugin, monkeypatch):
    seen = []

    def resume_pending(p, rec_dir, pending):
        seen.append(dict(p.probe_state))
        return {"results": "/nonexistent", "restart": "ran"}
    monkeypatch.setattr(plugin, "_automation_module", lambda: stub_module(
        read_pending=lambda rec_dir: {"t_restart": 1.0, "state": {}}, resume_pending=resume_pending))
    gate = _holding_edit_job(plugin, monkeypatch)
    plugin._resume_automation_probes()
    assert seen == [] and plugin.probe_state["job"] == "tidy"
    assert ("INFO", "automation probes: the run that restarted this plugin finishes when the probe "
                    "job now running ends") in plugin.logger.lines
    gate.set()
    plugin._edit_thread.join(10)
    plugin._automation_thread.join(10)
    assert [s["job"] for s in seen] == ["automation-resume"] and seen[0]["running"] is True
    assert plugin.probe_state["running"] is False and plugin.probe_state["job"] == "automation-resume"


# ------------------------------------------------------------------------------------------
# Whole runs with Record off (a new install's default), against stand-ins for the plugin,
# the capture and the saved-database reader (capture/indidb.py is not published)
# ------------------------------------------------------------------------------------------

def simulate_script(mod, plugin, sees_event_data=True):
    """What the probe group's script step does when the stand-in runs the group: logs its
    line, which reaches the plugin as a log broadcast. Indigo adds source "python" to the
    event_data of an execute from the indigo module (official scripting docs)."""
    real = type(mod.actionGroup).execute.__get__(mod.actionGroup)    # never a wrapper

    def execute(elem, event_data=None):
        real(elem, event_data=event_data)
        data = dict(event_data or {})
        data.setdefault("source", "python")
        for line in run_script(EventData(data) if sees_event_data else None):
            plugin._j("eventLogLineReceived", args=[{"Message": line, "TypeStr": "Script",
                                                     "TypeVal": 8}])
    mod.actionGroup.execute = execute


class FakePlugin:
    pluginId = PLUGIN_ID
    pluginDisplayName = "Conformance"
    pluginVersion = "0.2.0"

    def __init__(self, rec_dir):
        self.journal = []
        self.seq = 0
        self.writer = rc.DayWriter(rec_dir)
        self.logger = FakeLogger()

    def _j(self, cb, **info):
        self.seq += 1
        rec = {"t": time.time(), "seq": self.seq, "thr": "MainThread", "cb": cb}
        rec.update(info)
        self.journal.append(rec)
        self.writer.write(rec)
        return self.seq


class FakeCapture:
    """What the capture's "run" writes: one probe per object it was handed, a log line and an
    echo call inside each probe's window."""

    def __init__(self, plugin):
        self.plugin = plugin
        self.specs = []

    def __call__(self, spec_path, part_path):
        with open(spec_path, encoding="utf-8") as fh:
            spec = json.load(fh)
        self.specs.append(spec)
        probes, order = {}, []
        for key, oid in spec["objects"].items():
            if oid is None:
                continue
            label = f"http_{key}"
            t0 = time.time()
            self.plugin._j("eventLogLineReceived", args=[{"Message": f"line {label}",
                                                          "TypeStr": "Probe", "TypeVal": 8}])
            self.plugin._j("automationEchoAction", props={"probe": label})
            self.plugin._j("automationEchoAction", props={"probe": "another_probe"})
            probes[label] = {"label": label, "status": "ran", "t_sent": t0,
                             "t_end": time.time() + 0.001}
            order.append(label)
        rc.write_private_json(part_path, {"probe_order": order, "probes": probes,
                                          "feeds": {"log": {"connected": True}},
                                          "skipped": {}, "log_all": []})
        return {"rc": 0, "stdout": "written", "stderr": ""}


class SavedDatabase:
    """Stands in for the capture tools' saved-database reader: the database Indigo last saved
    is the stand-in's action groups, triggers and schedules, with their hand-built steps and
    conditions, as they were at save(). read() saves first, as a prompt save would, unless the
    store's save is frozen (one that lags)."""

    def __init__(self, store):
        self.store = store
        self.db = None
        self.mtime = None

    def save(self):
        db = {}
        for kind in ("actionGroups", "triggers", "schedules"):
            db[kind] = {}
            for elem in self.store.objs[kind].values():
                built = self.store.structure.get((kind, elem.id)) or {}
                obj = {"ID": elem.id, "Name": elem.name}
                obj.update(copy.deepcopy(built.get("fields") or {}))
                obj["steps"] = copy.deepcopy(built.get("steps", []))
                obj["conditions"] = copy.deepcopy(built.get("conditions", []))
                db[kind][elem.id] = obj
        self.db, self.mtime = db, time.time()

    def read(self):
        """What automation_runner.read_saved_db returns: (reader, db, info)."""
        if self.db is None or not self.store.db_frozen:
            self.save()
        return self, self.db, {"path": "saved.indiDb", "mtime": self.mtime, "read_s": 0.0}

    # The three calls the runner makes on the reader.
    def objects(self, db, kind):
        return db.get(kind, {})

    def action_steps(self, obj):
        return obj["steps"]

    def condition_rules(self, obj):
        return obj["conditions"]


class Restarted(BaseException):
    """What the plugin.restart does to the old process: it stops, mid-call."""


@pytest.fixture
def house(tmp_path, monkeypatch):
    plugin = FakePlugin(str(tmp_path / "plugin-recordings"))
    mod, store = fake_indigo.make_module(hook=plugin._j)
    house_ids = fake_indigo.add_house(store)
    saved = SavedDatabase(store)
    monkeypatch.setattr(ar, "indigo", mod)
    monkeypatch.setattr(ar, "_sleep", lambda secs: None)
    monkeypatch.setattr(ar, "read_saved_db", saved.read)
    monkeypatch.setattr(ar, "pinned_problem", lambda: None)
    simulate_script(mod, plugin)
    return {"mod": mod, "store": store, "plugin": plugin, "house": house_ids, "saved": saved,
            "rec_dir": str(tmp_path / "plugin-recordings")}


def results_of(summary):
    with open(summary["results"], encoding="utf-8") as fh:
        return json.load(fh)


def freeze_saved_db(house):
    """Indigo's save, done now and then held: a change after this is one it has not saved."""
    house["saved"].save()
    house["store"].db_frozen = True
    time.sleep(0.02)                    # a change after it is stamped later than the save


def test_with_record_off_the_restart_record_holds_the_new_process_and_says_so(house):
    """With Record unticked the old process's callbacks across the restart reach no file. The
    restart record holds the new process's own, from its journal, and says what is missing."""
    build_by_hand(house["store"], hand_schedule=True)
    old = house["plugin"]
    old.writer = rc.Recording(house["rec_dir"], on=False)
    old._j("runConcurrentThread_start")
    sent = {}

    def spawn_restart(spec_path, part_path):
        sent["part"] = part_path
        old._j("stopConcurrentThread")
        old._j("shutdown")
        raise Restarted()

    with pytest.raises(Restarted):
        ar.run(old, house["rec_dir"], restart=True, run_capture=FakeCapture(old),
               spawn_restart=spawn_restart)
    pending = ar.read_pending(house["rec_dir"])
    rc.write_private_json(sent["part"], {"reply": {"status": 200, "ms": 12},
                                        "started_seen": True, "log": []})
    new = FakePlugin(house["rec_dir"])
    new.writer = rc.Recording(house["rec_dir"], on=False)
    house["store"].hook = new._j
    for cb in ("__init__", "startup", "runConcurrentThread_start"):
        new._j(cb)
    summary = ar.resume_pending(new, house["rec_dir"], pending)
    res = results_of(summary)
    assert summary["restart"] == "ran"
    assert [r["cb"] for r in res["restart"]["plugin_journal"]] == [
        "__init__", "startup", "runConcurrentThread_start"]
    assert "Record is off" in res["restart"]["note"]
    assert any(p.startswith("restart:") and "Record is off" in p for p in ar.problems(summary))


def test_with_record_off_an_object_changed_after_the_last_save_is_still_not_run(house):
    """Nothing reaches the day file with Record unticked, so the check reads the plugin's own
    journal: an empty day file is not evidence that nothing changed."""
    house["plugin"].writer = rc.Recording(house["rec_dir"], on=False)
    ids = build_by_hand(house["store"], hand_schedule=True)
    freeze_saved_db(house)
    house["store"].change("actionGroups", ids["group"], description="a step added just now")
    summary = ar.run(house["plugin"], house["rec_dir"], restart=False,
                     run_capture=FakeCapture(house["plugin"]))
    res = results_of(summary)
    assert "run again in a minute" in res["needs_client"]["group"]
    executed = {oid for op, _k, oid in house["store"].ops if op == "execute"}
    assert not executed & set(ids.values())
    assert "journal_note" not in res and "journal_note" not in summary


def test_with_record_off_a_journal_that_starts_after_the_last_save_says_so(house):
    """A change made after Indigo's last save but before this process started is in no
    journal when Record is off: the run says the check could not look that far back."""
    ids = build_by_hand(house["store"], hand_schedule=True)
    freeze_saved_db(house)
    fresh = FakePlugin(house["rec_dir"])
    fresh.writer = rc.Recording(house["rec_dir"], on=False)
    house["store"].hook = fresh._j
    fresh._j("__init__")
    summary = ar.run(fresh, house["rec_dir"], restart=False, run_capture=FakeCapture(fresh))
    res = results_of(summary)
    assert "Record is off" in res["journal_note"] and summary["journal_note"] == res["journal_note"]
    assert any(p.startswith("unsaved-change check:") for p in ar.problems(summary))
    assert res["objects"]["group"]["check"] == "ready" and "group" not in res["needs_client"]
    assert ids


def test_the_stand_in_reader_holds_the_save_and_sees_what_the_check_needs(house):
    """The stand-in is only worth what it holds: a frozen save keeps the steps it had, and a
    run over a correctly built group reads it as ready (so a red test above is the runner's)."""
    ids = build_by_hand(house["store"], hand_schedule=True)
    freeze_saved_db(house)
    house["store"].structure[("actionGroups", ids["group"])] = {"steps": []}
    reader, db, info = ar.read_saved_db()
    assert reader.action_steps(reader.objects(db, "actionGroups")[ids["group"]])[0]["Class"] == 101
    assert info["mtime"] == house["saved"].mtime
    house["store"].structure[("actionGroups", ids["group"])] = {
        "steps": [{"Class": 101, "ScriptType": 0, "ScriptSource": ar.SCRIPT_TEXT}]}
    house["store"].db_frozen = False
    summary = ar.run(house["plugin"], house["rec_dir"], restart=False,
                     run_capture=FakeCapture(house["plugin"]))
    res = results_of(summary)
    assert res["objects"]["group"]["check"] == "ready"
    assert res["objects"]["stealth"]["check"] == "ready"
    assert res["objects"]["hand_schedule"]["check"] == "ready"
