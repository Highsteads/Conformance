#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_plugin_journal.py
# Description: Tests for the shapes of the Conformance plugin's journal records (0.1.6) with
#              plugin.py loaded against tests/fake_indigo.py: the trigger lifecycle records
#              carry enabled, pluginTypeId and plain pluginProps, didTriggerProcessingProperty
#              Change is journalled and returns its base answer, the default handler's
#              start/stop lands between a trigger callback and its *_return record, every
#              trigger/schedule/action group/variable/control page record carries the id and
#              a plain dict, unknown names raise AttributeError and are journalled once, and
#              the dialog callbacks keep one record each (the A1/A2 order) with the values
#              they were handed.
#              1.1 (review fixes): startup subscribes to no folder changes (no document names
#              that call or its callbacks) and no folder-like name is answered on a guess; a run
#              with problems ends on a WARNING and a clean one on INFO, with the database-check
#              line when holders were kept; startup tidies what a dead run left, and a resume
#              that fails hands the run to abandon_pending; Remove Dialog Test Device removes
#              the U1 new-device probe too.
#              The plugin's day file is written to a temporary folder, never the real one.
# Author:      CliveS & Claude Opus 5.5
# Date:        07-10-2026 17:10 BST; 07-10-2026 18:15 BST
# Version:     1.1

import ast
import importlib.util
import json
import os
import sys
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SP = os.path.join(REPO, "Conformance.indigoPlugin", "Contents", "Server Plugin")
sys.path.insert(0, SP)
sys.path.insert(0, HERE)

import edit_probes as ep    # noqa: E402
import fake_indigo          # noqa: E402
import indigo_surface       # noqa: E402

PLUGIN_ID = "com.clives.indigoplugin.conformance"


class Trig:
    """A trigger as a plugin is handed one: attributes plus dict() support."""

    def __init__(self, tid, name, enabled=True, pluginId=PLUGIN_ID, pluginTypeId="probeEvent",
                 props=None, plugin=True):
        self.id, self.name, self.enabled, self.folderId = tid, name, enabled, 0
        if plugin:
            self.pluginId, self.pluginTypeId = pluginId, pluginTypeId
        self.pluginProps = dict(props or {})

    def keys(self):
        return [k for k in vars(self)]

    def __getitem__(self, key):
        return vars(self)[key]


class Obj(Trig):
    def __init__(self, oid, name, **extra):
        self.id, self.name, self.folderId = oid, name, 0
        self.__dict__.update(extra)


