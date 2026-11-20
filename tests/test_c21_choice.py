#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_c21_choice.py
# Description: Probe C21 in Conformance 0.2.0: the devices it may touch are chosen in the
#              C21 1 dialog (or the action's settings), with no defaults, and nothing about a
#              particular house is built in. Run against tests/fake_indigo.py with made-up
#              devices and a scripted Z-Wave side:
#              - nothing chosen, or a choice it cannot use (a lock, a node using S0, a battery
#                device, a device that is not Z-Wave or not a dimmer or relay, a plug with no
#                meter, the same device twice), is refused naming the field, and the menu keeps
#                its dialog open with the error;
#              - the choice is kept for the run and every later step uses it, and only it;
#                a step refuses plainly when no dimmer was chosen or the device has moved;
#              - with no plug chosen the meter reset is skipped, saying why;
#              - the dialog's lists offer only what C21 may touch;
#              - no lock node is built in: locks and S0 nodes are found at C21 1, by any one
#                of five signals in either props source, every frame to or from one is kept
#                with its payload masked (in a log line too), the report says so, and C21 1
#                refuses when it cannot look or cannot read a Z-Wave device's settings;
#              - the C21 1 action's settings are checked at Save as the menu's dialog is;
#              - the report names no document file and no home folder;
#              - a step refuses a chosen device that C21 may no longer use (it has come to use
#                S0, be a lock, run on a battery or lose its meter), at the same id and node.
# Author:      CliveS & Claude Opus 5.5
# Date:        20-11-2026 15:10 GMT; 20-11-2026 17:00 GMT the review's findings;
#              20-11-2026 17:30 GMT the second review's; 20-11-2026 17:50 GMT a device
#              C21 may no longer use, checked again at each step; 20-11-2026 18:30 GMT
#              a battery device refused as the plug too, the chosen dimmer or relay kept as
#              "sender", the meter plug's base time made up
# Version:     1.2

import importlib.util
import json
import os
import sys
import types
import xml.etree.ElementTree as ET

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SP = os.path.join(REPO, "Conformance.indigoPlugin", "Contents", "Server Plugin")
if SP not in sys.path:
    sys.path.insert(0, SP)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import c21                  # noqa: E402
import fake_indigo          # noqa: E402

PLUGIN_ID = "com.clives.indigoplugin.conformance"
MADE_UP_CODE = [0x38, 0x36, 0x34, 0x32]


def _checksum(frame):
    chk = 0xFF
    for b in frame[1:]:
        chk ^= b
    return chk


def incoming(node, cmd):
    frame = [0x01, 0, 0x00, 0x04, 0x00, node, len(cmd)] + list(cmd)
    frame[1] = len(frame) - 1
    return frame + [_checksum(frame)]


