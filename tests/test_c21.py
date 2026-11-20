#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_c21.py
# Description: Probe C21 in the Conformance plugin (c21.py), run against
#              tests/fake_indigo.py with made-up devices, a scripted Z-Wave side and a fake
#              clock: the five menu items and actions; the refusals (a run already open, no run
#              open, Z-Wave enabled or disabled at the wrong time, a device gone); step 2 calls
#              only the harmless senders; read before writing (equal: one Set of the same value;
#              different, no report or no stored value: no Set); the meter reset only on a zero
#              total; no device but the two chosen is ever touched; User Code and Security frames never
#              journalled anywhere; the 30-minute close; the report and journal written 0600;
#              and, across a restart, Indigo's Z-Wave debug flags read as booleans with a
#              made-up network key in a made-up prefs file never reaching any output.
#              1.1: the review's findings: frames that can carry a door code without being
#              User Code or Security (Notification, Transport Service, Security 2, Door Lock
#              Logging, Entry Control, User Credential) and every frame to or from a lock's
#              node; lines naming a lock, other sources during a step, and codes in any byte
#              form; the meter read before the reset; the guards of step 3 nobody had watched
#              fail; an unreadable frame's shape; no frames at all said plainly; a step marked
#              done before it sends; C21 4 while a step runs; no "probes started"; one stop
#              event per sampler; a quiet second close; SEND_DATA callbacks not read as commands.
#              2.0 (Conformance 0.2.0): the two devices are chosen at C21 1 (open_run passes
#              the choice; test_c21_choice.py has the dialog itself), every name and node is
#              made up, and a lock's frames are kept with the payload masked, not dropped.
# Author:      CliveS & Claude Opus 5.5
# Date:        19-11-2026 10:10 GMT; 19-11-2026 10:31 GMT the review's findings;
#              20-11-2026 15:10 GMT 2.0 the chosen devices; 20-11-2026 18:30 GMT 2.1 the
#              report's summary is "summary" and C21 5 logs it after the report's path, the
#              meter plug's base time is made up
# Version:     2.1

import base64
import importlib.util
import json
import os
import stat
import sys
import threading
import time
import types
import xml.etree.ElementTree as ET

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SP = os.path.join(REPO, "Conformance.indigoPlugin", "Contents", "Server Plugin")
if SP not in sys.path:
    sys.path.insert(0, SP)
sys.path.insert(0, HERE)

import c21                  # noqa: E402
import fake_indigo          # noqa: E402
import indigo_surface       # noqa: E402

PLUGIN_ID = "com.clives.indigoplugin.conformance"
DIMMER = "Test Dimmer"
PLUG = "Test Meter Plug"

# A made-up S0 key and Home ID, for the prefs file the restart step reads. Neither is a real
# one: they exist only to prove that no form of what sits beside the flags gets out.
FAKE_KEY = [0xA7, 0x3C, 0xE1, 0x5B, 0x92, 0x0F, 0xD4, 0x68,
            0x2B, 0xF3, 0x71, 0xC6, 0x19, 0x8E, 0x45, 0xBA]
FAKE_HOME = "5EC0DE77"


# ------------------------------------------------------------------------------------------
# Frames
# ------------------------------------------------------------------------------------------

def _checksum(frame):
    chk = 0xFF
    for b in frame[1:]:
        chk ^= b
    return chk


def incoming(node, cmd):
    """A Serial API APPLICATION_COMMAND_HANDLER frame from node carrying cmd."""
    frame = [0x01, 0, 0x00, 0x04, 0x00, node, len(cmd)] + list(cmd)
    frame[1] = len(frame) - 1
    return frame + [_checksum(frame)]


def outgoing(node, cmd):
    """A Serial API SEND_DATA frame to node carrying cmd (tx options 0x25, callback 0x0A)."""
    frame = [0x01, 0, 0x00, 0x13, node, len(cmd)] + list(cmd) + [0x25, 0x0A]
    frame[1] = len(frame) - 1
    return frame + [_checksum(frame)]


# ------------------------------------------------------------------------------------------
# Fixtures
# ------------------------------------------------------------------------------------------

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

    def exception(self, exc):
        self.lines.append(("EXCEPTION", str(exc)))


class World:
    """The fake house, the plugin and the scripted radio, on a fake clock."""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.mod, self.store = fake_indigo.make_module()
        monkeypatch.setitem(sys.modules, "indigo", self.mod)
        monkeypatch.setattr(c21, "indigo", self.mod)
        self.rec_dir = str(tmp_path / "plugin-recordings")
        self.store.install_folder = str(tmp_path / "Indigo 2025.2")
        self.now = [1_800_000_000.0]
        self.report_value = 2          # what node 21 says parameter 1 is
        self.report_size = 1
        self.answer_config_get = True
        # What node 70 answers a Meter Get with: an electric kWh report of 0.00, or None for
        # no answer at all.
        self.meter_answer = [0x32, 0x02, 0x01, 0x41, 0x00, 0x00, 0x00]
        self.spawned = []
        self.ids = self._house()
        self.mod.zwave._radio = self.radio
        self.plugin = self.new_plugin()

    def _house(self):
        add = self.store.add
        ids = {}
        F = fake_indigo
        ids["dimmer"] = add("devices", DIMMER, cls=F.DimmerDevice, address="21", protocol=500,
                             ownerProps={"zwConfigVals": {"p1": 2, "p2": 99},
                                         "zwConfigValsStr": "20:1 1:2 2:99"},
                             globalProps={}, states={"onOffState": False}).id
        ids["switch2"] = add("devices", ".Test Dimmer - Switch 2 - NOT USED",
                             address="21", protocol=500, ownerProps={}, states={}).id
        ids["plug"] = add("devices", PLUG, cls=F.RelayDevice, address="70", protocol=500,
                          ownerProps={},
                          states={"accumEnergyTotal": 0.0, "accumEnergyTimeDelta": 0,
                                  "curEnergyLevel": 0.0},
                          energyAccumTotal=0.0, energyAccumTimeDelta=0,
                          energyAccumBaseTime=700000000).id
        ids["other_plug"] = add("devices", "Spare Meter Plug", cls=F.RelayDevice, address="71",
                                protocol=500, ownerProps={},
                                states={"accumEnergyTotal": 0.0}, energyAccumTotal=0.0).id
        ids["not_zwave"] = add("devices", "Test Dimmer (plugin copy)", cls=F.DimmerDevice,
                               address="21", protocol=999, ownerProps={}, states={}).id
        ids["lock"] = add("devices", "Test Lock", cls=F.RelayDevice, address="62", protocol=500,
                          deviceTypeId="zwLockType",
                          ownerProps={"IsLockSubType": True, "zwClassCmdBase": 98},
                          states={"onOffState": True}).id
        self.store.ops.clear()
        return ids

    def new_plugin(self):
        spec = importlib.util.spec_from_file_location("conformance_plugin_c21_under_test",
                                                      os.path.join(SP, "plugin.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.monkeypatch.setattr(module, "REC_DIR", self.rec_dir)
        p = module.Plugin(PLUGIN_ID, "Conformance", "0.1.9", {"note": ""})
        p.logger = Logger()
        # start-up's other jobs (the edit and automation probes) are not C21's business here
        p._resume_edit_probes = lambda: None
        p._resume_automation_probes = lambda: None
        r = p.c21
        r.clock = lambda: self.now[0]
        r.sleep = self.advance
        r.wait_event = lambda event, seconds: event.is_set() or (self.advance(seconds) or
                                                                 event.is_set())
        r.call_timeout = None
        r.spawn = self.spawn
        return p

    def advance(self, seconds):
        self.now[0] += seconds

    def spawn(self, target, name):
        """Steps run in line; the sampler is not started (the tests call sample_once)."""
        self.spawned.append(name)
        if "sampler" not in name:
            target()
        return None

    @property
    def runner(self):
        return self.plugin.c21

    def set_enabled(self, value):
        self.mod.zwave._enabled = value

    def radio(self, name, kwargs):
        """What the scripted Z-Wave side answers. A Configuration Get to node 21 is answered
        with a 70 06 report through the plugin's own callback, as Indigo would hand it on."""
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x70, 0x05, 0x01]:
            if self.answer_config_get:
                value = list(self.report_value.to_bytes(self.report_size, "big", signed=True))
                frame = incoming(21, [0x70, 0x06, 0x01, self.report_size] + value)
                self.plugin.zwaveCommandReceived({"bytes": frame, "nodeId": 21,
                                                  "endpoint": None})
            return {"Success": True, "TimeDelta": 40}
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x32, 0x01, 0x00]:
            if self.meter_answer is not None and \
                    getattr(kwargs.get("device"), "id", None) == self.ids["plug"]:
                self.plugin.zwaveCommandReceived({"bytes": incoming(70, self.meter_answer),
                                                  "nodeId": 70, "endpoint": None})
            return {"Success": True, "TimeDelta": 35}
        if name == "sendRaw":
            return {"Success": True, "TimeDelta": 30} if kwargs.get("waitUntilAck") else None
        if name == "sendConfigParm":
            return {"Success": True, "TimeDelta": 50}
        if name == "ping":
            return {"Success": True, "TimeDelta": 25}
        return None

    def calls(self, name=None):
        return [c for c in self.mod.zwave._calls if name is None or c[0] == name]

    def records(self, kind=None):
        return [r for r in self.runner.records if kind is None or r.get("kind") == kind]

    def output_text(self, only_c21=True):
        """The C21 files in the recordings folder (with only_c21 False, every file there, the
        day journal included), and every line the plugin logged."""
        texts = []
        for name in sorted(os.listdir(self.rec_dir)):
            if only_c21 and not name.startswith("c21-"):
                continue
            with open(os.path.join(self.rec_dir, name), encoding="utf-8", errors="replace") as fh:
                texts.append(fh.read())
        texts.append(json.dumps(self.plugin.logger.lines))
        return "\n".join(texts)


