#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    automation_runner.py
# Description: Probe C5 inside the Conformance plugin: what Indigo does with the automation
#              commands of its HTTP API and WebSocket feeds. Runs on a worker thread through the
#              plugin's runAutomationProbes action, which logs "probes started" first:
#              1. finds the objects a person built in the client (zzConformanceProbe_C5_group, an
#                 action group whose one step is an embedded script logging event_data;
#                 zzConformanceProbe_C5_stealth, a DISABLED Stealth Server Startup trigger
#                 whose one step executes that group; optionally zzConformanceProbe_C5_schedule,
#                 a disabled schedule whose one step executes it) and checks each in the saved
#                 database before anything runs it: the exact script, the exact step, nothing
#                 else. A missing or wrong object records "needs client" and the run carries on.
#              2. makes its own zz schedule and zz trigger (no steps: the interface cannot add
#                 one) for the schedule.* commands and a trigger whose execution is logged,
#                 and removes them at the end;
#              3. runs the same objects through the indigo module (the "python" origin, for
#                 comparison);
#              4. starts the capture tools' capture/automation_probes.py as an ordinary process
#                 (the capture tools folder is a Configure setting) for the HTTP and
#                 WebSocket probes, and adds to each what this plugin was handed in the same
#                 window (the automationEcho action's calls with their event_data, the log
#                 broadcast, the callbacks about the probe objects);
#              5. plugin.restart of Conformance itself: the capture script, started detached,
#                 sends it and listens for the Started line; the NEW process finishes the run
#                 (resume_pending), as the edit probes' P-T9 does. If the plugin is not
#                 restarted, this process finishes it.
#              Results: plugin-recordings/automation-probes-<date>_<time>.json (0600).
#              Nothing outside zzConformanceProbe* is touched, and only checked objects run.
#              1.1 (review, before install): the plugin also makes a non-stealth trigger of
#              its own (zzConformanceProbe_C5_auto_trig, a Probe Event with no steps) so the
#              Trigger line of an HTTP or feed execute is measured; the script reads the bare
#              name event_data (the documented form) and a control execute that passes
#              event_data must show it, or the run ends on a WARNING; an object changed after
#              Indigo last saved the database is not run (the check read the saved copy);
#              capture/automation_probes.py and capture/indidb.py run only when their sha256
#              is the one this file was built with; the hand-built schedule must not be due
#              within a day; tidy also removes the plugin's trigger, and make_safe() disables
#              what must not stay enabled when the tidy has to wait.
#              1.2 (Conformance 0.2.0): the capture tools folder and the Python that runs them
#              are given by the plugin (configure()), not fixed; with no folder set the run
#              says what it needs and runs nothing. A lock plugin's log line has its words
#              masked in the results, as in a recording.
# Author:      CliveS & Claude Opus 5.5
# Date:        08-10-2026 23:35 BST; 09-10-2026 00:05 BST review fixes; 20-11-2026 15:10 GMT 1.2;
#              20-11-2026 16:40 GMT lock plugins' lines masked in the results;
#              20-11-2026 17:10 GMT with Record off the unsaved-change check and the
#              restart record read the plugin's journal and say what they could not see;
#              20-11-2026 18:30 GMT comments and the hand-built group's wording no longer
#              point at README sections
# Version:     1.2

import ast
import datetime
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import time
import traceback

try:
    import indigo
except ImportError:      # the tests load this module with a stand-in for indigo
    indigo = None

import locations as loc
import recorder_core as rc

# ============================================================
# Constants
# ============================================================

PREFIX        = "zzConformanceProbe"
C5            = f"{PREFIX}_C5"
GROUP_NAME    = f"{C5}_group"
STEALTH_NAME  = f"{C5}_stealth"
HAND_SCHEDULE = f"{C5}_schedule"
AUTO_PREFIX   = f"{C5}_auto"            # everything the plugin makes and removes itself
AUTO_FOLDER   = AUTO_PREFIX             # in schedules and in triggers
AUTO_SCHEDULE = f"{AUTO_PREFIX}_sched"
AUTO_TRIGGER  = f"{AUTO_PREFIX}_trig"
PROBE_EVENT   = "probeEvent"            # Events.xml; Conformance never fires it itself
SCRIPT_MARK   = f"{PREFIX} C5 event_data "
# The probe group's script step. It logs the marker, the type of event_data and its contents.
# The documented form is the bare name ("the variable name will be event_data", official
# scripting docs), which they never call a global, so the script reads it that way and turns
# its absence into None: a local or a builtin is found as well as a global. repr() of an
# indigo.Dict is only "<indigo.Dict object at 0x...>" (measured with Run Probes, its
# p_dict_list.empty_repr), so the contents go through to_dict() (measured to return a dict);
# anything else (None, a plain dict) is shown as it is.
SCRIPT_TEXT   = ('try: e = event_data\n'
                 'except NameError: e = None\n'
                 'indigo.server.log("zzConformanceProbe C5 event_data " + type(e).__name__ + " " + '
                 'repr(e.to_dict() if hasattr(e, "to_dict") else e))')
NAMES         = {"group": GROUP_NAME, "stealth": STEALTH_NAME, "hand_schedule": HAND_SCHEDULE,
                 "schedule": AUTO_SCHEDULE, "auto_trigger": AUTO_TRIGGER}
KIND_OF       = {"group": "actionGroups", "stealth": "triggers", "hand_schedule": "schedules",
                 "schedule": "schedules", "auto_trigger": "triggers"}
OPTIONAL      = ("hand_schedule",)
# What must never be left enabled, as (kind, name): the stealth trigger runs at the next
# server start; the hand-built schedule would run at its time. make_safe() disables them.
SAFE_OFF      = (("triggers", STEALTH_NAME), ("schedules", HAND_SCHEDULE))
OWN           = (("triggers", AUTO_TRIGGER), ("schedules", AUTO_SCHEDULE))
# A log watcher may excuse the refusals the HTTP and feed probes provoke when this line
# (source Conformance) is in the log just before them - keep the wording exactly.
CAPTURE_CAUSE = "automation probes: sending the HTTP and feed probes"
RESTART_CAUSE = "automation probes: plugin.restart of Conformance itself now"
# The hand-built schedule is enabled for a moment over HTTP and the feeds; its time must not
# fall inside the next day (HAND_BUILT asks for a date next year).
SCHEDULE_LEAD = 24 * 3600

# .indiDb codes (data/schema/indidb-2025.2.json; automations.py)
CLASS_SCRIPT_STEP   = 101
CLASS_GROUP_STEP    = 100
CLASS_STARTUP       = 509
CLASS_SCHEDULE      = 100

