#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    edit_probes.py
# Description: The edit probes (P-T1..P-F1): make an edit through the `indigo` module - create, enable,
#              disable, change props, rename, move, delete a trigger, schedule, variable,
#              device, action group or folder - and record everything it causes: every
#              callback the plugin is handed (its journal), every feed message about the
#              objects (read back from the WebSocket recorder's files) and every log line,
#              per probe. Runs on its own thread inside the Conformance plugin, through the
#              plugin's runEditProbes action, which logs "probes started" first.
#              Every object it makes is named zzConformanceProbe_edit... and lives in a
#              zzConformanceProbe_edit folder; everything is deleted at the end, and a sweep
#              removes leftovers of a run that died. Nothing else in the house is touched.
#              Probes that need a step or condition only the client can build use hand-made
#              fixtures (zzConformanceProbe_fixture_...); without them the probe records
#              "needs client" and the run moves on. P-T9 restarts the plugin itself: its second
#              half, and the run's cleanup, run in the new process (resume_pending).
#              1.1 (review): the holders a fixture probe leaves behind after deleting what they
#              point at are KEPT, with their ids in results["db_check"], because the scripting
#              interface cannot show whether the step or condition went or was left dangling
#              (capture/edit_fixture_check.py reads that from a database copy); P-S6 runs its
#              fixtures only after the saved database shows each holds one step on the fixture
#              variable and nothing else; P-D1's fixture half has its own 501 and plugin
#              triggers; P-S2's times are always a minute or more ahead; a failed create stops
#              the probe; folder snapshots keep their arrival time and late ones are flagged;
#              tidy() and abandon_pending() clear what a dead run left; the summary carries
#              run_failed and feed_note, and problems() says what deserves a warning.
#              1.2 (Conformance 0.2.0): the database reader (INDIDB_PY) comes from the capture
#              tools folder the plugin is given, and the feed recorder's folder from the
#              plugin's data folder; with neither set the run says so plainly instead of
#              reaching for a fixed path. A lock plugin's log line has its words masked in
#              the results, as in a recording.
# Author:      CliveS & Claude Opus 5.5
# Date:        07-10-2026 17:05 BST; 07-10-2026 18:15 BST; 20-11-2026 15:10 GMT 1.2;
#              20-11-2026 16:40 GMT lock plugins' lines masked in the results;
#              20-11-2026 17:10 GMT with Record off P-T9 reads the new process's journal
#              and says it ran only in part
# Version:     1.2

import collections
import contextlib
import datetime
import importlib.util
import json
import os
import re
import time
import traceback

try:
    import indigo
except ImportError:      # the tests load this module with a stand-in for indigo
    indigo = None

import recorder_core as rc

# ============================================================
# Constants
# ============================================================

PREFIX          = "zzConformanceProbe"
EDIT_PREFIX     = f"{PREFIX}_edit"
FIXTURE_PREFIX  = f"{PREFIX}_fixture"
FIXTURE_FOLDER  = f"{PREFIX}_fixtures"
SETTLE          = 0.8      # seconds after an edit for its callbacks to arrive
MARK_PAUSE      = 0.6      # after a begin/end line, so the recorder's folder refresh goes first
RECORDER_WAIT   = 12       # the recorder flushes its file every 10 s
RESUME_WAIT     = 30       # new process: how long to wait for runConcurrentThread to start
RESUME_SETTLE   = 4        # ...and then for the trigger and device starts to arrive
PENDING_MAX_AGE = 900      # a pending restart older than this is cleaned up, not resumed
PENDING_NAME    = "edit-probes-pending.json"
# P-T9's second half reads the day file. With Record off there is none, and only the new
# process's own records are left: the probe says so, and the run counts it as a problem.
RECORD_OFF_NOTE = ("Record is off: the old process's callbacks after the restart was asked "
                   "for were not kept, so this holds only the new process's own")
# Where a WebSocket feed recorder writes its day files: given by the plugin (its data folder's
# recordings), "" when there is none.
RECORDER_DIR    = ""
# The .indiDb reader, capture/indidb.py in the capture tools folder: set by the plugin after
# each reload, "" when no capture tools folder is set.
INDIDB_PY       = ""
CAPTURE_HELP    = ("set Capture tools folder in Plugins > Conformance > Configure to a folder "
                   "holding capture/indidb.py")
CHECK_TOOL      = "capture/edit_fixture_check.py"

# Object kinds the probes make, in the order cleanup deletes them: holders before what
# they hold (a trigger can point at a device or variable; an action group at either).
KINDS         = ("triggers", "schedules", "actionGroups", "variables", "devices")
CLEANUP_ORDER = KINDS
FOLDER_KINDS  = KINDS
CMD           = {"triggers": "trigger", "schedules": "schedule", "actionGroups": "actionGroup",
                 "variables": "variable", "devices": "device"}

# Plugin callbacks that belong to the plugin's own lifecycle: kept across the P-T9 restart
# whatever object they name.
LIFECYCLE = frozenset((
    "__init__", "startup", "snapshot_done", "shutdown", "stopConcurrentThread",
    "runConcurrentThread_start", "runConcurrentThread_StopThread", "deviceStartComm",
    "deviceStopComm", "triggerStartProcessing", "triggerStopProcessing",
    "didTriggerProcessingPropertyChange", "triggerCreated", "triggerUpdated", "triggerDeleted",
    "prepareToSleep", "wakeUp", "subscribe_failed", "getDeviceStateList",
    "getDeviceDisplayStateId", "didDeviceCommPropertyChange"))

# The id the recorder (capture/recorder.py 1.3) gives a folder refresh it sends when it sees
# "edit probe <pid> begin|end" on the log feed; the reply echoes it.
FOLDER_REPLY_ID = re.compile(r"^rec-folders-([a-z]+)-(P-[A-Z]+\d+)-(begin|end)-")


def _sleep(secs):
    """Every wait goes through here, so the tests can run the probes without waiting."""
    if secs > 0:
        time.sleep(secs)


def obj_name(pid, what):
    """The name of an object a probe makes: zzConformanceProbe_edit_PT1_pe."""
    return f"{EDIT_PREFIX}_{pid.replace('-', '')}_{what}"


def fixture_name(key):
    return f"{FIXTURE_PREFIX}_{key}"


# ============================================================
# Hand-built fixtures
# ============================================================
# The scripting interface writes no action steps and no conditions, so the probes that
# delete something a step or condition uses need them built in the client. The menu item
# "Create Edit Probe Fixtures" makes every object below; a person then adds what the last
# column says. A probe uses its fixtures once: deleting the referenced object IS the
# measurement. The holders of what was deleted (V3, D1, D2, AG2) are then KEPT: the scripting
# interface shows no steps or conditions, so only a copy of the database can say whether
# Indigo removed the step or condition or left it pointing at an id that no longer exists
# (capture/edit_fixture_check.py). "Remove Edit Probe Leftovers and Fixtures" removes them
# once that is read. The S6 holders are RUN by P-S6, so each must hold that one step and
# nothing else; the probe checks the saved database for exactly that before running them.

FIXTURES = (
    # key,         kind,           added by hand (None: the plugin makes it complete)
    ("V3_var",     "variables",    None, None),
    ("V3_group",   "actionGroups", "step", "add the action 'Modify Variable': set {V3_var} to x"),
    ("V3_sched",   "schedules",    "condition", "add the condition: variable {V3_var} is equal to x"),
    ("D1_dev",     "devices",      None, None),
    ("D1_group",   "actionGroups", "step", "add the action 'Turn On' for {D1_dev}"),
    ("D1_sched",   "schedules",    "condition", "add the condition: device {D1_dev} onOffState is on"),
    ("D2_dev",     "devices",      None, None),
    ("D2_sched",   "schedules",    "condition", "set the conditions to ALL of two: device {D2_dev} onOffState is on, and the time is between 01:00 and 02:00"),
    ("AG2_group",  "actionGroups", None, None),
    ("AG2_trig",   "triggers",     "step", "add the action 'Execute Action Group' {AG2_group}"),
    ("S5_repeat",  "schedules",    "timing", "set it to repeat every 1 minute with Randomize on; leave it disabled"),
    ("S6_var",     "variables",    None, None),
    ("S6_group",   "actionGroups", "step", "add the action 'Modify Variable': set {S6_var} to group, with 'Delay by' 30 seconds, and no other action (the probe runs it)"),
    ("S6_sched",   "schedules",    "step", "give it any time of day, add the action 'Modify Variable': set {S6_var} to sched, with 'Delay by' 30 seconds, and no other action (the probe runs it); leave it disabled"),
    ("S6_trig",    "triggers",     "step", "add the action 'Modify Variable': set {S6_var} to trig, with 'Delay by' 30 seconds, and no other action (the probe runs it)"),
)
# The fixtures P-S6 executes: each must hold exactly one step, a Class 201 variable action
# on S6_var (automations.ACTION_CLASS), or the probe will not run it.
S6_HOLDERS = ("S6_group", "S6_sched", "S6_trig")
VARIABLE_ACTION_CLASS = 201
FIXTURE_KIND = {key: kind for key, kind, _via, _text in FIXTURES}
FIXTURE_VIA  = {key: via for key, _kind, via, _text in FIXTURES}

