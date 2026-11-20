#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_public_settings.py
# Description: The settings that make Conformance 0.2.0 safe to publish, with plugin.py loaded
#              against tests/fake_indigo.py and HOME pointed at a temporary folder (nothing
#              here can reach the real one):
#              - a new install records nothing to disk until Record is ticked in Configure,
#                and then records into ~/Library/Application Support/Conformance;
#              - an install that recorded before 0.2.0 (its old folder exists) carries on in
#                that folder, recording, keeping every day, unmasked, and Configure shows it
#                so; no retention value ever prunes that folder;
#              - the retention limit removes only day files older than the limit, 0 keeps all,
#                and a stored value that is blank or not a number deletes nothing;
#              - credential-shaped props and lock plugins' log lines are masked on disk while
#                Mask credentials is ticked (the default), and names are matched narrowly
#                (accessToken and pincode, not happyHourTokens or pingInterval), plurals and a
#                number at the end included (userCodes, apiKey2); everything under such a
#                name, or under a diff path with such a name in it, is masked value by value
#                with its shape kept; a state's display copy (userCode.ui) with its state, a
#                variable's value by the variable's name, a change to it and a rename away
#                from such a name included, and each run of bytes in a Z-Wave line that could
#                hold a door code, in recordings and probe results alike (the whole line when
#                that check cannot run); pwd, bearer, cookie and authorisation anywhere, psk at
#                the end, local, shared and licence keys and hyphenated names;
#              - the capture-tools folder comes from Configure or CONFORMANCE_CAPTURE_DIR, and
#                a probe that needs it says so plainly when there is none;
#              - Run Probes writes beside the capture tools when they are set, else in the data
#                folder; the Python that runs the capture scripts is worked out, not fixed;
#              - a capture script missing from the folder is named, and nothing runs;
#              - the edit probes' second half (after P-T9's restart) gets the feed recorder's
#                folder, whether it finishes or cleans up;
#              - Configure refuses a retention that is not a whole number of days (an empty box
#                included), or a folder that does not exist;
#              - no test runs against the real home (tests/conftest.py).
# Author:      CliveS & Claude Opus 5.5
# Date:        20-11-2026 15:10 GMT; 20-11-2026 17:00 GMT the review's findings;
#              20-11-2026 17:30 GMT the second review's; 20-11-2026 17:50 GMT the third
#              review's: lists and groups of settings under a credential name, plurals,
#              numbers, the added code words and the names that stay clear; 20-11-2026
#              18:45 GMT 1.2, the fourth review's
# Version:     1.2

import datetime
import glob
import gzip
import importlib
import importlib.util
import json
import os
import stat
import sys
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SP = os.path.join(REPO, "Conformance.indigoPlugin", "Contents", "Server Plugin")
if SP not in sys.path:
    sys.path.insert(0, SP)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import fake_indigo          # noqa: E402
import locations            # noqa: E402

PLUGIN_ID = "com.clives.indigoplugin.conformance"
APP = os.path.join("Library", "Application Support")
NEW = os.path.join(APP, "Conformance", "plugin-recordings")
# The folder versions before 0.2.0 wrote to, as locations.py names it.
OLD = os.path.join(locations.OLD_BASE, locations.RECORDINGS)
MADE_UP = "zz-made-up-secret-7f3a"          # appears only where a credential would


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


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("CONFORMANCE_CAPTURE_DIR", raising=False)
    return h