# Set by the plugin after each reload (configure()): the capture tools folder, the two files
# of it this module runs, and the Python to run the capture script with. "" and None when no
# folder is set or no interpreter was found; then nothing runs and the run says why.
PYTHON          = None
REPO_DIR        = ""
CAPTURE         = ""
INDIDB_PY       = ""
CAPTURE_HELP    = ("set Capture tools folder in Plugins > Conformance > Configure to a folder "
                   "holding capture/automation_probes.py and capture/indidb.py")
# The two capture-tool files the plugin runs (the capture as a process, indidb.py in this
# process), as they were when this file was built and reviewed. They are read from the capture
# tools folder, not the bundle: a later edit there must not reach a live server under a bundle
# that was never reviewed with it. The capture tools' own tests fail until these match their
# files, so a change to either moves the pin in the same commit.
CAPTURE_SHA256  = "a86ffd4f52000a387abf7c1f9778dd02e85aaf5265ab406f709b5f186c1a83e6"
INDIDB_SHA256   = "dd6c05e430ae3bd832dce16215334d2dc04cb1b423afaebd6bf66c95c559de81"
PENDING_NAME    = "automation-probes-pending.json"
SCRIPT_WAIT     = 5.0      # after an IOM execute: the longest wait for the script step's line
SETTLE          = 1.2      # ...and then for whatever follows it
OWN_CHANGE_SLACK = 3.0     # an update the run made reaches the journal this long after it
CAPTURE_TIMEOUT = 280      # the excuse window of CAPTURE_CAUSE is 300 s
RESTART_MAX     = 60       # the capture script waits this long for the Started line
ORPHAN_WAIT     = RESTART_MAX + 40   # old process: how long to wait for the restart's result
ORPHAN_GRACE    = 20       # ...and then for the restart to kill it, before finishing itself
RESUME_WAIT     = 30       # new process: how long to wait for runConcurrentThread to start
RESUME_SETTLE   = 4
PART_WAIT       = RESTART_MAX + 40   # new process: how long to wait for the restart's result
PENDING_MAX_AGE = 900
# Said when Record is off and the day files hold nothing to read.
RECORD_OFF_JOURNAL = "Record is off, so nothing is in the day files"
RECORD_OFF_RESTART = ("Record is off: the old process's callbacks across the restart were not "
                      "kept, so plugin_journal holds only the new process's own")
ENV             = {"HOME": os.path.expanduser("~"), "PATH": "/usr/bin:/bin"}

# What each hand-built object must hold, as told to the person.
HAND_BUILT = {
    "group": (f"an action group {GROUP_NAME} with one action: Type Server Actions > Script and "
              f"File Actions > Execute Script, Embedded Python, holding exactly this three-line "
              f"script, one line between each slash: "
              f"{' / '.join(SCRIPT_TEXT.splitlines())}"),
    "stealth": (f"a trigger {STEALTH_NAME}: Type Indigo Server Startup, no condition, one action "
                f"Server Actions > Execute Action Group: {GROUP_NAME}, 'Hide executions in Event "
                "Log' ticked, and disabled"),
    "hand_schedule": (f"(optional) a schedule {HAND_SCHEDULE} with a time on a date next year, "
                      f"one action Server Actions > Execute Action Group: {GROUP_NAME}, no "
                      "condition, disabled"),
}

# Plugin callbacks that belong to the plugin's own lifecycle: kept across the restart.
LIFECYCLE = frozenset((
    "__init__", "startup", "snapshot_done", "shutdown", "stopConcurrentThread",
    "runConcurrentThread_start", "runConcurrentThread_StopThread", "deviceStartComm",
    "deviceStopComm", "triggerStartProcessing", "triggerStopProcessing", "prepareToSleep",
    "wakeUp", "subscribe_failed", "automation_resume", "automationEchoAction"))
# Callbacks about a probe object that are worth keeping beside a probe.
OBJECT_CBS = frozenset((
    "triggerUpdated", "triggerUpdated_return", "scheduleUpdated", "scheduleCreated",
    "scheduleDeleted", "actionGroupUpdated", "triggerStartProcessing", "triggerStopProcessing"))


def _sleep(secs):
    """Every wait goes through here, so the tests can run without waiting."""
    if secs > 0:
        time.sleep(secs)


# ============================================================
# Pure helpers (no Indigo needed)
# ============================================================

def normalise_script(text):
    """The script with all whitespace removed and single quotes made double, so a person's
    spacing or quote style does not matter but any other difference does."""
    return "".join(str(text or "").split()).replace("'", '"')


def group_problem(stored):
    """None when the stored action group holds exactly the probe script step, else why not."""
    if "unreadable" in stored:
        return f"the saved database could not be read ({stored['unreadable']})"
    if not stored.get("found"):
        return ("not in the saved database yet (a save in the client reaches the file within about "
                "a minute): run again shortly")
    steps = stored.get("steps") or []
    if len(steps) != 1:
        return f"holds {len(steps)} actions, not one"
    step = steps[0]
    if step.get("Class") != CLASS_SCRIPT_STEP:
        return f"its action is not Execute Script (Class {step.get('Class')})"
    if step.get("ScriptUseLink") or step.get("ScriptLink2"):
        return "its script is a linked file, not Embedded Python (a linked script gets no event_data)"
    if normalise_script(step.get("ScriptSource")) != normalise_script(SCRIPT_TEXT):
        return f"its script is not exactly: {SCRIPT_TEXT}"
    return None


def _one_group_step(stored, group_id, what):
    if "unreadable" in stored:
        return f"the saved database could not be read ({stored['unreadable']})"
    if not stored.get("found"):
        return ("not in the saved database yet (a save in the client reaches the file within about "
                "a minute): run again shortly")
    steps = stored.get("steps") or []
    if len(steps) != 1:
        return f"holds {len(steps)} actions, not one"
    step = steps[0]
    if step.get("Class") != CLASS_GROUP_STEP or step.get("ActionGroupID") != group_id:
        return (f"its action is not Execute Action Group {GROUP_NAME} (Class {step.get('Class')}, "
                f"ActionGroupID {step.get('ActionGroupID')})")
    if stored.get("conditions"):
        return f"it has {len(stored['conditions'])} condition rules; {what} must have none"
    return None


