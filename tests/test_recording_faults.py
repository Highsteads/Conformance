#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_recording_faults.py
# Description: The faults mended in Conformance 0.2.1, each shown failing on 0.2.0 first. A
#              record that cannot be written is said in a warning, once for each spell of
#              trouble, and so is its end; half an emoji costs nothing; a clock set back past
#              midnight adds to the finished day's file and never replaces it; a finished day is
#              compressed by the flushing thread, never while Indigo waits for a callback; every
#              probe job gives its slot back, so a waiting job runs; ticking Record takes the
#              full copy there and then; personal values (position, e-mail, phone, street
#              address) are masked with the credentials; and on Indigo 2026.1 changes to
#              folders and to the tag library are recorded. No Indigo and no house needed.
# Author:      CliveS & Claude Opus 5.6
# Date:        29-12-2026
# Version:     1.0

import glob
import gzip
import importlib.util
import json
import os
import stat
import subprocess
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SP = os.path.join(os.path.dirname(HERE), "Conformance.indigoPlugin", "Contents", "Server Plugin")
for folder in (SP, HERE):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import fake_indigo           # noqa: E402
import recorder_core as rc   # noqa: E402

PLUGIN_ID = "com.clives.indigoplugin.conformance"
RECORD = {"recordHouse": True, "retentionDays": "30", "captureDir": ""}


class Logger:
    def __init__(self):
        self.lines = []

    def info(self, message):
        self.lines.append(("INFO", str(message)))

    def warning(self, message):
        self.lines.append(("WARNING", str(message)))

    def debug(self, message):
        self.lines.append(("DEBUG", str(message)))

    def exception(self, exc):
        self.lines.append(("EXCEPTION", str(exc)))

    def of(self, level):
        return [m for lvl, m in self.lines if lvl == level]


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("CONFORMANCE_CAPTURE_DIR", raising=False)
    return h