@pytest.fixture
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def choose(w, sender="dimmer", plug="plug"):
    """C21 1's settings as an action carries them: device ids as text, or "none"."""
    return types.SimpleNamespace(props={
        "c21Sender": "" if sender is None else str(w.ids.get(sender, sender)),
        "c21Plug": "none" if plug is None else str(w.ids.get(plug, plug))})


def open_run(w):
    res = w.plugin.c21StartAction(choose(w))
    assert res["started"] is True, res
    return res


def warnings(w):
    return [m for lvl, m in w.plugin.logger.lines if lvl == "WARNING"]


# ------------------------------------------------------------------------------------------
# The menu and the actions
# ------------------------------------------------------------------------------------------

NAMES = {"c21Start": "C21 1: start watching", "c21Disabled": "C21 2: senders while disabled",
         "c21Enabled": "C21 3: sends while enabled", "c21Restart": "C21 4: before a restart",
         "c21Finish": "C21 5: finish and write the report"}


def test_five_menu_items_and_five_visible_actions_of_the_same_names(w):
    menu = {m.get("id"): m for m in ET.parse(os.path.join(SP, "MenuItems.xml")).getroot()}
    actions = {a.get("id"): a for a in ET.parse(os.path.join(SP, "Actions.xml")).getroot()}
    assert set(NAMES) <= set(menu) and set(NAMES) <= set(actions)
    for item_id, name in NAMES.items():
        assert menu[item_id].findtext("Name") == name
        assert menu[item_id].findtext("CallbackMethod") == f"{item_id}Menu"
        assert actions[item_id].findtext("Name") == name
        assert actions[item_id].findtext("CallbackMethod") == f"{item_id}Action"
        # visible, so a person can put it in an action group
        assert actions[item_id].get("uiPath") is None
        assert callable(getattr(w.plugin, f"{item_id}Menu", None))
        assert callable(getattr(w.plugin, f"{item_id}Action", None))
    assert list(menu)[-1] == "showPluginInfo"


# ------------------------------------------------------------------------------------------
# Refusals
# ------------------------------------------------------------------------------------------

def test_a_second_start_is_refused_while_a_run_is_open(w):
    open_run(w)
    res = w.plugin.c21StartAction()
    assert res["started"] is False and "already open" in res["reason"]
    assert len(w.records("opened")) == 1
    assert any("C21 1 refused" in m for m in warnings(w))


def test_start_is_refused_naming_the_device_when_a_chosen_one_is_gone(w):
    gone = w.ids["plug"]
    w.store.delete("devices", gone)
    res = w.plugin.c21StartAction(choose(w))
    assert res["started"] is False and f"no device with id {gone}" in res["reason"]
    assert w.runner.run is None
    assert not os.path.exists(os.path.join(w.rec_dir, c21.OPEN_NAME))


@pytest.mark.parametrize("change, words", [({"address": ""}, "no Z-Wave node number"),
                                           ({"protocol": 999}, "not a Z-Wave device")])
def test_a_chosen_device_with_no_node_or_the_wrong_protocol_is_refused(w, change, words):
    w.store.change("devices", w.ids["dimmer"], **change)
    res = w.plugin.c21StartAction(choose(w))
    assert res["started"] is False and f'"{DIMMER}"' in res["reason"] and words in res["reason"]
    assert w.runner.run is None


@pytest.mark.parametrize("action", ["c21DisabledAction", "c21EnabledAction",
                                    "c21RestartAction", "c21FinishAction"])
@pytest.mark.parametrize("enabled", [True, False])
def test_every_later_step_is_refused_with_no_run_open(w, action, enabled):
    w.set_enabled(enabled)
    res = getattr(w.plugin, action)()
    assert res["started"] is False and "no run is open" in res["reason"]
    assert w.calls() == [] and w.store.ops == []


def test_step_2_is_refused_while_z_wave_is_enabled(w):
    open_run(w)
    w.set_enabled(True)
    res = w.plugin.c21DisabledAction()
    assert res["started"] is False and "isEnabled() is true" in res["reason"]
    assert w.calls() == []


def test_step_3_is_refused_while_z_wave_is_disabled(w):
    open_run(w)
    w.set_enabled(False)
    res = w.plugin.c21EnabledAction()
    assert res["started"] is False and "isEnabled() is false" in res["reason"]
    assert w.calls() == []


def test_a_step_is_refused_when_is_enabled_cannot_be_read(w):
    open_run(w)

    def broken():
        raise RuntimeError("interface gone")
    w.set_enabled(broken)
    for action in ("c21DisabledAction", "c21EnabledAction"):
        res = getattr(w.plugin, action)()
        assert res["started"] is False and "unreadable" in res["reason"]
    assert w.calls() == []


def test_steps_2_and_3_run_once_per_run(w):
    open_run(w)
    w.set_enabled(False)
    assert w.plugin.c21DisabledAction()["started"] is True
    n = len(w.calls())
    res = w.plugin.c21DisabledAction()
    assert res["started"] is False and "already run" in res["reason"]
    assert len(w.calls()) == n


def test_finish_is_refused_while_a_step_runs(w):
    open_run(w)
    w.runner.busy = "3"
    res = w.plugin.c21FinishAction()
    assert res.get("started") is False and "still running" in res.get("reason", "")
    assert w.runner.run is not None


# ------------------------------------------------------------------------------------------
# Step 2: the senders while disabled
# ------------------------------------------------------------------------------------------

def test_step_2_calls_only_the_four_harmless_senders_once_each(w):
    open_run(w)
    w.set_enabled(False)

    def radio(name, kwargs):
        if name == "exitInclusionExclusionMode":
            raise RuntimeError("Z-Wave interface is not enabled")
        return None
    w.mod.zwave._radio = radio
    assert w.plugin.c21DisabledAction()["started"] is True
    names = [c[0] for c in w.calls()]
    assert names == ["sendRaw", "sendConfigParm", "exitInclusionExclusionMode",
                     "stopNetworkOptimize"]
    raw = w.calls("sendRaw")[0][1]
    assert raw["device"].id == w.ids["dimmer"] and raw["cmdBytes"] == [0x20, 0x02]
    cfg = w.calls("sendConfigParm")[0][1]
    assert (cfg["nodeId"], cfg["paramIndex"], cfg["paramValue"]) == (21, 1, 2)
    calls = w.records("call")
    assert [c["function"] for c in calls] == names
    raised = [c for c in calls if "raised" in c]
    assert raised == [calls[2]]
    assert raised[0]["raised"] == {"type": "RuntimeError",
                                   "message": "Z-Wave interface is not enabled"}
    assert all(c["enabled_before"] is False for c in calls)
    # each call is followed by its 3 s window before the next
    assert all(b["t_call"] - a["t_return"] >= c21.AFTER_SECONDS for a, b in zip(calls, calls[1:]))
    listed = next(r for r in w.records("note") if r["text"] == "senders")["senders"]
    assert {s["name"] for s in listed} == indigo_surface.class_members("ZWaveInterface") - {
        "__init__", "isEnabled", "subscribeToIncoming", "subscribeToOutgoing"}