def stealth_problem(stored, live, group_id):
    """None when the stored and live trigger is the disabled Stealth Server Startup trigger
    holding one Execute Action Group step on the probe group, else why not."""
    problem = _one_group_step(stored, group_id, "the trigger")
    if problem:
        return problem
    fields = stored.get("fields") or {}
    if fields.get("Class") != CLASS_STARTUP:
        return f"its Type is not Indigo Server Startup (Class {fields.get('Class')})"
    if live.get("enabled") is not False:
        return "it is enabled: untick Enabled (it must be disabled)"
    if fields.get("Stealth") is not True or live.get("suppressLogging") is not True:
        return "'Hide executions in Event Log' is not on"
    return None


def due_soon(next_execution, now=None, lead=None):
    """The time a schedule is next due, when Indigo reports one inside `lead` seconds from
    now; else None. next_execution is what live_view holds (an ISO string, or None); a year-1
    value is Indigo's "no time set" (measured)."""
    try:
        when = datetime.datetime.fromisoformat(str(next_execution))
    except (TypeError, ValueError):
        return None
    if when.year <= 1:
        return None
    now = time.time() if now is None else now
    lead = SCHEDULE_LEAD if lead is None else lead
    try:
        ahead = when.timestamp() - now
    except (OverflowError, OSError, ValueError):
        return None
    return when.isoformat(sep=" ", timespec="minutes") if ahead < lead else None


def hand_schedule_problem(stored, live, group_id, now=None):
    """None when the schedule holds one Execute Action Group step on the probe group, is
    disabled, and is not due within a day: the probes enable it for a moment."""
    problem = _one_group_step(stored, group_id, "the schedule")
    if problem:
        return problem
    fields = stored.get("fields") or {}
    if fields.get("Class") != CLASS_SCHEDULE:
        return f"it is not a schedule (Class {fields.get('Class')})"
    if live.get("enabled") is not False:
        return "it is enabled: untick Enabled (it must be disabled)"
    soon = due_soon(live.get("nextExecution"), now)
    if soon:
        return (f"it is due at {soon}, within a day, and the probes enable it for a moment: "
                "set its date to next year")
    return None


def log_line(rec):
    """An eventLogLineReceived journal record as {t, typeStr, typeVal, message}. A lock
    plugin's line has its words masked (recorder_core.mask_record), as a recording does: the
    results keep every line of the house logged in a probe's window, Record ticked or not."""
    args = rec.get("args") or []
    entry = args[0] if args and isinstance(args[0], dict) else (rec.get("kwargs") or {})
    entry = rc.mask_record(entry)
    return {"t": rec.get("t"), "typeStr": entry.get("TypeStr"), "typeVal": entry.get("TypeVal"),
            "message": entry.get("Message")}


def echo_label(rec):
    """The probe label an automationEcho call was sent with (props["probe"]), or None when
    its props carried none (a probe that sends no props, or props that are not an object)."""
    props = rec.get("props")
    if isinstance(props, dict) and isinstance(props.get("probe"), str):
        return props["probe"]
    return None


def journal_window(records, t_from, t_to, ids, label=None):
    """What the plugin was handed in [t_from, t_to]: the automationEcho calls, the log
    broadcast, and the callbacks about a probe object. With a label, an echo call that names
    another probe is left out, so a late call is never credited to the wrong probe."""
    calls, lines, cbs = [], [], []
    for rec in records:
        t = rec.get("t")
        if not isinstance(t, (int, float)) or not t_from <= t <= t_to:
            continue
        cb = rec.get("cb")
        if cb == "automationEchoAction":
            named = echo_label(rec)
            if label is None or named is None or named == label:
                calls.append(rec)
        elif cb == "eventLogLineReceived":
            lines.append(log_line(rec))
        elif cb in OBJECT_CBS and rec.get("id") in ids:
            cbs.append(rec)
    return {"action_calls": calls, "log_broadcast": lines, "callbacks": cbs}


def script_line_data(message):
    """(type name, contents) from a line the probe script logged, else None. contents is the
    parsed value when its repr is a Python literal, else the raw text."""
    msg = str(message or "")
    if not msg.startswith(SCRIPT_MARK):
        return None
    tname, _sep, body = msg[len(SCRIPT_MARK):].partition(" ")
    try:
        return tname, ast.literal_eval(body)
    except (ValueError, SyntaxError):
        return tname, body


def event_data_control(rec):
    """None when the control execute (iom_ag_execute_event_data: event_data passed from the
    indigo module, documented to arrive) reached the script as a dict carrying zzProbe; else
    what the script showed. A script that cannot see event_data logs None for every origin,
    which would read as a clean run while U6 and U12 recorded nothing."""
    lines = [x for x in ((rec.get("plugin") or {}).get("log_broadcast") or [])
             if script_line_data(x.get("message")) is not None]
    if not lines:
        return "no script line from the control execute: the script step did not run"
    for line in lines:
        _tname, data = script_line_data(line.get("message"))
        if isinstance(data, dict) and data.get("zzProbe") == "iom":
            return None
    return (f"the script did not see the event_data it was passed (it logged: "
            f"{str(lines[0].get('message'))[len(SCRIPT_MARK):][:120]})")


def no_answer(probe):
    """True for a command that was never sent or got no reply. The capture process marks it
    "ran" all the same. An error Indigo sent back is a reply, and often the one looked for."""
    reply = probe.get("reply")
    return bool(probe.get("send_failed") or (isinstance(reply, dict) and reply.get("error")))


def problems(summary):
    """What in a summary deserves a WARNING rather than an INFO line."""
    out = []
    if summary.get("run_failed"):
        out.append(f"the run stopped: {summary['run_failed']}")
    if summary.get("event_data_control"):
        out.append(f"event_data control: {summary['event_data_control']}")
    if summary.get("failed"):
        out.append(f"failed: {', '.join(summary['failed'])}")
    if summary.get("iom_raised"):
        out.append(f"raised an error: {', '.join(summary['iom_raised'])}")
    if summary.get("feeds_down"):
        out.append(f"feeds not connected: {', '.join(summary['feeds_down'])} (no log lines or "
                   "feed messages for the probes that needed them)")
    if summary.get("restart") not in (None, "ran", "skipped", "restarting"):
        out.append(f"restart: {summary['restart']}")
    if summary.get("restart_note"):
        out.append(f"restart: {summary['restart_note']}")
    if summary.get("journal_note"):
        out.append(f"unsaved-change check: {summary['journal_note']}")
    if summary.get("cleanup"):
        out.append(f"cleanup: {'; '.join(summary['cleanup'])}")
    if summary.get("left"):
        out.append(f"left behind: {'; '.join(summary['left'])}")
    return out


CHANGE_CBS = {"actionGroups": ("actionGroupCreated", "actionGroupUpdated"),
              "triggers": ("triggerCreated", "triggerUpdated"),
              "schedules": ("scheduleCreated", "scheduleUpdated")}


