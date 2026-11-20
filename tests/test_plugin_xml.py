#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_plugin_xml.py
# Description: Tests for the Conformance plugin's XML (0.1.6): every file is well formed,
#              Events.xml carries probeEvent and probeEvent2 with one "note" textfield each,
#              the Configure dialog and the probeCustom device dialog keep every field they had
#              (same ids, same order, one dynamic list, so the measured A1/A2 callback order
#              still holds) and gain the U1/U2 fields with exactly the attributes the two
#              dialog questions ask about, and every CallbackMethod an XML file names exists in
#              plugin.py.
#              1.1 (review fixes): probeNewDialog, the only type a person creates, carries the
#              same static U1 menu and nothing else, so U1 is measured on a NEW device as well;
#              the menu gains Remove Edit Probe Leftovers and Fixtures.
#              1.2 (0.1.7, probe C5): the hidden actions runAutomationProbes and automationEcho
#              and the menu item Run Automation Probes; automationEcho's callback takes the
#              documented event_data parameter.
#              1.3 (0.1.8): the version; the marker item has its own file,
#              test_zwave_stick_marker.py.
#              1.4 (0.1.9): the version; the C21 items and actions are in test_c21.py.
#              1.5 (0.2.0): the version; the settings and C21's dialog are in
#              test_public_settings.py and test_c21_choice.py.
#              1.6: no text a person reads in the XML uses a semicolon, and the Mask
#              credentials help says which log lines are masked as the guide does.
# Author:      CliveS & Claude Opus 5.5
# Date:        07-10-2026 17:10 BST; 07-10-2026 18:15 BST; 08-10-2026 22:45 BST;
#              31-10-2026 12:05 GMT; 19-11-2026 10:10 GMT 0.1.9; 20-11-2026 15:10 GMT 0.2.0;
#              20-11-2026 17:50 GMT 1.6
# Version:     1.6

import ast
import glob
import os
import plistlib
import xml.etree.ElementTree as ET

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
BUNDLE = os.path.join(REPO, "Conformance.indigoPlugin", "Contents")
SP = os.path.join(BUNDLE, "Server Plugin")

# What each dialog held before 0.1.6, in order: the fields A1 (device) and A2 (Configure)
# were measured with. They must stay first and unchanged.
A1_FIELDS = [("note", "textfield"), ("flag", "checkbox"), ("choice", "menu"), ("press", "button")]
A2_FIELDS = [("intro", "label")] + A1_FIELDS
NEW_FIELDS = ["sepU", "u1Intro", "u1Menu", "u2Intro", "u2Flag", "u2ShowTrue", "u2ShowNotTrue",
              "u2Menu", "u2ShowZero", "u2ShowNotZero", "record"]


def parse(name):
    return ET.parse(os.path.join(SP, name)).getroot()