def make(monkeypatch, prefs=None, house=None):
    """plugin.py loaded fresh against a fake house; start-up's probe tidies left out."""
    mod, store = fake_indigo.make_module()
    monkeypatch.setitem(sys.modules, "indigo", mod)
    if house:
        house(store)
    spec = importlib.util.spec_from_file_location("conformance_plugin_public_settings",
                                                  os.path.join(SP, "plugin.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    p = module.Plugin(PLUGIN_ID, "Conformance", "0.2.0", dict(prefs or {}))
    p.logger = Logger()
    p.module, p.fake_mod, p.fake_store = module, mod, store
    p._resume_edit_probes = lambda: None
    p._resume_automation_probes = lambda: None
    return p


def a_house(store):
    store.add("devices", "Porch Light", protocol=500, address="12",
              pluginProps={"password": MADE_UP, "apiKey": MADE_UP, "note": "plain words"},
              states={"pincode": MADE_UP, "onOffState": True})
    store.add("variables", "porch_mode", value="evening")


def day_text(folder):
    """Every day file in folder, decompressed, as one string ('' when there are none)."""
    out = []
    for path in sorted(glob.glob(os.path.join(str(folder), "*.jsonl*"))):
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8") as fh:
            out.append(fh.read())
    return "\n".join(out)


def every_day_file(home):
    return sorted(glob.glob(os.path.join(str(home), "**", "*.jsonl*"), recursive=True))


def infos(p):
    return [m for lvl, m in p.logger.lines if lvl == "INFO"]


def day(offset):
    return (datetime.date.today() + datetime.timedelta(days=offset)).isoformat()


def test_no_test_runs_against_the_real_home():
    """tests/conftest.py points HOME at a temporary folder for every test, so a test that
    leaves out the home fixture still cannot write to, or prune, the real data folder."""
    import pwd
    real = pwd.getpwuid(os.getuid()).pw_dir
    assert os.path.realpath(os.path.expanduser("~")) != os.path.realpath(real)
    assert "CONFORMANCE_CAPTURE_DIR" not in os.environ


# ------------------------------------------------------------------------------------------
# Recording: off for a new install, on when asked, carried on for an old one
# ------------------------------------------------------------------------------------------

def test_a_new_install_records_nothing_to_disk_until_asked(home, monkeypatch):
    p = make(monkeypatch, house=a_house)
    p.startup()
    p.eventLogLineReceived({"TypeStr": "Indigo Server", "Message": "hello", "TypeVal": 0})
    p.shutdown()
    assert every_day_file(home) == []
    assert any("not recording" in m for m in infos(p)), infos(p)
    assert "recordHouse" not in p.pluginPrefs          # nothing is decided on its behalf


def test_recording_when_asked_goes_to_the_new_folder(home, monkeypatch):
    p = make(monkeypatch, prefs={"recordHouse": True}, house=a_house)
    p.startup()
    p.shutdown()
    text = day_text(home / NEW)
    assert '"cb":"snapshot"' in text and "porch_mode" in text
    assert not os.path.exists(home / OLD)
    assert any(m.startswith("recording ") and str(home / NEW) in m for m in infos(p)), infos(p)


def test_an_install_that_recorded_before_keeps_recording_in_its_folder(home, monkeypatch):
    old = home / OLD
    old.mkdir(parents=True)
    with gzip.open(old / "2025-01-01.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write('{"t":1,"cb":"startup"}\n')
    p = make(monkeypatch, prefs={"note": ""}, house=a_house)
    p.startup()
    p.shutdown()
    assert p.pluginPrefs.get("recordHouse") is True
    assert p.pluginPrefs.get("retentionDays") == "0"
    assert '"cb":"snapshot"' in day_text(old)
    assert (old / "2025-01-01.jsonl.gz").exists()          # 0 days: nothing is ever removed
    assert not os.path.exists(home / NEW)
    assert any("as before" in m for m in infos(p)), infos(p)
    # and Configure opens showing it, so a Save leaves it recording
    shown = p.getPrefsConfigUiValues()
    shown = shown[0] if isinstance(shown, tuple) else shown
    assert shown.get("recordHouse") is True and shown.get("retentionDays") == "0"


def test_a_choice_made_in_configure_is_never_overruled(home, monkeypatch):
    (home / OLD).mkdir(parents=True)
    p = make(monkeypatch, prefs={"recordHouse": False, "retentionDays": "30"}, house=a_house)
    p.startup()
    p.shutdown()
    assert p.pluginPrefs["recordHouse"] is False
    assert every_day_file(home) == []


def test_saving_configure_turns_recording_on_and_off(home, monkeypatch):
    p = make(monkeypatch, house=a_house)
    p.startup()
    p._j("before")
    values = {"recordHouse": True, "retentionDays": "30", "captureDir": ""}
    p.pluginPrefs.update(values)          # Indigo assigns the new prefs before closed...
    p.closedPrefsConfigUi(dict(values), False)
    p._j("while_on")
    values = dict(values, recordHouse=False)
    p.pluginPrefs.update(values)
    p.closedPrefsConfigUi(dict(values), False)
    p._j("after_off")
    p.shutdown()
    text = day_text(home / NEW)
    assert '"cb":"while_on"' in text
    assert '"cb":"before"' not in text and '"cb":"after_off"' not in text


# ------------------------------------------------------------------------------------------
# Retention
# ------------------------------------------------------------------------------------------

def _plant(folder, names):
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_text("{}\n", encoding="utf-8")


def _dates_left(folder):
    return {n[:10] for n in os.listdir(folder) if n.endswith((".jsonl", ".jsonl.gz"))}


def test_retention_removes_only_day_files_older_than_the_limit(home, monkeypatch):
    folder = home / NEW
    others = ["c21-2020-01-01_000000.json", "edit-probes-2020-01-01_000000.json",
              "automation-probes-pending.json", "notes.txt", "2020-01-01.json"]
    _plant(folder, [f"{day(-31)}.jsonl.gz", f"{day(-30)}.jsonl.gz", f"{day(-1)}.jsonl"] + others)
    p = make(monkeypatch, prefs={"recordHouse": True, "retentionDays": "30"})
    p.startup()
    p.shutdown()
    left = _dates_left(folder)
    assert day(-31) not in left
    assert {day(-30), day(-1), day(0)} <= left
    for name in others:
        assert (folder / name).exists(), name


def test_retention_of_0_keeps_every_day(home, monkeypatch):
    folder = home / NEW
    _plant(folder, [f"{day(-400)}.jsonl.gz", f"{day(-31)}.jsonl.gz"])
    p = make(monkeypatch, prefs={"recordHouse": True, "retentionDays": "0"})
    p.startup()
    p.shutdown()
    assert {day(-400), day(-31)} <= _dates_left(folder)


def test_the_limit_still_applies_after_recording_is_switched_off(home, monkeypatch):
    folder = home / NEW
    _plant(folder, [f"{day(-400)}.jsonl.gz", f"{day(-2)}.jsonl.gz"])
    p = make(monkeypatch, prefs={"recordHouse": False, "retentionDays": "30"})
    p.startup()
    p.shutdown()
    assert _dates_left(folder) == {day(-2)}            # and nothing new was written


@pytest.mark.parametrize("stored", ["", "abc", "-5"])
def test_a_stored_retention_that_is_not_a_number_deletes_nothing(home, monkeypatch, stored):
    """Only a pref that was never set means the 30-day default. A stored value that is blank
    or not a whole number of days keeps every day, with a warning, since a deleted day cannot
    come back."""
    folder = home / NEW
    _plant(folder, [f"{day(-400)}.jsonl.gz", f"{day(-31)}.jsonl.gz"])
    p = make(monkeypatch, prefs={"recordHouse": True, "retentionDays": stored})
    p.startup()
    p.shutdown()
    assert {day(-400), day(-31)} <= _dates_left(folder)
    warned = [m for lvl, m in p.logger.lines if lvl == "WARNING"]
    assert any("Keep recordings for" in m and "nothing is deleted" in m for m in warned), warned


def test_the_folder_versions_before_0_2_0_used_is_never_pruned(home, monkeypatch):
    """Its day files cannot be made again, so no retention value removes one: not a Save
    with a limit, not a cleared field, not the hourly prune."""
    old = home / OLD
    _plant(old, [f"{day(-400)}.jsonl.gz", f"{day(-43)}.jsonl.gz", f"{day(-31)}.jsonl.gz"])
    p = make(monkeypatch)
    p.startup()
    assert p.pluginPrefs.get("retentionDays") == "0"
    assert p.validatePrefsConfigUi({"recordHouse": True, "retentionDays": "", "captureDir": ""}
                                   )[0] is False
    values = {"recordHouse": True, "retentionDays": "30", "captureDir": ""}
    assert p.validatePrefsConfigUi(dict(values))[0] is True
    p.pluginPrefs.update(values)
    p.closedPrefsConfigUi(dict(values), False)
    assert p._prune() == []
    p.shutdown()
    assert {day(-400), day(-43), day(-31)} <= _dates_left(old)
    said = " ".join(m for _lvl, m in p.logger.lines)
    assert "nothing in it is deleted" in said, said


# ------------------------------------------------------------------------------------------
# Masking
# ------------------------------------------------------------------------------------------

def test_credential_props_and_states_are_masked_on_disk(home, monkeypatch):
    p = make(monkeypatch, prefs={"recordHouse": True}, house=a_house)
    p.startup()
    dev = next(iter(p.fake_mod.devices))
    new = p.fake_store.get("devices", dev.id)
    new.pluginProps = {"password": MADE_UP + "-2", "apiKey": MADE_UP, "note": "changed words"}
    p.deviceUpdated(dev, new)
    p.shutdown()
    text = day_text(home / NEW)
    assert MADE_UP not in text
    assert "plain words" in text and "changed words" in text
    assert "<masked>" in text
    # the in-memory journal the probes read is not masked: only what reaches disk is
    assert any(MADE_UP in json.dumps(r) for r in p.journal)


def test_lines_from_a_lock_plugin_are_masked_on_disk(home, monkeypatch):
    p = make(monkeypatch, prefs={"recordHouse": True})
    p.startup()
    for source in ("Z-Wave Lock Manager", "Z-Wave Lock Manager Error", "Smart Lock Debug"):
        p.eventLogLineReceived({"TypeStr": source, "TypeVal": 0,
                                "Message": f"user 3 unlocked with code {MADE_UP}"})
    p.eventLogLineReceived({"TypeStr": "Z-Wave", "TypeVal": 0, "Message": "sent \"Porch Light\" on"})
    p.shutdown()
    text = day_text(home / NEW)
    assert MADE_UP not in text
    assert "Z-Wave Lock Manager" in text           # the line is still there, its words are not
    assert 'sent \\"Porch Light\\" on' in text


def _change_porch_light(p):
    dev = next(iter(p.fake_mod.devices))
    new = p.fake_store.get("devices", dev.id)
    new.pluginProps = {"password": MADE_UP + "-2", "apiKey": MADE_UP, "note": "changed words"}
    p.deviceUpdated(dev, new)


def test_the_install_that_recorded_before_keeps_recording_unmasked_as_it_did(home, monkeypatch):
    """0.1.x wrote every value as it was, and what reads its recordings compares them with
    the real values, so the carried install keeps masking off; Configure shows it so."""
    (home / OLD).mkdir(parents=True)
    p = make(monkeypatch, house=a_house)
    p.startup()
    _change_porch_light(p)
    p.eventLogLineReceived({"TypeStr": "Smart Lock Debug", "TypeVal": 0,
                            "Message": f"made-up line {MADE_UP}"})
    p.shutdown()
    assert p.pluginPrefs.get("maskRecords") is False
    text = day_text(home / OLD)
    assert MADE_UP in text and "<masked" not in text
    assert any("as before" in m and "unmasked" in m for m in infos(p)), infos(p)


@pytest.mark.parametrize("mask", [True, False])
def test_masking_is_a_setting_on_unless_unticked(home, monkeypatch, mask):
    prefs = {"recordHouse": True} if mask else {"recordHouse": True, "maskRecords": False}
    p = make(monkeypatch, prefs=prefs, house=a_house)
    p.startup()
    _change_porch_light(p)
    p.shutdown()
    text = day_text(home / NEW)
    assert (MADE_UP in text) is not mask
    assert ("<masked>" in text) is mask


def test_saving_configure_switches_masking(home, monkeypatch):
    p = make(monkeypatch, prefs={"recordHouse": True}, house=a_house)
    p.startup()
    values = {"recordHouse": True, "maskRecords": False, "retentionDays": "30", "captureDir": ""}
    p.pluginPrefs.update(values)
    p.closedPrefsConfigUi(dict(values), False)
    _change_porch_light(p)
    p.shutdown()
    assert MADE_UP in day_text(home / NEW)


def test_the_masking_setting_sits_under_record_and_is_ticked_to_start_with():
    import xml.etree.ElementTree as ET
    root = ET.parse(os.path.join(SP, "PluginConfig.xml")).getroot()
    fields = root.findall("Field")
    ids = [f.get("id") for f in fields]
    mask = fields[ids.index("maskRecords")]
    assert mask.get("type") == "checkbox" and mask.get("defaultValue") == "true"
    assert ids.index("recordHouse") < ids.index("maskRecords") < ids.index("retentionDays")


@pytest.mark.parametrize("prefs, old, want", [
    ({}, False, "off"),
    ({"recordHouse": True}, False, "on, keeping 30 days, masked"),
    ({"recordHouse": True, "retentionDays": "0", "maskRecords": False}, False,
     "on, keeping every day, unmasked"),
    ({}, True, "on, keeping every day, unmasked"),
    ({"recordHouse": True, "retentionDays": "30", "maskRecords": True}, True,
     "on, keeping every day, masked"),
])
def test_show_plugin_info_says_how_it_records(home, monkeypatch, prefs, old, want):
    if old:
        (home / OLD).mkdir(parents=True)
    p = make(monkeypatch, prefs=prefs)
    shown = []
    monkeypatch.setattr(p.module, "log_startup_banner",
                        lambda *args, extras=None: shown.append(dict(extras or [])))
    p.showPluginInfo()
    assert shown and shown[0]["Recording:"] == want


@pytest.mark.parametrize("name", [
    "password", "Password2", "apiKey", "api_key", "networkKey", "s2Key", "secret", "clientSecret",
    "token", "accessToken", "refresh_token", "tokenValue", "credentials", "pin", "PIN", "pincode",
    "pinNumber", "userPin", "doorPin", "userCode", "userCode1", "keypadCode", "lockCode",
    "QRCode", "msgUser", "passcode", "key",
    # a PIN under any name, as a word at the end of it, numbered or not
    "alarmPin", "installerPin", "panelPIN", "pin1", "pin_code", "pinCode1", "ALARM_PIN",
    "userpin", "armpin", "gatePin", "safePin2", "garage_pin",
    # a code after an alarm or panel word, numbered or not
    "alarmCode", "disarmCode", "securityCode", "installerCode", "panelCode", "userCode_1",
    "alarm_code_2",
    # tokens, more than one or numbered
    "tokens", "token1", "access_tokens"])
def test_names_that_look_like_a_credential_are_masked(name):
    import recorder_core as rc
    assert rc.is_credential_key(name)


@pytest.mark.parametrize("name", [
    "tokenExpiry", "tokensUsed", "tokenCount", "pingInterval", "pinging", "pinned", "spin",
    "spinCount", "spinning", "opinion", "onOffState", "note", "address", "keypadEnabled",
    "codeVersion", "zipcode", "barcode", "keyframe", "monkey"])
def test_ordinary_names_are_not_masked(name):
    import recorder_core as rc
    assert not rc.is_credential_key(name)


def test_a_token_name_holding_a_number_is_a_count_and_is_kept():
    """happyHourTokens is a count: a name ending in token or tokens is masked unless its value
    is a number. Nothing else is let off for being a number: a PIN can be one."""
    import recorder_core as rc
    assert rc.is_credential_key("happyHourTokens")            # by its name alone
    assert not rc.is_credential_key("happyHourTokens", 3)
    assert not rc.is_credential_key("tokens", 2.5)
    assert rc.is_credential_key("tokens", "a1b2c3")
    assert rc.is_credential_key("accessToken", "a1b2c3")
    assert rc.is_credential_key("userPin", 1234) and rc.is_credential_key("alarmCode", 4321)
    out = rc.mask_record({"happyHourTokens": 4, "apiTokens": "a1b2c3", "alarmPin": 1234,
                          "diff": [["change", "states.tokens", "old", "new"],
                                   ["change", "states.tokens", 1, 2],
                                   ["change", "states.panelCode", 1111, 2222]]})
    assert out == {"happyHourTokens": 4, "apiTokens": "<masked>", "alarmPin": "<masked>",
                   "diff": [["change", "states.tokens", "<masked>", "<masked>"],
                            ["change", "states.tokens", 1, 2],
                            ["change", "states.panelCode", "<masked>", "<masked>"]]}


def test_an_ordinary_state_change_reaches_the_disk_as_it_was():
    import recorder_core as rc
    rec = {"cb": "deviceUpdated", "diff": [["change", "states.happyHourTokens", 2, 3],
                                            ["change", "states.pincode", "1111", "2222"]]}
    out = rc.mask_record(rec)
    assert out["diff"][0] == ["change", "states.happyHourTokens", 2, 3]
    assert out["diff"][1] == ["change", "states.pincode", "<masked>", "<masked>"]


@pytest.mark.parametrize("name", [
    # more than one, or a number at the end
    "pins", "PINS", "userPins", "pinCodes", "pin_codes_2", "codes", "userCodes",
    "alarm_codes_2", "keys", "Keys", "apiKeys", "networkKeys2", "key1", "key_2", "apiKey2",
    "s0Key2", "passwords", "secrets", "secret_3", "credentials2", "tokenValues", "tokenValue2",
    "pass2", "msgUser2",
    # a code or PIN after the words added in 0.2.0's last review
    "garageCode", "gate_code", "gateCode2", "duressCode", "duressPin", "pairingCode",
    "setupCode", "homekitCode", "homekit_code", "homekitSetupCode", "homekitPin", "authCode",
    "verificationCode", "unlockCode", "unlock_codes",
    # a code on its own
    "code", "Code", "code_1", "code2", "codes_3"])
def test_plurals_numbers_and_the_added_code_words_are_masked(name):
    import recorder_core as rc
    assert rc.is_credential_key(name)


@pytest.mark.parametrize("name", [
    "errorCode", "statusCode", "countryCode", "responseCodes", "codec", "codecs", "decode",
    "postcode", "unicode", "codesVersion", "setupComplete", "pairingMode", "authMode",
    "homekitEnabled", "gateOpen", "garageDoorState", "verificationStatus", "unlockedBy",
    "duressAlarm", "spins", "opinions", "pingIntervals", "hotkeys", "monkeys", "keyCount",
    "keypadLocked", "passed", "bypassMode", "accumEnergyTotal", "curEnergyLevel",
    "energyAccumTimeDelta", "energyAccumBaseTime"])
def test_names_near_the_added_ones_stay_clear(name):
    import recorder_core as rc
    assert not rc.is_credential_key(name)


def test_every_value_under_a_credential_name_is_masked_keeping_its_shape():
    """A credential name holding a list or a group of settings: every value under it is
    masked, at any depth, with the keys and the shape kept. A blank, None or a tick box stays,
    as it does on its own, and under a token name a number stays (a count)."""
    import recorder_core as rc
    rec = {"pluginProps": {
        "credentials": {"user": "zz-user", "secret2": MADE_UP, "port": 8443, "on": True,
                        "spare": "", "list": [MADE_UP, {"inner": MADE_UP}]},
        "userCodes": [MADE_UP, "4321", None],
        "pins": {"1": 1234, "2": "5678"},
        "apiTokens": {"used": 3, "value": MADE_UP},
        "note": "plain words", "zones": [1, 2, 3]}}
    assert rc.mask_record(rec) == {"pluginProps": {
        "credentials": {"user": "<masked>", "secret2": "<masked>", "port": "<masked>",
                        "on": True, "spare": "",
                        "list": ["<masked>", {"inner": "<masked>"}]},
        "userCodes": ["<masked>", "<masked>", None],
        "pins": {"1": "<masked>", "2": "<masked>"},
        "apiTokens": {"used": 3, "value": "<masked>"},
        "note": "plain words", "zones": [1, 2, 3]}}


def test_a_diff_whose_path_passes_through_a_credential_name_is_masked():
    """A diff path counts as a credential's when any part of it is a credential name, and a
    list or group of settings in it is masked value by value, keeping its shape."""
    import recorder_core as rc
    rec = {"cb": "deviceUpdated", "diff": [
        ["change", "pluginProps.credentials.user", "zz-old", "zz-new"],
        ["add", "pluginProps.userCodes", None, {"1": MADE_UP, "2": "4321"}],
        ["change", "pluginProps.pins", [1111], [2222, 3333]],
        ["remove", "globalProps.com.example.door.keys", ["a1", "b2"], None],
        ["change", "states.tokens", 1, 2],
        ["add", "pluginProps", None, {"password": MADE_UP, "note": "plain words"}],
        ["change", "states.curEnergyLevel", 1.5, 2.5]]}
    assert rc.mask_record(rec)["diff"] == [
        ["change", "pluginProps.credentials.user", "<masked>", "<masked>"],
        ["add", "pluginProps.userCodes", None, {"1": "<masked>", "2": "<masked>"}],
        ["change", "pluginProps.pins", ["<masked>"], ["<masked>", "<masked>"]],
        ["remove", "globalProps.com.example.door.keys", ["<masked>", "<masked>"], None],
        ["change", "states.tokens", 1, 2],
        ["add", "pluginProps", None, {"password": "<masked>", "note": "plain words"}],
        ["change", "states.curEnergyLevel", 1.5, 2.5]]


def test_a_group_of_settings_under_a_credential_name_never_reaches_the_disk(home, monkeypatch):
    def house(store):
        store.add("devices", "Gate Keypad", protocol=500, address="14",
                  pluginProps={"credentials": {"user": MADE_UP, "list": [MADE_UP]},
                               "userCodes": [MADE_UP], "note": "plain words"},
                  states={"onOffState": True})
    p = make(monkeypatch, prefs={"recordHouse": True}, house=house)
    p.startup()
    dev = next(iter(p.fake_mod.devices))
    new = p.fake_store.get("devices", dev.id)
    new.pluginProps = {"credentials": {"user": MADE_UP + "-2", "list": [MADE_UP, MADE_UP]},
                       "userCodes": [MADE_UP, MADE_UP + "-3"], "note": "changed words"}
    p.deviceUpdated(dev, new)
    p.shutdown()
    text = day_text(home / NEW)
    assert MADE_UP not in text
    assert "plain words" in text and "changed words" in text
    assert '"credentials":{"user":"<masked>"' in text


def test_a_state_s_display_copy_is_masked_with_the_state():
    """Indigo keeps "<state>.ui" beside a state given a display value, usually holding the
    same text. A dict key counts by its parts between dots, as a diff path does."""
    import recorder_core as rc
    rec = {"obj": {"states": {"userCode": MADE_UP, "userCode.ui": MADE_UP, "pin.ui": MADE_UP,
                              "token.ui": MADE_UP, "apiKey.ui": MADE_UP, "code.ui": MADE_UP,
                              "curEnergyLevel.ui": "1.5 W", "onOffState.ui": "on",
                              "curEnergyLevel": 1.5}}}
    assert rc.mask_record(rec) == {"obj": {"states": {
        "userCode": "<masked>", "userCode.ui": "<masked>", "pin.ui": "<masked>",
        "token.ui": "<masked>", "apiKey.ui": "<masked>", "code.ui": "<masked>",
        "curEnergyLevel.ui": "1.5 W", "onOffState.ui": "on", "curEnergyLevel": 1.5}}}
    rec = {"diff": [["add", "states", None, {"pinCode.ui": MADE_UP, "onOffState.ui": "off"}],
                    ["change", "states.userCode.ui", MADE_UP, MADE_UP + "-2"]]}
    assert rc.mask_record(rec)["diff"] == [
        ["add", "states", None, {"pinCode.ui": "<masked>", "onOffState.ui": "off"}],
        ["change", "states.userCode.ui", "<masked>", "<masked>"]]


def test_a_state_s_display_copy_never_reaches_the_disk(home, monkeypatch):
    def house(store):
        store.add("devices", "Front Keypad", protocol=500, address="15",
                  states={"userCode": MADE_UP, "userCode.ui": MADE_UP, "onOffState": True,
                          "onOffState.ui": "on"})
    p = make(monkeypatch, prefs={"recordHouse": True}, house=house)
    p.startup()
    p.shutdown()
    text = day_text(home / NEW)
    assert MADE_UP not in text
    assert '"userCode.ui":"<masked>"' in text and '"onOffState.ui":"on"' in text


def _variables(store):
    store.add("variables", "alarm_code", value=MADE_UP)
    store.add("variables", "weatherApiKey", value=MADE_UP)
    store.add("variables", "porch_mode", value="evening")


def _update_variable(p, var_name, **fields):
    old = next(v for v in p.fake_mod.variables if v.name == var_name)
    new = p.fake_store.get("variables", old.id)
    for key, val in fields.items():
        setattr(new, key, val)
    p.variableUpdated(old, new)


def test_a_variable_with_a_credential_s_name_never_reaches_the_disk(home, monkeypatch):
    """A variable is recorded as {name, value}, so its value sits under the key value: it is
    masked when the variable's name is a credential's, and so is a change to it, a change
    that renames it away from such a name included."""
    p = make(monkeypatch, prefs={"recordHouse": True}, house=_variables)
    p.startup()
    _update_variable(p, "alarm_code", value=MADE_UP + "-2")
    _update_variable(p, "porch_mode", value="night")
    _update_variable(p, "weatherApiKey", name="weather_spare", value=MADE_UP + "-3")
    p.shutdown()
    text = day_text(home / NEW)
    assert MADE_UP not in text
    assert "evening" in text and "night" in text and "weather_spare" in text
    assert '"name":"alarm_code"' in text


def test_a_variable_record_is_masked_by_its_name():
    import recorder_core as rc
    assert rc.mask_record({"obj": {"name": "alarm_code", "value": "1234", "id": 7}}) == \
        {"obj": {"name": "alarm_code", "value": "<masked>", "id": 7}}
    assert rc.mask_record({"obj": {"name": "porch_mode", "value": "night"}}) == \
        {"obj": {"name": "porch_mode", "value": "night"}}
    rec = {"cb": "variableUpdated", "obj": {"name": "api_token", "value": "b2"},
           "diff": [["change", "value", "a1", "b2"]]}
    assert rc.mask_record(rec) == {"cb": "variableUpdated",
                                   "obj": {"name": "api_token", "value": "<masked>"},
                                   "diff": [["change", "value", "<masked>", "<masked>"]]}
    rec = {"cb": "variableUpdated", "obj": {"name": "spare", "value": "b2"},
           "diff": [["change", "name", "userPin", "spare"], ["change", "value", "a1", "b2"]]}
    assert rc.mask_record(rec) == {"cb": "variableUpdated",
                                   "obj": {"name": "spare", "value": "<masked>"},
                                   "diff": [["change", "name", "userPin", "spare"],
                                            ["change", "value", "<masked>", "<masked>"]]}
    rec = {"cb": "variableUpdated", "obj": {"name": "porch_mode", "value": "night"},
           "diff": [["change", "value", "evening", "night"]]}
    assert rc.mask_record(rec) == rec


# A User Code Report from node 14 (made-up digits), a Security 2 frame and a Door Lock Logging
# record, each as Indigo's Z-Wave debug lines print a frame, and the same code as decimals.
CODE_FRAME = "01 0C 00 04 00 0E 06 63 03 01 01 37 39 31 35"
S2_FRAME = "01 0A 00 04 00 0E 04 9F 03 10 20"
LOGGING_FRAME = "01 0B 00 04 00 0E 05 4C 04 37 39 31"
BASIC_REPORT = "01 09 00 04 00 0E 03 20 03 FF"


def test_a_z_wave_line_has_every_run_of_bytes_that_could_hold_a_code_masked():
    import recorder_core as rc
    for message in (f"received: {CODE_FRAME}", f"received: {S2_FRAME}",
                    f"received: {LOGGING_FRAME}", "user code report 99, 3, 1, 1, 55, 57"):
        for source in ("Z-Wave", "Z-Wave Debug", "Z-Wave Error"):
            out = rc.mask_record({"TypeStr": source, "Message": message})["Message"]
            assert out.endswith("**") and "37 39" not in out and "55, 57" not in out, out
    # what holds no code is kept as it was, and a line from any other source is not touched
    for source, message in (("Z-Wave", 'sent "Porch Light" on'),
                            ("Z-Wave Debug", f"received: {BASIC_REPORT}"),
                            ("Some Plugin", f"echo {CODE_FRAME}")):
        rec = {"TypeStr": source, "Message": message}
        assert rc.mask_record(rec) == rec


def test_a_z_wave_line_that_cannot_be_checked_is_masked_whole(monkeypatch):
    import recorder_core as rc
    monkeypatch.setitem(sys.modules, "c21", None)        # import c21 now fails
    out = rc.mask_record({"TypeStr": "Z-Wave Debug", "Message": f"received: {CODE_FRAME}"})
    assert out["Message"] == rc.ZWAVE_LINE_MASK


def test_z_wave_lines_are_masked_on_disk_and_in_probe_results(home, monkeypatch):
    import automation_runner as ar
    import edit_probes as ep
    p = make(monkeypatch, prefs={"recordHouse": True})
    p.startup()
    p.eventLogLineReceived({"TypeStr": "Z-Wave Debug", "TypeVal": 0,
                            "Message": f"received: {CODE_FRAME}"})
    p.eventLogLineReceived({"TypeStr": "Z-Wave", "TypeVal": 0, "Message": 'sent "Porch Light" on'})
    p.shutdown()
    text = day_text(home / NEW)
    assert "63 03" not in text and "received: **" in text
    assert 'sent \\"Porch Light\\" on' in text
    rec = {"t": 1.0, "cb": "eventLogLineReceived",
           "args": [{"TypeStr": "Z-Wave Debug", "TypeVal": 0, "Message": f"received: {CODE_FRAME}"}]}
    assert ep.log_line(rec)["message"] == "received: **"
    assert ar.log_line(rec)["message"] == "received: **"


@pytest.mark.parametrize("name", [
    "psk", "wifiPsk", "noise_psk", "psk2", "pwd", "mqttPwd", "pwd_2", "localKey", "sharedKey",
    "preSharedKey", "licenseKey", "licence_key", "bearer", "bearerToken", "authorization",
    "authorisationHeader", "cookie", "sessionCookie", "api-key", "gate-code", "alarm-pin",
    "pin-code", "access-token", "pass-2", "api-keys-2"])
def test_the_names_added_in_the_fourth_review_are_masked(name):
    import recorder_core as rc
    assert rc.is_credential_key(name)


@pytest.mark.parametrize("name", [
    "local", "localTime", "shared", "sharedFolder", "license", "licenseExpiry", "pskMode",
    "spin-count", "ping-interval", "error-code", "status-code", "hot-keys", "key-count"])
def test_names_near_the_fourth_review_s_stay_clear(name):
    import recorder_core as rc
    assert not rc.is_credential_key(name)


# ------------------------------------------------------------------------------------------
# The capture tools folder and the interpreter
# ------------------------------------------------------------------------------------------

class Ran:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")


def _tools(tmp_path, *names):
    cap = tmp_path / "capture-tools"
    (cap / "capture").mkdir(parents=True)
    for name in names:
        (cap / "capture" / name).write_text("# made up\n", encoding="utf-8")
    return cap


@pytest.mark.parametrize("which", ["http", "message"])
def test_a_probe_that_needs_the_capture_tools_says_so_when_none_are_set(home, monkeypatch, which):
    p = make(monkeypatch, house=a_house)
    ran = Ran()
    monkeypatch.setattr(p.module.subprocess, "run", ran)
    if which == "http":
        p._run_http_probes()
    else:
        p._run_script_probe("message_probes.py", "message")
    assert ran.calls == []
    said = " ".join(m for _lvl, m in p.logger.lines)
    assert "Capture tools folder" in said, said
    assert "Capture tools folder" in json.dumps(p.probe_state["last"])


@pytest.mark.parametrize("which", ["http", "message"])
def test_a_probe_whose_capture_script_is_not_in_the_folder_says_so(home, monkeypatch, tmp_path,
                                                                  which):
    """A folder is set but holds no capture/<script>: nothing runs, the warning names the
    missing file, and "probes started" (which a log watcher excuses errors by) is not logged."""
    cap = tmp_path / "empty-tools"
    (cap / "capture").mkdir(parents=True)
    p = make(monkeypatch, prefs={"captureDir": str(cap)}, house=a_house)
    ran = Ran()
    monkeypatch.setattr(p.module.subprocess, "run", ran)
    if which == "http":
        p._run_http_probes()
    else:
        p._run_script_probe("message_probes.py", "message")
    assert ran.calls == []
    said = " ".join(m for _lvl, m in p.logger.lines)
    assert "is not there" in said and str(cap / "capture") in said, said
    assert "probes started" not in said
    assert "is not there" in json.dumps(p.probe_state["last"])


def test_the_capture_tools_folder_comes_from_configure_or_the_environment(home, monkeypatch, tmp_path):
    cap = _tools(tmp_path, "http_probes.py", "message_probes.py")
    p = make(monkeypatch, prefs={"captureDir": str(cap)}, house=a_house)
    ran = Ran()
    monkeypatch.setattr(p.module.subprocess, "run", ran)
    p._run_http_probes()
    assert ran.calls and ran.calls[-1][1] == str(cap / "capture" / "http_probes.py")
    assert ran.calls[-1][4] == str(cap / "data" / "golden" / "http-2025.2.json")
    other = _tools(tmp_path / "x", "http_probes.py", "message_probes.py")
    monkeypatch.setenv("CONFORMANCE_CAPTURE_DIR", str(other))
    p._run_script_probe("message_probes.py", "message")
    assert ran.calls[-1][1] == str(other / "capture" / "message_probes.py")
    assert ran.calls[-1][2] == str(other / "data" / "golden" / "message-2025.2.json")


def test_the_python_that_runs_the_capture_scripts_is_worked_out(home, monkeypatch, tmp_path):
    cap = _tools(tmp_path, "message_probes.py")
    fake_bin = tmp_path / "py" / "bin"
    fake_bin.mkdir(parents=True)
    exe = fake_bin / "python3.13"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(sys, "executable", str(exe))
    p = make(monkeypatch, prefs={"captureDir": str(cap)})
    ran = Ran()
    monkeypatch.setattr(p.module.subprocess, "run", ran)
    p._run_script_probe("message_probes.py", "message")
    assert ran.calls and ran.calls[-1][0] == str(exe)


@pytest.mark.parametrize("set_tools", [True, False])
def test_run_probes_writes_beside_the_capture_tools_or_in_the_data_folder(home, monkeypatch,
                                                                         tmp_path, set_tools):
    cap = _tools(tmp_path)
    p = make(monkeypatch, prefs={"captureDir": str(cap)} if set_tools else {})
    import probes_plugin
    seen = []
    monkeypatch.setattr(importlib, "reload", lambda m: m)
    monkeypatch.setattr(probes_plugin, "run", lambda plugin, out: seen.append(out) or "ok")
    p._run_probes()
    want = (cap / "data" / "golden") if set_tools else (home / NEW)
    assert seen == [str(want / "plugin-probes-2025.2.json")]


def test_edit_and_automation_probes_take_the_capture_tools_folder(home, monkeypatch, tmp_path):
    cap = _tools(tmp_path)
    p = make(monkeypatch, prefs={"captureDir": str(cap)})
    ep = p._edit_module()
    assert ep.INDIDB_PY == str(cap / "capture" / "indidb.py")
    ar = p._automation_module()
    assert ar.CAPTURE == str(cap / "capture" / "automation_probes.py")
    assert ar.INDIDB_PY == str(cap / "capture" / "indidb.py")
    p.pluginPrefs["captureDir"] = ""
    ep = p._edit_module()
    with pytest.raises(Exception) as got:
        ep.load_indidb()
    assert "Capture tools folder" in str(got.value)
    ar = p._automation_module()
    assert "Capture tools folder" in (ar.pinned_problem() or "")


def test_the_edit_probes_read_the_feed_recorder_beside_the_data_folder(home, monkeypatch):
    p = make(monkeypatch)
    got = {}

    def run(plugin, rec_dir, only="", restart=True, recorder_dir=None):
        got.update(rec_dir=rec_dir, recorder_dir=recorder_dir)
        return {"restarting": False}
    ns = types.SimpleNamespace(run=run, problems=lambda s: [], db_check_instructions=lambda s: "")
    monkeypatch.setattr(p, "_edit_module", lambda: ns)
    p._run_edit_job("run", {"only": "", "restart": False})
    assert got.get("rec_dir") == str(home / NEW)
    assert got.get("recorder_dir") == str(home / APP / "Conformance" / "recordings")


@pytest.mark.parametrize("resume_fails", [False, True])
def test_the_edit_probes_second_half_reads_the_feed_recorder_beside_the_data_folder(
        home, monkeypatch, resume_fails):
    """After P-T9's restart the new process finishes the run (resume_pending), or cleans it
    up when that fails (abandon_pending): the feed is read in that half, so both must be
    given the feed recorder's folder."""
    p = make(monkeypatch)
    got = {}

    def resume_pending(plugin, rec_dir, pending, recorder_dir=None):
        got["resume"] = recorder_dir
        if resume_fails:
            raise RuntimeError("made-up resume failure")
        return {}

    def abandon_pending(plugin, rec_dir, pending, reason, recorder_dir=None):
        got["abandon"] = recorder_dir
        return {}
    ns = types.SimpleNamespace(read_pending=lambda rec_dir: {"t_restart": 1.0},
                               resume_pending=resume_pending, abandon_pending=abandon_pending,
                               problems=lambda s: [], db_check_instructions=lambda s: "",
                               pending_path=lambda rec_dir: os.path.join(rec_dir, "pending"))
    monkeypatch.setattr(p, "_edit_module", lambda: ns)
    type(p)._resume_edit_probes(p)
    p._edit_thread.join(10)
    want = str(home / APP / "Conformance" / "recordings")
    assert got.get("resume") == want
    assert got.get("abandon") == (want if resume_fails else None)


# ------------------------------------------------------------------------------------------
# Configure
# ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("values, bad", [
    ({"retentionDays": "abc"}, "retentionDays"),
    ({"retentionDays": "-1"}, "retentionDays"),
    ({"retentionDays": "2.5"}, "retentionDays"),
    ({"retentionDays": ""}, "retentionDays"),
    ({"retentionDays": "   "}, "retentionDays"),
    ({"retentionDays": "30", "captureDir": "/nonexistent/zz-capture-tools"}, "captureDir"),
])
def test_configure_refuses_what_it_cannot_use(home, monkeypatch, values, bad):
    p = make(monkeypatch)
    got = p.validatePrefsConfigUi(dict({"recordHouse": True, "captureDir": ""}, **values))
    assert isinstance(got, tuple) and got[0] is False and len(got) == 3, got
    assert bad in got[2]


@pytest.mark.parametrize("values", [
    {"retentionDays": "30", "captureDir": ""},
    {"retentionDays": " 0 ", "captureDir": ""},
    {"retentionDays": "365", "captureDir": "HOME"},
])
def test_configure_takes_what_it_can_use(home, monkeypatch, values):
    p = make(monkeypatch)
    values = {k: (str(home) if v == "HOME" else v) for k, v in values.items()}
    got = p.validatePrefsConfigUi(dict(values, recordHouse=False))
    assert got[0] is True


def test_a_capture_folder_written_with_a_tilde_follows_the_home_it_runs_under(home, monkeypatch,
                                                                             tmp_path):
    """A harness that moves HOME moves the capture tools with it, as 0.1.9's fixed
    ~/... path did: the ~ is read when a probe runs, not when Configure is saved."""
    cap = home / "tools"
    (cap / "capture").mkdir(parents=True)
    (cap / "capture" / "http_probes.py").write_text("# made up\n", encoding="utf-8")
    p = make(monkeypatch, prefs={"captureDir": "~/tools"}, house=a_house)
    assert p.validatePrefsConfigUi({"captureDir": "~/tools", "retentionDays": "30"})[0] is True
    ran = Ran()
    monkeypatch.setattr(p.module.subprocess, "run", ran)
    p._run_http_probes()
    assert ran.calls and ran.calls[-1][1] == str(cap / "capture" / "http_probes.py")


def test_with_no_python_to_run_them_the_capture_probes_say_so(home, monkeypatch, tmp_path):
    cap = _tools(tmp_path, "message_probes.py")
    p = make(monkeypatch, prefs={"captureDir": str(cap)})
    # a host that is no python, beside no library with one: nothing to run them with
    host = tmp_path / "IndigoPluginHost3"
    host.write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(host))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path / "nowhere"))
    monkeypatch.setattr(os, "__file__", str(tmp_path / "nowhere" / "lib" / "python3.13" / "os.py"))
    ran = Ran()
    monkeypatch.setattr(p.module.subprocess, "run", ran)
    p._run_script_probe("message_probes.py", "message")
    assert ran.calls == []
    assert "no Python interpreter" in json.dumps(p.probe_state["last"])