def only_enabled(rec):
    """True when a journalled update changed `enabled` and nothing else the plugin saw."""
    diff = rec.get("diff")
    return isinstance(diff, list) and bool(diff) and all(
        isinstance(d, (list, tuple)) and len(d) > 1 and d[1] == "enabled" for d in diff)


def changed_since(records, kind, oid, saved_at, own=()):
    """The time of the newest Created or Updated record for one object after saved_at (the
    saved database's mtime), or None. The check reads the SAVED database and the run then
    executes the LIVE object, so a change Indigo has not saved yet is a step the check never
    saw. own: (t_from, t_to) spans in which this run itself changed `enabled`; a record in one
    that changed only `enabled` is the run's own doing and does not count."""
    newest = None
    for rec in records:
        if rec.get("cb") not in CHANGE_CBS[kind] or rec.get("id") != oid:
            continue
        t = rec.get("t")
        if not isinstance(t, (int, float)) or t <= saved_at:
            continue
        if only_enabled(rec) and any(a <= t <= b for a, b in own):
            continue
        newest = t if newest is None else max(newest, t)
    return newest


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def configure(capture_dir, python):
    """The capture tools folder ("" for none) and the Python to run its script with (None for
    none found), from the plugin."""
    global PYTHON, REPO_DIR, CAPTURE, INDIDB_PY
    REPO_DIR = capture_dir or ""
    CAPTURE = loc.capture_file(REPO_DIR, "automation_probes.py")
    INDIDB_PY = loc.capture_file(REPO_DIR, "indidb.py")
    PYTHON = python or None


def pinned_problem():
    """None when the capture script and indidb.py are byte for byte the files this plugin was
    built with (CAPTURE_SHA256, INDIDB_SHA256), else why not (no capture tools folder set
    among the reasons)."""
    if not CAPTURE or not INDIDB_PY:
        return f"no capture tools folder is set: {CAPTURE_HELP}. Nothing was run"
    for path, want in ((CAPTURE, CAPTURE_SHA256), (INDIDB_PY, INDIDB_SHA256)):
        rel = os.path.relpath(path, REPO_DIR) if path.startswith(REPO_DIR) else path
        try:
            got = sha256_of(path)
        except OSError as exc:
            return f"{rel} cannot be read ({type(exc).__name__}): nothing was run"
        if got != want:
            return (f"{rel} is not the file this plugin was built with (sha256 {got[:12]}, "
                    f"built with {want[:12]}): nothing was run. Install the plugin built from "
                    "the same commit, or check out the commit the plugin was built from")
    return None


def pending_path(rec_dir):
    return os.path.join(rec_dir, PENDING_NAME)


def read_pending(rec_dir):
    path = pending_path(rec_dir)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def wait_for_file(path, seconds, step=0.5):
    """True once path exists (polling every `step`), False after about `seconds`."""
    for _ in range(int(seconds / step) + 1):
        if os.path.exists(path):
            return True
        _sleep(step)
    return os.path.exists(path)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:
        return {"error": f"{path} could not be read: {type(exc).__name__}: {exc}"}


def read_part(path):
    """The capture process's results, with a lock plugin's words and the runs of bytes in a
    Z-Wave line masked, as log_line() masks the same lines when the plugin is handed them: that
    process reads the event log for itself, and keeps every line of the house it sees."""
    return rc.mask_log_lines(read_json(path))


WORKING_FILE = re.compile(r"^automation-probes-[\d_-]+\.(spec|part-run|part-restart)\.json$")


def remove_working_files(rec_dir):
    """Delete the files a run works with and removes at its end, when no run is waiting to be
    finished: a run that died left them. Returns the names."""
    try:
        gone = [name for name in os.listdir(rec_dir) if WORKING_FILE.match(name)]
    except OSError:
        return []
    remove_quietly(*(os.path.join(rec_dir, name) for name in gone))
    return gone


def remove_quietly(*paths):
    for path in paths:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass


# ============================================================
# Indigo access (every call goes through the module-level `indigo`)
# ============================================================

def _coll(kind):
    return getattr(indigo, kind)


def find_by_name(kind, name):
    for obj in _coll(kind):
        if obj.name == name:
            return obj.id
    return None


def live_view(kind, oid):
    """enabled and suppressLogging of a live object (and a schedule's next run), read now."""
    try:
        obj = _coll(kind)[oid]
    except Exception as exc:
        return {"missing": f"{type(exc).__name__}: {exc}"}
    out = {}
    fields = ("enabled", "suppressLogging", "name", "folderId")
    if kind == "schedules":
        fields += ("nextExecution",)
    for field in fields:
        try:
            out[field] = rc.to_plain(getattr(obj, field))
        except Exception:
            continue
    return out


_INDIDB = {}


def load_indidb():
    """capture/indidb.py from the repo, loaded once by path (the bundle does not carry it),
    and only when it is the file this plugin was built with: it runs in this process."""
    if not INDIDB_PY:
        raise RuntimeError(f"no capture tools folder is set: {CAPTURE_HELP}")
    mod = _INDIDB.get(INDIDB_PY)
    if mod is None:
        if sha256_of(INDIDB_PY) != INDIDB_SHA256:
            raise RuntimeError("capture/indidb.py is not the file this plugin was built with")
        spec = importlib.util.spec_from_file_location("conformance_indidb_c5", INDIDB_PY)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _INDIDB[INDIDB_PY] = mod
    return mod


def read_saved_db():
    """(indidb module, db, info) from the database file Indigo last saved, read only."""
    indidb = load_indidb()
    path = str(indigo.server.getDbFilePath())
    t0 = time.time()
    _tag, db = indidb.load(path)
    return indidb, db, {"path": path, "mtime": os.path.getmtime(path),
                        "read_s": round(time.time() - t0, 3)}


def stored_view(indidb, db, kind, oid):
    """What the saved database holds for one object: its class, Stealth and Enabled flags,
    action steps and condition rules."""
    obj = indidb.objects(db, kind).get(oid)
    if obj is None:
        return {"found": False}
    return {"found": True,
            "fields": {k: obj.get(k) for k in ("Class", "Stealth", "Enabled", "Name")},
            "steps": indidb.action_steps(obj), "conditions": indidb.condition_rules(obj)}


LABEL = {"schedules": "schedule", "triggers": "trigger"}


def _delete(kind, oid):
    if kind == "schedules":
        indigo.schedule.delete(oid)
    else:
        indigo.trigger.delete(oid)