def plugin_methods():
    with open(os.path.join(SP, "plugin.py"), encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "Plugin":
            return {n.name for n in node.body if isinstance(n, ast.FunctionDef)}
    raise AssertionError("no Plugin class")


def probe_custom_configui():
    for dev in parse("Devices.xml").findall("Device"):
        if dev.get("id") == "probeCustom":
            return dev.find("ConfigUI")
    raise AssertionError("no probeCustom device")


DIALOGS = {"Configure (PluginConfig.xml)": (lambda: parse("PluginConfig.xml"), A2_FIELDS),
           "probeCustom device": (probe_custom_configui, A1_FIELDS)}


def fields(root):
    return {f.get("id"): f for f in root.findall("Field")}


def test_every_xml_file_is_well_formed():
    names = sorted(os.path.basename(p) for p in glob.glob(os.path.join(SP, "*.xml")))
    assert names == ["Actions.xml", "Devices.xml", "Events.xml", "MenuItems.xml",
                     "PluginConfig.xml"]
    for name in names:
        parse(name)


def test_info_plist_is_0_2_0_and_the_bundle_layout_version_is_untouched():
    with open(os.path.join(BUNDLE, "Info.plist"), "rb") as fh:
        info = plistlib.load(fh)
    assert info["PluginVersion"] == "0.2.0"
    assert info["CFBundleVersion"] == "1.0.0"


def test_events_xml_has_the_two_probe_events_with_one_note_field_each():
    events = parse("Events.xml").findall("Event")
    assert [e.get("id") for e in events] == ["probeEvent", "probeEvent2"]
    for event in events:
        assert event.findtext("Name")
        ui = event.find("ConfigUI").findall("Field")
        assert [(f.get("id"), f.get("type")) for f in ui] == [("note", "textfield")]


@pytest.mark.parametrize("dialog", sorted(DIALOGS))
def test_old_fields_stay_first_and_unchanged(dialog):
    get_root, old = DIALOGS[dialog]
    root = get_root()
    got = [(f.get("id"), f.get("type")) for f in root.findall("Field")]
    assert got[:len(old)] == old
    f = fields(root)
    choice = f["choice"]
    assert choice.get("defaultValue") == "none"
    lst = choice.find("List")
    assert (lst.get("class"), lst.get("method"), lst.get("dynamicReload")) == \
        ("self", "dynamicList", "true")
    assert choice.findtext("CallbackMethod") == "choiceChanged"
    assert f["press"].findtext("CallbackMethod") == "buttonPressed"
    assert f["flag"].get("defaultValue") == "false"
    # Still exactly one dynamic list, so opening the dialog makes one list call as before.
    dynamic = [x for x in root.iter("List") if x.get("class")]
    assert len(dynamic) == 1


@pytest.mark.parametrize("dialog", sorted(DIALOGS))
def test_u1_static_menu_with_an_empty_first_option(dialog):
    root = DIALOGS[dialog][0]()
    ids = [x.get("id") for x in root.findall("Field")]
    assert ids[-len(NEW_FIELDS):] == NEW_FIELDS
    menu = fields(root)["u1Menu"]
    assert menu.get("type") == "menu"
    assert menu.get("defaultValue") == ""
    lst = menu.find("List")
    assert lst.get("class") is None and lst.get("method") is None     # static
    options = [(o.get("value"), o.text) for o in lst.findall("Option")]
    assert options[0] == ("", "None")
    assert len(options) == 3 and all(v for v, _t in options[1:])


@pytest.mark.parametrize("dialog", sorted(DIALOGS))
def test_u2_negated_bindings_and_their_controls(dialog):
    f = fields(DIALOGS[dialog][0]())
    assert f["u2Flag"].get("type") == "checkbox"
    assert f["u2Flag"].get("defaultValue") == "false"
    menu_values = [o.get("value") for o in f["u2Menu"].find("List").findall("Option")]
    assert "0" in menu_values and f["u2Menu"].find("List").get("class") is None
    expected = {"u2ShowTrue": ("u2Flag", "true"), "u2ShowNotTrue": ("u2Flag", "!true"),
                "u2ShowZero": ("u2Menu", "0"), "u2ShowNotZero": ("u2Menu", "!0")}
    for fid, (bound_to, value) in expected.items():
        assert f[fid].get("visibleBindingId") == bound_to, fid
        assert f[fid].get("visibleBindingValue") == value, fid
    assert f["record"].get("type") == "button"
    assert f["record"].findtext("CallbackMethod") == "recordValues"
    # changing any U1/U2 control journals the values through the existing callback
    for fid in ("u1Menu", "u2Flag", "u2Menu"):
        assert f[fid].findtext("CallbackMethod") == "choiceChanged", fid


def test_every_callback_the_xml_names_exists_in_plugin_py():
    methods = plugin_methods()
    named = set()
    for name in ("Actions.xml", "Devices.xml", "Events.xml", "MenuItems.xml", "PluginConfig.xml"):
        root = parse(name)
        named |= {el.text.strip() for el in root.iter("CallbackMethod") if el.text}
        named |= {el.get("method") for el in root.iter("List")
                  if el.get("class") == "self" and el.get("method")}
    assert named - methods == set()
    assert {"runEditProbesAction", "cleanupEditProbesAction", "runEditProbesMenu",
            "makeEditFixturesMenu", "cleanupEditProbesMenu", "cleanupEditFixturesMenu",
            "recordValues", "runAutomationProbesAction", "runAutomationProbesMenu",
            "automationEchoAction"} <= named


def _u1_menu(root):
    menu = fields(root)["u1Menu"]
    return (menu.get("type"), menu.get("defaultValue"),
            [(o.get("value"), o.text) for o in menu.find("List").findall("Option")],
            menu.find("List").get("class"), menu.findtext("CallbackMethod"))


def test_u1_new_device_type_is_the_only_one_a_person_creates_and_holds_the_same_menu():
    devices = {d.get("id"): d for d in parse("Devices.xml").findall("Device")}
    creatable = [i for i, d in devices.items() if d.get("allowUserCreation") == "true"]
    assert creatable == ["probeNewDialog"]
    new = devices["probeNewDialog"].find("ConfigUI")
    assert [f.get("id") for f in new.findall("Field")] == ["u1Intro", "u1Menu", "record"]
    assert not [x for x in new.iter("List") if x.get("class")]       # no dynamic list
    assert _u1_menu(new) == _u1_menu(probe_custom_configui())
    assert fields(new)["record"].findtext("CallbackMethod") == "recordValues"
    # the name it asks for is one Remove Dialog Test Device deletes
    assert "zzConformanceProbe_dialog_new" in fields(new)["u1Intro"].findtext("Label")


def test_new_actions_are_hidden_and_menu_items_are_ids_unique():
    actions = {a.get("id"): a for a in parse("Actions.xml").findall("Action")}
    for aid in ("runEditProbes", "cleanupEditProbes", "runAutomationProbes", "automationEcho"):
        assert actions[aid].get("uiPath") == "hidden"
    assert actions["runAutomationProbes"].findtext("CallbackMethod") == "runAutomationProbesAction"
    assert actions["automationEcho"].findtext("CallbackMethod") == "automationEchoAction"
    menu = parse("MenuItems.xml").findall("MenuItem")
    ids = [m.get("id") for m in menu]
    assert len(ids) == len(set(ids))
    assert ids[-1] == "showPluginInfo"
    runner = [m for m in menu if m.get("id") == "runAutomationProbes"][0]
    assert runner.findtext("Name") == "Run Automation Probes"
    assert runner.findtext("CallbackMethod") == "runAutomationProbesMenu"


def test_automation_echo_takes_the_documented_event_data_parameter():
    """Indigo's plugin documentation: (self, action, dev, callerWaitingForResult, event_data=None).
    Indigo hands event_data only to a callback that takes it, so the name and place matter."""
    with open(os.path.join(SP, "plugin.py"), encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    cls = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Plugin"][0]
    fn = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "automationEchoAction"][0]
    assert [a.arg for a in fn.args.args] == ["self", "action", "dev", "callerWaitingForResult",
                                             "event_data"]
    assert fn.args.vararg is None and fn.args.kwarg is None


# Elements whose text the Indigo client shows a person.
USER_TEXT = ("Label", "Description", "Title", "Name", "Option")


def test_no_text_a_person_reads_in_the_xml_uses_a_semicolon():
    found = []
    for path in sorted(glob.glob(os.path.join(SP, "*.xml"))):
        for elem in ET.parse(path).getroot().iter():
            if elem.tag in USER_TEXT and ";" in (elem.text or ""):
                found.append(f"{os.path.basename(path)}: {elem.tag} {elem.text.strip()[:60]}")
    assert found == [], found


def test_the_mask_help_says_which_log_lines_are_masked_as_the_guide_does():
    """Masked are the lines whose source has the word Lock in it (recorder_core.LOCK_SOURCE),
    which is what the guide says, not every line a lock plugin logs."""
    helps = {f.get("id"): f.findtext("Label") for f in parse("PluginConfig.xml").findall("Field")}
    assert "whose source has the word Lock in it" in helps["maskHelp"]
    assert "a lock plugin logs" not in helps["maskHelp"]