def make(monkeypatch, prefs=None, host=None):
    """plugin.py loaded fresh against a small fake house; start-up's probe tidies left out.
    host(mod) may change the stand-in before the plugin class is made from it."""
    mod, store = fake_indigo.make_module()
    monkeypatch.setitem(sys.modules, "indigo", mod)
    if host:
        host(mod)
    store.add("devices", "Porch Light", protocol=500, address="12", pluginProps={},
              states={"onOffState": True})
    store.add("variables", "porch_mode", value="evening")
    spec = importlib.util.spec_from_file_location("conformance_plugin_faults",
                                                  os.path.join(SP, "plugin.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    p = module.Plugin(PLUGIN_ID, "Conformance", "0.2.1", dict(prefs or {}))
    p.logger = Logger()
    p.module, p.fake_mod, p.fake_store = module, mod, store
    p._resume_edit_probes = lambda: None
    p._resume_automation_probes = lambda: None
    return p


def on_disk(p):
    """Every record in the plugin's day files, in order."""
    p.writer.flush()
    out = []
    for path in sorted(glob.glob(os.path.join(p.rec_dir, "*.jsonl*"))):
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8") as fh:
            out += [json.loads(line) for line in fh]
    return out


def read(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def until(what, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if what():
            return True
        time.sleep(0.01)
    return False


# ------------------------------------------------------------------------------------------
# A record that cannot be written
# ------------------------------------------------------------------------------------------

def full_disk(*_args, **_kwargs):
    raise OSError(28, "No space left on device")


def test_a_failed_write_is_said_once_and_its_end_is_said_too(home, monkeypatch):
    p = make(monkeypatch, RECORD)
    p.startup()
    p.logger.lines.clear()
    good = p.writer.write
    monkeypatch.setattr(p.writer, "write", full_disk)
    for _ in range(5):
        p._j("something")
    said = p.logger.of("WARNING")
    assert len(said) == 1 and "No space left on device" in said[0], said
    # back again: said once a record has reached the disk and the trouble is a minute old
    monkeypatch.setattr(p.writer, "write", good)
    p._j("one more")
    p._flush_tick()
    assert not [m for m in p.logger.of("INFO") if "again" in m]
    p._trouble["at"] -= 120
    p._flush_tick()
    back = [m for m in p.logger.of("INFO") if "again" in m]
    assert len(back) == 1 and "5" in back[0], p.logger.lines
    p._flush_tick()
    assert len([m for m in p.logger.of("INFO") if "again" in m]) == 1
    # and a second spell is said again
    monkeypatch.setattr(p.writer, "write", full_disk)
    p._j("something")
    assert len(p.logger.of("WARNING")) == 2


def test_a_failed_flush_is_said_and_the_end_waits_for_a_record_on_disk(home, monkeypatch):
    p = make(monkeypatch, RECORD)
    p.startup()
    p.logger.lines.clear()
    good = p.writer.flush
    monkeypatch.setattr(p.writer, "flush", full_disk)
    p._flush_tick()
    p._flush_tick()
    assert len(p.logger.of("WARNING")) == 1
    monkeypatch.setattr(p.writer, "flush", good)
    p._trouble["at"] -= 120
    p._flush_tick()              # nothing written since, so nothing is known to work
    assert not p.logger.of("INFO")
    p._j("one more")
    p._flush_tick()
    assert len([m for m in p.logger.of("INFO") if "again" in m]) == 1


def test_show_plugin_info_says_when_records_are_being_lost(home, monkeypatch):
    p = make(monkeypatch, RECORD)
    shown = []
    monkeypatch.setattr(p.module, "log_startup_banner",
                        lambda *args, extras=None: shown.append(dict(extras or [])))
    monkeypatch.setattr(p.writer, "write", full_disk)
    p._j("something")
    p.showPluginInfo()
    assert "NOT being written" in shown[0]["Recording:"], shown


def test_startup_finishes_when_the_house_cannot_be_written(home, monkeypatch):
    p = make(monkeypatch, RECORD)
    monkeypatch.setattr(p.writer, "write", full_disk)
    resumed = []
    p._resume_edit_probes = lambda: resumed.append(1)
    p.startup()
    assert resumed == [1] and len(p.logger.of("WARNING")) == 1
    assert not [m for m in p.logger.of("INFO") if m.startswith("recording ")]


def test_what_is_lost_on_a_real_full_disk_is_counted_and_every_line_left_is_whole(tmp_path):
    """A file size limit, which the system enforces as it does a full disk, in a process of its
    own. Then the limit is lifted, and the records after it follow on."""
    code = """
import resource, signal, sys
sys.path.insert(0, sys.argv[1])
import recorder_core as rc
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
hard = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
resource.setrlimit(resource.RLIMIT_FSIZE, (20011, hard))
w = rc.Recording(sys.argv[2], on=True)
lost = 0
def put(n):
    try:
        w.write({"n": n, "pad": "x" * 40})
        return 0
    except OSError:
        return 1
for n in range(1000):
    lost += put(n)
resource.setrlimit(resource.RLIMIT_FSIZE, (hard, hard))
for n in range(1000, 1100):
    lost += put(n)
w.close()
print(lost)
"""
    res = subprocess.run([sys.executable, "-c", code, SP, str(tmp_path / "rec")],
                         capture_output=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    kept = [r["n"] for r in read(glob.glob(str(tmp_path / "rec" / "*.jsonl"))[0])]
    lost = int(res.stdout)
    assert lost > 500 and len(kept) + lost == 1100
    assert kept[-100:] == list(range(1000, 1100))


def test_unticking_record_on_a_full_disk_raises_nothing(tmp_path, monkeypatch):
    w = rc.Recording(str(tmp_path / "rec"), on=True)
    w.write({"n": 1})
    monkeypatch.setattr(rc.os, "write", full_disk)
    with pytest.raises(OSError):
        w.write({"n": 2})
    w.set(False, 30)                    # nothing is held back, so there is nothing to fail
    monkeypatch.undo()
    w.set(True, 30)
    w.write({"n": 3})
    w.close()
    assert [r["n"] for r in read(glob.glob(str(tmp_path / "rec" / "*.jsonl"))[0])] == [1, 3]


def test_half_an_emoji_costs_nothing(home, monkeypatch):
    p = make(monkeypatch, RECORD)
    p._j("odd", value="half \ud83d an emoji, and \u00a3")
    got = [r for r in on_disk(p) if r["cb"] == "odd"]
    assert [r["value"] for r in got] == ["half \ud83d an emoji, and \u00a3"]
    assert p.logger.lines == []


# ------------------------------------------------------------------------------------------
# The day files
# ------------------------------------------------------------------------------------------

def test_a_clock_set_back_past_midnight_adds_to_the_finished_day(tmp_path):
    day = {"v": "2026-12-28"}
    w = rc.DayWriter(str(tmp_path), today=lambda: day["v"])
    w.write({"n": 1})
    day["v"] = "2026-12-29"
    w.write({"n": 2})
    w.compress_finished()
    day["v"] = "2026-12-28"
    w.write({"n": 3})
    w.compress_finished()
    day["v"] = "2026-12-29"
    w.write({"n": 4})
    w.compress_finished()
    w.close()
    assert sorted(os.listdir(tmp_path)) == ["2026-12-28.jsonl.gz", "2026-12-29.jsonl"]
    assert [r["n"] for r in read(tmp_path / "2026-12-28.jsonl.gz")] == [1, 3]
    assert [r["n"] for r in read(tmp_path / "2026-12-29.jsonl")] == [2, 4]
    assert stat.S_IMODE(os.stat(tmp_path / "2026-12-28.jsonl.gz").st_mode) == 0o600


def test_a_compressed_file_cut_short_is_made_again_from_the_whole_day(tmp_path):
    """What a stop part way through leaves: a short .gz beside the day it was made from."""
    (tmp_path / "2026-12-28.jsonl").write_text('{"n":1}\n{"n":2}\n', encoding="utf-8")
    (tmp_path / "2026-12-28.jsonl.gz").write_bytes(gzip.compress(b'{"n":1}\n{"n":2}\n')[:-9])
    w = rc.DayWriter(str(tmp_path), today=lambda: "2026-12-29")
    w.write({"n": 3})
    w.compress_finished()
    w.close()
    assert [r["n"] for r in read(tmp_path / "2026-12-28.jsonl.gz")] == [1, 2]
    assert not (tmp_path / "2026-12-28.jsonl").exists()


def test_a_finished_day_is_compressed_by_the_flushing_thread_not_by_a_callback(home, monkeypatch):
    p = make(monkeypatch, RECORD)
    day = {"v": "2026-12-28"}
    p.rec_dir = str(home / "rec")
    p.writer = rc.Recording(p.rec_dir, on=True, today=lambda: day["v"])
    p._j("first")
    day["v"] = "2026-12-29"
    p._j("second")
    assert (os.path.exists(os.path.join(p.rec_dir, "2026-12-28.jsonl")) and
            not os.path.exists(os.path.join(p.rec_dir, "2026-12-28.jsonl.gz")))
    p._flush_tick()
    assert sorted(os.listdir(p.rec_dir)) == ["2026-12-28.jsonl.gz", "2026-12-29.jsonl"]


def test_a_day_that_will_not_compress_is_not_called_a_loss(home, monkeypatch):
    p = make(monkeypatch, RECORD)
    p.rec_dir = str(home / "rec")
    os.makedirs(p.rec_dir)
    for day in ("2026-12-20", "2026-12-27"):
        with open(os.path.join(p.rec_dir, f"{day}.jsonl"), "w", encoding="utf-8") as fh:
            fh.write('{"n":1}\n')
    p.writer = rc.Recording(p.rec_dir, on=True, today=lambda: "2026-12-29")
    tried = []
    real = rc.DayWriter._compress

    def compress(self, src):
        tried.append(os.path.basename(src))
        if "2026-12-20" in src:
            full_disk()
        return real(self, src)
    monkeypatch.setattr(rc.DayWriter, "_compress", compress)
    p._j("one")
    for _ in range(30):
        p._flush_tick()
    said = p.logger.of("WARNING")
    assert len(said) == 1 and "2026-12-20" in said[0] and "compress" in said[0], said
    assert "lost" not in said[0].replace("nothing is lost", ""), said
    assert p._trouble is None
    assert tried.count("2026-12-20.jsonl") == 1             # not at every tick
    assert os.path.exists(os.path.join(p.rec_dir, "2026-12-27.jsonl.gz"))   # the next day is
    p.writer._writer._compress_after = 0                    # an hour later
    p._flush_tick()
    assert tried.count("2026-12-20.jsonl") == 2 and len(p.logger.of("WARNING")) == 1


def test_a_day_whose_file_could_not_be_removed_is_not_added_twice(tmp_path, monkeypatch):
    w = rc.DayWriter(str(tmp_path), today=lambda: "2026-12-29")
    (tmp_path / "2026-12-28.jsonl").write_text('{"n":1}\n{"n":2}\n', encoding="utf-8")
    real = os.remove

    def remove(path):
        if str(path).endswith(".jsonl"):
            raise PermissionError(13, "made up")
        real(path)
    monkeypatch.setattr(rc.os, "remove", remove)
    for _ in range(3):
        w.write({"n": 9})
        w._to_compress, w._compress_after = True, 0
        w.compress_finished()
    monkeypatch.undo()
    w._to_compress, w._compress_after = True, 0
    assert w.compress_finished() == []
    w.close()
    assert sorted(os.listdir(tmp_path)) == ["2026-12-28.jsonl.gz", "2026-12-29.jsonl"]
    assert [r["n"] for r in read(tmp_path / "2026-12-28.jsonl.gz")] == [1, 2]


def test_a_good_gzip_that_cannot_be_read_just_now_is_never_replaced(tmp_path, monkeypatch):
    dst = tmp_path / "2026-12-28.jsonl.gz"
    dst.write_bytes(gzip.compress(b'{"n":1}\n' * 1000))
    before = dst.read_bytes()
    (tmp_path / "2026-12-28.jsonl").write_text('{"n":2}\n', encoding="utf-8")
    w = rc.DayWriter(str(tmp_path), today=lambda: "2026-12-29")
    w.write({"n": 9})
    real = gzip.open

    def refuse(path, *args, **kwargs):
        raise PermissionError(13, "made up")
    monkeypatch.setattr(rc.gzip, "open", refuse)
    assert [name for name, _why in w.compress_finished()] == ["2026-12-28.jsonl"]
    monkeypatch.setattr(rc.gzip, "open", real)
    assert dst.read_bytes() == before and (tmp_path / "2026-12-28.jsonl").exists()
    w._compress_after = 0
    assert w.compress_finished() == [] and len(read(dst)) == 1001
    w.close()


def test_a_day_writer_closed_and_written_to_again_carries_on(tmp_path):
    w = rc.DayWriter(str(tmp_path), today=lambda: "2026-12-29")
    w.write({"n": 1})
    w.close()
    w.write({"n": 2})
    w.close()
    assert [r["n"] for r in read(tmp_path / "2026-12-29.jsonl")] == [1, 2]


# ------------------------------------------------------------------------------------------
# One probe job at a time, and the one that waits
# ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("which", ["_start_probes", "runMessageProbesAction",
                                   "runHttpProbesAction"])
def test_a_waiting_job_runs_when_a_simple_probe_run_ends(home, monkeypatch, which):
    p = make(monkeypatch, {"captureDir": ""})
    go = threading.Event()
    if which == "_start_probes":
        import probes_plugin
        monkeypatch.setattr(importlib, "reload", lambda mod: mod)
        monkeypatch.setattr(probes_plugin, "run", lambda *a: go.wait(5) and {"failed": []},
                            raising=False)
    else:
        monkeypatch.setattr(p, "_capture", lambda: go.wait(5) and "")
    assert getattr(p, which)()["started"] is True
    ran = []
    p._queue_job("tidy", lambda: ran.append(1))
    assert ran == []                       # it waits
    go.set()
    assert until(lambda: ran == [1])
    assert p.probe_state["running"] is False


def test_a_simple_probe_run_is_refused_while_another_holds_the_slot(home, monkeypatch):
    p = make(monkeypatch)
    assert p._claim_slot({"running": True, "last": None})
    for which in ("_start_probes", "runMessageProbesAction", "runHttpProbesAction"):
        assert getattr(p, which)()["started"] is False


def test_a_tidy_whose_turn_is_taken_waits_again(home, monkeypatch):
    p = make(monkeypatch)
    p.probe_state = {"running": True}
    done = []

    def start(job, **_kw):
        if len(done) == 0:
            done.append("refused")          # a menu click had the slot first
            p.probe_state = {"running": True}
            return {"started": False, "reason": "already running"}
        done.append(job)
        return {"started": True}
    monkeypatch.setattr(p, "_start_automation_job", start)
    p._queue_job("automation-tidy", p._automation_tidy_turn)
    p._end_job({"running": False})
    p._end_job({"running": False})
    assert done == ["refused", "tidy"]


def test_probes_that_cannot_even_load_give_the_slot_back(home, monkeypatch):
    p = make(monkeypatch)

    def broken(_mod):
        raise SyntaxError("half an edit")
    monkeypatch.setattr(importlib, "reload", broken)
    p.probe_state = {"running": True, "last": None}
    p._run_probes()
    assert p.probe_state["running"] is False and "half an edit" in p.probe_state["last"]


# ------------------------------------------------------------------------------------------
# Ticking Record
# ------------------------------------------------------------------------------------------

def test_ticking_record_takes_the_full_copy_there_and_then(home, monkeypatch):
    p = make(monkeypatch)
    p.startup()
    p.pluginPrefs.update(RECORD)
    p.closedPrefsConfigUi(dict(RECORD), False)
    assert until(lambda: any(r["cb"] == "snapshot_done" for r in list(p.journal)))
    kinds = {r["kind"] for r in on_disk(p) if r["cb"] == "snapshot"}
    assert {"devices", "variables", "devices.folders"} <= kinds
    assert until(lambda: any(m.startswith("recording 2 objects") for m in p.logger.of("INFO")))
    # saving again with Record still ticked takes no second copy
    n = len([r for r in on_disk(p) if r["cb"] == "snapshot"])
    p.closedPrefsConfigUi(dict(RECORD), False)
    time.sleep(0.1)
    assert len([r for r in on_disk(p) if r["cb"] == "snapshot"]) == n


# ------------------------------------------------------------------------------------------
# Personal values
# ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "latitude", "longitude", "homeLatitude", "Longitude_2", "lat", "lng", "lon", "home_lat",
    "homeLng", "latLng", "coordinates", "gpsCoords", "gps", "gpsLocation", "geoLocation",
    "email", "emailAddress", "userEmail", "e-mail", "email_2", "notifyEmails",
    "phone", "phoneNumber", "homePhone", "telephone", "mobileNumber", "phone_number", "phones",
    "homeAddress", "streetAddress", "street", "postcode", "postCode", "post_code", "zipCode",
    "billing_address"])
def test_personal_names_are_masked(name):
    value = "+44 7700 900123 bob@example.com"       # what any of them could hold
    record = rc.mask_record({"cb": "x", "obj": {"pluginProps": {name: value}}})
    assert record["obj"]["pluginProps"][name] == rc.MASK
    assert rc.mask_record([["change", f"states.{name}", value, value]]) == [
        ["change", f"states.{name}", rc.MASK, rc.MASK]]


@pytest.mark.parametrize("name", [
    "address", "ipAddress", "macAddress", "flat", "platform", "relation", "translation",
    "location", "position", "latency", "plate", "template", "salon", "balloon", "microphone",
    "headphones", "gpsEnabledCount", "streetLight", "mobile", "colon", "epsilon", "longPress",
    "isolat", "gyp", "postal", "zip", "onOffState", "brightness", "distance"])
def test_names_near_the_personal_ones_are_kept(name):
    assert rc.mask_record({"props": {name: "plain"}})["props"][name] == "plain"


@pytest.mark.parametrize("name, value, masked", [
    ("MyiPhone", "home", False), ("Bob_iPhone", "true", False), ("BobsPhone", "away", False),
    ("BobsPhone", "+44 7700 900123", True), ("phone", 7700900123, True), ("phones", 2, False),
    ("voicemail", "3", False), ("sendEmail", "true", False),
    ("lastEmail", "2026-12-29 10:00:00", False), ("sendEmail", "bob@example.com", True),
    ("emailTo", "bob@example.com", True), ("cellNumber", "555 010 0199", True),
    ("mailAddress", "bob@example.com", True), ("colorCoords", "0.31,0.32", False),
    ("xyCoordinates", "0.31,0.32", False), ("galaxyCoords", "54.0,-1.0", True),
    ("coordinates", "54.0,-1.0", True)])
def test_a_personal_name_is_masked_for_what_it_holds(name, value, masked):
    """A phone's name is also what people call a presence variable, and voicemail ends in
    email: those two are masked only when the value could be a number or an address."""
    got = rc.mask_record({"name": name, "value": value})
    assert (got["value"] == rc.MASK) is masked, got
    assert (rc.mask_record({name: value})[name] == rc.MASK) is masked


@pytest.mark.parametrize("group", ["com.indigodomo.email", "email", "phone", "mail", "props"])
def test_a_password_inside_a_group_named_like_an_email_or_a_phone_is_masked(group):
    """globalProps is keyed by plugin id, and Indigo's own Email+ is com.indigodomo.email."""
    inside = {"serverPassword": "hunter2", "pin": "1234", "server": "mail.example.com",
              "list": [{"apiKey": "hunter2"}],
              "line": {"TypeStr": "Smart Lock", "Message": "PIN 8642"}}
    for record in ({"obj": {"globalProps": {group: inside}}},
                   {"diff": [["add", f"globalProps.{group}", None, inside]]}):
        text = json.dumps(rc.mask_record(record))
        assert "hunter2" not in text and "1234" not in text and "8642" not in text, text
        assert "mail.example.com" in text


def test_a_variable_with_a_personal_name_is_masked_and_a_switch_is_not():
    assert rc.mask_record({"name": "home_latitude", "value": "12.345"})["value"] == rc.MASK
    assert rc.mask_record({"props": {"email": True, "phone": "", "latitude": None}}) == {
        "props": {"email": True, "phone": "", "latitude": None}}


# ------------------------------------------------------------------------------------------
# Indigo 2026.1: folders and the tag library
# ------------------------------------------------------------------------------------------

class Folder:
    def __init__(self, name, parent="device"):
        self.id, self.name, self.parentType, self.remoteDisplay, self.tags = (
            7, name, parent, True, [])


def host_2026_1(calls):
    def change(mod):
        base = type("PluginBase2026", (mod.PluginBase,), {
            n: (lambda self, *a: None) for n in (
                "folder_created", "folder_updated", "folder_deleted",
                "tag_created", "tag_updated", "tag_deleted")})
        mod.PluginBase = base
        for coll in ("devices", "variables", "triggers", "schedules", "actionGroups",
                     "controlPages"):
            getattr(mod, coll).folders.subscribeToChanges = lambda c=coll: calls.append(c)
        mod.server.subscribeToTagChanges = lambda: calls.append("tags")
    return change


def test_on_2026_1_folder_and_tag_changes_are_recorded(home, monkeypatch):
    calls = []
    p = make(monkeypatch, RECORD, host=host_2026_1(calls))
    p.startup()
    assert sorted(calls) == sorted(["devices", "variables", "triggers", "schedules",
                                    "actionGroups", "controlPages", "tags"])
    p.folder_created(Folder("one"))
    p.folder_updated(Folder("one"), Folder("two"))
    p.folder_deleted(Folder("two"))
    red, blue = {"color": "AA0000"}, {"color": "0000AA"}
    p.tag_created({"attic": red})
    p.tag_updated({"attic": red}, {"attic": blue})
    p.tag_deleted({"attic": blue})
    got = {r["cb"]: r for r in on_disk(p)}
    assert got["folder_created"]["obj"] == {"id": 7, "name": "one", "remoteDisplay": True,
                                            "parentType": "device", "tags": []}
    assert got["folder_updated"]["diff"] == [["change", "name", "one", "two"]]
    assert got["folder_deleted"]["obj"]["name"] == "two"
    assert got["tag_updated"]["diff"] == [["change", "attic.color", "AA0000", "0000AA"]]
    assert got["tag_created"]["tag"] == {"attic": red} and got["tag_deleted"]["tag"] == {"attic": blue}
    # the probes read the journal in memory and compare it between versions: not in there
    assert not [r for r in p.journal if r["cb"].startswith(("folder_", "tag_"))]


def test_a_folder_list_that_cannot_be_subscribed_to_stops_nothing(home, monkeypatch):
    calls = []

    def change(mod):
        host_2026_1(calls)(mod)

        def refuse():
            raise ValueError("only from a plugin")
        mod.devices.folders.subscribeToChanges = refuse
    p = make(monkeypatch, RECORD, host=change)
    p.startup()
    assert "tags" in calls and "variables" in calls
    assert [r["collection"] for r in p.journal if r["cb"] == "subscribe_failed"] == [
        "devices.folders"]


def test_on_2025_2_nothing_is_asked_of_folders_or_tags(home, monkeypatch):
    calls = []

    def change(mod):
        mod.devices.folders.subscribeToChanges = lambda: calls.append("devices")
    p = make(monkeypatch, RECORD, host=change)
    p.startup()
    assert calls == []