def _disable(kind, oid):
    if kind == "schedules":
        indigo.schedule.enable(oid, value=False)
    else:
        indigo.trigger.enable(oid, value=False)


def make_safe(dry_run=False, also_own=False):
    """Disable what must never be left enabled: the stealth trigger (it would run at the next
    server start) and the hand-built schedule; with also_own, the plugin's own trigger and
    schedule as well (tidy deletes those; this is for when the tidy has to wait). Touches
    nothing else. Returns what it did (dry_run: what it would do)."""
    done = []
    for kind, name in SAFE_OFF + (OWN if also_own else ()):
        oid = find_by_name(kind, name)
        if oid is None or live_view(kind, oid).get("enabled") is not True:
            continue
        if dry_run:
            done.append(f"{LABEL[kind]} {name} is enabled")
            continue
        try:
            _disable(kind, oid)
            done.append(f"disabled {LABEL[kind]} {name}")
        except Exception as exc:
            done.append(f"{LABEL[kind]} {name}: {type(exc).__name__}: {exc}")
    return done


def tidy(dry_run=False):
    """What a run that died can leave: the plugin's own zz schedule and trigger and their
    folders, and a hand-built trigger or schedule left enabled. Deletes the first (by their
    exact prefix, a folder only when empty), disables the second, touches nothing else.
    Returns what it did (dry_run: what it would do)."""
    done = []
    for kind, label in LABEL.items():
        for obj in list(_coll(kind)):
            if not obj.name.startswith(AUTO_PREFIX):
                continue
            if dry_run:
                done.append(f"{label} {obj.name}")
                continue
            try:
                _delete(kind, obj.id)
                done.append(f"deleted {label} {obj.name}")
            except Exception as exc:
                done.append(f"{label} {obj.name}: {type(exc).__name__}: {exc}")
        for folder in list(_coll(kind).folders):
            if folder.name != AUTO_FOLDER:
                continue
            members = [o.name for o in list(_coll(kind)) if o.folderId == folder.id]
            if dry_run:
                if not members or all(n.startswith(AUTO_PREFIX) for n in members):
                    done.append(f"{label} folder {folder.name}")
                continue
            if members:
                done.append(f"{label} folder {folder.name} still holds {len(members)}: left alone")
                continue
            try:
                _coll(kind).folder.delete(folder.id)
                done.append(f"deleted {label} folder {folder.name}")
            except Exception as exc:
                done.append(f"{label} folder {folder.name}: {type(exc).__name__}: {exc}")
    done.extend(make_safe(dry_run))
    return done


# ============================================================
# The two processes the capture script runs as
# ============================================================

def default_run_capture(spec_path, part_path):
    """The HTTP and feed probes, as an ordinary process (a request made from inside a web
    dispatch would queue behind it). The host's environment is nearly empty and decodes as
    ASCII, so both are passed."""
    if not PYTHON:
        raise RuntimeError("no Python interpreter was found beside the one this plugin runs on, "
                           "to run the capture tools with")
    res = subprocess.run([PYTHON, CAPTURE, "run", spec_path, part_path], capture_output=True,
                         encoding="utf-8", errors="replace", timeout=CAPTURE_TIMEOUT, env=ENV)
    return {"rc": res.returncode, "stdout": res.stdout.strip()[-300:],
            "stderr": res.stderr.strip()[-600:]}


def default_spawn_restart(spec_path, part_path):
    """plugin.restart of this plugin, sent by a process in its own session: it must outlive
    the plugin process that starts it, which the restart stops."""
    if not PYTHON:
        raise RuntimeError("no Python interpreter was found beside the one this plugin runs on, "
                           "to run the capture tools with")
    proc = subprocess.Popen([PYTHON, CAPTURE, "restart", spec_path, part_path],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
                            env=ENV)
    return {"pid": proc.pid}


# ============================================================
# The run
# ============================================================