def test_a_sender_that_never_answers_is_left_behind_and_the_rest_go_on(w):
    open_run(w)
    w.set_enabled(False)
    w.runner.call_timeout = 0.2
    release = threading.Event()

    def radio(name, kwargs):
        if name == "sendRaw":
            release.wait(5)
            return {"Success": False}
        return None
    w.mod.zwave._radio = radio
    w.plugin.c21DisabledAction()
    calls = w.records("call")
    assert [c["function"] for c in calls] == ["sendRaw", "sendConfigParm",
                                              "exitInclusionExclusionMode", "stopNetworkOptimize"]
    assert calls[0].get("timed_out") is True and "returned" not in calls[0]
    release.set()
    deadline = time.time() + 5
    while not w.records("late_return") and time.time() < deadline:
        time.sleep(0.02)
    late = w.records("late_return")
    assert len(late) == 1 and late[0]["returned"] == {"Success": False}


def test_step_2_never_calls_a_network_changing_sender(w):
    open_run(w)
    w.set_enabled(False)
    w.plugin.c21DisabledAction()
    names = {c[0] for c in w.calls()}
    assert not names & {"enterInclusionMode", "enterExclusionMode", "startNetworkOptimize"}


def test_step_2_stops_when_z_wave_comes_back_on(w):
    open_run(w)
    reads = iter([False, False, True])
    w.set_enabled(lambda: next(reads, True))
    w.plugin.c21DisabledAction()
    assert [c[0] for c in w.calls()] == ["sendRaw"]
    assert any("no longer false" in r["text"] for r in w.records("note"))


def test_step_2_sends_no_config_value_it_does_not_know(w):
    w.store.change("devices", w.ids["dimmer"], ownerProps={})
    open_run(w)
    w.set_enabled(False)
    w.plugin.c21DisabledAction()
    assert w.calls("sendConfigParm") == []


# ------------------------------------------------------------------------------------------
# Step 3: the sends while enabled
# ------------------------------------------------------------------------------------------

def run_step_3(w):
    open_run(w)
    w.set_enabled(True)
    res = w.plugin.c21EnabledAction()
    assert res["started"] is True, res


def test_step_3_sends_four_basic_gets_with_each_send_mode_and_ack(w):
    run_step_3(w)
    gets = [c[1] for c in w.calls("sendRaw") if c[1]["cmdBytes"] == [0x20, 0x02]]
    assert [(g["sendMode"], g["waitUntilAck"]) for g in gets] == [(0, True), (0, False),
                                                                   (1, True), (1, False)]
    assert all(g["device"].id == w.ids["dimmer"] for g in gets)
    returns = [c.get("returned") for c in w.records("call") if c["call"].startswith("Basic Get")]
    assert returns == [{"Success": True, "TimeDelta": 30}, None,
                       {"Success": True, "TimeDelta": 30}, None]


def test_read_before_writing_equal_values_send_one_set_of_the_same_value(w):
    run_step_3(w)
    sets = w.calls("sendConfigParm")
    assert len(sets) == 1
    s = sets[0][1]
    assert (s["nodeId"], s["paramIndex"], s["paramSize"], s["paramValue"]) == (21, 1, 1, 2)
    names = [c[0] for c in w.calls()]
    before = w.calls()[names.index("sendConfigParm") - 1]
    assert before[0] == "sendRaw" and before[1]["cmdBytes"] == [0x70, 0x05, 0x01]
    read = w.records("config_read")[0]
    assert (read["reported"], read["stored"], read["reported_size"]) == (2, 2, 1)
    assert read["stored_from"] == "ownerProps.zwConfigVals.p1"


def test_read_before_writing_uses_the_size_the_device_reports(w):
    w.report_size = 2
    run_step_3(w)
    assert w.calls("sendConfigParm")[0][1]["paramSize"] == 2


def test_read_before_writing_different_values_send_no_set(w):
    w.report_value = 5
    run_step_3(w)
    assert w.calls("sendConfigParm") == []
    read = w.records("config_read")[0]
    assert read["reported"] == 5 and read["stored"] == 2
    assert "reports 5" in read["why_no_set"] and "stores 2" in read["why_no_set"]


def test_read_before_writing_no_report_sends_no_set(w):
    w.answer_config_get = False
    run_step_3(w)
    assert w.calls("sendConfigParm") == []
    assert "no 70 06 report" in w.records("config_read")[0]["why_no_set"]


def test_read_before_writing_with_no_stored_value_sends_no_set(w):
    w.store.change("devices", w.ids["dimmer"], ownerProps={"zwConfigVals": {"p2": 99}})
    run_step_3(w)
    assert w.calls("sendConfigParm") == []
    assert "not known" in w.records("config_read")[0]["why_no_set"]


def test_read_before_writing_stored_sources_that_disagree_send_no_set(w):
    w.store.change("devices", w.ids["dimmer"],
                   ownerProps={"zwConfigVals": {"p1": 2}, "zwConfigValsStr": "1:3"})
    run_step_3(w)
    assert w.calls("sendConfigParm") == []


def test_a_config_report_from_another_node_is_not_taken(w):
    open_run(w)
    w.set_enabled(True)

    def radio(name, kwargs):
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x70, 0x05, 0x01]:
            w.plugin.zwaveCommandReceived({"bytes": incoming(158, [0x70, 0x06, 0x01, 0x01, 0x02])})
            return {"Success": True, "TimeDelta": 40}
        return World.radio(w, name, kwargs)
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    assert w.calls("sendConfigParm") == []
    assert "no 70 06 report" in w.records("config_read")[0]["why_no_set"]


def test_the_meter_reset_goes_to_the_plug_when_its_total_is_zero(w):
    run_step_3(w)
    resets = w.calls("resetEnergyAccumTotal")
    assert resets == [("resetEnergyAccumTotal", {"device": w.ids["plug"],
                                                 "updateStatesOnly": False})]
    assert len(w.records("reset_done")) == 1


@pytest.mark.parametrize("total", [1.25, 0.001, "0.0", None, True])
def test_the_meter_reset_is_skipped_unless_the_total_reads_zero(w, total):
    states = {"accumEnergyTimeDelta": 0}
    if total is not None:
        states["accumEnergyTotal"] = total
    w.store.change("devices", w.ids["plug"], states=states)
    run_step_3(w)
    assert w.calls("resetEnergyAccumTotal") == []
    skipped = w.records("reset_skipped")[0]
    assert skipped["accumEnergyTotal"] == ("absent" if total is None else repr(total))


def test_ping_and_beep_go_to_the_dimmer(w):
    run_step_3(w)
    assert ("ping", "devices", w.ids["dimmer"]) in w.store.ops
    assert ("beep", "devices", w.ids["dimmer"]) in w.store.ops


def test_no_device_but_the_two_named_is_ever_touched(w):
    open_run(w)
    w.set_enabled(False)
    w.plugin.c21DisabledAction()
    w.set_enabled(True)
    w.plugin.c21EnabledAction()
    allowed = {w.ids["dimmer"], w.ids["plug"], 21, None}
    touched = {op[2] for op in w.store.ops}
    assert touched <= allowed, touched
    for _name, kwargs in w.calls():
        dev = kwargs.get("device")
        assert getattr(dev, "id", dev) in (None, w.ids["dimmer"], w.ids["plug"])
        assert kwargs.get("nodeId") in (None, 21)


def test_a_step_stops_when_a_device_is_gone(w):
    open_run(w)
    w.store.delete("devices", w.ids["dimmer"])
    w.set_enabled(True)
    w.plugin.c21EnabledAction()
    assert w.calls() == []
    assert any(f'"{DIMMER}"' in r["text"] for r in w.records("note"))


def test_frames_and_lines_after_a_call_are_kept_with_it(w):
    open_run(w)
    w.set_enabled(True)

    def radio(name, kwargs):
        if name == "ping":
            w.plugin.eventLogLineReceived({"Message": 'sent "Test Dimmer" ping',
                                           "TypeStr": "Z-Wave", "TypeVal": 8})
        return World.radio(w, name, kwargs)
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    path = w.plugin.c21FinishAction()["report"]
    with open(path, encoding="utf-8") as fh:
        report = json.load(fh)
    step3 = next(s for s in report["steps"] if s["step"] == "3")
    ping = next(r for r in step3["records"] if r.get("call") == "ping")
    assert [x["message"] for x in ping["after"] if x["kind"] == "line"] == \
        ['sent "Test Dimmer" ping']
    get = next(r for r in step3["records"] if r.get("call") == "Configuration Get")
    assert any(x.get("command") == "70 06 01 01 02" for x in get["after"])
    beep = next(r for r in step3["records"] if r.get("call") == "beep")
    assert not [x for x in beep["after"] if x["kind"] == "line"]


# ------------------------------------------------------------------------------------------
# Frames: kept with what they carry, User Code and Security never journalled
# ------------------------------------------------------------------------------------------