def test_the_python_is_found_beside_the_library_when_the_host_is_not_a_python(tmp_path):
    spec = importlib.util.find_spec("locations")
    assert spec is not None, "the plugin works its folders and interpreter out in locations.py"
    import locations as loc
    prefix = tmp_path / "Python.framework" / "Versions" / "3.13"
    (prefix / "bin").mkdir(parents=True)
    (prefix / "lib" / "python3.13").mkdir(parents=True)
    exe = prefix / "bin" / "python3.13"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    host = tmp_path / "IndigoPluginHost3"
    host.write_text("", encoding="utf-8")
    host.chmod(0o755)
    stdlib = str(prefix / "lib" / "python3.13")
    # the host is not a python; base_prefix is no help; the library it runs on is
    assert loc.python_path(str(host), "/nonexistent", stdlib, (3, 13)) == str(exe)
    assert loc.python_path(str(host), str(prefix), "/nonexistent/lib/python3.13", (3, 13)) == str(exe)
    exe.chmod(0o644)                         # there but not runnable: no interpreter at all
    assert loc.python_path(str(host), str(prefix), stdlib, (3, 13)) is None


def test_the_limit_is_applied_hourly_while_the_plugin_runs(home, monkeypatch):
    folder = home / NEW
    p = make(monkeypatch, prefs={"recordHouse": True, "retentionDays": "30"})
    p.startup()
    old_day = day(-45)
    _plant(folder, [f"{old_day}.jsonl.gz"])           # as an old day ages past the limit
    # the plugin's own clock only (the dates of the day files stay real)
    clock = [1_900_000_000.0]
    monkeypatch.setattr(p.module, "time", types.SimpleNamespace(time=lambda: clock[0],
                                                                sleep=lambda s: None))
    ticks = []

    def sleep(seconds):
        ticks.append(seconds)
        clock[0] += getattr(p.module, "PRUNE_SECONDS", 3600)
        if len(ticks) >= 2:
            raise p.StopThread()
    monkeypatch.setattr(p, "sleep", sleep)
    p.runConcurrentThread()
    p.shutdown()
    assert len(ticks) == 2
    assert old_day not in _dates_left(folder)