class AutomationRun:
    """One run: the objects it checked or made, its paths, and its results."""

    def __init__(self, plugin, rec_dir, run_capture=None, spawn_restart=None, stamp=None):
        self.plugin        = plugin
        self.rec_dir       = rec_dir
        self.run_capture   = run_capture or default_run_capture
        self.spawn_restart = spawn_restart or default_spawn_restart
        stamp = stamp or datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        base = os.path.join(rec_dir, f"automation-probes-{stamp}")
        self.results_path  = f"{base}.json"
        self.spec_path     = f"{base}.spec.json"
        self.part_path     = f"{base}.part-run.json"
        self.restart_part  = f"{base}.part-restart.json"
        self.usable        = {}       # object key -> id, for the objects that passed their check
        self.made          = {"schedules": [], "triggers": [], "folders": []}
        self.own_changes   = []       # (t_from, t_to): when this run itself changed `enabled`
        self.results       = {
            "indigo_version": str(indigo.server.version),
            "api_version":    str(indigo.server.apiVersion),
            "plugin_version": str(getattr(plugin, "pluginVersion", "")),
            "run_at":         datetime.datetime.now().isoformat(timespec="seconds"),
            "t_start":        time.time(),
            "objects":        {},
            "needs_client":   {},
            "iom":            {},
            "probes":         {},
            "probe_order":    [],
            "cleanup":        [],
        }

    # -- state carried across the restart ---------------------------------------------------

    def state(self):
        return {"results_path": self.results_path, "spec_path": self.spec_path,
                "part_path": self.part_path, "restart_part": self.restart_part,
                "usable": self.usable, "made": self.made}

    @classmethod
    def restore(cls, plugin, rec_dir, state, results):
        r = cls(plugin, rec_dir)
        r.results_path = state.get("results_path") or r.results_path
        r.spec_path    = state.get("spec_path") or r.spec_path
        r.part_path    = state.get("part_path") or r.part_path
        r.restart_part = state.get("restart_part") or r.restart_part
        r.usable       = dict(state.get("usable") or {})
        made           = state.get("made") or {}
        r.made         = {kind: list(made.get(kind, [])) for kind in ("schedules", "triggers", "folders")}
        if results is not None:
            r.results = results
        return r

    def ids(self):
        return {oid for oid in self.usable.values() if isinstance(oid, int)} | \
               set(self.made["schedules"]) | set(self.made["triggers"]) | set(self.made["folders"])

    def pre_tidy(self):
        """tidy() before anything else, remembering when: a stealth trigger it disables is
        this run's own change, not one Indigo has yet to save."""
        t0 = time.time()
        self.results["pre_tidy"] = tidy()
        self.own_changes.append((t0, time.time() + OWN_CHANGE_SLACK))

    def write_results(self):
        rc.write_private_json(self.results_path, self.results)

    # -- 1. the hand-built objects ------------------------------------------------------------

    def check_objects(self):
        found = {key: find_by_name(KIND_OF[key], NAMES[key]) for key in HAND_BUILT}
        objects = self.results["objects"]
        for key, oid in found.items():
            objects[key] = {"name": NAMES[key], "id": oid}
        if any(oid is not None for oid in found.values()):
            try:
                indidb, db, info = read_saved_db()
                self.results["saved_db"] = info
                stored = {k: stored_view(indidb, db, KIND_OF[k], oid)
                          for k, oid in found.items() if oid is not None}
            except Exception as exc:
                reason = f"{type(exc).__name__}: {exc}"
                self.results["saved_db"] = {"error": reason}
                stored = {k: {"unreadable": reason} for k, oid in found.items() if oid is not None}
        else:
            stored = {}
        group_id = found["group"]
        verdicts = {}
        for key in HAND_BUILT:
            oid = found[key]
            if oid is None:
                verdicts[key] = None if key in OPTIONAL else "missing"
                continue
            live = live_view(KIND_OF[key], oid)
            objects[key]["live"] = live
            objects[key]["stored"] = stored.get(key)
            if key == "group":
                problem = group_problem(stored[key])
            elif verdicts.get("group") is not True:
                problem = f"it runs {GROUP_NAME}, which is not ready"
            elif key == "stealth":
                problem = stealth_problem(stored[key], live, group_id)
            else:
                problem = hand_schedule_problem(stored[key], live, group_id)
            verdicts[key] = True if problem is None else problem
        self.refuse_unsaved_changes(found, verdicts)
        for key, verdict in verdicts.items():
            if verdict is True:
                self.usable[key] = found[key]
                objects[key]["check"] = "ready"
            elif verdict == "missing":
                self.results["needs_client"][key] = f"{NAMES[key]} does not exist: make {HAND_BUILT[key]}"
            elif verdict is None:
                objects[key]["check"] = "not built (optional)"
            else:
                objects[key]["check"] = verdict
                self.results["needs_client"][key] = (f"{NAMES[key]}: {verdict}. It must be "
                                                     f"{HAND_BUILT[key]}")

    def journal_since(self, t_from):
        """Every record from t_from on: the day files (the in-memory journal is bounded and
        device updates fill it), or the journal when they cannot be read or Record is off
        (an empty day file is then no evidence that nothing happened). When the journal
        starts after t_from, results["journal_note"] says the check could not look back."""
        why = RECORD_OFF_JOURNAL
        if rc.writes_to_disk(self.plugin.writer):
            try:
                self.plugin.writer.flush()
                return rc.read_day_records(self.rec_dir, t_from, time.time() + 1)
            except Exception as exc:
                why = f"the day files could not be read ({type(exc).__name__})"
        journal = list(self.plugin.journal)
        first = journal[0].get("t") if journal and isinstance(journal[0], dict) else None
        if not isinstance(first, (int, float)) or first > t_from:
            starts = (f"starts {round(first - t_from)} s after Indigo last saved the database"
                      if isinstance(first, (int, float)) else "is empty")
            self.results["journal_note"] = (
                f"{why}, and this plugin's journal {starts}, so a change made since that save "
                "and before the journal's first record was not looked for")
        return rc.records_since(journal, t_from)

    def refuse_unsaved_changes(self, found, verdicts):
        """An object that passed its check but changed after Indigo last saved the database
        is not run: the check read the saved copy, and the run executes the live object, so
        a step added in the last minute would run unchecked."""
        saved_at = (self.results.get("saved_db") or {}).get("mtime")
        ready = [k for k, v in verdicts.items() if v is True]
        if not ready or not isinstance(saved_at, (int, float)):
            return
        records = self.journal_since(saved_at)
        for key in ready:
            t = changed_since(records, KIND_OF[key], found[key], saved_at, self.own_changes)
            if t is not None:
                verdicts[key] = (f"it changed {round(time.time() - t)} s ago, after Indigo last saved "
                                 "the database the check reads (Indigo saves within about a "
                                 "minute): run again in a minute")
        if verdicts.get("group") is not True:
            for key in ready:
                if key != "group" and verdicts.get(key) is True:
                    verdicts[key] = f"it runs {GROUP_NAME}, which is not ready"

    # -- 2. the plugin's own schedule and trigger ---------------------------------------------

    def own_folder(self, kind):
        for folder in list(_coll(kind).folders):
            if folder.name == AUTO_FOLDER:
                return folder.id
        fid = _coll(kind).folder.create(AUTO_FOLDER).id
        self.made["folders"].append(fid)
        return fid

    def make_schedule(self):
        fid = self.own_folder("schedules")
        sched = indigo.schedule.create(name=AUTO_SCHEDULE, folder=fid)
        self.made["schedules"].append(sched.id)
        indigo.schedule.enable(sched.id, value=False)
        self.usable["schedule"] = sched.id
        self.results["objects"]["schedule"] = {"name": AUTO_SCHEDULE, "id": sched.id,
                                               "folder": fid, "check": "made by the plugin"}

    def make_trigger(self):
        """A plugin-event trigger of this plugin's own (Probe Event, which Conformance never
        fires), not stealth and with no steps: the one trigger whose Trigger line an HTTP or
        feed execute can show. Made, then disabled, like the schedule."""
        fid = self.own_folder("triggers")
        trig = indigo.pluginEvent.create(name=AUTO_TRIGGER, description="", folder=fid,
                                         pluginId=self.plugin.pluginId, pluginTypeId=PROBE_EVENT,
                                         props={"note": "C5"})
        self.made["triggers"].append(trig.id)
        indigo.trigger.enable(trig.id, value=False)
        self.usable["auto_trigger"] = trig.id
        self.results["objects"]["auto_trigger"] = {"name": AUTO_TRIGGER, "id": trig.id,
                                                   "folder": fid, "check": "made by the plugin"}

    def make_own_objects(self):
        self.make_schedule()
        self.make_trigger()

    # -- 3. the same objects run from the indigo module ---------------------------------------

    def wait_for_script(self, t_from):
        """Seconds from t_from to the first script-step line the log broadcast brought, or
        None after SCRIPT_WAIT: the next step runs the same group, so it waits for this one's
        line rather than for a fixed time."""
        step = 0.1
        for _ in range(int(SCRIPT_WAIT / step) + 1):
            for rec in reversed(list(self.plugin.journal)):
                t = rec.get("t")
                if not isinstance(t, (int, float)) or t < t_from:
                    break
                if rec.get("cb") == "eventLogLineReceived" and \
                        script_line_data(log_line(rec)["message"]) is not None:
                    return round(t - t_from, 3)
            _sleep(step)
        return None

    def iom_step(self, label, fn, script=True):
        out = {"label": label, "t_sent": time.time(), "runs_script": script}
        try:
            out["returned"] = rc.to_plain(fn())
        except Exception as exc:
            out["raised"] = type(exc).__name__
            out["msg"] = str(exc)[:300]
        out["t_returned"] = time.time()
        if script:
            out["script_after_s"] = self.wait_for_script(out["t_sent"])
        _sleep(SETTLE)
        out["t_end"] = time.time()
        out["plugin"] = journal_window(list(self.plugin.journal), out["t_sent"], out["t_end"],
                                       self.ids())
        self.results["iom"][label] = out

    def run_iom(self):
        gid, sid, hid, aid = (self.usable.get(k) for k in ("group", "stealth", "hand_schedule",
                                                            "auto_trigger"))
        if gid is not None:
            self.iom_step("iom_ag_execute", lambda: indigo.actionGroup.execute(gid))
            # The control: event_data is documented to reach the script from here. If the
            # script shows none, it cannot see event_data at all (see event_data_control).
            self.iom_step("iom_ag_execute_event_data", lambda: indigo.actionGroup.execute(
                gid, event_data=indigo.Dict({"zzProbe": "iom", "source": f"{PREFIX}-iom"})))
        if sid is not None:
            self.iom_step("iom_trigger_execute", lambda: indigo.trigger.execute(
                sid, trigger_data=indigo.Dict({"zzProbe": "iom"})))
        if aid is not None:
            self.iom_step("iom_auto_trigger_execute", lambda: indigo.trigger.execute(
                aid, trigger_data=indigo.Dict({"zzProbe": "iom"})), script=False)
        if hid is not None:
            self.iom_step("iom_schedule_execute_hand", lambda: indigo.schedule.execute(
                hid, schedule_data=indigo.Dict({"zzProbe": "iom"})))

    # -- 4. the HTTP and feed probes -------------------------------------------------------------

    def spec(self):
        return {"plugin_id": self.plugin.pluginId,
                "plugin_name": getattr(self.plugin, "pluginDisplayName", "Conformance"),
                "objects": {k: self.usable.get(k) for k in NAMES},
                "names": dict(NAMES),
                "skip": {k: v for k, v in self.results["needs_client"].items()}}

    def run_probes(self):
        rc.write_private_json(self.spec_path, self.spec())
        # Both lines can start an excuse window in a log watcher: "probes started" for what
        # every probe run provokes, CAPTURE_CAUSE for the refusals only these probes provoke.
        self.plugin.logger.info("probes started")
        self.plugin.logger.info(CAPTURE_CAUSE)
        try:
            self.results["capture_process"] = self.run_capture(self.spec_path, self.part_path)
        except Exception as exc:
            self.results["capture_process"] = {"failed": f"{type(exc).__name__}: {exc}"}
        part = read_part(self.part_path) if os.path.exists(self.part_path) else \
            {"error": "the capture process wrote no results"}
        if part.get("error"):
            self.results["run_failed"] = f"capture: {part['error']}"
        records = list(self.plugin.journal)
        ids = self.ids()
        for label in part.get("probe_order") or []:
            rec = (part.get("probes") or {}).get(label) or {}
            t0, t1 = rec.get("t_sent"), rec.get("t_end")
            if isinstance(t0, (int, float)) and isinstance(t1, (int, float)):
                rec["plugin"] = journal_window(records, t0, t1, ids, label=label)
            self.results["probes"][label] = rec
            self.results["probe_order"].append(label)
        self.results["capture"] = {k: part.get(k) for k in
                                   ("version", "run_at", "base", "t_start", "t_end", "feeds",
                                    "safety", "skipped", "replays_dropped", "reconnects",
                                    "closed_feeds", "error")}
        self.results["log_all"] = part.get("log_all") or []

    # -- 5. the restart -------------------------------------------------------------------------

    def start_restart(self):
        """Write everything, hand the run to the next process, ask for the restart. Returns
        True when the restart was asked for."""
        t_restart = time.time()
        self.results["restart"] = {"status": "restarting", "t_restart": t_restart}
        self.write_results()
        rc.write_private_json(pending_path(self.rec_dir), {
            "version": 1, "kind": "automation", "t_restart": t_restart, "state": self.state()})
        self.plugin.logger.info(f"{RESTART_CAUSE}; the run finishes in the new process")
        try:
            self.results["restart"]["process"] = self.spawn_restart(self.spec_path, self.restart_part)
        except Exception as exc:
            self.results["restart"]["status"] = f"not sent: {type(exc).__name__}: {exc}"
            remove_quietly(pending_path(self.rec_dir))
            return False
        return True

    def restart_not_seen(self):
        """Still running after the restart's result arrived (or never did): the plugin was not
        restarted, so this process takes the run back and finishes it."""
        arrived = wait_for_file(self.restart_part, ORPHAN_WAIT)
        if arrived:
            _sleep(ORPHAN_GRACE)
        remove_quietly(pending_path(self.rec_dir))
        rec = self.results["restart"]
        rec["capture"] = read_part(self.restart_part) if arrived else {"error": "no result from the restart process"}
        rec["status"] = ("the plugin was not restarted: this process was still running "
                         f"{ORPHAN_GRACE} s after the restart process finished" if arrived else
                         "no result from the restart process, and the plugin was not restarted")
        rec["t_end"] = time.time()

    def take_restart_record(self, pending):
        """In the new process: what both processes journalled across the restart, and the
        capture script's view (reply, timing, log lines). With Record off the day file holds
        nothing: the new process's own records come from its journal, and rec["note"] says
        the old process's are missing."""
        rec = self.results.setdefault("restart", {})
        t_restart = float(pending.get("t_restart") or time.time())
        if time.time() - t_restart > PENDING_MAX_AGE:
            rec["status"] = (f"resumed {round(time.time() - t_restart)} s after the restart: too late "
                             "to say anything about its timing")
            return
        for _ in range(RESUME_WAIT * 2):
            if any(x.get("cb") == "runConcurrentThread_start" for x in list(self.plugin.journal)):
                break
            _sleep(0.5)
        _sleep(RESUME_SETTLE)
        arrived = wait_for_file(self.restart_part, PART_WAIT)
        rec["capture"] = read_part(self.restart_part) if arrived else {"error": "no result from the restart process"}
        self.plugin.writer.flush()
        if rc.writes_to_disk(self.plugin.writer):
            records = rc.read_day_records(self.rec_dir, t_restart - 1, time.time() + 1)
        else:
            records = rc.records_since(self.plugin.journal, t_restart - 1)
            rec["note"] = RECORD_OFF_RESTART
        journal, lines = [], []
        for x in records:
            cb = x.get("cb")
            if cb == "eventLogLineReceived":
                lines.append(log_line(x))
            elif cb in LIFECYCLE:
                journal.append(x)
        rec["plugin_journal"] = journal
        rec["log_broadcast"] = lines
        rec["status"] = "ran" if arrived and not rec["capture"].get("error") else \
            f"no usable result: {rec['capture'].get('error')}"
        rec["t_end"] = time.time()

    # -- the end ----------------------------------------------------------------------------------

    def cleanup(self):
        """Delete the plugin's own schedule, trigger and folders; leave the hand-built trigger
        and schedule disabled. Returns every entry; those starting "deleted" or "disabled"
        are routine."""
        notes = []
        for kind in LABEL:
            for oid in self.made[kind]:
                try:
                    obj = _coll(kind)[oid]
                except Exception:
                    continue
                if not obj.name.startswith(AUTO_PREFIX):
                    notes.append(f"{LABEL[kind]} {oid} is not the probe's own: left alone")
                    continue
                try:
                    _delete(kind, oid)
                except Exception as exc:
                    notes.append(f"{LABEL[kind]} {obj.name}: {type(exc).__name__}: {exc}")
        notes.extend(tidy())
        return notes

    def finish(self):
        self.results["t_finish"] = time.time()
        try:
            self.results["cleanup"] = self.cleanup()
            self.results["left_after_cleanup"] = tidy(dry_run=True)
        except Exception as exc:
            self.results["cleanup"].append(f"cleanup failed: {type(exc).__name__}: {exc}")
        self.write_results()
        remove_quietly(self.spec_path, self.part_path, self.restart_part)

    def summary(self):
        probes = self.results.get("probes") or {}
        unanswered = {k for k, p in probes.items() if no_answer(p)}
        out = {"results": self.results_path,
               "ran": len([k for k, p in probes.items()
                           if p.get("status") == "ran" and k not in unanswered]),
               "failed": sorted(k for k, p in probes.items()
                                if p.get("status") not in ("ran", None) or k in unanswered),
               "needs_client": sorted(self.results.get("needs_client") or {}),
               "skipped": len((self.results.get("capture") or {}).get("skipped") or {}),
               "iom": sorted(self.results.get("iom") or {}),
               "cleanup": [n for n in self.results.get("cleanup", [])
                           if not n.startswith(("deleted", "disabled"))],
               "left": self.results.get("left_after_cleanup", [])}
        raised = sorted(k for k, x in (self.results.get("iom") or {}).items()
                        if isinstance(x, dict) and x.get("raised"))
        if raised:
            out["iom_raised"] = raised
        feeds = (self.results.get("capture") or {}).get("feeds") or {}
        down = sorted(name for name, st in feeds.items()
                      if isinstance(st, dict) and not st.get("connected"))
        if down:
            out["feeds_down"] = down
        reconnects = (self.results.get("capture") or {}).get("reconnects") or {}
        if reconnects:      # the server closed a feed after a probe: a finding, not a fault
            out["feeds_reopened"] = reconnects
        restart = self.results.get("restart")
        out["restart"] = restart.get("status") if isinstance(restart, dict) else "skipped"
        if isinstance(restart, dict) and restart.get("note"):
            out["restart_note"] = restart["note"]
        if self.results.get("journal_note"):
            out["journal_note"] = self.results["journal_note"]
        if self.results.get("run_failed"):
            out["run_failed"] = self.results["run_failed"]
        control = (self.results.get("iom") or {}).get("iom_ag_execute_event_data")
        if isinstance(control, dict):
            verdict = event_data_control(control)
            if verdict:
                out["event_data_control"] = verdict
        return out