def test_a_frame_is_journalled_with_time_direction_node_endpoint_and_bytes(w):
    open_run(w)
    frame = incoming(21, [0x26, 0x03, 0x63])       # a Multilevel report whose level is 0x63
    w.plugin.zwaveCommandReceived({"bytes": frame, "nodeId": 21, "endpoint": 1})
    w.plugin.zwaveCommandSent({"bytes": outgoing(21, [0x20, 0x02]), "nodeId": 21,
                               "endpoint": None})
    got = w.records("frame")
    assert [(f["dir"], f["node"], f["endpoint"]) for f in got] == [("in", 21, 1),
                                                                   ("out", 21, None)]
    assert got[0]["bytes"] == frame and got[0]["command"] == "26 03 63"
    assert all(isinstance(f["t"], float) for f in got)


SECRET_FRAMES = [
    ("in", incoming(62, [0x63, 0x03, 0x01, 0x01, 0x31, 0x32, 0x33, 0x34])),
    ("out", outgoing(62, [0x63, 0x01, 0x02, 0x01, 0x33, 0x35, 0x37, 0x39])),
    ("in", incoming(62, [0x98, 0x81, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88])),
    ("out", outgoing(62, [0x98, 0x40])),
    ("in", incoming(41, [0x60, 0x0D, 0x01, 0x00, 0x63, 0x03, 0x01, 0x01, 0x39])),
    ("in", incoming(41, [0x6C, 0x01, 0x05, 0x04, 0x63, 0x01, 0x02, 0x03])),
    ("in", incoming(41, [0x56, 0x01, 0x98, 0x81, 0x01, 0xAB, 0xCD])),
    ("in", incoming(41, [0x8F, 0x01, 0x02, 0x02, 0x20, 0x02, 0x03, 0x63, 0x02, 0x05])),
    ("out", [0x63, 0x01, 0x03, 0x01, 0x34, 0x34, 0x34, 0x34]),       # bare, no framing
    ("out", "63 01 04 01 35 35 35 35"),                               # as a hex string
    ("in", [0x01, 0x09, 0x00, 0x04, 0x00, 62, 0x09, 0x98, 0x81]),     # length runs past the end
]


def test_user_code_and_security_frames_are_never_journalled_anywhere(w):
    open_run(w)
    for direction, frame in SECRET_FRAMES:
        cb = w.plugin.zwaveCommandReceived if direction == "in" else w.plugin.zwaveCommandSent
        cb({"bytes": frame, "nodeId": 62, "endpoint": None})
    # a device that is not a lock, so the line is kept and its bytes masked
    w.plugin.eventLogLineReceived({"Message": 'sent "Test Keypad" raw command [63 01 02 01 '
                                              '35 36 37 38]', "TypeStr": "Z-Wave", "TypeVal": 8})
    w.plugin.zwaveCommandReceived({"bytes": incoming(21, [0x20, 0x03, 0x00]), "nodeId": 21,
                                   "endpoint": None})
    path = w.plugin.c21FinishAction()["report"]
    assert [f.get("command") for f in w.records("frame")] == ["20 03 00"]
    assert sum(w.runner.dropped.values()) == len(SECRET_FRAMES)
    text = w.output_text()
    flat = "".join(text.split())
    for code in ("31 32 33 34", "35 36 37 38", "34 34 34 34", "35 35 35 35", "11 22 33 44",
                 "98 40", "98 81"):
        values = [int(x, 16) for x in code.split()]
        assert code not in text and code.replace(" ", "") not in flat, code
        assert ",".join(str(v) for v in values) not in flat, code
    with open(path, encoding="utf-8") as fh:
        report = json.load(fh)
    assert sum(report["dropped"].values()) == len(SECRET_FRAMES)
    assert report["lines"][-1]["message"] == 'sent "Test Keypad" raw command [**]'
    # and no frame reaches the plugin's day journal at all
    assert not [r for r in w.plugin.journal if "bytes" in r or str(r["cb"]).startswith("zwave")]


def test_frames_outside_a_run_go_nowhere(w):
    w.plugin.zwaveCommandReceived({"bytes": incoming(21, [0x20, 0x03, 0x00])})
    assert w.runner.records == [] and not os.path.exists(w.rec_dir + "/c21-open.json")


def test_a_frame_that_cannot_be_read_never_raises(w):
    open_run(w)
    for cmd in (None, 5, {"bytes": object()}, {"bytes": [300, 1]}, {}, {"bytes": [True]}):
        w.plugin.zwaveCommandReceived(cmd)
        w.plugin.zwaveCommandSent(cmd)
    assert w.records("frame") == []


def test_only_z_wave_and_conformance_lines_are_journalled(w):
    open_run(w)
    for src in ("Z-Wave", "Z-Wave Error", "Conformance", "Z-Wave Lock Manager", "Indigo Server",
                "Error"):
        w.plugin.eventLogLineReceived({"Message": f"from {src}", "TypeStr": src, "TypeVal": 8})
    got = [r["message"] for r in w.records("line")]
    assert "from Z-Wave" in got and "from Z-Wave Error" in got and "from Conformance" in got
    assert not {"from Z-Wave Lock Manager", "from Indigo Server", "from Error"} & set(got)


def test_indigo_s_lines_are_kept_while_a_step_runs_and_lock_manager_s_never(w):
    open_run(w)
    w.set_enabled(False)

    def radio(name, kwargs):
        if name == "sendRaw":
            for src in ("Error", "Indigo Server", "Z-Wave Lock Manager"):
                w.plugin.eventLogLineReceived({"Message": f"during, {src}", "TypeStr": src,
                                               "TypeVal": 1})
        return None
    w.mod.zwave._radio = radio
    w.plugin.c21DisabledAction()
    w.plugin.eventLogLineReceived({"Message": "after, Error", "TypeStr": "Error", "TypeVal": 1})
    got = [r["message"] for r in w.records("line")]
    assert got == ["during, Error", "during, Indigo Server"]


def test_frame_callbacks_take_whatever_indigo_passes(w):
    open_run(w)
    raised = []
    for call in (lambda: w.plugin.zwaveCommandReceived({"bytes": incoming(21, [0x20, 0x03, 0x00])},
                                                       7, flag=True),
                 lambda: w.plugin.zwaveCommandSent()):
        try:
            call()
        except Exception as exc:
            raised.append(type(exc).__name__)
    assert raised == []
    assert w.records("frame")[0]["extra"] == {"args": ["int"], "kwargs": ["flag"]}


def test_frame_verdict_and_masking_units():
    keep = c21.frame_verdict(incoming(21, [0x70, 0x06, 0x01, 0x01, 0x02]))
    assert keep[0] == "keep" and keep[1] == 21 and keep[2] == [0x70, 0x06, 0x01, 0x01, 0x02]
    assert c21.frame_verdict([0x05, 0x06, 0x07])[0] == "keep"          # unparsed, harmless
    for _d, frame in SECRET_FRAMES:
        assert c21.frame_verdict(frame)[0] == "drop", frame
    assert c21.mask_line("raw command [70 05 01]") == ("raw command [70 05 01]", 0)
    assert c21.mask_line("bytes 0x98, 0x40 sent") == ("bytes ** sent", 1)
    assert c21.config_report([0x60, 0x0D, 0x00, 0x01, 0x70, 0x06, 0x01, 0x02, 0xFF, 0xFE]) == \
        (2, -2)


def test_zwave_named_callbacks_indigo_looks_for_are_noted(w):
    open_run(w)
    with pytest.raises(AttributeError):
        w.plugin.zwaveCommandSentRaw
    with pytest.raises(AttributeError):
        w.plugin.someOtherHook
    assert [r["name"] for r in w.records("callback_asked")] == ["zwaveCommandSentRaw"]


# ------------------------------------------------------------------------------------------
# isEnabled() timeline and the 30-minute close
# ------------------------------------------------------------------------------------------

def test_is_enabled_changes_are_journalled_once_each(w):
    open_run(w)
    for value in (True, True, False, False, False, True):
        w.set_enabled(value)
        w.runner.sample_once()
        w.advance(c21.SAMPLE_SECONDS)
    assert [r["enabled"] for r in w.records("enabled")] == [True, False, True]


def test_the_run_closes_itself_after_thirty_minutes(w):
    open_run(w)
    w.advance(c21.HOLD_SECONDS - 1)
    w.runner.sample_once()
    assert w.runner.run is not None
    w.advance(1)
    w.runner.sample_once()
    assert w.runner.run is None
    reports = [n for n in os.listdir(w.rec_dir) if n.startswith("c21-") and n.endswith(".json")
               and n != c21.OPEN_NAME]
    assert len(reports) == 1
    with open(os.path.join(w.rec_dir, reports[0]), encoding="utf-8") as fh:
        assert json.load(fh)["closed_because"] == "the 30 minutes were up"
    assert not os.path.exists(os.path.join(w.rec_dir, c21.OPEN_NAME))