class RecLogger:
    def __init__(self):
        self.lines = []

    def info(self, message):
        self.lines.append(("INFO", message))

    def warning(self, message):
        self.lines.append(("WARNING", message))

    def debug(self, message):
        pass

    def exception(self, exc):
        self.lines.append(("EXCEPTION", str(exc)))


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    mod, store = fake_indigo.make_module()
    monkeypatch.setitem(sys.modules, "indigo", mod)
    spec = importlib.util.spec_from_file_location("conformance_plugin_under_test",
                                                  os.path.join(SP, "plugin.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "REC_DIR", str(tmp_path / "plugin-recordings"))
    p = module.Plugin(PLUGIN_ID, "Conformance", "0.1.6", {"note": ""})
    p.module = module
    p.fake_mod, p.fake_store = mod, store
    p.logger = RecLogger()
    # The edit jobs get edit_probes aimed at this stand-in, never reloaded from disk.
    monkeypatch.setattr(ep, "indigo", mod)
    monkeypatch.setattr(ep, "_sleep", lambda secs: None)
    monkeypatch.setattr(p, "_edit_module", lambda: ep)
    return p


def stub_edit_module(**funcs):
    """An edit_probes stand-in for the job tests: the real problems() and
    db_check_instructions(), plus whatever the test supplies."""
    ns = types.SimpleNamespace(problems=ep.problems, db_check_instructions=ep.db_check_instructions,
                               pending_path=ep.pending_path, tidy=lambda dry_run=False: [],
                               read_pending=lambda rec_dir: None)
    ns.__dict__.update(funcs)
    return ns


def summary_of(**extra):
    out = {"results": "/tmp/zz-edit-probes.json", "restarting": False, "ran": ["P-T1"],
           "needs_client": [], "failed": [], "cleanup": [], "left": []}
    out.update(extra)
    return out


def cbs(p, since=0):
    return [r["cb"] for r in p.journal if r["seq"] > since]


def last(p, cb):
    return [r for r in p.journal if r["cb"] == cb][-1]


def test_start_and_stop_records_carry_enabled_type_and_plain_props(plugin):
    t = Trig(5, "zz", enabled=True, props={"note": "a"})
    plugin.triggerStartProcessing(t)
    rec = last(plugin, "triggerStartProcessing")
    assert rec["id"] == 5 and rec["enabled"] is True and rec["pluginTypeId"] == "probeEvent"
    assert rec["pluginProps"] == {"note": "a"} and isinstance(rec["pluginProps"], dict)
    plugin.triggerStopProcessing(Trig(5, "zz", enabled=False, props={"note": "b"}))
    rec = last(plugin, "triggerStopProcessing")
    assert (rec["enabled"], rec["pluginProps"]) == (False, {"note": "b"})
    # a trigger class with no plugin type still journals, with None
    plugin.triggerStartProcessing(Trig(6, "var trigger", plugin=False))
    assert last(plugin, "triggerStartProcessing")["pluginTypeId"] is None
    json.dumps(list(plugin.journal)[-1])


def test_did_trigger_processing_property_change_returns_the_base_answer(plugin):
    old, new = Trig(5, "zz", props={"note": "a"}), Trig(5, "zz", props={"note": "b"})
    assert plugin.didTriggerProcessingPropertyChange(old, new) is True
    rec = last(plugin, "didTriggerProcessingPropertyChange")
    assert rec["result"] is True
    assert rec["props_diff"] == [["change", "note", "a", "b"]]
    assert plugin.didTriggerProcessingPropertyChange(old, Trig(5, "zz", props={"note": "a"})) is False


def test_nested_start_stop_lands_between_the_callback_and_its_return(plugin):
    seq = plugin.last_seq()
    plugin.triggerUpdated(Trig(5, "zz", props={"note": "a"}), Trig(5, "zz", props={"note": "b"}))
    assert cbs(plugin, seq) == ["triggerUpdated", "didTriggerProcessingPropertyChange",
                                "triggerStopProcessing", "triggerStartProcessing",
                                "triggerUpdated_return"]
    rec = [r for r in plugin.journal if r["seq"] > seq][0]
    assert rec["own"] is True and rec["old"]["pluginProps"] == {"note": "a"}
    assert rec["new"]["pluginProps"] == {"note": "b"} and rec["obj"]["name"] == "zz"
    seq = plugin.last_seq()
    plugin.triggerCreated(Trig(7, "zz2"))
    assert cbs(plugin, seq) == ["triggerCreated", "triggerStartProcessing", "triggerCreated_return"]
    seq = plugin.last_seq()
    plugin.triggerDeleted(Trig(7, "zz2"))
    assert cbs(plugin, seq) == ["triggerDeleted", "triggerStopProcessing", "triggerDeleted_return"]
    assert last(plugin, "triggerDeleted")["obj"]["name"] == "zz2"


@pytest.mark.parametrize("kind", ["variable", "schedule", "actionGroup", "controlPage"])
def test_every_collection_record_has_the_id_and_a_plain_dict(plugin, kind):
    old, new = Obj(3, "a", value="1"), Obj(3, "b", value="2")
    getattr(plugin, f"{kind}Created")(old)
    getattr(plugin, f"{kind}Updated")(old, new)
    getattr(plugin, f"{kind}Deleted")(new)
    created, updated, deleted = (last(plugin, f"{kind}{w}") for w in ("Created", "Updated", "Deleted"))
    for rec in (created, updated, deleted):
        assert rec["id"] == 3 and isinstance(rec["obj"], dict)
    assert updated["obj"]["name"] == "b"
    assert ["change", "name", "a", "b"] in updated["diff"]
    assert deleted["obj"]["name"] == "b"
    json.dumps(list(plugin.journal))


def test_startup_subscribes_to_every_collection_and_the_log_but_never_to_folders(plugin, monkeypatch):
    calls = []
    for coll in plugin.module.COLLECTIONS:
        monkeypatch.setattr(getattr(plugin.fake_mod, coll).folders, "subscribeToChanges",
                            lambda c=coll: calls.append(c))
    plugin.startup()
    assert calls == []
    assert not [r for r in plugin.journal if r["cb"] in ("subscribed_folders", "subscribe_failed")]
    # and nothing in the source subscribes to folders: no document names that call's callbacks
    with open(os.path.join(SP, "plugin.py"), encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                and n.attr == "subscribeToChanges" and isinstance(n.value, ast.Attribute)
                and n.value.attr == "folders"]


def test_unknown_names_raise_and_are_journalled_once_folder_like_ones_included(plugin):
    for name in ("folderCreated", "deviceFolderUpdated", "folder_deleted", "somethingElse"):
        for _ in range(2):
            with pytest.raises(AttributeError):
                getattr(plugin, name)
    misses = [r["name"] for r in plugin.journal if r["cb"] == "attr_miss"]
    assert misses == ["folderCreated", "deviceFolderUpdated", "folder_deleted", "somethingElse"]
    assert not hasattr(plugin, "__not_there__")
    assert not hasattr(plugin.module, "is_folder_callback_name")


def _run_job(plugin, job, **kwargs):
    plugin._start_edit_job(job, **kwargs)
    plugin._edit_thread.join(5)
    assert not plugin._edit_thread.is_alive()


def test_a_run_with_problems_ends_on_a_warning_and_a_clean_one_on_info(plugin, monkeypatch):
    bad = summary_of(run_failed="RuntimeError: folder create refused", left=["triggers zz_x"])
    monkeypatch.setattr(plugin, "_edit_module",
                        lambda: stub_edit_module(run=lambda *a, **k: bad))
    _run_job(plugin, "run", only="", restart=False)
    lines = plugin.logger.lines
    assert lines[0] == ("INFO", "probes started")
    assert lines[-1][0] == "WARNING"
    assert "the run stopped: RuntimeError: folder create refused" in lines[-1][1]
    assert "left behind: triggers zz_x" in lines[-1][1]
    assert plugin.probe_state["last"] == bad

    plugin.logger.lines.clear()
    good = summary_of(needs_client=["P-S6"], kept_for_db_check=["zzConformanceProbe_fixture_V3_group"])
    monkeypatch.setattr(plugin, "_edit_module",
                        lambda: stub_edit_module(run=lambda *a, **k: good))
    _run_job(plugin, "run", only="", restart=False)
    levels = [level for level, _m in plugin.logger.lines]
    assert "WARNING" not in levels
    assert plugin.logger.lines[1] == ("INFO", f"edit probes finished: {good}")
    assert "database check" in plugin.logger.lines[2][1]


def test_startup_tidies_what_a_dead_run_left_and_does_nothing_when_clean(plugin):
    plugin.startup()
    assert plugin._edit_thread is None
    assert not [r for r in plugin.journal if r["cb"] == "edit_tidy"]
    store = plugin.fake_store
    ep.make_fixtures(plugin)
    s5 = ep._find_by_name("schedules", ep.fixture_name("S5_repeat"))
    store.objs["schedules"][s5].enabled = True
    store.add("triggers", "zzConformanceProbe_edit_PT1_pe")
    store.add("devices", "House lamp", by="house")
    plugin.startup()
    plugin._edit_thread.join(5)
    assert store.objs["schedules"][s5].enabled is False
    assert ep._find_by_name("triggers", "zzConformanceProbe_edit_PT1_pe") is None
    assert ep._find_by_name("devices", "House lamp") is not None
    assert ("INFO", "probes started") in plugin.logger.lines
    assert [m for level, m in plugin.logger.lines if level == "WARNING" and "tidied" in m]
    assert plugin.probe_state == {"running": False, "last": plugin.probe_state["last"], "job": "tidy"}


def test_a_resume_that_fails_hands_the_run_to_abandon_pending(plugin, monkeypatch):
    calls = {}

    def resume_pending(p, rec_dir, pending, recorder_dir=None):
        raise RuntimeError("results unreadable")

    def abandon_pending(p, rec_dir, pending, reason, recorder_dir=None):
        calls["reason"] = reason
        return summary_of(ran=[], failed=["P-T9"], run_failed=f"resume failed: {reason}")
    monkeypatch.setattr(plugin, "_edit_module", lambda: stub_edit_module(
        read_pending=lambda rec_dir: {"t_restart": 1.0, "state": {}},
        resume_pending=resume_pending, abandon_pending=abandon_pending))
    plugin._resume_edit_probes()
    plugin._edit_thread.join(5)
    assert calls["reason"] == "RuntimeError: results unreadable"
    assert [m for level, m in plugin.logger.lines if level == "WARNING" and "resume failed" in m]
    assert plugin.probe_state["running"] is False


def test_remove_dialog_test_device_removes_the_u1_new_device_probe_too(plugin):
    store = plugin.fake_store
    for name in ("zzConformanceProbe_dialog", "zzConformanceProbe_dialog_new"):
        store.add("devices", name)
    store.add("devices", "House lamp", by="house")
    plugin.removeDialogDevice()
    names = {d.name for d in store.objs["devices"].values()}
    assert names == {"House lamp"}


def test_dialog_callbacks_keep_one_record_each_with_the_answer(plugin):
    seq = plugin.last_seq()
    plugin.getPrefsConfigUiValues()
    plugin.getDeviceConfigUiValues({"note": ""}, "probeCustom", 9)
    plugin.getEventConfigUiValues({"note": "a"}, "probeEvent", 11)
    assert cbs(plugin, seq) == ["getPrefsConfigUiValues", "getDeviceConfigUiValues",
                                "getEventConfigUiValues"]
    assert last(plugin, "getPrefsConfigUiValues")["returned"] == {"note": ""}
    assert last(plugin, "getDeviceConfigUiValues")["props"] == {"note": ""}
    assert last(plugin, "getEventConfigUiValues")["returned"] == [{"note": "a"}, {}]


def test_record_values_hands_the_values_back_unchanged(plugin):
    values = {"u1Menu": "", "u2Flag": True, "u2Menu": "0", "note": "x"}
    assert plugin.recordValues(values, "probeCustom", 9) is values
    rec = last(plugin, "recordValues")
    assert rec["values"] == values
    assert rec["types"] == {"u1Menu": "str", "u2Flag": "bool", "u2Menu": "str", "note": "str"}


def test_event_dialog_save_and_cancel_are_journalled(plugin):
    ok, vals = plugin.validateEventConfigUi({"note": "b"}, "probeEvent", 11)
    assert ok is True and vals == {"note": "b"}
    plugin.closedEventConfigUi({"note": "a"}, True, "probeEvent", 11)
    rec = last(plugin, "closedEventConfigUi")
    assert rec["cancelled"] is True and rec["values"] == {"note": "a"}
    assert last(plugin, "validateEventConfigUi")["values"] == {"note": "b"}


def test_the_fake_is_strict():
    """Every name the stand-in offers exists in the real module, so it cannot hide a call to
    something Indigo lacks."""
    mod, _store = fake_indigo.make_module()
    offered = []
    for name in vars(mod):
        if name.startswith("_"):
            continue
        offered.append(name)
        obj = getattr(mod, name)
        for attr in dir(obj):
            if attr.startswith("_") or isinstance(obj, type):
                continue
            if name in fake_indigo.KINDS and attr in ("folder", "folders"):
                for sub in dir(getattr(obj, attr)):
                    if not sub.startswith("_"):
                        offered.append(f"{name}.{attr}.{sub}")
            offered.append(f"{name}.{attr}")
    missing = sorted(n for n in offered if not indigo_surface.has(n))
    assert missing == []
    base = {n for n in vars(fake_indigo.FakePluginBase) if not n.startswith("_")}
    assert base - indigo_surface.class_members("PluginBase") == set()
    for fake_cls, real in ((fake_indigo.PluginInfo, "PluginInfo"), (fake_indigo.Folder, "Folder"),
                           (fake_indigo.ServerInfo, "ServerInfo")):
        names = {n for n in vars(fake_cls) if not n.startswith("_")}
        assert names - indigo_surface.class_members(real) == set(), real


def test_every_indigo_name_plugin_py_uses_exists():
    path = os.path.join(SP, "plugin.py")
    missing = sorted(c for c in indigo_surface.chains_in_source(path) if not indigo_surface.has(c))
    assert missing == []