# ============================================================
# Entry points (called from plugin.py on a worker thread, after "probes started")
# ============================================================

def run(plugin, rec_dir, restart=True, run_capture=None, spawn_restart=None):
    """The whole run. Returns its summary, or - when the restart was asked for and this
    process was stopped by it - never returns (the new process finishes the run)."""
    r = AutomationRun(plugin, rec_dir, run_capture, spawn_restart)
    refused = pinned_problem()
    if refused:
        r.results["run_failed"] = refused
        r.results["restart"] = {"status": "skipped", "reason": "nothing was run"}
        r.finish()
        return r.summary()
    try:
        r.pre_tidy()
        r.check_objects()
        r.make_own_objects()
        r.run_iom()
        r.run_probes()
        if restart and not r.results.get("run_failed"):
            if r.start_restart():
                r.restart_not_seen()
        else:
            r.results["restart"] = {"status": "skipped", "reason": "run with restart=false" if
                                    not restart else "not asked for: the run failed"}
    except Exception as exc:
        r.results["run_failed"] = f"{type(exc).__name__}: {exc}"
        r.results["trace"] = traceback.format_exc()[-1500:]
    r.finish()
    return r.summary()


def resume_pending(plugin, rec_dir, pending):
    """The second half of the restart probe, in the new process: take the restart's record,
    then clean up and write the results as the old process would have."""
    remove_quietly(pending_path(rec_dir))
    state = pending["state"]
    with open(state["results_path"], encoding="utf-8") as fh:
        results = json.load(fh)
    r = AutomationRun.restore(plugin, rec_dir, state, results)
    # What the results say if this process stops too, in the minutes this can take.
    r.results.setdefault("restart", {})["status"] = ("the plugin stopped before the run could be "
                                                     "finished")
    r.write_results()
    r.take_restart_record(pending)
    r.finish()
    return r.summary()


def abandon_pending(plugin, rec_dir, pending, reason):
    """When resume_pending itself failed: rebuild the run from what the old process saved and
    clean up as finish() would. Returns the summary."""
    remove_quietly(pending_path(rec_dir))
    state = (pending or {}).get("state") or {}
    results = None
    try:
        with open(state["results_path"], encoding="utf-8") as fh:
            results = json.load(fh)
    except Exception:
        pass
    r = AutomationRun.restore(plugin, rec_dir, state, results)
    r.results["run_failed"] = f"resume failed: {reason}"
    r.results.setdefault("restart", {})["status"] = f"the new process could not finish: {reason}"
    try:
        r.finish()
    except Exception as exc:
        r.results["run_failed"] += f"; results not written: {type(exc).__name__}: {exc}"
    return r.summary()