def test_a_close_that_falls_due_during_a_step_waits_for_it(w):
    open_run(w)
    w.set_enabled(True)
    seen = []

    def radio(name, kwargs):
        if name == "ping":                      # the sampler finds the time up mid-step
            w.advance(c21.HOLD_SECONDS)
            w.runner.sample_once()
            seen.append(w.runner.run is not None)
        return World.radio(w, name, kwargs)
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    assert seen == [True]                       # not closed under the running step
    assert w.runner.run is None                 # closed as the step ended
    assert len(w.calls("resetEnergyAccumTotal")) == 1     # the step ran to its end first


def test_the_sampler_thread_closes_the_run_on_its_own(w, monkeypatch):
    monkeypatch.setattr(c21, "HOLD_SECONDS", 0.4)
    monkeypatch.setattr(c21, "SAMPLE_SECONDS", 0.02)
    r = w.runner
    r.clock, r.spawn = time.time, r._spawn_thread
    open_run(w)

    def written():
        return any(m.startswith("C21 report written to ") for _lvl, m in list(w.plugin.logger.lines))
    deadline = time.time() + 5
    while not written() and time.time() < deadline:      # the run closes, then the report
        time.sleep(0.02)
    assert r.run is None
    assert written()


def test_the_report_journal_and_open_run_files_are_private(w):
    open_run(w)
    open_file = os.path.join(w.rec_dir, c21.OPEN_NAME)
    journal = w.runner._journal_path()
    for path in (open_file, journal):
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600, path
    w.set_enabled(False)
    w.plugin.c21DisabledAction()
    path = w.plugin.c21FinishAction()["report"]
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert os.path.dirname(path) == w.rec_dir
    assert os.path.basename(path) == os.path.basename(journal).replace("-journal.jsonl", ".json")
    with open(path, encoding="utf-8") as fh:
        report = json.load(fh)
    assert report["summary"].startswith("C21: ") and path in report["summary"]
    info = [m for lvl, m in w.plugin.logger.lines if lvl == "INFO" and "report" in m]
    assert info == [f"C21 report written to {path}", report["summary"]]
    assert [k for k, v in report.items() if v == report["summary"]] == ["summary"]
    assert [s["name"] for s in report["senders"]][:2] == ["sendRaw", "sendConfigParm"]


# ------------------------------------------------------------------------------------------
# Step 4, the restart, and the network key
# ------------------------------------------------------------------------------------------

def write_prefs(w, one_line=False, main="true", more="false"):
    folder = os.path.join(w.store.install_folder, "Preferences", "Plugins")
    os.makedirs(folder, exist_ok=True)
    items = "".join(f'\t\t<Item type="integer">{b}</Item>\n' for b in FAKE_KEY)
    text = ('<?xml version="1.0" encoding="UTF-8"?>\n<Prefs type="dict">\n'
            f'\t<findNeighborNodes type="bool">false</findNeighborNodes>\n'
            f'\t<mainDebugLogging type="bool">{main}</mainDebugLogging>\n'
            f'\t<moreDebugLogging type="bool">{more}</moreDebugLogging>\n'
            f'\t<networkSecurityKey type="vector">\n{items}\t</networkSecurityKey>\n'
            f'\t<securityKeySet type="dict">\n\t\t<Home{FAKE_HOME}_Node045 type="bool">true'
            f'</Home{FAKE_HOME}_Node045>\n\t</securityKeySet>\n</Prefs>\n')
    if one_line:
        text = text.replace("\n", "").replace("\t", "")
    with open(os.path.join(folder, f"{c21.ZWAVE_PLUGIN_ID}.indiPref"), "w",
              encoding="utf-8") as fh:
        fh.write(text)


def key_forms():
    raw = bytes(FAKE_KEY)
    forms = {raw.hex(), raw.hex().upper(), " ".join(f"{b:02X}" for b in FAKE_KEY),
             " ".join(f"{b:02x}" for b in FAKE_KEY), base64.b64encode(raw).decode(),
             "networkSecurityKey", FAKE_HOME, FAKE_HOME.lower()}
    for i in range(len(FAKE_KEY) - 2):
        three = FAKE_KEY[i:i + 3]
        for sep in (", ", ",", " "):
            forms.add(sep.join(str(b) for b in three))
        forms.add(f'<Item type="integer">{three[0]}</Item>')
    return forms


@pytest.mark.parametrize("one_line", [False, True])
def test_a_restart_records_is_enabled_and_the_debug_flags_and_never_the_key(w, one_line):
    write_prefs(w, one_line=one_line)
    open_run(w)
    w.set_enabled(False)
    assert w.plugin.c21RestartAction()["started"] is True
    w.plugin.shutdown()
    # Indigo restarts: a new plugin process finds the run and finishes step 4's half of it
    w.set_enabled(False)
    w.plugin = w.new_plugin()
    w.plugin.startup()
    r = w.runner
    start = [x for x in r.records if x["kind"] == "restart_start"]
    minute = [x for x in r.records if x["kind"] == "restart_minute"]
    assert len(start) == 1 and start[0]["enabled"] is False
    assert len(minute) == 1 and minute[0]["t"] - start[0]["t"] >= c21.RESTART_RECHECK
    flags = start[0]["debug_flags"]
    assert flags["mainDebugLogging"] is True and flags["moreDebugLogging"] is False
    assert set(flags) == {"file", "saved_at", "mainDebugLogging", "moreDebugLogging"}
    assert flags["file"] == "read"
    path = w.plugin.c21FinishAction()["report"]
    with open(path, encoding="utf-8") as fh:
        report = json.load(fh)
    assert [x["kind"] for x in report["restart"]] == ["restart_coming", "restart_start",
                                                      "restart_minute"]
    text = w.output_text(only_c21=False)
    leaked = sorted(f for f in key_forms() if f in text)
    assert leaked == []


def test_read_debug_flags_keeps_booleans_only(tmp_path):
    path = tmp_path / "z.indiPref"
    assert c21.read_debug_flags(str(path))["file"] == "missing"
    path.write_text('<mainDebugLogging type="bool">true</mainDebugLogging>\n'
                    '<moreDebugLogging type="bool">true</moreDebugLogging>\n'
                    '<moreDebugLogging type="bool">false</moreDebugLogging>\n'
                    '<networkSecurityKey type="vector"><Item type="integer">167</Item>'
                    '</networkSecurityKey>\n', encoding="utf-8")
    got = c21.read_debug_flags(str(path))
    assert got["mainDebugLogging"] is True and got["moreDebugLogging"] is None
    assert set(got) == {"file", "saved_at", "mainDebugLogging", "moreDebugLogging"}
    assert all(v is None or isinstance(v, (bool, str)) for v in got.values())


def test_a_restart_without_step_4_carries_the_run_on(w):
    open_run(w)
    w.plugin.shutdown()
    w.plugin = w.new_plugin()
    w.plugin.startup()
    assert w.runner.run is not None
    assert [x["kind"] for x in w.runner.records if x["kind"] == "plugin_started"] == \
        ["plugin_started"]
    assert not [x for x in w.runner.records if x["kind"] == "restart_start"]


def test_a_run_whose_time_ran_out_while_stopped_is_closed_at_start(w):
    open_run(w)
    w.plugin.shutdown()
    w.advance(c21.HOLD_SECONDS + 60)
    w.plugin = w.new_plugin()
    w.plugin.startup()
    assert w.runner.run is None
    assert not os.path.exists(os.path.join(w.rec_dir, c21.OPEN_NAME))


# ------------------------------------------------------------------------------------------
# Nothing raises into Indigo, and every indigo name exists
# ------------------------------------------------------------------------------------------

def test_no_menu_item_or_action_raises_when_indigo_misbehaves(w):
    def broken(*args, **kwargs):
        raise RuntimeError("server went away")
    w.set_enabled(broken)
    w.mod.zwave._radio = broken
    raised = []

    def press(name):
        try:
            getattr(w.plugin, name)()
        except Exception as exc:
            raised.append(f"{name}: {type(exc).__name__}")
    for item_id in NAMES:
        press(f"{item_id}Menu")
        press(f"{item_id}Action")
    open_run(w)
    w.monkeypatch.setattr(w.mod.devices, "iter", broken)
    for item_id in NAMES:
        press(f"{item_id}Menu")
    assert raised == []
    assert not [m for lvl, m in w.plugin.logger.lines if lvl in ("ERROR", "EXCEPTION")]