# probe -> (the object the probe deletes or edits, the hand-built holders that must exist).
# For the probes in KEEP_HOLDERS the probe deletes the first and the holders stay behind for
# the database check.
KEEP_HOLDERS = ("P-V3", "P-D1", "P-D2", "P-AG2")
FIXTURE_SETS = {
    "P-V3":  ("V3_var",    ("V3_group", "V3_sched")),
    "P-D1":  ("D1_dev",    ("D1_group", "D1_sched")),
    "P-D2":  ("D2_dev",    ("D2_sched",)),
    "P-AG2": ("AG2_group", ("AG2_trig",)),
    "P-S5":  ("S5_repeat", ()),
    "P-S6":  ("S6_var",    ("S6_group", "S6_sched", "S6_trig")),
}


def fixture_instructions(keys=None):
    """'name: what to add by hand' for each fixture that needs a person (or those in keys)."""
    names = {key: fixture_name(key) for key, _k, _v, _t in FIXTURES}
    out = []
    for key, _kind, _via, text in FIXTURES:
        if text and (keys is None or key in keys):
            out.append(f"{names[key]}: {text.format(**names)}")
    return out


# ============================================================
# Pure helpers: journal and feed records (no Indigo needed)
# ============================================================

def describe(value):
    """A comparable description of what a call returned."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return {"type": type(value).__name__, "value": value}
    try:
        oid = getattr(value, "id", None)
    except Exception:
        oid = None
    if isinstance(oid, int) and not isinstance(value, dict):
        return {"type": type(value).__name__, "id": oid, "name": getattr(value, "name", None)}
    return {"type": type(value).__name__, "value": rc.to_plain(value)}


def record_name(rec):
    """The object name a journal record carries, if any."""
    for key in ("obj", "info", "new"):
        part = rec.get(key)
        if isinstance(part, dict) and isinstance(part.get("name"), str):
            return part["name"]
    name = rec.get("name")
    return name if isinstance(name, str) else None


def log_line(rec):
    """An eventLogLineReceived journal record as {t, type, typeVal, message}. A lock plugin's
    line has its words masked (recorder_core.mask_record), as a recording does: the results
    keep every line of the house logged during a run, Record ticked or not."""
    args = rec.get("args") or []
    entry = args[0] if args and isinstance(args[0], dict) else (rec.get("kwargs") or {})
    entry = rc.mask_record(entry)
    return {"t": rec.get("t"), "type": entry.get("TypeStr"), "typeVal": entry.get("TypeVal"),
            "message": entry.get("Message")}


def keep_journal(records, ids):
    """Split journal records into (callbacks, log lines) for one probe window.

    A callback is kept when it names no object (lifecycle, attribute misses), names an
    object of the run (ids), names a probe object, or concerns a hidden
    schedule created in the window (Indigo's own delayed-action schedules). The house's own
    traffic in the same seconds is left out. Every log line in the window is kept.
    """
    hidden, journal, log = set(), [], []
    for rec in records:
        cb = rec.get("cb")
        if cb == "eventLogLineReceived":
            log.append(log_line(rec))
            continue
        if cb == "snapshot":
            continue
        rid = rec.get("id")
        name = record_name(rec)
        if cb == "scheduleCreated" and name and (name.startswith("_") or PREFIX in name):
            hidden.add(rid)
        if rid is None or rid in ids or rid in hidden or (name and PREFIX in name):
            journal.append(rec)
    return journal, log


def feed_object(msg):
    """(object id, object name) a feed message concerns, or (None, None)."""
    if not isinstance(msg, dict):
        return None, None
    od = msg.get("objectDict") if isinstance(msg.get("objectDict"), dict) else {}
    return msg.get("objectId", od.get("id")), od.get("name")


def _window_of(t, windows):
    for pid, (t_begin, t_end) in windows.items():
        if t_begin - 0.3 <= t <= t_end + 1.0:
            return pid
    return None


def assign_feed(records, windows, ids):
    """Split WebSocket recorder records between probe windows.

    windows: {pid: (t_begin, t_end)}, in run order. A folder-refresh reply goes to the probe
    its id names (begin or end), with the time it arrived, so a "begin" list that came back
    after the probe's first edit can be told apart (late_begin_feeds). An add/patch/delete
    goes to the window it arrived in when it concerns an object of the run, a probe-named
    object, or a hidden schedule added in a window. Returns
    {pid: {"objects": [...], "folders": {"begin"|"end": {feed: {"t": arrival, "list": [...]}}}}}.
    """
    out = {pid: {"objects": [], "folders": {}} for pid in windows}
    hidden = set()
    for rec in records:
        msg, feed = rec.get("msg"), rec.get("feed")
        # "event" records are the recorder's own (connected, sent, not-sent...): a "sent"
        # one carries the REQUEST, which has the same id as its reply but no list.
        if not isinstance(msg, dict) or feed == "log" or rec.get("event"):
            continue
        reply = FOLDER_REPLY_ID.match(str(msg.get("id") or ""))
        if reply and msg.get("message") == "refresh":
            pid, edge = reply.group(2), reply.group(3)
            if pid in out:
                out[pid]["folders"].setdefault(edge, {})[feed] = {"t": rec.get("t"),
                                                                  "list": msg.get("list")}
            continue
        if msg.get("message") not in ("add", "patch", "delete"):
            continue
        pid = _window_of(rec.get("t", 0), windows)
        if pid is None:
            continue
        oid, name = feed_object(msg)
        named = isinstance(name, str)
        if msg.get("message") == "add" and named and (name.startswith("_") or PREFIX in name):
            hidden.add(oid)
        if oid in ids or oid in hidden or (named and PREFIX in name):
            out[pid]["objects"].append({"t": rec.get("t"), "feed": feed, "msg": msg})
    return out


def first_edit_time(rec):
    """When a probe's first edit began (its first step that is not a read), or its t_end
    when it made none. A folder snapshot that arrived before this shows the state before
    the probe changed anything."""
    for step in rec.get("steps") or []:
        if not step.get("read"):
            return rec["t_begin"] + step.get("ms", 0) / 1000.0
    return rec.get("t_end", rec.get("t_begin", 0))


def late_begin_feeds(rec, feed):
    """The feeds whose "begin" folder list arrived after the probe's first edit began (or
    carries no time): their list may already show the edit, so it is not a "before"."""
    edge = (feed.get("folders") or {}).get("begin") or {}
    limit = first_edit_time(rec)
    late = []
    for name, entry in sorted(edge.items()):
        t = entry.get("t") if isinstance(entry, dict) else None
        if not isinstance(t, (int, float)) or t > limit:
            late.append(name)
    return late


def s2_targets(now):
    """The two P-S2 times: a schedule time has whole minutes, so "now + N min" written as
    hour:minute lands up to a minute early. Taking now + 3 and now + 2 and dropping the
    seconds puts the first 120-180 s ahead and the second 60-120 s ahead: never in the past
    and never inside the few seconds before the probe disables the schedule."""
    first = (now + datetime.timedelta(minutes=3)).replace(second=0, microsecond=0)
    second = (now + datetime.timedelta(minutes=2)).replace(second=0, microsecond=0)
    return first, second


def problems(summary):
    """What in a run's summary deserves a WARNING rather than an INFO line: a run that
    died, a probe that failed or ran only in part, no feed, cleanup that could not delete
    something, objects left behind, or a folder snapshot taken too late to be a "before"."""
    out = []
    if summary.get("run_failed"):
        out.append(f"the run stopped: {summary['run_failed']}")
    if summary.get("failed"):
        out.append(f"failed: {', '.join(summary['failed'])}")
    for pid, note in sorted((summary.get("incomplete") or {}).items()):
        out.append(f"incomplete: {pid} ({note})")
    if summary.get("feed_note"):
        out.append(f"feed: {summary['feed_note']}")
    if summary.get("cleanup"):
        out.append(f"cleanup: {'; '.join(summary['cleanup'])}")
    if summary.get("left"):
        out.append(f"left behind: {'; '.join(summary['left'])}")
    late = summary.get("late_folder_snapshots") or {}
    if late:
        out.append("folder list taken after the first edit: " +
                   "; ".join(f"{pid} ({', '.join(feeds)})" for pid, feeds in sorted(late.items())))
    return out


def parse_only(only):
    """'P-T1, P-T3' -> {'P-T1', 'P-T3'}; '' -> set() (every probe)."""
    return {part.strip().upper() for part in str(only or "").split(",") if part.strip()}


def ids_in(plain):
    """Every ID/id value anywhere in a plain structure (a getDependencies answer)."""
    found = set()
    if isinstance(plain, dict):
        for key, val in plain.items():
            if key in ("ID", "id") and isinstance(val, (int, str)) and str(val).isdigit():
                found.add(int(val))
            else:
                found |= ids_in(val)
    elif isinstance(plain, list):
        for val in plain:
            found |= ids_in(val)
    return found


def pending_path(rec_dir):
    return os.path.join(rec_dir, PENDING_NAME)


# ============================================================
# Indigo access (every call goes through the module-level `indigo`)
# ============================================================

def _coll(kind):
    return getattr(indigo, kind)


def _get(kind, oid):
    """The object, or None when Indigo has no such id."""
    try:
        return _coll(kind)[oid]
    except Exception:
        return None


def _find_by_name(kind, name):
    for obj in _coll(kind):
        if obj.name == name:
            return obj.id
    return None


def _named(kind, prefixes):
    return [(obj.id, obj.name) for obj in list(_coll(kind)) if obj.name.startswith(prefixes)]


def _delete(kind, oid):
    if kind == "devices":
        # Indigo deletes every device grouped with this one too unless told not to.
        indigo.device.delete(oid, autoDeleteSiblingDevices=False)
    else:
        getattr(indigo, CMD[kind]).delete(oid)


def _delete_folder_if_ours(kind, fid):
    """Delete a probe folder only when it is empty; a folder that still holds anything is
    left alone and reported (what Indigo does to members is what P-F1 measures)."""
    folders = _coll(kind).folders
    try:
        folder = folders[fid]
    except Exception:
        return []
    if not folder.name.startswith(PREFIX):
        return [f"{kind} folder {fid} is not a probe folder: left alone"]
    members = [obj.name for obj in list(_coll(kind)) if obj.folderId == fid]
    if members:
        return [f"{kind} folder {folder.name} still holds {len(members)}: left alone"]
    try:
        _coll(kind).folder.delete(fid)
        return [f"deleted {kind} folder {folder.name}"]
    except Exception as exc:
        return [f"{kind} folder {folder.name}: {type(exc).__name__}: {exc}"]


def sweep(include_fixtures=False, dry_run=False):
    """Delete every object and empty folder named zzConformanceProbe_edit... (and, when
    asked, zzConformanceProbe_fixture...). Touches nothing else. Returns what it did."""
    prefixes = (EDIT_PREFIX, FIXTURE_PREFIX) if include_fixtures else (EDIT_PREFIX,)
    done = []
    for kind in CLEANUP_ORDER:
        for oid, name in _named(kind, prefixes):
            if dry_run:
                done.append(f"{kind} {name}")
                continue
            try:
                _delete(kind, oid)
                done.append(f"deleted {kind} {name}")
            except Exception as exc:
                done.append(f"{kind} {name}: {type(exc).__name__}: {exc}")
    for kind in FOLDER_KINDS:
        for folder in list(_coll(kind).folders):
            if not folder.name.startswith(prefixes):
                continue
            if dry_run:
                done.append(f"{kind} folder {folder.name}")
            else:
                done.extend(_delete_folder_if_ours(kind, folder.id))
    return done


def make_fixtures(plugin):
    """Create every fixture object that does not exist yet (disabled where it could run),
    in zzConformanceProbe_fixtures folders. Returns what was made and what a person must
    still add in the client."""
    made, existing = [], []
    folders = {}
    for key, kind, _via, _text in FIXTURES:
        name = fixture_name(key)
        if _find_by_name(kind, name) is not None:
            existing.append(name)
            continue
        if kind not in folders:
            fid = None
            for folder in list(_coll(kind).folders):
                if folder.name == FIXTURE_FOLDER:
                    fid = folder.id
            folders[kind] = fid if fid is not None else _coll(kind).folder.create(FIXTURE_FOLDER).id
        fid = folders[kind]
        if kind == "variables":
            indigo.variable.create(name, value="x" if key.startswith("V3") else "start", folder=fid)
        elif kind == "devices":
            indigo.device.create(protocol=indigo.kProtocol.Plugin, name=name,
                                 deviceTypeId="probeRelay", props={}, folder=fid)
        elif kind == "actionGroups":
            indigo.actionGroup.create(name=name, folder=fid)
        elif kind == "schedules":
            sched = indigo.schedule.create(name=name, folder=fid)
            indigo.schedule.enable(sched.id, value=False)
        elif kind == "triggers":
            trig = indigo.pluginEvent.create(name=name, description="", folder=fid,
                                             pluginId=plugin.pluginId, pluginTypeId="probeEvent2",
                                             props={"note": ""})
            indigo.trigger.enable(trig.id, value=False)
        made.append(name)
    return {"made": made, "existing": existing, "by_hand": fixture_instructions()}


def tidy(dry_run=False):
    """What a run that died can leave behind: a fixture schedule or trigger still enabled
    (P-S5 and P-S6 enable theirs for a few seconds) and zzConformanceProbe_edit... objects.
    Disables the first, sweeps the second, touches nothing else. Returns what it did, or with
    dry_run what it would do (an empty list: nothing to do)."""
    done = []
    for kind in ("schedules", "triggers"):
        for oid, name in _named(kind, (FIXTURE_PREFIX,)):
            obj = _get(kind, oid)
            if obj is None or not obj.enabled:
                continue
            if dry_run:
                done.append(f"{kind} {name} is enabled")
                continue
            try:
                getattr(indigo, CMD[kind]).enable(oid, value=False)
                done.append(f"disabled {kind} {name}")
            except Exception as exc:
                done.append(f"{kind} {name}: {type(exc).__name__}: {exc}")
    done.extend(sweep(include_fixtures=False, dry_run=dry_run))
    return done


# ============================================================
# The saved database (read only): the steps and conditions the scripting interface cannot
# show. Structure reaches the file within about a minute of a save in the client (the saved
# database lags the live server).
# ============================================================

_INDIDB = {}


def load_indidb():
    """capture/indidb.py from the capture tools folder, loaded once by path (the bundle does
    not carry it). Raises, saying what is needed, when it is not there."""
    if not INDIDB_PY:
        raise FileNotFoundError(f"no capture tools folder is set: {CAPTURE_HELP}")
    if not os.path.isfile(INDIDB_PY):
        raise FileNotFoundError(f"{INDIDB_PY} is not there: {CAPTURE_HELP}")
    mod = _INDIDB.get(INDIDB_PY)
    if mod is None:
        spec = importlib.util.spec_from_file_location("conformance_indidb", INDIDB_PY)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _INDIDB[INDIDB_PY] = mod
    return mod


def read_saved_db():
    """(db, info) from the database file Indigo last saved, opened read only."""
    indidb = load_indidb()
    path = str(indigo.server.getDbFilePath())
    t0 = time.time()
    _tag, db = indidb.load(path)
    return db, {"path": path, "mtime": os.path.getmtime(path), "read_s": round(time.time() - t0, 3)}


def structure_of(indidb, db, kind, oid):
    """What the saved database holds for one object: its action steps and condition rules."""
    obj = indidb.objects(db, kind).get(oid)
    if obj is None:
        return {"found": False}
    return {"found": True, "steps": indidb.action_steps(obj),
            "conditions": indidb.condition_rules(obj)}


def s6_step_problem(structure, var_id):
    """None when a stored P-S6 holder holds exactly one action, a variable action on the
    fixture variable; otherwise what is wrong with it."""
    if "unreadable" in structure:
        return f"the saved database could not be read ({structure['unreadable']})"
    if not structure.get("found"):
        return ("not in the saved database yet (a save in the client reaches the file within "
                "about a minute): run again shortly")
    steps = structure.get("steps") or []
    if len(steps) != 1:
        return f"holds {len(steps)} actions, not one"
    step = steps[0]
    if step.get("Class") != VARIABLE_ACTION_CLASS or step.get("VarID") != var_id:
        return (f"its action is not Modify Variable on {fixture_name('S6_var')} "
                f"(Class {step.get('Class')}, VarID {step.get('VarID')})")
    return None


# ============================================================
# The runner
# ============================================================

class EditRunner:
    """Holds one run: its folders, every object it made (for cleanup and for picking its
    own records out of the journal and the feed), and the results."""

    def __init__(self, plugin, rec_dir, recorder_dir=RECORDER_DIR):
        self.plugin        = plugin
        self.rec_dir       = rec_dir
        self.recorder_dir  = recorder_dir
        self.folder        = {}
        self.folder2       = {}
        self.made          = {k: [] for k in KINDS}
        self.made_folders  = {k: [] for k in FOLDER_KINDS}
        self.fixtures_used = {k: [] for k in KINDS}
        # Holders left in place for the database check (results["db_check"] says why)
        self.kept          = {k: [] for k in KINDS}
        self.ids           = set()
        self.cur           = None
        self._saved        = None
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        self.results_path  = os.path.join(rec_dir, f"edit-probes-{stamp}.json")
        self.results       = {
            "indigo_version": str(indigo.server.version),
            "api_version":    str(indigo.server.apiVersion),
            "plugin_version": str(getattr(plugin, "pluginVersion", "")),
            "run_at":         datetime.datetime.now().isoformat(timespec="seconds"),
            "t_start":        time.time(),
            "probe_order":    [],
            "probes":         {},
            "cleanup":        [],
            "db_check":       [],
        }

    # -- state carried across the P-T9 restart ------------------------------------------

    def state(self):
        return {"results_path": self.results_path, "folder": self.folder,
                "folder2": self.folder2, "made": self.made, "made_folders": self.made_folders,
                "fixtures_used": self.fixtures_used, "kept": self.kept,
                "ids": sorted(self.ids)}

    @classmethod
    def restore(cls, plugin, rec_dir, state, results, recorder_dir=RECORDER_DIR):
        """The run as the old process left it. results None (its file could not be read):
        a fresh results record, written to the same path."""
        r = cls(plugin, rec_dir, recorder_dir)
        r.results_path  = state.get("results_path") or r.results_path
        r.folder        = dict(state.get("folder") or {})
        r.folder2       = dict(state.get("folder2") or {})
        r.made          = {k: list((state.get("made") or {}).get(k, [])) for k in KINDS}
        r.made_folders  = {k: list((state.get("made_folders") or {}).get(k, []))
                           for k in FOLDER_KINDS}
        r.fixtures_used = {k: list((state.get("fixtures_used") or {}).get(k, [])) for k in KINDS}
        r.kept          = {k: list((state.get("kept") or {}).get(k, [])) for k in KINDS}
        r.ids           = set(state.get("ids") or [])
        if results is not None:
            r.results   = results
            r.results.setdefault("db_check", [])
        return r

    # -- small tools --------------------------------------------------------------------

    def log(self, message):
        self.plugin.logger.info(message)

    def settle(self, secs=SETTLE):
        indigo.server.waitUntilIdle()
        _sleep(secs)

    def name(self, what):
        return obj_name(self.cur["id"], what)

    def register(self, kind, oid):
        if oid is not None:
            self.made[kind].append(oid)
            self.ids.add(oid)
        return oid

    def ms(self):
        return round((time.time() - self.cur["t_begin"]) * 1000)

    def step(self, label, fn, settle=SETTLE, read=False):
        """Run one edit, record what it returned or raised, then let its callbacks arrive."""
        out = {"step": label, "ms": self.ms(), "seq_before": self.plugin.last_seq()}
        if read:
            out["read"] = True
        value = None
        try:
            value = fn()
            out["ok"] = describe(value)
        except Exception as exc:
            out["raised"] = type(exc).__name__
            out["msg"] = str(exc)[:300]
        if settle:
            self.settle(settle)
        out["seq_after"] = self.plugin.last_seq()
        self.cur["steps"].append(out)
        return value

    def look(self, label, fn):
        """Record a read, with no wait after it."""
        return self.step(label, fn, settle=0, read=True)

    def create(self, kind, label, fn, settle=SETTLE):
        """Make an object. When the call made nothing (it raised, or returned no id), the
        probe stops here: every later step would be aimed at a missing id."""
        value = self.step(label, fn, settle=settle)
        oid = getattr(value, "id", None)
        if not isinstance(oid, int) or isinstance(oid, bool):
            raise RuntimeError(f"{label} made nothing (the step says why); the probe stops here")
        return self.register(kind, oid)

    def needs_client(self, text):
        """Record what a person has to do first. A probe that has made no edit yet (only
        reads, or nothing) did not run at all: its status says so."""
        self.cur["needs_client"] = text
        if not any(not s.get("read") for s in self.cur["steps"]):
            self.cur["status"] = "needs client"

    # -- views ---------------------------------------------------------------------------

    def view(self, kind, oid):
        obj = _get(kind, oid)
        if obj is None:
            return {"missing": True}
        out = {"obj": rc.snapshot(obj)}
        if kind == "triggers":
            out["info"] = rc.trigger_info(obj)
        if kind == "schedules":
            for field in ("nextExecution", "enabled", "timeType", "dateType", "absoluteTime",
                          "randomizeBy", "suppressLogging"):
                try:
                    out[field] = rc.to_plain(getattr(obj, field))
                except Exception as exc:
                    out[field] = f"raises {type(exc).__name__}"
        return out

    def folder_view(self, kind, fid):
        try:
            folder = _coll(kind).folders[fid]
        except Exception as exc:
            return {"missing": True, "lookup": f"{type(exc).__name__}: {exc}"}
        return {"id": folder.id, "name": folder.name,
                "remoteDisplay": rc.to_plain(getattr(folder, "remoteDisplay", None))}

    def deps(self, kind, oid):
        return rc.to_plain(getattr(indigo, CMD[kind]).getDependencies(oid))

    # -- makers (each registers what it makes) -------------------------------------------

    def new_folder(self, kind, name):
        fid = _coll(kind).folder.create(name).id
        self.made_folders[kind].append(fid)
        self.ids.add(fid)
        return fid

    def setup_folders(self):
        for kind in FOLDER_KINDS:
            self.folder[kind]  = self.new_folder(kind, EDIT_PREFIX)
            self.folder2[kind] = self.new_folder(kind, f"{EDIT_PREFIX}_second")

    def make_folder(self, kind, what):
        name = self.name(what)
        fid = self.step(f"{kind}.folder.create", lambda: self.new_folder(kind, name))
        if not isinstance(fid, int) or isinstance(fid, bool):
            raise RuntimeError(f"{kind}.folder.create made nothing (the step says why); "
                               "the probe stops here")
        return fid

    def make_plugin_trigger(self, what, note="a", type_id="probeEvent", settle=SETTLE):
        return self.create("triggers", f"pluginEvent.create {type_id}", lambda: indigo.pluginEvent.create(
            name=self.name(what), description="", folder=self.folder["triggers"],
            pluginId=self.plugin.pluginId, pluginTypeId=type_id, props={"note": note}),
            settle=settle)

    def make_var(self, what, value="", folder=None, settle=SETTLE):
        fid = self.folder["variables"] if folder is None else folder
        return self.create("variables", "variable.create", lambda: indigo.variable.create(
            self.name(what), value=value, folder=fid), settle=settle)

    def make_var_trigger(self, what, vid):
        tid = self.create("triggers", "varValueChange.create", lambda: indigo.varValueChange.create(
            self.name(what), folder=self.folder["triggers"]), settle=0)

        def wire():
            trig = indigo.triggers[tid]
            trig.variableId = vid
            trig.variableChangeType = indigo.kVarChange.Changes
            trig.replaceOnServer()
        self.step("variable trigger: set variableId, replaceOnServer", wire)
        return tid

    def make_device(self, what, settle=SETTLE):
        return self.create("devices", "device.create probeRelay", lambda: indigo.device.create(
            protocol=indigo.kProtocol.Plugin, name=self.name(what), deviceTypeId="probeRelay",
            props={}, folder=self.folder["devices"]), settle=settle)

    def make_dev_trigger(self, what, did):
        tid = self.create("triggers", "devStateChange.create", lambda: indigo.devStateChange.create(
            self.name(what), folder=self.folder["triggers"]), settle=0)

        def wire():
            trig = indigo.triggers[tid]
            trig.deviceId = did
            trig.stateSelector = "onOffState"
            trig.stateChangeType = indigo.kStateChange.Changes
            trig.replaceOnServer()
        self.step("device trigger: set deviceId, replaceOnServer", wire)
        return tid

    def make_schedule(self, what, settle=SETTLE):
        return self.create("schedules", "schedule.create", lambda: indigo.schedule.create(
            name=self.name(what), folder=self.folder["schedules"]), settle=settle)

    def make_group(self, what, settle=SETTLE):
        return self.create("actionGroups", "actionGroup.create", lambda: indigo.actionGroup.create(
            name=self.name(what), folder=self.folder["actionGroups"]), settle=settle)

    def set_fields(self, kind, oid, **fields):
        """Write fields onto a fresh copy, one at a time (an unwritable one is reported and
        skipped), then replaceOnServer."""
        obj = _coll(kind)[oid]
        refused = {}
        for field, value in fields.items():
            try:
                setattr(obj, field, value)
            except Exception as exc:
                refused[field] = f"{type(exc).__name__}: {exc}"[:200]
        obj.replaceOnServer()
        return {"refused": refused, "after": self.view(kind, oid)}

    def set_time(self, sid, hour, minute):
        """An every-day absolute time (absoluteTime reads back on base date 2000-01-01)."""
        return self.set_fields("schedules", sid, timeType=indigo.kTimeType.Absolute,
                               dateType=indigo.kDateType.EveryDay,
                               absoluteTime=datetime.datetime(2000, 1, 1, hour, minute))

    def rename(self, kind, oid, what):
        return self.set_fields(kind, oid, name=self.name(what))

    # -- fixtures ------------------------------------------------------------------------

    def saved_db(self):
        """(indidb module, db) from the saved database, read once per run, or (None, the
        reason it could not be read). Read before any fixture probe deletes anything."""
        if self._saved is None:
            try:
                db, info = read_saved_db()
                self._saved = (load_indidb(), db)
                self.results["saved_db"] = info
            except Exception as exc:
                self._saved = (None, f"{type(exc).__name__}: {exc}")
                self.results["saved_db"] = {"error": self._saved[1]}
        return self._saved

    def saved_structure(self, kind, oid):
        indidb, db = self.saved_db()
        if indidb is None:
            return {"unreadable": db}
        return structure_of(indidb, db, kind, oid)

    def use_fixtures(self, pid):
        """{key: id} for the probe's fixtures when they are all there and the hand-built
        steps are in place; otherwise record "needs client" and return None. Also records
        what the saved database holds for each holder now, before the probe changes it."""
        ref_key, holders = FIXTURE_SETS[pid]
        found, missing = {}, []
        for key in (ref_key,) + holders:
            oid = _find_by_name(FIXTURE_KIND[key], fixture_name(key))
            if oid is None:
                missing.append(key)
            else:
                found[key] = oid
        if missing:
            left = [k for k in holders if k in found]
            if ref_key in missing and left:
                self.needs_client(
                    f"{fixture_name(ref_key)} is gone but " + ", ".join(fixture_name(k) for k in left) +
                    " are still there: an earlier run kept them for the database check. Run "
                    f"{CHECK_TOOL} on that run's results and a database copy, then Plugins > "
                    "Conformance > Remove Edit Probe Leftovers and Fixtures, then Create Edit "
                    "Probe Fixtures and do the hand work again")
                return None
            self.needs_client(
                "fixtures missing: " + ", ".join(fixture_name(k) for k in missing) +
                ". Plugins > Conformance > Create Edit Probe Fixtures makes them; then by hand: " +
                "; ".join(fixture_instructions(set((ref_key,) + holders))))
            return None
        ref_kind = FIXTURE_KIND[ref_key]
        if holders:
            deps = self.look(f"getDependencies({fixture_name(ref_key)})",
                             lambda: self.deps(ref_kind, found[ref_key]))
            listed = ids_in(deps)
            unlisted = [k for k in holders if found[k] not in listed]
            self.cur["fixture_holders_listed"] = {k: found[k] in listed for k in holders}
            no_step = [k for k in unlisted if FIXTURE_VIA[k] == "step"]
            if no_step:
                self.needs_client(
                    "getDependencies does not list " + ", ".join(fixture_name(k) for k in no_step) +
                    ", so its action is not in place: " + "; ".join(fixture_instructions(set(no_step))))
                return None
        if pid == "P-S5":
            sched = _coll("schedules")[found[ref_key]]
            if int(sched.timeType) != int(indigo.kTimeType.Countdown):
                self.needs_client(f"{fixture_name(ref_key)} is not repeating yet: " +
                                  "; ".join(fixture_instructions({ref_key})))
                return None
        if pid == "P-S6":
            sched = _coll("schedules")[found["S6_sched"]]
            if int(sched.timeType) == int(indigo.kTimeType.Absolute) and sched.absoluteTime is None:
                self.needs_client(f"{fixture_name('S6_sched')} has no time (executing it would log "
                                  "an 'uninitialized absolute time' error): give it any time")
                return None
        if holders:
            self.cur["saved_before"] = {k: self.saved_structure(FIXTURE_KIND[k], found[k])
                                        for k in holders}
        for key, oid in found.items():
            self.fixtures_used[FIXTURE_KIND[key]].append(oid)
            self.ids.add(oid)
        self.cur["fixtures"] = {fixture_name(k): v for k, v in found.items()}
        return found

    def release_fixtures(self, found):
        """The probe will not use these after all: cleanup leaves them for the next run."""
        for key, oid in found.items():
            used = self.fixtures_used[FIXTURE_KIND[key]]
            if oid in used:
                used.remove(oid)

    def keep_holders(self, pid, fx):
        """Call straight after the probe's delete of its fixture object. The scripting
        interface shows no steps or conditions, so whether Indigo removed the holder's step
        or condition, or left it pointing at a deleted id, can only be read from a database
        copy taken later. Keeps the holders out of cleanup and records them, with what the
        saved database held for each before the delete, in results["db_check"]. When the
        delete raised, nothing was used up: the fixtures are left as they are for the next run."""
        ref_key, holders = FIXTURE_SETS[pid]
        last = self.cur["steps"][-1] if self.cur["steps"] else {}
        if "raised" in last:
            self.cur["holder_fate"] = ("the delete raised, so nothing was used up: the fixtures "
                                       "are left as they are")
            self.release_fixtures(fx)
            return
        before = self.cur.get("saved_before") or {}
        entry = {"probe": pid,
                 "deleted": {"key": ref_key, "kind": FIXTURE_KIND[ref_key], "id": fx[ref_key],
                             "name": fixture_name(ref_key)},
                 "deleted_at": self.cur["t_begin"] + last.get("ms", 0) / 1000.0,
                 "holders": []}
        for key in holders:
            kind = FIXTURE_KIND[key]
            self.kept[kind].append(fx[key])
            entry["holders"].append({"key": key, "kind": kind, "id": fx[key],
                                     "name": fixture_name(key), "via": FIXTURE_VIA[key],
                                     "saved_before": before.get(key)})
        self.results["db_check"].append(entry)
        self.cur["holder_fate"] = (
            "not visible through the scripting interface: " +
            ", ".join(h["name"] for h in entry["holders"]) + " are kept so that "
            f"{CHECK_TOOL} can read from a database copy taken after this run whether each "
            f"step or condition went, or still points at {fx[ref_key]}")

    def check_s6_holders(self, fx):
        """P-S6 RUNS three hand-built objects, so it runs them only when the saved database
        shows each holds exactly one action: Modify Variable on the fixture variable. Anything
        else (or a database that cannot be read) records "needs client", gives the fixtures
        back and returns False."""
        before = self.cur.get("saved_before") or {}
        verdicts = {k: s6_step_problem(before.get(k) or {"found": False}, fx["S6_var"])
                    for k in S6_HOLDERS}
        self.cur["s6_check"] = {fixture_name(k): v or "one action, Modify Variable on the "
                                "fixture variable" for k, v in verdicts.items()}
        bad = [f"{fixture_name(k)}: {v}" for k, v in verdicts.items() if v]
        if bad:
            self.needs_client("P-S6 runs its fixtures, so it checks them in the saved database "
                              "first, and did not run them: " + "; ".join(bad) + ". Each must "
                              f"hold one action, Modify Variable on {fixture_name('S6_var')}, "
                              "and nothing else")
            self.release_fixtures(fx)
            return False
        return True

    # -- one probe window ----------------------------------------------------------------

    def begin(self, pid):
        rec = {"id": pid, "status": "ran", "steps": []}
        self.cur = rec
        self.log(f"edit probe {pid} begin")
        _sleep(MARK_PAUSE)
        rec["t_begin"] = time.time()
        rec["seq_begin"] = self.plugin.last_seq()
        return rec

    def end(self, rec):
        try:
            self.settle()
        except Exception as exc:
            rec.setdefault("notes", []).append(f"settle: {type(exc).__name__}: {exc}")
        rec["t_end"] = time.time()
        self.log(f"edit probe {rec['id']} end")
        _sleep(MARK_PAUSE)
        rec["journal"], rec["log"] = keep_journal(self.plugin.journal_since(rec["seq_begin"]),
                                                  self.ids)
        self.results["probes"][rec["id"]] = rec
        self.cur = None

    @contextlib.contextmanager
    def probe(self, pid):
        rec = self.begin(pid)
        try:
            yield rec
        except Exception as exc:
            rec["status"] = "failed"
            rec["probe_failed"] = f"{type(exc).__name__}: {exc}"
            rec["trace"] = traceback.format_exc()[-1500:]
        finally:
            self.end(rec)

    # -- P-T9: restart the plugin from its own action ---------------------------------------

    def restart_probe(self):
        """First half of P-T9. Returns True once the restart is asked for: from then on the
        new process owns the run (resume_pending)."""
        pid = "P-T9"
        self.results["probe_order"].append(pid)
        rec = self.begin(pid)
        try:
            self.make_plugin_trigger("pe")
            self.make_device("dev")
            self.look("trigger before restart", lambda: self.view("triggers", self.made["triggers"][-1]))
            rec["t_restart"] = time.time()
            rec["journal_before_restart"], rec["log"] = keep_journal(
                self.plugin.journal_since(rec["seq_begin"]), self.ids)
            rec["status"] = "restarting"
            self.results["probes"][pid] = rec
            self.write_results()
            rc.write_private_json(pending_path(self.rec_dir), {
                "version": 1, "probe": pid, "t_restart": rec["t_restart"],
                "state": self.state()})
        except Exception as exc:
            rec["status"] = "failed"
            rec["probe_failed"] = f"{type(exc).__name__}: {exc}"
            rec["trace"] = traceback.format_exc()[-1500:]
            self.results["probes"][pid] = rec
            self.cur = None
            return False
        try:
            indigo.server.getPlugin(self.plugin.pluginId).restart(waitUntilDone=False)
        except Exception as exc:
            rec["status"] = "failed"
            rec["restart_raised"] = f"{type(exc).__name__}: {exc}"
            try:
                os.remove(pending_path(self.rec_dir))
            except OSError:
                pass
            self.cur = None
            return False
        self.cur = None
        return True

    # -- the end of a run -----------------------------------------------------------------

    def attach_feed(self):
        _sleep(RECORDER_WAIT)
        windows = collections.OrderedDict()
        for pid in self.results["probe_order"]:
            rec = self.results["probes"].get(pid) or {}
            if "t_begin" in rec:
                windows[pid] = (rec["t_begin"], rec.get("t_end", time.time()))
        if not self.recorder_dir:
            self.results["feed_records_read"] = 0
            self.results["feed_note"] = "no feed recorder folder was given, so no feed was read"
            return
        records = rc.read_day_records(self.recorder_dir, self.results["t_start"] - 1,
                                      time.time() + 1)
        self.results["feed_records_read"] = len(records)
        if not records:
            self.results["feed_note"] = (
                f"no recorder records in the run's time range in {self.recorder_dir}: is the "
                "WebSocket feed recorder from the capture tools running?")
            return
        by_probe = assign_feed(records, windows, self.ids)
        folder_replies = 0
        late_all = {}
        for pid, feed in by_probe.items():
            rec = self.results["probes"][pid]
            late = late_begin_feeds(rec, feed)
            if late:
                feed["late_begin"] = late
                late_all[pid] = late
            rec["feed"] = feed
            folder_replies += sum(len(v) for v in feed["folders"].values())
        if late_all:
            self.results["late_folder_snapshots"] = late_all
        if not folder_replies:
            self.results["feed_note"] = (
                "no folder-refresh replies: the recorder that ran is older than 1.3 - restart "
                "it with the capture tools' current recorder")

    def cleanup(self):
        """Delete everything the run made and every fixture it used, except the holders kept
        for the database check: holders first, then the run's folders, then sweep anything
        else named zzConformanceProbe_edit..."""
        notes = []
        for kind in CLEANUP_ORDER:
            kept = set(self.kept[kind])
            used = [oid for oid in self.fixtures_used[kind] if oid not in kept]
            for oid in list(self.made[kind]) + used:
                obj = _get(kind, oid)
                if obj is None:
                    continue
                if not obj.name.startswith(PREFIX):
                    notes.append(f"{kind} {oid} is not a probe object: left alone")
                    continue
                try:
                    _delete(kind, oid)
                except Exception as exc:
                    notes.append(f"{kind} {obj.name}: {type(exc).__name__}: {exc}")
        for kind in FOLDER_KINDS:
            for fid in self.made_folders[kind]:
                notes.extend(n for n in _delete_folder_if_ours(kind, fid)
                             if not n.startswith("deleted"))
        notes.extend(sweep(include_fixtures=False))
        return notes

    def write_results(self):
        rc.write_private_json(self.results_path, self.results)

    def finish(self):
        self.results["t_finish"] = time.time()
        try:
            self.attach_feed()
        except Exception as exc:
            self.results["feed_note"] = f"feed not read: {type(exc).__name__}: {exc}"
        try:
            self.results["cleanup"] = self.cleanup()
            self.results["left_after_cleanup"] = sweep(include_fixtures=False, dry_run=True)
        except Exception as exc:
            self.results["cleanup"].append(f"cleanup failed: {type(exc).__name__}: {exc}")
        self.write_results()

    def summary(self, restarting=False):
        """What the plugin logs at the end. problems() picks out what deserves a warning."""
        probes = self.results["probes"]
        out = {"results": self.results_path, "restarting": restarting,
               "ran": sorted(p for p, r in probes.items() if r.get("status") == "ran"),
               "needs_client": sorted(p for p, r in probes.items() if r.get("needs_client")),
               "failed": sorted(p for p, r in probes.items() if r.get("status") == "failed"),
               "cleanup": [n for n in self.results.get("cleanup", [])
                           if not n.startswith("deleted")],
               "left": self.results.get("left_after_cleanup", [])}
        for key in ("run_failed", "feed_note", "late_folder_snapshots"):
            if self.results.get(key):
                out[key] = self.results[key]
        incomplete = {p: r["incomplete"] for p, r in probes.items() if r.get("incomplete")}
        if incomplete:
            out["incomplete"] = incomplete
        kept = [h["name"] for entry in self.results.get("db_check", []) for h in entry["holders"]]
        if kept:
            out["kept_for_db_check"] = kept
        return out


# ============================================================
# The probes
# ============================================================

def p_t1(r):
    tid = r.make_plugin_trigger("pe", note="a")
    r.look("trigger after create", lambda: r.view("triggers", tid))


def p_t2(r):
    tid = r.make_plugin_trigger("pe", settle=0)
    r.step("trigger.enable(False) straight after create", lambda: indigo.trigger.enable(tid, value=False))
    r.look("trigger after", lambda: r.view("triggers", tid))
    tid2 = r.make_plugin_trigger("pe2", settle=0)
    r.step("enabled = False on the copy, replaceOnServer, straight after create",
           lambda: r.set_fields("triggers", tid2, enabled=False))
    r.look("second trigger after", lambda: r.view("triggers", tid2))


def p_t3(r):
    tid = r.make_plugin_trigger("pe")
    r.step("trigger.enable(False)", lambda: indigo.trigger.enable(tid, value=False))
    r.look("after disable", lambda: r.view("triggers", tid))
    r.step("trigger.enable(True)", lambda: indigo.trigger.enable(tid, value=True))
    r.look("after enable", lambda: r.view("triggers", tid))


def p_t4(r):
    tid = r.make_plugin_trigger("pe", note="a")
    r.step("replacePluginPropsOnServer note b",
           lambda: indigo.triggers[tid].replacePluginPropsOnServer({"note": "b"}))
    r.look("trigger after", lambda: r.view("triggers", tid))


def p_t5(r):
    tid = r.make_plugin_trigger("pe", note="a")
    vid = r.make_var("var", "0")
    vt = r.make_var_trigger("vt", vid)
    r.step("plugin trigger: replacePluginPropsOnServer with the same props",
           lambda: indigo.triggers[tid].replacePluginPropsOnServer({"note": "a"}))
    r.step("plugin trigger: replaceOnServer with nothing changed",
           lambda: indigo.triggers[tid].replaceOnServer())
    r.step("variable trigger: replaceOnServer with nothing changed",
           lambda: indigo.triggers[vt].replaceOnServer())
    r.look("plugin trigger after", lambda: r.view("triggers", tid))


def p_t6(r):
    tid = r.make_plugin_trigger("pe")
    r.step("rename, replaceOnServer", lambda: r.rename("triggers", tid, "pe_renamed"))
    r.step("trigger.moveToFolder (second probe folder)",
           lambda: indigo.trigger.moveToFolder(tid, value=r.folder2["triggers"]))
    r.step("trigger.displayInRemoteUI False", lambda: indigo.trigger.displayInRemoteUI(tid, value=False))
    r.step("trigger.displayInRemoteUI True", lambda: indigo.trigger.displayInRemoteUI(tid, value=True))
    r.look("trigger after", lambda: r.view("triggers", tid))


def p_t7(r):
    tid = r.make_plugin_trigger("pe")
    r.step("trigger.delete", lambda: indigo.trigger.delete(tid))
    r.look("lookup after delete", lambda: r.view("triggers", tid))


def p_t8(r):
    tid = r.make_plugin_trigger("pe")
    r.step("trigger.delete", lambda: indigo.trigger.delete(tid))
    r.step("trigger.execute on the deleted id", lambda: indigo.trigger.execute(tid))


def p_t10(r):
    tid = r.make_plugin_trigger("pe")
    r.step("trigger.enable(False, delay=2, duration=3)",
           lambda: indigo.trigger.enable(tid, value=False, delay=2, duration=3), settle=0)
    t0, timeline = time.time(), []
    for _ in range(16):           # 8 s: covers the 2 s delay and the 3 s duration after it
        obj = _get("triggers", tid)
        timeline.append([round((time.time() - t0) * 1000),
                         None if obj is None else rc.to_plain(obj.enabled)])
        _sleep(0.5)
    r.cur["enabled_timeline_ms"] = timeline
    r.look("trigger after", lambda: r.view("triggers", tid))


def p_s1(r):
    sid = r.make_schedule("sch")
    r.look("schedule after create", lambda: r.view("schedules", sid))
    r.step("absolute time 03:00 every day, replaceOnServer", lambda: r.set_time(sid, 3, 0))


def p_s2(r):
    sid = r.make_schedule("sch")
    now = datetime.datetime.now()
    first, second = s2_targets(now)
    r.cur["targets"] = {"now": now.isoformat(timespec="milliseconds"),
                        "first": first.isoformat(timespec="seconds"),
                        "second": second.isoformat(timespec="seconds")}
    r.step(f"time {first:%H:%M} (2-3 min ahead)", lambda: r.set_time(sid, first.hour, first.minute))
    r.step(f"time {second:%H:%M} (1-2 min ahead, sooner than the first)",
           lambda: r.set_time(sid, second.hour, second.minute))
    r.step("disable, so it cannot run during the later probes",
           lambda: indigo.schedule.enable(sid, value=False))
    r.look("schedule after", lambda: r.view("schedules", sid))


def p_s3(r):
    sid = r.make_schedule("sch")
    r.step("absolute time 03:00 every day", lambda: r.set_time(sid, 3, 0))
    r.step("rename, replaceOnServer", lambda: r.rename("schedules", sid, "sch_renamed"))
    r.step("schedule.moveToFolder (second probe folder)",
           lambda: indigo.schedule.moveToFolder(sid, value=r.folder2["schedules"]))
    r.step("suppressLogging (Stealth) True, replaceOnServer",
           lambda: r.set_fields("schedules", sid, suppressLogging=True))
    r.look("schedule after", lambda: r.view("schedules", sid))


def p_s4(r):
    sid = r.make_schedule("sch")
    r.step("absolute time 03:00 every day", lambda: r.set_time(sid, 3, 0))
    r.step("schedule.enable(False)", lambda: indigo.schedule.enable(sid, value=False))
    r.look("disabled: nextExecution", lambda: r.view("schedules", sid))
    r.step("schedule.enable(True)", lambda: indigo.schedule.enable(sid, value=True))
    r.look("enabled again: nextExecution", lambda: r.view("schedules", sid))


def p_s5(r):
    # The interface has no field for a repeat interval, so the automatic half randomises an
    # every-day absolute time; the repeating form uses a hand-made fixture.
    sid = r.make_schedule("sch")
    r.step("absolute time 03:00 every day", lambda: r.set_time(sid, 3, 0))
    r.step("randomizeBy 1, replaceOnServer", lambda: r.set_fields("schedules", sid, randomizeBy=1))
    r.step("randomizeBy 2, replaceOnServer", lambda: r.set_fields("schedules", sid, randomizeBy=2))
    r.step("rename, replaceOnServer", lambda: r.rename("schedules", sid, "sch_renamed"))
    fx = r.use_fixtures("P-S5")
    if fx is None:
        return
    rid = fx["S5_repeat"]
    r.step("fixture: schedule.enable(True)", lambda: indigo.schedule.enable(rid, value=True))
    r.step("fixture: randomizeBy 2, replaceOnServer",
           lambda: r.set_fields("schedules", rid, randomizeBy=2))
    r.step("fixture: randomizeBy 1, replaceOnServer",
           lambda: r.set_fields("schedules", rid, randomizeBy=1))
    r.step("fixture: rename, replaceOnServer", lambda: r.rename("schedules", rid, "repeat_renamed"))
    r.step("fixture: schedule.enable(False)", lambda: indigo.schedule.enable(rid, value=False))


def p_s6(r):
    fx = r.use_fixtures("P-S6")
    if fx is None or not r.check_s6_holders(fx):
        return
    var = fx["S6_var"]
    r.log("edit probe P-S6 runs " + ", ".join(fixture_name(k) for k in S6_HOLDERS) +
          f": the saved database shows each holds one action, Modify Variable on "
          f"{fixture_name('S6_var')}, and nothing else")
    r.step("fixture variable to 'start'", lambda: indigo.variable.updateValue(var, value="start"))
    r.step("actionGroup.execute (30 s delayed step)",
           lambda: indigo.actionGroup.execute(fx["S6_group"]), settle=2)
    r.step("actionGroup.delete inside the delay", lambda: indigo.actionGroup.delete(fx["S6_group"]))
    r.step("schedule.enable(True)", lambda: indigo.schedule.enable(fx["S6_sched"], value=True), settle=0)
    r.step("schedule.execute (30 s delayed step)",
           lambda: indigo.schedule.execute(fx["S6_sched"]), settle=2)
    r.step("schedule.delete inside the delay", lambda: indigo.schedule.delete(fx["S6_sched"]))
    r.step("trigger.execute (30 s delayed step)",
           lambda: indigo.trigger.execute(fx["S6_trig"]), settle=2)
    r.step("trigger.delete inside the delay", lambda: indigo.trigger.delete(fx["S6_trig"]))
    r.step("wait 35 s for the delayed steps", lambda: None, settle=35)
    r.look("fixture variable after (its variableUpdated records say which steps ran)",
           lambda: r.view("variables", var))


def p_v1(r):
    vid = r.make_var("var", "a")
    r.step("rename, replaceOnServer", lambda: r.rename("variables", vid, "var_renamed"))
    r.step("variable.displayInRemoteUI False", lambda: indigo.variable.displayInRemoteUI(vid, value=False))
    r.step("variable.displayInRemoteUI True", lambda: indigo.variable.displayInRemoteUI(vid, value=True))
    r.look("variable after", lambda: r.view("variables", vid))


def p_v2(r):
    vid = r.make_var("var", "x")
    r.step("updateValue to the current value", lambda: indigo.variable.updateValue(vid, value="x"))
    r.step("updateValue to a new value (for contrast)", lambda: indigo.variable.updateValue(vid, value="y"))


def p_v3(r):
    vid = r.make_var("var", "x")
    tid = r.make_var_trigger("vt", vid)
    r.look("getDependencies(variable)", lambda: r.deps("variables", vid))
    r.step("variable.delete", lambda: indigo.variable.delete(vid))
    r.look("variable trigger after", lambda: r.view("triggers", tid))
    fx = r.use_fixtures("P-V3")
    if fx is None:
        return
    fvt = r.make_var_trigger("fixture_vt", fx["V3_var"])
    r.step("variable.delete (fixture variable)", lambda: indigo.variable.delete(fx["V3_var"]))
    r.keep_holders("P-V3", fx)
    r.look("fixture action group after", lambda: r.view("actionGroups", fx["V3_group"]))
    r.look("fixture schedule after", lambda: r.view("schedules", fx["V3_sched"]))
    r.look("variable trigger on the fixture after", lambda: r.view("triggers", fvt))


def p_d1(r):
    did = r.make_device("dev")
    tid = r.make_dev_trigger("dt", did)
    ptid = r.make_plugin_trigger("pe", note=str(did))
    r.look("getDependencies(device)", lambda: r.deps("devices", did))
    r.step("device.delete", lambda: indigo.device.delete(did))
    r.look("device trigger after", lambda: r.view("triggers", tid))
    r.look("plugin trigger after (its note holds the device id)", lambda: r.view("triggers", ptid))
    fx = r.use_fixtures("P-D1")
    if fx is None:
        return
    # One delete with every kind of dependant at once (gap doc 10.2 P-D1): a 501 trigger and a
    # plugin trigger, made here, beside the hand-built step and condition, so the order Indigo
    # uses between deleting a whole object and removing a part shows up in one delete.
    fdev = fx["D1_dev"]
    fdt = r.make_dev_trigger("fixture_dt", fdev)
    fpt = r.make_plugin_trigger("fixture_pe", note=str(fdev))
    r.look("getDependencies(fixture device)", lambda: r.deps("devices", fdev))
    r.step("device.delete (fixture device: a 501 trigger, a plugin trigger's note, a step and a "
           "condition point at it)", lambda: indigo.device.delete(fdev))
    r.keep_holders("P-D1", fx)
    r.look("device trigger on the fixture after", lambda: r.view("triggers", fdt))
    r.look("plugin trigger on the fixture after (its note holds the device id)",
           lambda: r.view("triggers", fpt))
    r.look("fixture action group after", lambda: r.view("actionGroups", fx["D1_group"]))
    r.look("fixture schedule after", lambda: r.view("schedules", fx["D1_sched"]))


def p_d2(r):
    fx = r.use_fixtures("P-D2")
    if fx is None:
        return
    r.step("device.delete (fixture device; one of two ALL conditions)",
           lambda: indigo.device.delete(fx["D2_dev"]))
    r.keep_holders("P-D2", fx)
    r.look("fixture schedule after", lambda: r.view("schedules", fx["D2_sched"]))


def p_d3(r):
    did = r.make_device("dev")
    r.step("device.moveToFolder (second probe folder)",
           lambda: indigo.device.moveToFolder(did, value=r.folder2["devices"]))
    r.look("device after", lambda: r.view("devices", did))


def p_ag1(r):
    gid = r.make_group("group")
    r.step("rename, replaceOnServer", lambda: r.rename("actionGroups", gid, "group_renamed"))
    r.step("actionGroup.moveToFolder (second probe folder)",
           lambda: indigo.actionGroup.moveToFolder(gid, value=r.folder2["actionGroups"]))
    r.step("actionGroup.displayInRemoteUI False",
           lambda: indigo.actionGroup.displayInRemoteUI(gid, value=False))
    r.step("actionGroup.displayInRemoteUI True",
           lambda: indigo.actionGroup.displayInRemoteUI(gid, value=True))
    r.look("action group before delete", lambda: r.view("actionGroups", gid))
    r.step("actionGroup.delete", lambda: indigo.actionGroup.delete(gid))


def p_ag2(r):
    fx = r.use_fixtures("P-AG2")
    if fx is None:
        return
    r.step("actionGroup.delete (fixture group a trigger's step executes)",
           lambda: indigo.actionGroup.delete(fx["AG2_group"]))
    r.keep_holders("P-AG2", fx)
    # getDependencies(trigger) lists what depends ON the trigger, not what its steps use, so it
    # cannot say whether the step went; the database check does (keep_holders).
    r.look("holder trigger after", lambda: r.view("triggers", fx["AG2_trig"]))


def p_f1(r):
    f1 = r.make_folder("variables", "folder1")
    v1 = r.make_var("in_folder1", "a", folder=f1)
    r.step("variables.folder.delete(folder) - deleteAllChildren left at its default",
           lambda: indigo.variables.folder.delete(f1))
    r.look("member after", lambda: r.view("variables", v1))
    r.look("folder after", lambda: r.folder_view("variables", f1))
    f2 = r.make_folder("variables", "folder2")
    v2 = r.make_var("in_folder2", "a", folder=f2)
    r.step("variables.folder.delete(folder, deleteAllChildren=True)",
           lambda: indigo.variables.folder.delete(f2, deleteAllChildren=True))
    r.look("member after", lambda: r.view("variables", v2))
    f3 = r.make_folder("variables", "folder3")

    def rename_folder():
        folder = indigo.variables.folders[f3]
        folder.name = r.name("folder3_renamed")
        folder.replaceOnServer()
    r.step("folder rename, replaceOnServer", rename_folder)
    r.step("variables.folder.displayInRemoteUI False",
           lambda: indigo.variables.folder.displayInRemoteUI(f3, value=False))
    r.step("variables.folder.displayInRemoteUI True",
           lambda: indigo.variables.folder.displayInRemoteUI(f3, value=True))
    r.look("folder after", lambda: r.folder_view("variables", f3))


def p_t9_placeholder(r):
    """P-T9 restarts the plugin, so run() handles it last, outside the probe loop."""
    raise RuntimeError("P-T9 is run by run(), never through the table")


ProbeEntry = collections.namedtuple("ProbeEntry", "pid func mode settles")

# The probe table, in its order. mode: "auto" (the interface does
# all of it), "auto+fixture" (automatic, plus a hand-built half), "fixture" (needs the
# client first; records "needs client" until the fixtures exist), "restart" (P-T9).
PROBE_TABLE = (
    ProbeEntry("P-T1",  p_t1,  "auto", "owner order triggerCreated vs triggerStartProcessing; feed add and whether a patch follows; log"),
    ProbeEntry("P-T2",  p_t2,  "auto", "whether a trigger can be created disabled via the interface; start/stop pair"),
    ProbeEntry("P-T3",  p_t3,  "auto", "is the stop inside triggerUpdated or after it; does stop get the still-enabled object; feed for enable"),
    ProbeEntry("P-T4",  p_t4,  "auto", "didTriggerProcessingPropertyChange called; stop(old)/start(new) objects; feed patch shape"),
    ProbeEntry("P-T5",  p_t5,  "auto", "callbacks on a no-change save; trigger feed patch [] or nothing"),
    ProbeEntry("P-T6",  p_t6,  "auto", "triggerUpdated diffs; any stop/start; feed patches"),
    ProbeEntry("P-T7",  p_t7,  "auto", "triggerDeleted vs triggerStopProcessing order"),
    ProbeEntry("P-T8",  p_t8,  "auto", "exception class and text for execute of a deleted trigger"),
    ProbeEntry("P-T9",  p_t9_placeholder, "restart", "order of triggerStopProcessing vs deviceStopComm vs shutdown; at start triggerStartProcessing vs deviceStartComm vs runConcurrentThread"),
    ProbeEntry("P-T10", p_t10, "auto", "hidden schedules (scheduleCreated names), callback and feed timeline"),
    ProbeEntry("P-S1",  p_s1,  "auto", "one or two scheduleUpdated; nextExecution patch"),
    ProbeEntry("P-S2",  p_s2,  "auto", "re-plan from now; callback/feed count"),
    ProbeEntry("P-S3",  p_s3,  "auto", "nextExecution untouched; callbacks"),
    ProbeEntry("P-S4",  p_s4,  "auto", "nextExecution when disabled; feed"),
    ProbeEntry("P-S5",  p_s5,  "auto+fixture", "re-randomised on which edits"),
    ProbeEntry("P-S6",  p_s6,  "fixture", "does a delayed step still run after its owner is deleted (R10)"),
    ProbeEntry("P-V1",  p_v1,  "auto", "variableUpdated diffs; feed delete/add"),
    ProbeEntry("P-V2",  p_v2,  "auto", "does a subscriber get variableUpdated(diff []) for a same-value update"),
    ProbeEntry("P-V3",  p_v3,  "auto+fixture", "does the interface cascade a variable delete; what goes; order of callbacks and feed"),
    ProbeEntry("P-D1",  p_d1,  "auto+fixture", "the same for devices; that plugin props are left alone"),
    ProbeEntry("P-D2",  p_d2,  "fixture", "'Same with conditions': owner deleted or condition removed"),
    ProbeEntry("P-D3",  p_d3,  "auto", "deviceUpdated diff; didDeviceCommPropertyChange; feed"),
    ProbeEntry("P-AG1", p_ag1, "auto", "actionGroupCreated/Updated/Deleted; action feed shapes"),
    ProbeEntry("P-AG2", p_ag2, "fixture", "cascade on the holder of an Execute Action Group step"),
    ProbeEntry("P-F1",  p_f1,  "auto", "members' folderId after a folder delete; member callbacks and feed; no folder messages"),
)


# ============================================================
# Entry points (called from plugin.py on a worker thread)
# ============================================================

def run(plugin, rec_dir, only="", restart=True, recorder_dir=RECORDER_DIR):
    """Run the probes (every one, or those named in only), P-T9 last. plugin.py has logged
    "probes started" before calling this."""
    wanted = parse_only(only)
    r = EditRunner(plugin, rec_dir, recorder_dir)
    handed_over = False
    try:
        r.results["pre_sweep"] = sweep(include_fixtures=False)
        r.setup_folders()
        for entry in PROBE_TABLE:
            if entry.pid == "P-T9" or (wanted and entry.pid not in wanted):
                continue
            r.results["probe_order"].append(entry.pid)
            with r.probe(entry.pid):
                entry.func(r)
        if not wanted or "P-T9" in wanted:
            if restart:
                handed_over = r.restart_probe()
            else:
                r.results["probes"]["P-T9"] = {"id": "P-T9", "status": "skipped",
                                               "reason": "run with restart=false"}
    except Exception as exc:
        r.results["run_failed"] = f"{type(exc).__name__}: {exc}"
        r.results["trace"] = traceback.format_exc()[-1500:]
    finally:
        if not handed_over:
            r.finish()
    return r.summary(restarting=handed_over)


def read_pending(rec_dir):
    path = pending_path(rec_dir)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def resume_pending(plugin, rec_dir, pending, recorder_dir=RECORDER_DIR):
    """Second half of P-T9, in the new plugin process: wait for the restart to settle, take
    the callbacks both processes journalled across it from the day file, then finish the run
    (feed, cleanup, results) as the old process would have. With Record off there is no day
    file: the new process's own records come from its journal, and the probe is marked
    incomplete (RECORD_OFF_NOTE)."""
    with open(pending["state"]["results_path"], encoding="utf-8") as fh:
        results = json.load(fh)
    r = EditRunner.restore(plugin, rec_dir, pending["state"], results, recorder_dir)
    rec = results["probes"].setdefault("P-T9", {"id": "P-T9", "steps": []})
    t_restart = float(pending.get("t_restart") or time.time())
    if time.time() - t_restart > PENDING_MAX_AGE:
        rec["status"] = "failed"
        rec["probe_failed"] = (f"resumed {round(time.time() - t_restart)} s after the restart: "
                               "too late to say anything about the order")
    else:
        for _ in range(RESUME_WAIT * 2):
            if any(x.get("cb") == "runConcurrentThread_start" for x in list(plugin.journal)):
                break
            _sleep(0.5)
        _sleep(RESUME_SETTLE)
        plugin.writer.flush()
        if rc.writes_to_disk(plugin.writer):
            records = rc.read_day_records(rec_dir, t_restart, time.time() + 1)
        else:
            records = rc.records_since(plugin.journal, t_restart)
            rec["incomplete"] = RECORD_OFF_NOTE
        journal, log = [], []
        for x in records:
            cb = x.get("cb")
            if cb == "eventLogLineReceived":
                log.append(log_line(x))
            elif cb != "snapshot" and (cb in LIFECYCLE or x.get("id") in r.ids) and \
                    (x.get("id") is None or x.get("id") in r.ids or x.get("own")):
                journal.append(x)
        rec["across_restart"] = journal
        rec["log"] = list(rec.get("log") or []) + log
        rec["status"] = "ran"
    rec["t_end"] = time.time()
    plugin.logger.info("edit probe P-T9 end")
    _sleep(MARK_PAUSE)
    try:
        os.remove(pending_path(rec_dir))
    except OSError:
        pass
    r.finish()
    return r.summary()


def abandon_pending(plugin, rec_dir, pending, reason, recorder_dir=RECORDER_DIR):
    """When resume_pending itself failed: remove the pending file first (so the next start
    cannot loop on it), rebuild the run from the state the old process saved, and clean up as
    finish() would - the fixtures the run used included, the holders kept for the database
    check excepted. The feed is not read. Returns the summary."""
    try:
        os.remove(pending_path(rec_dir))
    except OSError:
        pass
    state = (pending or {}).get("state") or {}
    try:
        with open(state["results_path"], encoding="utf-8") as fh:
            results = json.load(fh)
    except Exception:
        results = None
    r = EditRunner.restore(plugin, rec_dir, state, results, recorder_dir)
    rec = r.results["probes"].setdefault("P-T9", {"id": "P-T9", "steps": []})
    rec["status"] = "failed"
    rec["probe_failed"] = f"the new process could not finish the run: {reason}"
    r.results["run_failed"] = f"resume failed: {reason}"
    r.results["t_finish"] = time.time()
    try:
        r.results["cleanup"] = r.cleanup()
        r.results["left_after_cleanup"] = sweep(include_fixtures=False, dry_run=True)
    except Exception as exc:
        r.results.setdefault("cleanup", []).append(f"cleanup failed: {type(exc).__name__}: {exc}")
    try:
        r.write_results()
    except Exception as exc:
        r.results["run_failed"] += f"; results not written: {type(exc).__name__}: {exc}"
    return r.summary()


def db_check_instructions(summary):
    """The line that tells the person what to do with the holders a run kept, or None."""
    kept = summary.get("kept_for_db_check") or []
    if not kept:
        return None
    return (f"edit probes kept {len(kept)} fixture holders for the database check "
            f"({', '.join(kept)}). In a few minutes, once Indigo has saved, copy the database "
            f"with cp -p and run: python3 {CHECK_TOOL} \"{summary.get('results')}\" <the copy>. "
            "Then Plugins > Conformance > Remove Edit Probe Leftovers and Fixtures.")