def outgoing(node, cmd):
    frame = [0x01, 0, 0x00, 0x13, node, len(cmd)] + list(cmd) + [0x25, 0x0A]
    frame[1] = len(frame) - 1
    return frame + [_checksum(frame)]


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
    """A made-up house: a dimmer, a relay, a metered plug, a lock, an S0 relay and some
    devices C21 must never take."""

    def __init__(self, tmp_path, monkeypatch, with_lock=True):
        self.monkeypatch = monkeypatch
        self.mod, self.store = fake_indigo.make_module()
        monkeypatch.setitem(sys.modules, "indigo", self.mod)
        monkeypatch.setattr(c21, "indigo", self.mod)
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        self.rec_dir = str(tmp_path / "plugin-recordings")
        self.store.install_folder = str(tmp_path / "Indigo 2025.2")
        self.now = [1_800_000_000.0]
        self.ids = self._house(with_lock)
        self.mod.zwave._radio = self.radio
        self.plugin = self.new_plugin()

    def _house(self, with_lock):
        add, F = self.store.add, fake_indigo
        ids = {}
        # A node with no encryption carries the two S0 props as Indigo writes them for one:
        # an empty map and "- none -".
        plain = {"zwEncryptClassCmdMapStr": "- none -", "zwEncryptClassCmdMap": {}}
        ids["dimmer"] = add("devices", "Test Dimmer", cls=F.DimmerDevice, address="21",
                            protocol=500, ownerProps=dict(plain, zwConfigVals={"p1": 2},
                                                          zwConfigValsStr="1:2"),
                            globalProps={}, states={"onOffState": False}).id
        ids["relay"] = add("devices", "Test Relay", cls=F.RelayDevice, address="22",
                           protocol=500, ownerProps=dict(plain), states={}).id
        ids["battery"] = add("devices", "Battery Dimmer", cls=F.DimmerDevice, address="23",
                             protocol=500, ownerProps={}, states={}, batteryLevel=80).id
        ids["plug"] = add("devices", "Test Meter Plug", cls=F.RelayDevice, address="34",
                          protocol=500, ownerProps=dict(plain),
                          states={"accumEnergyTotal": 0.0, "accumEnergyTimeDelta": 0,
                                  "curEnergyLevel": 0.0},
                          energyAccumTotal=0.0, energyAccumTimeDelta=0,
                          energyAccumBaseTime=700000000).id
        ids["battery_plug"] = add("devices", "Battery Meter Plug", cls=F.RelayDevice,
                                  address="35", protocol=500, ownerProps=dict(plain),
                                  states={"accumEnergyTotal": 0.0}, energyAccumTotal=0.0,
                                  batteryLevel=70).id
        if with_lock:
            ids["lock"] = add("devices", "Test Lock", cls=F.RelayDevice, address="56",
                              protocol=500, deviceTypeId="zwLockType",
                              ownerProps={"IsLockSubType": True, "zwClassCmdBase": 98},
                              states={"onOffState": True}).id
        ids["secure"] = add("devices", "Secure Relay", cls=F.RelayDevice, address="57",
                            protocol=500, ownerProps={"zwEncryptClassCmdMapStr": "25 20"},
                            states={}).id
        ids["plugin_lamp"] = add("devices", "Plugin Lamp", cls=F.DimmerDevice, address="21",
                                 protocol=999, ownerProps={}, states={}).id
        ids["sensor"] = add("devices", "Test Sensor", address="60", protocol=500,
                            ownerProps={}, states={}).id
        self.store.ops.clear()
        return ids

    def new_plugin(self):
        spec = importlib.util.spec_from_file_location("conformance_plugin_c21_choice",
                                                      os.path.join(SP, "plugin.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.monkeypatch.setattr(module, "REC_DIR", self.rec_dir)
        p = module.Plugin(PLUGIN_ID, "Conformance", "0.2.0", {})
        p.logger = Logger()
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
        if "sampler" not in name:
            target()
        return None

    def radio(self, name, kwargs):
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x70, 0x05, 0x01]:
            self.plugin.zwaveCommandReceived({"bytes": incoming(21, [0x70, 0x06, 0x01, 0x01, 0x02]),
                                              "nodeId": 21, "endpoint": None})
            return {"Success": True}
        if name == "sendRaw" and list(kwargs.get("cmdBytes") or []) == [0x32, 0x01, 0x00]:
            self.plugin.zwaveCommandReceived({"bytes": incoming(34, [0x32, 0x02, 0x01, 0x41,
                                                                     0x00, 0x00, 0x00]),
                                              "nodeId": 34, "endpoint": None})
            return {"Success": True}
        return {"Success": True}

    def calls(self, name=None):
        return [c for c in self.mod.zwave._calls if name is None or c[0] == name]

    def choice(self, sender="dimmer", plug="plug"):
        return {"c21Sender": "" if sender is None else str(self.ids.get(sender, sender)),
                "c21Plug": "none" if plug is None else str(self.ids.get(plug, plug))}

    def start(self, sender="dimmer", plug="plug"):
        return self.plugin.c21StartAction(types.SimpleNamespace(props=self.choice(sender, plug)))

    def report(self):
        res = self.plugin.c21FinishAction()
        assert res.get("report"), res
        with open(res["report"], encoding="utf-8") as fh:
            return json.load(fh)


@pytest.fixture
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


class UnreadableProps(fake_indigo.RelayDevice):
    """A Z-Wave relay whose ownerProps cannot be read."""

    @property
    def ownerProps(self):
        raise RuntimeError("made-up props failure")


def test_c21_carries_no_house_devices_or_lock_node():
    assert getattr(c21, "TARGETS", None) is None
    assert not getattr(c21, "LOCK_NODES", ())


def test_c21_1_with_nothing_chosen_is_refused_in_plain_words(w):
    res = w.start(sender=None, plug=None)
    assert res["started"] is False
    assert "choose a Z-Wave dimmer or relay" in res["reason"]
    assert w.plugin.c21.run is None


def test_the_menu_keeps_its_dialog_open_naming_the_field(w):
    got = w.plugin.c21StartMenu(w.choice(sender=None, plug=None), "c21Start")
    assert isinstance(got, tuple) and got[0] is False and "c21Sender" in got[2], got
    assert w.plugin.c21.run is None
    assert w.plugin.c21StartMenu(w.choice(), "c21Start") is True
    assert w.plugin.c21.run is not None


def test_c21_1_keeps_the_choice_and_every_step_uses_only_it(w):
    res = w.start()
    assert res.get("started") is True, res
    devices = w.plugin.c21.run["devices"]
    assert devices == {"sender": {"id": w.ids["dimmer"], "name": "Test Dimmer", "node": 21},
                       "plug": {"id": w.ids["plug"], "name": "Test Meter Plug", "node": 34}}
    w.mod.zwave._enabled = False
    assert w.plugin.c21DisabledAction()["started"] is True
    w.mod.zwave._enabled = True
    assert w.plugin.c21EnabledAction()["started"] is True
    raw = [k for n, k in w.calls() if n == "sendRaw"]
    assert raw and all(getattr(k.get("device"), "id", None) in (w.ids["dimmer"], w.ids["plug"])
                       or k.get("nodeId") == 21 for k in raw)
    cfg = [k for n, k in w.calls("sendConfigParm")]
    assert cfg and all(k["nodeId"] == 21 for k in cfg)
    assert [k["device"] for n, k in w.calls() if n in ("ping", "beep")] == [w.ids["dimmer"]] * 2
    assert [k["device"] for n, k in w.calls("resetEnergyAccumTotal")] == [w.ids["plug"]]
    touched = {i for op, kind, i in w.store.ops if kind == "devices"}
    assert touched <= {w.ids["dimmer"], w.ids["plug"]}


@pytest.mark.parametrize("sender, plug, field, words", [
    ("lock", None, "c21Sender", "lock"),
    ("secure", None, "c21Sender", "S0"),
    ("battery", None, "c21Sender", "battery"),
    ("plugin_lamp", None, "c21Sender", "not a Z-Wave"),
    ("sensor", None, "c21Sender", "dimmer or relay"),
    ("999999", None, "c21Sender", "no device"),
    ("dimmer", "relay", "c21Plug", "energy meter"),
    ("dimmer", "lock", "c21Plug", "lock"),
    ("dimmer", "battery_plug", "c21Plug", "battery"),
    ("plug", "plug", "c21Plug", "different"),
])
def test_a_choice_c21_cannot_use_is_refused_naming_the_field(w, sender, plug, field, words):
    got = w.plugin.c21StartMenu(w.choice(sender, plug), "c21Start")
    assert isinstance(got, tuple) and got[0] is False, got
    assert words in got[2].get(field, ""), got[2]
    assert w.plugin.c21.run is None
    assert w.calls() == []


def test_the_c21_1_actions_settings_are_checked_when_saved(w):
    """An action group step for C21 1 is checked at Save as the menu's dialog is, so a bad
    choice is refused there and not only when the step runs."""
    check = w.plugin.validateActionConfigUi
    got = check(w.choice(sender=None, plug=None), "c21Start", 0)
    assert got[0] is False and "c21Sender" in got[2], got
    got = check(w.choice(sender="dimmer", plug="lock"), "c21Start", 0)
    assert got[0] is False and "lock" in got[2].get("c21Plug", ""), got
    got = check(w.choice(sender="lock", plug=None), "c21Start", 0)
    assert got[0] is False and "lock" in got[2].get("c21Sender", ""), got
    got = check(w.choice(sender="plug", plug="plug"), "c21Start", 0)
    assert got[0] is False and "different" in got[2].get("c21Plug", ""), got
    good = w.choice()
    assert check(good, "c21Start", 0) == (True, good)
    assert check({"only": ""}, "runEditProbes", 0) == (True, {"only": ""})
    assert w.plugin.c21.run is None and w.calls() == []


def test_with_no_plug_chosen_the_meter_reset_is_skipped_saying_why(w):
    assert w.start(plug=None)["started"] is True
    assert "plug" not in w.plugin.c21.run["devices"]
    assert w.plugin.c21EnabledAction()["started"] is True
    assert w.calls("resetEnergyAccumTotal") == []
    ends = [r for r in w.plugin.c21.records if r.get("kind") == "step_end"]
    assert "meter reset not sent: no plug was chosen at C21 1" in ends[-1]["summary"]


def test_the_dialog_lists_offer_only_what_c21_may_touch(w):
    senders = getattr(w.plugin, "c21SenderList", None)
    plugs = getattr(w.plugin, "c21PlugList", None)
    assert callable(senders) and callable(plugs)
    got = senders("", {}, "c21Start", 0)
    assert sorted(v for v, _label in got) == sorted([str(w.ids["dimmer"]), str(w.ids["relay"]),
                                                     str(w.ids["plug"])])
    assert any("node 21" in label for _v, label in got)
    got = plugs("", {}, "c21Start", 0)
    assert got[0][0] == "none"
    assert [v for v, _label in got[1:]] == [str(w.ids["plug"])]


def test_a_step_refuses_when_the_chosen_device_has_moved(w):
    assert w.start()["started"] is True
    w.store.change("devices", w.ids["dimmer"], address="99")
    w.mod.zwave._enabled = False
    w.plugin.c21DisabledAction()
    assert w.calls() == []
    notes = [r["text"] for r in w.plugin.c21.records if r.get("kind") == "note"]
    assert any("Test Dimmer" in t and "node 21" in t for t in notes), notes


@pytest.mark.parametrize("change, step, words", [
    ({"ownerProps": {"zwEncryptClassCmdMapStr": "25 20"}}, "c21DisabledAction", "S0"),
    ({"deviceTypeId": "zwLockType"}, "c21EnabledAction", "lock"),
    ({"batteryLevel": 60}, "c21DisabledAction", "battery"),
])
def test_a_step_refuses_a_chosen_dimmer_c21_may_no_longer_use(w, change, step, words):
    """Every step checks the chosen devices again, as ones C21 may use and not only by id and
    node: a dimmer that has since come to use S0, be a lock or run on a battery gets nothing."""
    assert w.start()["started"] is True
    w.store.change("devices", w.ids["dimmer"], **change)
    w.mod.zwave._enabled = step == "c21EnabledAction"
    getattr(w.plugin, step)()
    assert w.calls() == []
    notes = [r["text"] for r in w.plugin.c21.records if r.get("kind") == "note"]
    assert any("Test Dimmer" in t and words in t for t in notes), notes


def test_the_meter_reset_is_not_sent_to_a_plug_that_has_lost_its_meter(w):
    assert w.start()["started"] is True
    w.store.change("devices", w.ids["plug"], energyAccumTotal=None)
    w.mod.zwave._enabled = True
    assert w.plugin.c21EnabledAction()["started"] is True
    assert w.calls("resetEnergyAccumTotal") == []
    assert not [k for n, k in w.calls("sendRaw") if k.get("cmdBytes") == [0x32, 0x01, 0x00]]
    ends = [r for r in w.plugin.c21.records if r.get("kind") == "step_end"]
    assert "meter reset not sent" in ends[-1]["summary"]
    assert "has no energy meter" in ends[-1]["summary"]


def test_the_meter_reset_is_not_sent_to_a_plug_that_now_runs_on_a_battery(w):
    """The plug is checked again at the step as one C21 may use, a battery device included:
    no Meter Get and no reset go to it."""
    assert w.start()["started"] is True
    w.store.change("devices", w.ids["plug"], batteryLevel=60)
    w.mod.zwave._enabled = True
    assert w.plugin.c21EnabledAction()["started"] is True
    assert w.calls("resetEnergyAccumTotal") == []
    assert not [k for n, k in w.calls("sendRaw") if k.get("cmdBytes") == [0x32, 0x01, 0x00]]
    ends = [r for r in w.plugin.c21.records if r.get("kind") == "step_end"]
    assert "meter reset not sent" in ends[-1]["summary"]
    assert "runs on a battery" in ends[-1]["summary"]


def test_later_steps_refuse_plainly_when_no_dimmer_was_chosen(w):
    assert w.start()["started"] is True
    w.plugin.c21.run["devices"] = {}            # as a run opened without one would hold
    w.mod.zwave._enabled = False
    res = w.plugin.c21DisabledAction()
    assert res["started"] is False and "no dimmer or relay was chosen" in res["reason"]
    assert w.calls() == []


def test_frames_of_a_lock_or_s0_node_are_kept_with_the_payload_masked(w):
    assert w.start()["started"] is True
    door_report = [0x62, 0x03, 0xFF, 0x00, 0x00, 0xFE, 0xFE]
    w.plugin.zwaveCommandReceived({"bytes": incoming(56, door_report), "nodeId": 56,
                                   "endpoint": None})
    w.plugin.zwaveCommandSent({"bytes": outgoing(57, [0x25, 0x01, 0xFF]), "nodeId": 57,
                               "endpoint": None})
    w.plugin.zwaveCommandReceived({"bytes": incoming(21, [0x20, 0x03, 0x00]), "nodeId": 21,
                                   "endpoint": None})
    rep = w.report()
    by_node = {f["node"]: f for f in rep["frames"]}
    for node in (56, 57):
        f = by_node[node]
        assert f.get("masked") and f.get("bytes") is None, f
        assert "62 03" not in json.dumps(f) and "25 01" not in json.dumps(f)
    assert by_node[21].get("masked") is None and by_node[21]["command"] == "20 03 00"
    assert sorted(rep["locks"]["nodes"]) == [56, 57]
    assert "S0" in rep.get("masking", "") and "masked" in rep["summary"]


@pytest.mark.parametrize("source", ["Z-Wave Debug", "Z-Wave"])
def test_a_lock_or_s0_nodes_frame_in_a_log_line_is_masked_as_its_frame_is(w, source):
    assert w.start()["started"] is True
    texts = ["RCVD doorLockReport: " + c21.hex_of(incoming(56, [0x62, 0x03, 0xFF, 0x00, 0x00,
                                                                  0xFE, 0xFE])),
             "SENT switch: " + c21.hex_of(outgoing(57, [0x25, 0x01, 0xFF])),
             "node 56 sent report [62 03 FF]",
             "RCVD basicReport: " + c21.hex_of(incoming(21, [0x20, 0x03, 0x00]))]
    for text in texts:
        w.plugin.eventLogLineReceived({"TypeStr": source, "TypeVal": 0, "Message": text})
    got = [x["message"] for x in w.report()["lines"] if x["typeStr"] == source]
    assert got == ["RCVD doorLockReport: **", "SENT switch: **", "node 56 sent report [**]",
                   texts[3]]


def test_mask_line_masks_a_lock_nodes_frame_in_any_byte_form():
    frame = incoming(56, [0x62, 0x03, 0xFF])
    hexed = c21.hex_of(frame)
    assert c21.mask_line(f"got {hexed}", (56,)) == ("got **", 1)
    assert c21.mask_line(f"got {hexed}") == (f"got {hexed}", 0)       # 56 is no lock here
    assert c21.mask_line("got " + hexed.replace(" ", ""), (56,)) == ("got **", 1)
    decimals = ", ".join(str(b) for b in frame)
    assert c21.mask_line(f"got [{decimals}]", (56,)) == ("got [**]", 1)
    assert c21.mask_line("Node 56: [20 03 00] and [25 01]", (56,)) == ("Node 56: [**] and [**]", 2)
    assert c21.mask_line("node 21: [20 03 00]", (56,)) == ("node 21: [20 03 00]", 0)
    assert c21.mask_line("values 300, 400", (56,)) == ("values 300, 400", 0)
    # a frame of a class that is dropped is masked in a line too, whatever its node
    s2 = c21.hex_of(incoming(21, [0x9F, 0x03, 0x10, 0x11]))
    assert c21.mask_line(f"got {s2}") == ("got **", 1)
    # a byte printed just before the frame joins its run: an ACK, a length, a time
    assert c21.mask_line(f"got 06 {hexed}", (56,)) == ("got **", 1)
    assert c21.mask_line(f"frame 0B: {hexed}", (56,)) == ("frame **", 1)
    assert c21.mask_line(f"10:15:30 {hexed}", (56,)) == ("**", 1)
    assert c21.mask_line(f"got 06 {s2}") == ("got **", 1)
    # straight after another frame, one that is kept on its own
    other = c21.hex_of(incoming(21, [0x20, 0x03, 0x00]))
    assert c21.mask_line(f"got {other} {hexed}", (56,)) == ("got **", 1)
    assert c21.mask_line(f"got 06 {other}", (56,)) == (f"got 06 {other}", 0)
    # decimals with only spaces between them
    spaced = " ".join(str(b) for b in frame)
    assert c21.mask_line(f"got {spaced}", (56,)) == ("got **", 1)
    assert c21.mask_line(f"got 6 {spaced}", (56,)) == ("got **", 1)
    harmless = " ".join(str(b) for b in incoming(21, [0x20, 0x03, 0x00]))
    assert c21.mask_line(f"got {harmless}", (56,)) == (f"got {harmless}", 0)
    assert c21.mask_line("values 1 2 3 4 5", (56,)) == ("values 1 2 3 4 5", 0)
    # a node written in hex, or after from or to
    assert c21.mask_line("node 0x38: [20 03 00]", (56,)) == ("node 0x38: [**]", 1)
    assert c21.mask_line("from 056: [20 03 00]", (56,)) == ("from 056: [**]", 1)
    assert c21.mask_line("sent to 56 [20 03 00]", (56,)) == ("sent to 56 [**]", 1)
    assert c21.mask_line("node 0x15: [20 03 00]", (56,)) == ("node 0x15: [20 03 00]", 0)
    # runs of two kinds over the same bytes (hex "99, 98 63", decimal "99, 98") are one "**"
    assert c21.mask_line("got 99, 98 63", ()) == ("got **", 1)


def test_a_door_code_from_a_lock_is_still_dropped_not_masked(w):
    assert w.start()["started"] is True
    w.plugin.zwaveCommandReceived({"bytes": incoming(56, [0x63, 0x03, 0x01, 0x01] + MADE_UP_CODE),
                                   "nodeId": 56, "endpoint": None})
    rep = w.report()
    assert rep["frames"] == []
    assert sum(rep["dropped"].values()) == 1


def test_no_lock_node_is_built_in(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, with_lock=False)
    assert w.start()["started"] is True
    w.plugin.zwaveCommandReceived({"bytes": incoming(45, [0x62, 0x03, 0xFF]), "nodeId": 45,
                                   "endpoint": None})
    rep = w.report()
    assert [(f["node"], f.get("command")) for f in rep["frames"]] == [(45, "62 03 FF")]
    assert 45 not in rep["locks"]["nodes"]


def test_c21_1_refuses_when_it_cannot_look_for_locks(w, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("made-up lookup failure")
    monkeypatch.setattr(w.mod.devices, "iter", broken)
    res = w.start()
    assert res["started"] is False and "lock" in res["reason"].lower(), res
    assert w.plugin.c21.run is None


def test_the_report_names_no_document_file_or_home_folder(w):
    assert w.start()["started"] is True
    text = json.dumps(w.report())
    assert ".md" not in text and "/Users/" not in text


def test_the_menu_item_and_action_carry_the_two_pickers_with_no_default_device():
    for name, tag in (("MenuItems.xml", "MenuItem"), ("Actions.xml", "Action")):
        root = ET.parse(os.path.join(SP, name)).getroot()
        item = [x for x in root.findall(tag) if x.get("id") == "c21Start"][0]
        ui = item.find("ConfigUI")
        assert ui is not None, name
        fields = {f.get("id"): f for f in ui.findall("Field")}
        sender, plug = fields.get("c21Sender"), fields.get("c21Plug")
        assert sender is not None and plug is not None, name
        assert not sender.get("defaultValue")
        assert sender.find("List").get("method") == "c21SenderList"
        assert plug.find("List").get("method") == "c21PlugList"
        assert plug.get("defaultValue") == "none"


def test_c21_1_refuses_when_a_lock_s_node_cannot_be_read(w):
    w.store.add("devices", "Odd Lock", cls=fake_indigo.RelayDevice, address="", protocol=500,
                deviceTypeId="zwLockType", ownerProps={"IsLockSubType": True}, states={})
    res = w.start()
    assert res["started"] is False and "Odd Lock" in res["reason"], res
    assert w.plugin.c21.run is None


def test_a_node_counts_as_s0_when_either_props_source_says_so(w):
    """The lock and S0 check reads ownerProps and globalProps[the Z-Wave plugin] alike: either
    one saying S0 is enough, and one that cannot be read is not taken as "no"."""
    zw = c21.ZWAVE_PLUGIN_ID
    odd = w.store.add("devices", "Odd S0 Relay", cls=UnreadableProps, address="58",
                      protocol=500, globalProps={zw: {"zwEncryptClassCmdMapStr": "25 20"}},
                      states={}).id
    stale = w.store.add("devices", "Stale Relay", cls=fake_indigo.RelayDevice, address="59",
                        protocol=500, ownerProps={"zwEncryptClassCmdMapStr": "- none -"},
                        globalProps={zw: {"zwEncryptClassCmdMapStr": "25 20"}}, states={}).id
    offered = {v for v, _label in w.plugin.c21SenderList("", {}, "c21Start", 0)}
    assert str(odd) not in offered and str(stale) not in offered
    for dev_id in (odd, stale):
        got = w.plugin.c21StartMenu(w.choice(sender=str(dev_id), plug=None), "c21Start")
        assert isinstance(got, tuple) and "S0" in got[2].get("c21Sender", ""), got
    assert w.start()["started"] is True
    assert {58, 59} <= set(w.plugin.c21.run["lock_nodes"])


def test_c21_1_refuses_when_a_z_wave_devices_settings_cannot_be_read(w):
    odd = w.store.add("devices", "Unreadable Relay", cls=UnreadableProps, address="58",
                      protocol=500, states={}).id
    assert str(odd) not in {v for v, _label in w.plugin.c21SenderList("", {}, "c21Start", 0)}
    got = w.plugin.c21StartMenu(w.choice(sender=str(odd), plug=None), "c21Start")
    assert isinstance(got, tuple) and "could not be checked" in got[2].get("c21Sender", ""), got
    res = w.start()
    assert res["started"] is False and "Unreadable Relay" in res["reason"], res
    assert w.plugin.c21.run is None
    assert w.calls() == []


# Each way a device shows it is a lock or uses S0, on its own (lock_signal).
LOCK_SIGNALS = {
    "lock relay subtype": {"ownerProps": {"IsLockSubType": True}},
    "lock device type": {"deviceTypeId": "zwLockType", "ownerProps": {}},
    "Door Lock class": {"ownerProps": {"zwClassCmdBase": 98}},
    "S0 class map": {"ownerProps": {"zwEncryptClassCmdMap": {"c37": [1]},
                                    "zwEncryptClassCmdMapStr": "- none -"}},
    "S0 class list": {"ownerProps": {"zwEncryptClassCmdMapStr": "25 20",
                                     "zwEncryptClassCmdMap": {}}},
}


@pytest.mark.parametrize("signal", sorted(LOCK_SIGNALS))
def test_each_lock_or_s0_signal_on_its_own_is_enough(tmp_path, monkeypatch, signal):
    w = World(tmp_path, monkeypatch, with_lock=False)
    dev = w.store.add("devices", "Signal Relay", cls=fake_indigo.RelayDevice, address="61",
                      protocol=500, states={}, energyAccumTotal=0.0, **LOCK_SIGNALS[signal]).id
    assert str(dev) not in {v for v, _label in w.plugin.c21SenderList("", {}, "c21Start", 0)}
    assert str(dev) not in {v for v, _label in w.plugin.c21PlugList("", {}, "c21Start", 0)}
    got = w.plugin.c21StartMenu(w.choice(sender=str(dev), plug=None), "c21Start")
    assert isinstance(got, tuple) and "lock or uses S0" in got[2].get("c21Sender", ""), got
    got = w.plugin.c21StartMenu(w.choice(sender="dimmer", plug=str(dev)), "c21Start")
    assert isinstance(got, tuple) and "lock or uses S0" in got[2].get("c21Plug", ""), got
    assert w.start()["started"] is True
    assert 61 in w.plugin.c21.run["lock_nodes"]
    w.plugin.zwaveCommandReceived({"bytes": incoming(61, [0x25, 0x03, 0xFF]), "nodeId": 61,
                                   "endpoint": None})
    frames = [f for f in w.report()["frames"] if f["node"] == 61]
    assert len(frames) == 1 and frames[0].get("masked") and frames[0]["hex"] == "**"