def test_every_indigo_name_c21_uses_exists():
    path = os.path.join(SP, "c21.py")
    missing = sorted(c for c in indigo_surface.chains_in_source(path) if not indigo_surface.has(c))
    assert missing == []
    assert indigo_surface.has("zwave.sendRaw") and indigo_surface.has("kProtocol.ZWave")


def test_a_subscription_that_failed_is_tried_again_at_the_next_step(w):
    calls = []

    def failing():
        calls.append("in")
        if len(calls) == 1:
            raise RuntimeError("Z-Wave is not running")
    w.monkeypatch.setattr(w.mod.zwave, "subscribeToIncoming", failing)
    open_run(w)
    w.set_enabled(False)
    w.plugin.c21DisabledAction()
    w.set_enabled(True)
    w.plugin.c21EnabledAction()
    assert calls == ["in", "in"]
    assert w.mod.zwave._subscribed == ["out"]          # the one that worked is not repeated
    assert [r["kind"] for r in w.runner.records if r["kind"].startswith("subscri")] == \
        ["subscribe_failed", "subscribed", "subscribed"]


def test_the_sampler_and_steps_use_their_own_threads(w):
    open_run(w)
    w.set_enabled(False)
    w.plugin.c21DisabledAction()
    assert w.spawned == ["conformance-c21-sampler", "conformance-c21-step2"]
    assert threading.current_thread().name == "MainThread"


# ==========================================================================================
# 1.1: the review's findings
# ==========================================================================================

def finish_report(w):
    path = w.plugin.c21FinishAction()["report"]
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


FAKE_PIN = [0x32, 0x34, 0x36, 0x38]          # made up: "2468" as a lock sends it

# Frames that can carry a door code without being a User Code or Security frame, from node 41,
# which is not a lock, so it is what the frame holds that has to stop them.
CODE_FRAMES = [
    # a Notification (keypad unlock) whose event parameters hold a whole User Code Report
    ("in", incoming(41, [0x71, 0x05, 0x00, 0x00, 0x00, 0xFF, 0x06, 0x06, 0x07,
                         0x63, 0x03, 0x01, 0x01] + FAKE_PIN)),
    # the same inside Multi Channel
    ("in", incoming(41, [0x60, 0x0D, 0x01, 0x00, 0x71, 0x05, 0x00, 0x00, 0x00, 0xFF, 0x06,
                         0x06, 0x07, 0x63, 0x03, 0x01, 0x01] + FAKE_PIN)),
    # Transport Service: the first segment of a User Code Report, then a later one, which
    # holds only the middle of it and no 0x63 at all
    ("in", incoming(41, [0x55, 0xC0, 0x10, 0x00, 0x63, 0x03, 0x01, 0x01] + FAKE_PIN +
                    [0xAA, 0xBB])),
    ("in", incoming(41, [0x55, 0xE0, 0x10, 0x00, 0x04] + FAKE_PIN + [0xAA, 0xBB])),
    # Security 2 Message Encapsulation
    ("in", incoming(41, [0x9F, 0x03, 0x2A, 0x00] + FAKE_PIN + [0x11, 0x22])),
    # Door Lock Logging Record Report: the record holds the code used
    ("in", incoming(41, [0x4C, 0x04, 0x01, 0x07, 0xEA, 0x0B, 0x13, 0x0A, 0x0F, 0x1E, 0x06,
                         0x01, 0x04] + FAKE_PIN)),
    # Entry Control Notification: the digits typed at a keypad
    ("in", incoming(41, [0x6F, 0x01, 0x05, 0x02, 0x02, 0x04] + FAKE_PIN)),
    # User Credential
    ("out", outgoing(41, [0x83, 0x0A, 0x00, 0x01, 0x01, 0x00, 0x01, 0x04] + FAKE_PIN)),
    # a Door Lock Logging report with no Serial API framing at all
    ("in", [0x4C, 0x04, 0x01, 0x07, 0xEA, 0x0B, 0x13, 0x0A, 0x0F, 0x1E, 0x06, 0x01, 0x04]
     + FAKE_PIN),
]

# Frames to or from a lock's node: kept with the payload masked, whatever they hold.
LOCK_FRAMES = [
    ("in", incoming(62, [0x62, 0x03, 0xFF, 0x00, 0x00, 0xFE, 0xFE])),   # Door Lock report
    ("out", outgoing(62, [0x8B, 0x01, 0x0A, 0x0F, 0x1E])),               # Time Parameters Set
    ("in", incoming(61, [0x80, 0x03, 0x5A])),                            # a second, secure node
]


def pin_forms():
    forms = {hex_form for hex_form in (" ".join(f"{b:02X}" for b in FAKE_PIN),
                                       " ".join(f"{b:02x}" for b in FAKE_PIN),
                                       "".join(f"{b:02X}" for b in FAKE_PIN))}
    forms |= {", ".join(str(b) for b in FAKE_PIN), ",".join(str(b) for b in FAKE_PIN)}
    return forms


def test_frames_that_can_carry_a_door_code_are_never_journalled(w):
    open_run(w)
    for direction, frame in CODE_FRAMES:
        cb = w.plugin.zwaveCommandReceived if direction == "in" else w.plugin.zwaveCommandSent
        cb({"bytes": frame, "nodeId": 41, "endpoint": None})
    report = finish_report(w)
    assert w.records("frame") == []
    assert sum(report["dropped"].values()) == len(CODE_FRAMES)
    text = w.output_text()
    flat = "".join(text.split())
    leaked = sorted(f for f in pin_forms() if f in text or f.replace(" ", "") in flat)
    assert leaked == []


def test_every_frame_to_or_from_a_lock_or_s0_node_is_kept_with_its_payload_masked(w):
    # a second lock, found at C21 1 only because its node uses S0
    w.store.add("devices", "Test Keypad", address="61", protocol=500,
                ownerProps={"zwEncryptClassCmdMapStr": "62 63 98"}, states={})
    open_run(w)
    for direction, frame in LOCK_FRAMES:
        cb = w.plugin.zwaveCommandReceived if direction == "in" else w.plugin.zwaveCommandSent
        cb({"bytes": frame, "nodeId": None, "endpoint": None})
    # and one whose bytes do not name the node, but whose nodeId does
    w.plugin.zwaveCommandReceived({"bytes": [0x05, 0x06, 0x07], "nodeId": 62, "endpoint": None})
    report = finish_report(w)
    kept = w.records("frame")
    assert len(kept) == len(LOCK_FRAMES) + 1 and report["masked_frames"] == len(kept)
    for f in kept:
        assert f["masked"] and f["bytes"] is None and f["hex"] == "**", f
        assert f.get("command") in (None, "**")
    assert [f["node"] for f in kept[:3]] == [62, 62, 61] and kept[3]["nodeId"] == 62
    assert report["dropped"] == {}
    text = w.output_text()
    for payload in ("62 03 FF 00 00 FE FE", "8B 01 0A 0F 1E", "80 03 5A", "05 06 07"):
        assert payload not in text, payload
    assert "S0" in report["masking"]


def test_a_harmless_frame_from_another_node_is_still_kept(w):
    open_run(w)
    w.plugin.zwaveCommandReceived({"bytes": incoming(41, [0x71, 0x05, 0x00, 0x00, 0x00, 0xFF,
                                                          0x07, 0x08, 0x00]),
                                   "nodeId": 41, "endpoint": None})
    assert [f.get("command") for f in w.records("frame")] == ["71 05 00 00 00 FF 07 08 00"]


def test_lines_naming_a_lock_are_never_journalled(w):
    open_run(w)
    w.plugin.eventLogLineReceived({"Message": 'received "Test Lock" status update is '
                                              'unlocked', "TypeStr": "Z-Wave", "TypeVal": 8})
    w.plugin.eventLogLineReceived({"Message": 'sent "Test Dimmer" on', "TypeStr": "Z-Wave",
                                   "TypeVal": 8})
    report = finish_report(w)
    assert [r["message"] for r in report["lines"]] == ['sent "Test Dimmer" on']
    assert "Test Lock\" status" not in w.output_text()


def test_during_a_step_only_indigo_s_own_sources_are_journalled(w):
    open_run(w)
    w.set_enabled(False)

    def radio(name, kwargs):
        if name == "sendRaw":
            for src in ("Some Plugin", "Some Plugin Debug", "Indigo Server Error", "Z-Wave Error",
                        "Warning"):
                w.plugin.eventLogLineReceived({"Message": f"during, {src}", "TypeStr": src,
                                               "TypeVal": 1})
        return None
    w.mod.zwave._radio = radio
    w.plugin.c21DisabledAction()
    got = [r["message"] for r in w.records("line")]
    assert got == ["during, Indigo Server Error", "during, Z-Wave Error", "during, Warning"]


@pytest.mark.parametrize("message, masked", [
    ("received raw [99, 3, 1, 1, 50, 52, 54, 56]", "received raw [**]"),
    ("received 63-03-01-01-32-34-36-38", "received **"),
    ("received 63:03:01:01:32:34:36:38", "received **"),
    ("received 63.03.01.01.32.34.36.38", "received **"),
    ("received 6303010132343638", "received **"),
    ("received 0x6303010132343638", "received **"),
    ("received 9881AB01", "received **"),
])
def test_a_line_carrying_a_code_in_any_byte_form_is_masked(message, masked):
    assert c21.mask_line(message) == (masked, 1)


@pytest.mark.parametrize("message", [
    "raw command [70 05 01]", "brightness 99", "at 2026-11-19 10:15:30.639",
    'device "Test Dimmer" (1234567890) updated', "values 98 and 63",
])
def test_lines_without_a_code_run_are_left_alone(message):
    assert c21.mask_line(message) == (message, 0)


def test_an_unreadable_frame_is_counted_by_its_shape_and_names_only(w):
    open_run(w)
    w.plugin.zwaveCommandReceived({"data": incoming(21, [0x20, 0x03, 0x00]), "nodeId": 21})
    assert list(w.runner.dropped) == ["in: unreadable bytes (dict: data, nodeId)"]
    rec = w.records("frame_unreadable")
    assert [r.get("shape") for r in rec] == ["dict: data, nodeId"]
    assert set(rec[0]) == {"t", "seq", "kind", "dir", "shape"}


def test_an_unreadable_frame_shows_in_the_window_of_the_call_it_followed(w):
    open_run(w)
    w.set_enabled(True)

    def radio(name, kwargs):
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x70, 0x05, 0x01]:
            w.plugin.zwaveCommandReceived({"data": incoming(21, [0x70, 0x06, 0x01, 0x01, 0x02])})
            return {"Success": True}
        return World.radio(w, name, kwargs)
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    report = finish_report(w)
    step3 = next(s for s in report["steps"] if s["step"] == "3")
    get = next(r for r in step3["records"] if r.get("call") == "Configuration Get")
    assert [x.get("shape") for x in get["after"] if x["kind"] == "frame_unreadable"] == \
        ["dict: data"]
    assert w.calls("sendConfigParm") == []


def test_a_run_with_no_frames_at_all_says_so_plainly(w):
    open_run(w)
    report = finish_report(w)
    assert report.get("frames_received") == 0
    assert "no Z-Wave frames were received" in report["summary"]


def test_a_run_with_frames_says_how_many_came_and_where_they_went(w):
    open_run(w)
    w.plugin.zwaveCommandReceived({"bytes": incoming(21, [0x20, 0x03, 0x00]), "nodeId": 21})
    w.plugin.zwaveCommandReceived({"bytes": incoming(62, [0x62, 0x03, 0xFF]), "nodeId": 62})
    w.plugin.zwaveCommandReceived({"bytes": incoming(62, [0x63, 0x03, 0x01, 0x01] + FAKE_PIN),
                                   "nodeId": 62})
    report = finish_report(w)
    assert report.get("frames_received") == 3
    assert ("3 Z-Wave frames received: 2 kept (1 with the payload masked) and 1 dropped"
            in report["summary"])


# --- the meter: Indigo's numbers and then the meter's own -------------------------------------

def test_the_meter_reset_needs_the_device_property_at_zero_too(w):
    w.store.change("devices", w.ids["plug"], energyAccumTotal=12.5)
    run_step_3(w)
    assert w.calls("resetEnergyAccumTotal") == []
    skipped = w.records("reset_skipped")
    assert len(skipped) == 1 and "energyAccumTotal is 12.5" in skipped[0].get("why", "")


def test_the_meter_is_read_before_the_reset(w):
    run_step_3(w)
    names = [(c[0], c[1].get("cmdBytes")) for c in w.calls()]
    at = names.index(("resetEnergyAccumTotal", None))
    assert names[at - 1] == ("sendRaw", [0x32, 0x01, 0x00])
    meter_get = w.calls()[at - 1][1]
    assert meter_get["device"].id == w.ids["plug"]
    assert w.records("meter_read")[0]["reported"] == {"scale": 0, "rate": 0, "precision": 2,
                                                      "raw": 0}


@pytest.mark.parametrize("answer", [
    None,                                              # no report at all
    [0x32, 0x02, 0x01, 0x41, 0x05, 0x00, 0x00],        # 0.05 kWh
    [0x32, 0x02, 0x01, 0x51, 0x00, 0x00, 0x00],        # 0 W: a power reading, not the total
    [0x32, 0x02, 0x81, 0x41, 0x00, 0x00, 0x00],        # scale 4 (volts on v4), not kWh
    [0x32, 0x02, 0x02, 0x41, 0x00, 0x00, 0x00],        # a gas meter
    [0x32, 0x02, 0x41, 0x41, 0x00, 0x00, 0x00],        # 0 kWh exported, which says nothing
])
def test_the_meter_reset_needs_the_meter_s_own_reading_of_zero_kwh(w, answer):
    w.meter_answer = answer
    run_step_3(w)
    assert w.calls("resetEnergyAccumTotal") == []
    assert len([c for c in w.calls("sendRaw") if c[1]["cmdBytes"] == [0x32, 0x01, 0x00]]) == 1
    assert len(w.records("reset_skipped")) == 1


def test_a_meter_report_from_another_node_is_not_taken(w):
    open_run(w)
    w.set_enabled(True)

    def radio(name, kwargs):
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x32, 0x01, 0x00]:
            w.plugin.zwaveCommandReceived({"bytes": incoming(71, [0x32, 0x02, 0x01, 0x41, 0x00]),
                                           "nodeId": 71})
            return {"Success": True}
        return World.radio(w, name, kwargs)
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    assert w.calls("resetEnergyAccumTotal") == []


# --- step 3's guards, each watched failing ---------------------------------------------------

def test_step_3_stops_before_the_next_basic_get_when_z_wave_goes_off(w):
    open_run(w)
    w.set_enabled(True)

    def radio(name, kwargs):
        w.set_enabled(False)
        return World.radio(w, name, kwargs)
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    assert [c[0] for c in w.calls()] == ["sendRaw"]
    assert any("no longer true" in r["text"] for r in w.records("note"))


def test_step_3_sends_no_set_when_z_wave_goes_off_after_the_read(w):
    open_run(w)
    w.set_enabled(True)

    def radio(name, kwargs):
        out = World.radio(w, name, kwargs)
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x70, 0x05, 0x01]:
            w.set_enabled(False)
        return out
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    assert w.calls("sendConfigParm") == []
    assert not [c for c in w.calls() if c[0] in ("ping", "beep", "resetEnergyAccumTotal")]


def test_step_3_sends_no_meter_reset_when_z_wave_goes_off_before_it(w):
    open_run(w)
    w.set_enabled(True)

    def radio(name, kwargs):
        out = World.radio(w, name, kwargs)
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x32, 0x01, 0x00]:
            w.set_enabled(False)
        return out
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    assert w.calls("resetEnergyAccumTotal") == []


def test_step_3_sends_no_meter_read_when_z_wave_goes_off_after_the_beep(w):
    open_run(w)
    w.set_enabled(True)

    def radio(name, kwargs):
        out = World.radio(w, name, kwargs)
        if name == "beep":
            w.set_enabled(False)
        return out
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    assert [c for c in w.calls() if c[0] == "resetEnergyAccumTotal" or
            c[1].get("cmdBytes") == [0x32, 0x01, 0x00]] == []


def test_only_the_chosen_device_is_used_when_another_shares_its_name_and_node(w):
    # the choice is by id, so a second device of the same name at the same node is never
    # taken for it (the fake's own name check is stepped round by renaming after it is made)
    twin = w.store.add("devices", "Test Dimmer twin", cls=fake_indigo.DimmerDevice,
                       address="21", protocol=500, ownerProps={}, states={}).id
    w.store.change("devices", twin, name=DIMMER)
    w.store.ops.clear()
    open_run(w)
    w.set_enabled(False)
    w.plugin.c21DisabledAction()
    raw = [k for n, k in w.calls("sendRaw")]
    assert raw and all(getattr(k["device"], "id", None) == w.ids["dimmer"] for k in raw)
    assert twin not in {i for _op, _kind, i in w.store.ops}


def test_a_stored_true_is_not_taken_as_a_configuration_value(w):
    w.store.change("devices", w.ids["dimmer"], ownerProps={"zwConfigVals": {"p1": True}})
    open_run(w)
    w.set_enabled(False)
    w.plugin.c21DisabledAction()
    assert w.calls("sendConfigParm") == []


def test_a_config_report_for_another_parameter_is_not_taken(w):
    open_run(w)
    w.set_enabled(True)

    def radio(name, kwargs):
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x70, 0x05, 0x01]:
            # parameter 2, whose value happens to equal parameter 1's stored 2
            w.plugin.zwaveCommandReceived({"bytes": incoming(21, [0x70, 0x06, 0x02, 0x01, 0x02]),
                                           "nodeId": 21})
            return {"Success": True}
        return World.radio(w, name, kwargs)
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    assert w.calls("sendConfigParm") == []


def test_a_config_report_seen_going_out_is_not_taken(w):
    open_run(w)
    w.set_enabled(True)

    def radio(name, kwargs):
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x70, 0x05, 0x01]:
            w.plugin.zwaveCommandSent({"bytes": outgoing(21, [0x70, 0x06, 0x01, 0x01, 0x02]),
                                       "nodeId": 21})
            return {"Success": True}
        return World.radio(w, name, kwargs)
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    assert w.calls("sendConfigParm") == []


# --- step 2's one-byte write ---------------------------------------------------------------

@pytest.mark.parametrize("value", [300, 128, -129])
def test_step_2_sends_no_config_value_that_does_not_fit_one_byte(w, value):
    w.store.change("devices", w.ids["dimmer"],
                   ownerProps={"zwConfigVals": {"p1": value}, "zwConfigValsStr": f"1:{value}"})
    open_run(w)
    w.set_enabled(False)
    w.plugin.c21DisabledAction()
    assert w.calls("sendConfigParm") == []
    assert any("one byte" in r["text"] for r in w.records("note"))


# --- restarts and steps ----------------------------------------------------------------------

def test_step_4_is_refused_while_a_step_runs(w):
    open_run(w)
    w.runner.busy = "3"
    res = w.plugin.c21RestartAction()
    assert res["started"] is False and "still running" in res["reason"]
    assert w.runner.run["restart_coming"] is False


def test_a_step_is_marked_done_on_disk_before_it_sends_anything(w):
    open_run(w)
    w.set_enabled(True)
    seen = []

    def radio(name, kwargs):
        if not seen:
            with open(os.path.join(w.rec_dir, c21.OPEN_NAME), encoding="utf-8") as fh:
                seen.append(json.load(fh)["done"])
        return World.radio(w, name, kwargs)
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    assert seen == [["3"]]


def test_a_restart_in_the_middle_of_step_3_does_not_let_it_run_again(w):
    open_run(w)
    w.set_enabled(True)
    open_file = os.path.join(w.rec_dir, c21.OPEN_NAME)
    at_ping = {}

    def radio(name, kwargs):
        if name == "ping" and not at_ping:
            with open(open_file, encoding="utf-8") as fh:
                at_ping["text"] = fh.read()
        return World.radio(w, name, kwargs)
    w.mod.zwave._radio = radio
    w.plugin.c21EnabledAction()
    # Indigo killed the plugin at the ping: the open-run file is as it was then
    w.plugin.shutdown()
    with open(open_file, "w", encoding="utf-8") as fh:
        fh.write(at_ping["text"])
    n = len(w.calls())
    w.plugin = w.new_plugin()
    w.plugin.startup()
    res = w.plugin.c21EnabledAction()
    assert res["started"] is False and "already run" in res["reason"]
    assert len(w.calls()) == n


def test_no_c21_line_says_probes_started(w):
    open_run(w)
    w.set_enabled(False)
    w.plugin.c21DisabledAction()
    w.set_enabled(True)
    w.plugin.c21EnabledAction()
    w.plugin.c21FinishAction()
    said = [m for _lvl, m in w.plugin.logger.lines]
    assert "probes started" not in said
    assert "C21 2: senders starting" in said and "C21 3: sends starting" in said


# --- threads and closes ---------------------------------------------------------------------

def test_an_old_sampler_stops_even_when_a_new_run_has_started(w, monkeypatch):
    monkeypatch.setattr(c21, "SAMPLE_SECONDS", 0.01)
    targets = []
    w.runner.spawn = lambda target, name: targets.append((name, target))
    open_run(w)
    w.plugin.c21FinishAction()
    open_run(w)
    old = targets[0][1]
    th = threading.Thread(target=old, daemon=True)
    th.start()
    th.join(1.0)
    still_running = th.is_alive()
    w.plugin.c21FinishAction()
    th.join(2.0)
    assert [n for n, _t in targets] == ["conformance-c21-sampler"] * 2
    assert still_running is False


def test_a_close_that_finds_the_run_already_closed_says_nothing(w):
    open_run(w)
    w.plugin.c21FinishAction()
    said = list(w.plugin.logger.lines)
    res = w.runner.finish(because="the 30 minutes were up")
    assert w.plugin.logger.lines == said
    assert res.get("report") is None


# --- what a SEND_DATA callback is not ------------------------------------------------------

def _framed(body):
    frame = [0x01, len(body) + 1] + body
    return frame + [_checksum(frame)]


def test_send_data_callbacks_responses_and_wrong_way_frames_are_not_read_as_commands(w):
    open_run(w)
    callback = _framed([0x00, 0x13, 0x0A, 0x01])           # SEND_DATA callback: id 0x0A, status
    response = _framed([0x01, 0x13, 0x01])                 # SEND_DATA response (RES)
    w.plugin.zwaveCommandReceived({"bytes": callback, "nodeId": None})
    w.plugin.zwaveCommandReceived({"bytes": response, "nodeId": None})
    # a frame Indigo reports sending, shaped as one it received, and the reverse
    w.plugin.zwaveCommandSent({"bytes": incoming(21, [0x20, 0x03, 0x00]), "nodeId": None})
    w.plugin.zwaveCommandReceived({"bytes": outgoing(21, [0x20, 0x02]), "nodeId": None})
    got = [(f["node"], f.get("command"), f["layout"]) for f in w.records("frame")]
    assert got == [(None, None, "unparsed")] * 4


def test_a_response_frame_is_never_read_with_a_request_s_layout():
    # A SEND_DATA response (type 0x01) laid out so that a request's reading would find a node
    # and a command in it: only a request (type 0x00) is read that way, whichever direction.
    res = _framed([0x01, 0x13, 0x9D, 0x02, 0x20, 0x02, 0x25, 0x0A])
    assert c21.frame_verdict(res)[0] == "keep" and c21.frame_verdict(res)[3] == "unparsed"


def test_an_odd_run_of_hex_digits_is_read_both_ways():
    assert c21.mask_line("received 16398") == ("received **", 1)


def test_step_4_is_refused_when_a_step_starts_while_it_reads_the_flags(w):
    open_run(w)

    def flags():
        w.runner.busy = "3"
        return {"file": "missing"}
    w.runner._flags = flags
    res = w.plugin.c21RestartAction()
    assert res["started"] is False and "meanwhile" in res["reason"]
    assert w.runner.run["restart_coming"] is False


def test_a_step_whose_thread_never_started_is_not_marked_done(w):
    open_run(w)
    w.set_enabled(False)

    def spawn(target, name):
        if "step" in name:
            raise RuntimeError("no thread")
    w.runner.spawn = spawn
    w.plugin.c21DisabledAction()
    with open(os.path.join(w.rec_dir, c21.OPEN_NAME), encoding="utf-8") as fh:
        assert json.load(fh)["done"] == []
    assert w.runner.run["done"] == [] and w.runner.busy is None


def test_the_dropped_counts_survive_a_restart(w):
    open_run(w)
    w.plugin.zwaveCommandReceived({"bytes": incoming(62, [0x63, 0x03, 0x01, 0x01] + FAKE_PIN),
                                   "nodeId": 62})
    w.plugin.eventLogLineReceived({"Message": "x", "TypeStr": "Z-Wave Lock Manager", "TypeVal": 8})
    w.plugin.shutdown()
    w.plugin = w.new_plugin()
    w.plugin.startup()
    w.plugin.zwaveCommandReceived({"bytes": incoming(62, [0x62, 0x03, 0x00]), "nodeId": 62})
    report = finish_report(w)
    assert report.get("frames_received") == 2
    assert sum(report["dropped"].values()) == 1 and report["masked_frames"] == 1
    assert report.get("lines_dropped") == {"Z-Wave Lock Manager": 1}
    assert "no Z-Wave frames were received" not in report["summary"]
