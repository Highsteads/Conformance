#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    plugin.py
# Description: Conformance - records what Indigo hands a plugin, in order: every callback,
#              every change to every device (hidden ones included), variable, trigger,
#              schedule, action group and control page, the folder lists at start, and the
#              event log. Owns probe devices and two probe events (Events.xml) so behaviour that
#              only an owner can observe (action callbacks, state writes, device and trigger
#              start/stop order) can be measured. Runs the probe sets from its menu: the plugin
#              probes, the edit probes (edit_probes.py), the automation probes
#              (automation_runner.py) and probe C21 (c21.py). Copying the house to disk is off
#              until Record is ticked in Configure (see locations.py for where things go).
# Author:      CliveS & Claude Opus 5.5, Opus 5.6
# Date:        05-10-2026 14:20 BST; 07-10-2026 17:20 BST 0.1.6: Events.xml and the trigger
#              lifecycle journalled, objects journalled as plain dicts, U1/U2 dialog fields,
#              runEditProbes / fixtures / cleanup, a start-up tidy of what a dead run left;
#              08-10-2026 23:35 BST 0.1.7: runAutomationProbes action and menu item
#              (automation commands over HTTP and the feeds, server.log, executeAction, and a
#              plugin.restart of itself finished by the new process), the hidden action
#              automationEcho, and one probe job at a time with a queue;
#              31-10-2026 12:04 GMT 0.1.8: the menu item Mark Z-Wave Stick Session, one line a
#              log watcher can explain Indigo's Z-Wave port complaints by while a stick is
#              worked on outside Indigo;
#              19-11-2026 10:10 GMT 0.1.9: probe C21 (c21.py), five menu items and five actions;
#              20-11-2026 15:10 GMT 0.2.0, the version that can be published: C21's devices are
#              chosen in its dialog with nothing built in, and lock and S0 frames are kept with
#              the payload masked; recording the house is a Configure checkbox, off for a new
#              install, with a retention limit, credential-shaped props and lock plugins' lines
#              masked on disk, and an install that recorded before carries on as it was; the
#              capture tools folder is a Configure setting (CONFORMANCE_CAPTURE_DIR for test
#              harnesses), the data folder is under the user's own home and the Python that
#              runs the capture scripts is worked out;
#              20-11-2026 17:00 GMT 0.2.0, the review's findings: masking is a Configure
#              checkbox (Mask credentials), left off by the carry-over so this house records
#              as before; the folder versions before 0.2.0 used is never pruned, Save refuses
#              an empty retention box and a stored bad value deletes nothing; probe results
#              mask lock plugins' lines; C21 masks lock and S0 frames in lines and refuses a
#              Z-Wave device whose settings it cannot read; 20-11-2026 18:30 GMT the fourth
#              review's: log lines split where a semicolon joined two sentences, comments
#              point at the guide;
#              29-12-2026 0.2.1: a record that could not be written is said in a warning, with
#              how many were lost, and so is the recovery; ticking Record takes the full copy of
#              the house at once; folder and tag changes are recorded on Indigo 2026.1; a queued
#              tidy always runs; what a Run Probes that died left is tidied too
# Version:     0.2.1

try:
    import indigo
except ImportError:
    pass

import collections
import itertools
import json
import logging
import os as _os
import subprocess
import sys as _sys
import threading
import time
from datetime import datetime

_sys.path.insert(0, _os.getcwd())   # plugin_utils.py and our modules live in Server Plugin/
try:
    from plugin_utils import log_startup_banner
except ImportError:
    log_startup_banner = None

import recorder_core as rc  # noqa: E402
import locations as loc  # noqa: E402
import c21  # noqa: E402

# ============================================================
# Constants
# ============================================================

PLUGIN_ID      = "com.clives.indigoplugin.conformance"
PLUGIN_VERSION = "0.2.1"
# The data folder's plugin-recordings, when a test sets one; None: worked out at start
# (locations.py), under the user's own home.
REC_DIR        = None
# A log watcher matches these exact words: keep them as they are.
ZWAVE_STICK_SESSION = "zwave stick session started"
PROBE_PREFIX   = "zzConformanceProbe"
JOURNAL_SIZE   = 50000
FLUSH_SECONDS  = 10
PRUNE_SECONDS  = 3600       # how often the retention limit is applied while running
TROUBLE_SECONDS = 60        # how long writing must work before a spell of trouble is over
RECORD_PREF    = "recordHouse"
RETAIN_PREF    = "retentionDays"
MASK_PREF      = "maskRecords"
RETAIN_DEFAULT = 30
COLLECTIONS   = ("devices", "variables", "triggers", "schedules", "actionGroups",
                 "controlPages")

# ============================================================
# Helpers
# ============================================================

_LOG_LEVELS = {
    "DEBUG":    logging.DEBUG,
    "INFO":     logging.INFO,
    "WARNING":  logging.WARNING,
    "ERROR":    logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def _lvl(level):
    """Map a level NAME to a Python logging int (a string is silently ignored by Indigo)."""
    if isinstance(level, int):
        return level
    return _LOG_LEVELS.get(str(level).upper(), logging.INFO)


def log(message, level="INFO"):
    indigo.server.log(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] {message}",
                      level=_lvl(level))


def trigger_fields(trigger):
    """enabled, pluginTypeId and plain pluginProps of a trigger, for the start/stop records
    (each None when the trigger class has no such attribute)."""
    out = {}
    for name in ("enabled", "pluginTypeId", "pluginProps"):
        try:
            out[name] = rc.to_plain(getattr(trigger, name))
        except Exception:
            out[name] = None
    return out


def action_summary(action):
    """Every public, non-callable attribute of an action object, made plain."""
    out = {"class": type(action).__name__}
    for name in dir(action):
        if name.startswith("_"):
            continue
        try:
            val = getattr(action, name)
        except Exception as exc:
            out[name] = f"raises {type(exc).__name__}"
            continue
        if callable(val):
            continue
        out[name] = rc.to_plain(val)
    return out


def _extra(args, kwargs):
    """What a callback was handed beyond its first argument: types and names, no values."""
    if not args and not kwargs:
        return None
    return {"args": [type(a).__name__ for a in args], "kwargs": sorted(str(k) for k in kwargs)}


def _as_bool(value):
    """A checkbox pref as a bool. Indigo stores a checkbox as a real bool; text is read as a
    person would mean it."""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("true", "1", "yes")


def _read_json(path):
    """A results file as a dict, or {} (a summary line must not fail on it)."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


# ============================================================
# Plugin class
# ============================================================

class Plugin(indigo.PluginBase):

    def __init__(self, pluginId, pluginDisplayName, pluginVersion, pluginPrefs):
        super().__init__(pluginId, pluginDisplayName, pluginVersion, pluginPrefs)
        self.journal      = collections.deque(maxlen=JOURNAL_SIZE)
        self._seq         = itertools.count(1)
        self._seq_lock    = threading.Lock()
        # Where things go (locations.py): an install that recorded before 0.2.0 keeps its
        # folder; a new one uses ~/Library/Application Support/Conformance.
        if REC_DIR:
            self.rec_dir, self.carried = REC_DIR, False
            base = _os.path.dirname(REC_DIR)
        else:
            base, self.carried = loc.data_base()
            self.rec_dir = loc.rec_dir(base)
        self.recorder_dir = loc.recorder_dir(base)
        self._start_notes = []
        self._trouble      = None         # why records are being lost, while they are
        self._trouble_lock = threading.Lock()
        self._not_compressed = set()        # finished days already said not to compress
        self._carry_over()
        # The day journal on disk: off until Configure says otherwise, masked, pruned.
        self.writer       = rc.Recording(self.rec_dir)
        self._apply_settings(quiet=True)
        # How probe devices answer an action: "obey" applies it to their states,
        # "ignore" only records it (shows what Indigo does by itself).
        self.action_mode  = "obey"
        self.probe_state  = {"running": False, "last": None}
        self._edit_thread = None
        self._automation_thread = None
        # One probe job at a time. Start-up can find work for both kinds (an edit-probe tidy
        # and an automation tidy or resume); the second waits here and starts when the first
        # ends (_end_job), instead of being refused or overwriting the first one's state.
        self._job_lock    = threading.Lock()
        self._queued_jobs = []
        # Names Indigo asked this plugin for and did not find (see __getattr__), journalled
        # once each: which optional callbacks the host looks for.
        self._attr_misses = set()
        # Probe C21 (c21.py): one run at a time, its own journal and report.
        self.c21 = c21.Runner(self, self.rec_dir)
        self._j("__init__", version=pluginVersion)

    # --------------------------------------------------------
    # Callbacks Indigo has no documented name for
    # --------------------------------------------------------

    def __getattr__(self, name):
        """Only reached when normal lookup fails. Journals each missing name once - which
        optional callbacks the host looks for - then raises AttributeError, as it would
        without this method. Nothing is answered on a guess."""
        if name.startswith("__"):
            raise AttributeError(name)
        own = self.__dict__
        misses = own.get("_attr_misses")
        if misses is not None and name not in misses and "journal" in own:
            misses.add(name)
            self._j("attr_miss", name=name)
        runner = own.get("c21")
        if runner is not None:
            runner.callback_asked(name)
        raise AttributeError(name)

    # --------------------------------------------------------
    # Journal
    # --------------------------------------------------------

    def _j(self, cb, **info):
        with self._seq_lock:
            seq = next(self._seq)
        rec = {"t": time.time(), "seq": seq, "thr": threading.current_thread().name, "cb": cb}
        rec.update(info)
        self.journal.append(rec)
        self._to_disk(rec)
        return seq

    def _to_disk(self, rec):
        """One record to the day file, when Record is on. Never raises: recording must not
        break a callback."""
        try:
            self.writer.write(rec)
        except Exception as exc:
            self._write_failed(exc, lost=1)

    def _write_failed(self, exc, lost=0):
        """Count what could not be written, and say so once for each spell of trouble. The
        warning is itself a log line that comes back to be recorded, so the trouble is noted
        before it is said."""
        with self._trouble_lock:
            first = self._trouble is None
            if first:
                self._trouble = {"lost": 0}
            self._trouble.update(lost=self._trouble["lost"] + lost, at=time.time(),
                                 count=self.writer.count, why=f"{type(exc).__name__}: {exc}")
        if first:
            self.logger.warning(f"the recording in {self.rec_dir} cannot be written, so records "
                                f"are being lost: {type(exc).__name__}: {exc}. A line will say "
                                "when it can be written again")

    def _write_worked(self):
        """After a flush that raised nothing: the end of a spell of trouble, once a record has
        reached the disk since and TROUBLE_SECONDS have passed without another failure."""
        with self._trouble_lock:
            was = self._trouble
            if (was is None or self.writer.count <= was["count"] or
                    time.time() - was["at"] < TROUBLE_SECONDS):
                return
            self._trouble = None
        self.logger.info(f"the recording can be written again: {was['lost']} "
                         f"{'record was' if was['lost'] == 1 else 'records were'} lost")

    def _flush_tick(self):
        """What the flushing thread does each time: the records to disk, then any day that is
        over compressed. Never raises."""
        try:
            self.writer.flush()
            self._write_worked()
        except Exception as exc:
            self._write_failed(exc)
            return
        try:
            failed = self.writer.compress_finished()
        except Exception as exc:
            failed = [("a finished day", f"{type(exc).__name__}: {exc}")]
        for name, why in failed:
            if name not in self._not_compressed:
                self._not_compressed.add(name)
                self.logger.warning(f"{name} in {self.rec_dir} could not be compressed: {why}. It "
                                    "is kept as it is, nothing is lost, and it is tried again "
                                    "every hour")

    def journal_since(self, seq, cb=None, elem_id=None):
        """Journal entries after seq, optionally only one callback or one element."""
        out = []
        for rec in list(self.journal):
            if rec["seq"] <= seq:
                continue
            if cb and rec["cb"] != cb and not (isinstance(cb, tuple) and rec["cb"] in cb):
                continue
            if elem_id is not None and rec.get("id") != elem_id:
                continue
            out.append(rec)
        return out

    def last_seq(self):
        return self.journal[-1]["seq"] if self.journal else 0

    def _own(self, elem):
        return getattr(elem, "pluginId", "") == self.pluginId

    # --------------------------------------------------------
    # Settings (Configure): recording, its retention limit, the capture tools folder
    # --------------------------------------------------------

    def _carry_over(self):
        """An install that recorded before 0.2.0 (always, from start-up) carries on as it was:
        recording, in the same folder, keeping every day, every value as it is (0.1.x masked
        nothing, and what reads its recordings compares them with the real values). Written
        into the prefs once, so Configure shows it and a Save leaves it so; a choice already
        made is never changed. That folder is never pruned (_prune)."""
        if RECORD_PREF in self.pluginPrefs or not self.carried:
            return False
        self.pluginPrefs[RECORD_PREF] = True
        self.pluginPrefs[RETAIN_PREF] = "0"
        self.pluginPrefs[MASK_PREF] = False
        self._start_notes.append(
            ("info", f"recording carries on as before 0.2.0, in {self.rec_dir}, keeping every "
                     "day, unmasked: change Record or Mask credentials in Plugins > "
                     "Conformance > Configure"))
        return True

    def _settings(self, prefs=None):
        """(record, days, mask, problem) from the prefs: problem says why a stored retention
        value could not be used (then nothing is deleted), else None. Only a value never set
        means the default; masking is on unless unticked."""
        prefs = self.pluginPrefs if prefs is None else prefs
        days, problem = loc.retention_days(prefs.get(RETAIN_PREF), RETAIN_DEFAULT)
        mask = prefs.get(MASK_PREF)
        return (_as_bool(prefs.get(RECORD_PREF, False)), days,
                True if mask is None else _as_bool(mask), problem)

    def _apply_settings(self, quiet=False):
        """Recording on or off and the retention limit as the prefs say, then the limit
        applied. Never raises."""
        record, days, mask, problem = self._settings()
        if problem:
            note = ("warning", f"Keep recordings for: {problem}, so nothing is deleted until a "
                               "whole number of days is set in Plugins > Conformance > Configure")
            if quiet:
                self._start_notes.append(note)
            else:
                self.logger.warning(note[1])
        self.writer.set(record, days, mask)
        self._prune()

    def _prune(self):
        """The retention limit applied to the day files. Never in the folder versions before
        0.2.0 used: its days cannot be made again, so it keeps every one whatever the limit."""
        if self.carried:
            return []
        try:
            gone = self.writer.prune()
        except Exception as exc:
            self._j("prune_failed", error=f"{type(exc).__name__}: {exc}")
            return []
        if gone:
            self._j("pruned", files=gone)
        return gone

    def _capture(self):
        """The capture tools folder (CONFORMANCE_CAPTURE_DIR, else Configure), or ""."""
        return loc.capture_dir(self.pluginPrefs)

    def _results_dir(self):
        return loc.results_dir(self._capture(), self.rec_dir)

    # --------------------------------------------------------
    # Lifecycle
    # --------------------------------------------------------

    def startup(self):
        self._j("startup")
        for level, message in self._start_notes:
            getattr(self.logger, level)(message)
        self._start_notes = []
        for coll in COLLECTIONS:
            try:
                getattr(indigo, coll).subscribeToChanges()
            except Exception as exc:
                self._j("subscribe_failed", collection=coll, error=str(exc))
        self._subscribe_2026_1()
        try:
            indigo.server.subscribeToLogBroadcasts()
        except Exception as exc:
            self._j("subscribe_failed", collection="log", error=str(exc))
        # Before the snapshots, which can take seconds: a C21 run open across a restart
        # records Z-Wave's state as early in the start as it can.
        try:
            self.c21.on_startup()
        except Exception as exc:
            self._j("c21_startup_failed", error=f"{type(exc).__name__}: {exc}")
        if not self.writer.on:
            self.logger.info("not recording: tick Record in Plugins > Conformance > Configure to "
                             "keep a copy of every object and every log line")
        else:
            self._snapshot_house()
        self._resume_edit_probes()
        self._resume_automation_probes()

    def _subscribe_2026_1(self):
        """From 2026.1 Indigo tells a plugin about changes to folders, one list at a time, and
        to its tag library. Before that a folder subscription did nothing, so none is made."""
        if not hasattr(indigo.PluginBase, "folder_created"):
            return
        for coll in COLLECTIONS:
            try:
                getattr(indigo, coll).folders.subscribeToChanges()
            except Exception as exc:
                self._j("subscribe_failed", collection=f"{coll}.folders", error=str(exc))
        try:
            getattr(indigo.server, "subscribeToTagChanges")()
        except Exception as exc:
            self._j("subscribe_failed", collection="tags", error=str(exc))

    def _snapshot_house(self):
        """A full copy of every object and folder list to the day file: at start, and when
        Record is ticked."""
        counts = {}
        for coll in COLLECTIONS:
            n = 0
            for elem in getattr(indigo, coll):
                self._to_disk({"t": time.time(), "cb": "snapshot", "kind": coll,
                               "id": elem.id, "obj": rc.snapshot(elem)})
                n += 1
            counts[coll] = n
            try:
                folders = [{"id": f.id, "name": f.name,
                            "remoteDisplay": rc.to_plain(getattr(f, "remoteDisplay", None))}
                           for f in getattr(indigo, coll).folders]
                self._to_disk({"t": time.time(), "cb": "snapshot", "kind": f"{coll}.folders",
                               "obj": folders})
            except Exception as exc:
                self._j("snapshot_failed", collection=f"{coll}.folders", error=str(exc))
        self._j("snapshot_done", counts=counts)
        if self._trouble is None and self.writer.on:
            self.logger.info(f"recording {sum(counts.values())} objects and every change to them "
                             f"in {self.rec_dir}")

    def _snapshot_on_its_own(self):
        """The full copy on a thread of its own: a large house takes seconds, and Configure is
        waiting for closedPrefsConfigUi to come back."""
        def copy():
            try:
                self._snapshot_house()
            except Exception as exc:
                self.logger.exception(exc)
        threading.Thread(target=copy, name="conformance-snapshot", daemon=True).start()

    def shutdown(self):
        self._j("shutdown")
        try:
            self.c21.on_shutdown()
        except Exception:
            pass
        try:
            self.writer.close()
        except Exception as exc:
            self._write_failed(exc)

    def runConcurrentThread(self):
        self._j("runConcurrentThread_start")
        last_prune = time.time()
        try:
            while True:
                self._flush_tick()
                if time.time() - last_prune >= PRUNE_SECONDS:
                    last_prune = time.time()
                    self._prune()
                self.sleep(FLUSH_SECONDS)
        except self.StopThread:
            self._j("runConcurrentThread_StopThread")

    def stopConcurrentThread(self):
        self._j("stopConcurrentThread")
        super().stopConcurrentThread()

    def prepareToSleep(self):
        self._j("prepareToSleep")
        super().prepareToSleep()

    def wakeUp(self):
        self._j("wakeUp")
        super().wakeUp()

    # --------------------------------------------------------
    # Event log broadcast (name observed, not assumed: the catch-all signature
    # records whatever Indigo passes)
    # --------------------------------------------------------

    def eventLogLineReceived(self, *args, **kwargs):
        self._j("eventLogLineReceived", args=[rc.to_plain(a) for a in args],
                kwargs={k: rc.to_plain(v) for k, v in kwargs.items()})
        try:
            self.c21.log_line(args[0] if args else kwargs)
        except Exception:
            pass

    # --------------------------------------------------------
    # Z-Wave frames (indigo.zwave.subscribeToIncoming/Outgoing, made when a C21 run opens; there
    # is no unsubscribe, so frames that arrive outside a run are let go at once). They go to
    # the C21 run alone, never to the day journal: User Code and Security frames are dropped
    # there before anything is written. Never raises.
    # --------------------------------------------------------

    # Neither name nor argument list is documented, so both take whatever Indigo passes;
    # anything beyond cmd is noted by type and name only.

    def zwaveCommandReceived(self, cmd=None, *args, **kwargs):
        try:
            self.c21.frame("in", cmd, _extra(args, kwargs))
        except Exception:
            pass

    def zwaveCommandSent(self, cmd=None, *args, **kwargs):
        try:
            self.c21.frame("out", cmd, _extra(args, kwargs))
        except Exception:
            pass

    # --------------------------------------------------------
    # Change subscriptions - every collection
    # --------------------------------------------------------

    def deviceCreated(self, dev):
        self._j("deviceCreated", id=dev.id, own=self._own(dev), obj=rc.snapshot(dev))
        super().deviceCreated(dev)

    def deviceUpdated(self, orig_dev, new_dev):
        diff = rc.diff(rc.snapshot(orig_dev), rc.snapshot(new_dev))
        self._j("deviceUpdated", id=new_dev.id, own=self._own(new_dev), diff=diff)
        try:
            self.c21.device_updated(new_dev.id, getattr(new_dev, "name", None), diff)
        except Exception:
            pass
        super().deviceUpdated(orig_dev, new_dev)

    def deviceDeleted(self, dev):
        self._j("deviceDeleted", id=dev.id, own=self._own(dev))
        super().deviceDeleted(dev)

    # Variables, triggers, schedules, action groups and control pages: every record carries
    # the object's id and the object as a plain dict ("obj"; for an update the new one, with
    # the diff from the old). A trigger record also carries what its owner decides on
    # (rc.trigger_info), and the default PluginBase handler is bracketed by a *_return
    # record, so a triggerStart/StopProcessing it makes shows up BETWEEN the two and one
    # Indigo sends separately shows up after.

    def variableCreated(self, var):
        self._j("variableCreated", id=var.id, obj=rc.snapshot(var))
        super().variableCreated(var)

    def variableUpdated(self, orig_var, new_var):
        new = rc.snapshot(new_var)
        self._j("variableUpdated", id=new_var.id, diff=rc.diff(rc.snapshot(orig_var), new),
                obj=new)
        super().variableUpdated(orig_var, new_var)

    def variableDeleted(self, var):
        self._j("variableDeleted", id=var.id, obj=rc.snapshot(var))
        super().variableDeleted(var)

    def triggerCreated(self, trigger):
        self._j("triggerCreated", id=trigger.id, own=self._own(trigger),
                info=rc.trigger_info(trigger), obj=rc.snapshot(trigger))
        super().triggerCreated(trigger)
        self._j("triggerCreated_return", id=trigger.id)

    def triggerUpdated(self, orig_trigger, new_trigger):
        new = rc.snapshot(new_trigger)
        self._j("triggerUpdated", id=new_trigger.id,
                own=self._own(orig_trigger) or self._own(new_trigger),
                diff=rc.diff(rc.snapshot(orig_trigger), new), obj=new,
                old=rc.trigger_info(orig_trigger), new=rc.trigger_info(new_trigger))
        super().triggerUpdated(orig_trigger, new_trigger)
        self._j("triggerUpdated_return", id=new_trigger.id)

    def triggerDeleted(self, trigger):
        self._j("triggerDeleted", id=trigger.id, own=self._own(trigger),
                info=rc.trigger_info(trigger), obj=rc.snapshot(trigger))
        super().triggerDeleted(trigger)
        self._j("triggerDeleted_return", id=trigger.id)

    def scheduleCreated(self, schedule):
        self._j("scheduleCreated", id=schedule.id, obj=rc.snapshot(schedule))
        super().scheduleCreated(schedule)

    def scheduleUpdated(self, orig_schedule, new_schedule):
        new = rc.snapshot(new_schedule)
        self._j("scheduleUpdated", id=new_schedule.id,
                diff=rc.diff(rc.snapshot(orig_schedule), new), obj=new)
        super().scheduleUpdated(orig_schedule, new_schedule)

    def scheduleDeleted(self, schedule):
        self._j("scheduleDeleted", id=schedule.id, obj=rc.snapshot(schedule))
        super().scheduleDeleted(schedule)

    def actionGroupCreated(self, group):
        self._j("actionGroupCreated", id=group.id, obj=rc.snapshot(group))
        super().actionGroupCreated(group)

    def actionGroupUpdated(self, orig_group, new_group):
        new = rc.snapshot(new_group)
        self._j("actionGroupUpdated", id=new_group.id,
                diff=rc.diff(rc.snapshot(orig_group), new), obj=new)
        super().actionGroupUpdated(orig_group, new_group)

    def actionGroupDeleted(self, group):
        self._j("actionGroupDeleted", id=group.id, obj=rc.snapshot(group))
        super().actionGroupDeleted(group)

    # Folders and the tag library: only Indigo 2026.1 and later call these. They go to the day
    # file alone, not the journal in memory, which the probes read and compare from one version
    # of Indigo to the next.

    def _folder(self, cb, folder, **more):
        self._to_disk({"t": time.time(), "cb": cb, "obj": self._folder_info(folder), **more})

    @staticmethod
    def _folder_info(folder):
        return {name: rc.to_plain(getattr(folder, name, None))
                for name in ("id", "name", "parentType", "remoteDisplay", "tags")}

    def folder_created(self, folder):
        self._folder("folder_created", folder)

    def folder_updated(self, orig_folder, new_folder):
        self._folder("folder_updated", new_folder,
                     diff=rc.diff(self._folder_info(orig_folder), self._folder_info(new_folder)))

    def folder_deleted(self, folder):
        self._folder("folder_deleted", folder)

    def tag_created(self, tag):
        self._to_disk({"t": time.time(), "cb": "tag_created", "tag": rc.to_plain(tag)})

    def tag_updated(self, orig_tag, new_tag):
        self._to_disk({"t": time.time(), "cb": "tag_updated", "tag": rc.to_plain(new_tag),
                       "diff": rc.diff(rc.to_plain(orig_tag), rc.to_plain(new_tag))})

    def tag_deleted(self, tag):
        self._to_disk({"t": time.time(), "cb": "tag_deleted", "tag": rc.to_plain(tag)})

    def controlPageCreated(self, page):
        self._j("controlPageCreated", id=page.id, obj=rc.snapshot(page))
        super().controlPageCreated(page)

    def controlPageUpdated(self, orig_page, new_page):
        new = rc.snapshot(new_page)
        self._j("controlPageUpdated", id=new_page.id,
                diff=rc.diff(rc.snapshot(orig_page), new), obj=new)
        super().controlPageUpdated(orig_page, new_page)

    def controlPageDeleted(self, page):
        self._j("controlPageDeleted", id=page.id, obj=rc.snapshot(page))
        super().controlPageDeleted(page)

    # --------------------------------------------------------
    # Own devices: comm lifecycle and the questions Indigo asks
    # --------------------------------------------------------

    def deviceStartComm(self, dev):
        self._j("deviceStartComm", id=dev.id, typeId=dev.deviceTypeId, enabled=dev.enabled,
                configured=dev.configured)

    def deviceStopComm(self, dev):
        self._j("deviceStopComm", id=dev.id, typeId=dev.deviceTypeId, enabled=dev.enabled)

    def didDeviceCommPropertyChange(self, orig_dev, new_dev):
        result = super().didDeviceCommPropertyChange(orig_dev, new_dev)
        self._j("didDeviceCommPropertyChange", id=new_dev.id, result=bool(result),
                props_diff=rc.diff(rc.to_plain(orig_dev.pluginProps),
                                   rc.to_plain(new_dev.pluginProps)))
        return result

    def getDeviceStateList(self, dev):
        self._j("getDeviceStateList", id=dev.id)
        return super().getDeviceStateList(dev)

    def getDeviceDisplayStateId(self, dev):
        result = super().getDeviceDisplayStateId(dev)
        self._j("getDeviceDisplayStateId", id=dev.id, result=result)
        return result

    # Own triggers (Events.xml): Conformance never fires them; the records show which object
    # (still enabled or not, old or new props) Indigo hands over, and when.

    def triggerStartProcessing(self, trigger):
        self._j("triggerStartProcessing", id=trigger.id, **trigger_fields(trigger),
                info=rc.trigger_info(trigger))
        super().triggerStartProcessing(trigger)

    def triggerStopProcessing(self, trigger):
        self._j("triggerStopProcessing", id=trigger.id, **trigger_fields(trigger),
                info=rc.trigger_info(trigger))
        super().triggerStopProcessing(trigger)

    def didTriggerProcessingPropertyChange(self, orig_trigger, new_trigger):
        result = super().didTriggerProcessingPropertyChange(orig_trigger, new_trigger)
        old, new = rc.trigger_info(orig_trigger), rc.trigger_info(new_trigger)
        self._j("didTriggerProcessingPropertyChange", id=new_trigger.id,
                result=rc.to_plain(result), old=old, new=new,
                props_diff=rc.diff(old.get("pluginProps"), new.get("pluginProps")))
        return result

    # --------------------------------------------------------
    # Config dialogs - recorded so the order Indigo calls them in is known
    # --------------------------------------------------------

    # Every dialog callback journals the values it is handed, so a field's value at open
    # (what get...ConfigUiValues returns), on change (a menu or checkbox CallbackMethod, a
    # list rebuild, the Record values button) and at Save (validate, closed) is all on record
    # - the U1/U2 fields included.

    def getPrefsConfigUiValues(self):
        # One record per callback, as before 0.1.6 (the A2 sequence), now with the answer too.
        stored = rc.to_plain(self.pluginPrefs)
        result = super().getPrefsConfigUiValues()
        self._j("getPrefsConfigUiValues", stored=stored, returned=rc.to_plain(result))
        return result

    def validatePrefsConfigUi(self, valuesDict):
        self._j("validatePrefsConfigUi", values=rc.to_plain(valuesDict),
                stored=rc.to_plain(self.pluginPrefs))
        errors = {}
        # A blank field is refused, not read as the default: it would delete old days at once.
        raw = valuesDict.get(RETAIN_PREF)
        problem = None if raw is None else loc.retention_days(raw, RETAIN_DEFAULT)[1]
        if problem:
            errors[RETAIN_PREF] = (f"{problem}. Give a whole number of days, 0 or more (0 keeps "
                                   "every day).")
        cap = str(valuesDict.get(loc.CAPTURE_PREF, "") or "").strip()
        if cap and not _os.path.isdir(_os.path.expanduser(cap)):
            errors[loc.CAPTURE_PREF] = ("There is no such folder. Leave this blank if you do not "
                                        "have the capture tools.")
        if errors:
            out = indigo.Dict()
            for key, text in errors.items():
                out[key] = text
            return False, valuesDict, out
        return True, valuesDict

    def closedPrefsConfigUi(self, valuesDict, userCancelled):
        # `stored` answers the undocumented question: has Indigo already copied the dialog's
        # values into pluginPrefs when this is called?
        self._j("closedPrefsConfigUi", cancelled=bool(userCancelled),
                values=rc.to_plain(valuesDict), stored=rc.to_plain(self.pluginPrefs))
        if userCancelled:
            return
        was = self.writer.on
        try:
            self._apply_settings()
        except Exception as exc:
            self.logger.warning(f"the new settings could not be applied: {exc}")
            return
        if self.carried and self._settings()[1]:
            self.logger.info(f"Keep recordings for: {self.rec_dir} is the folder versions "
                             "before 0.2.0 used, and nothing in it is deleted: the limit "
                             "applies only to a new install's folder")
        if self.writer.on and not was:
            self.logger.info(f"recording switched on, to {self.rec_dir}: a full copy of every "
                             "object is being taken now")
            self._snapshot_on_its_own()
        elif was and not self.writer.on:
            self.logger.info("recording switched off: nothing more is written")

    def getDeviceConfigUiValues(self, pluginProps, typeId, devId):
        props = rc.to_plain(pluginProps)
        result = super().getDeviceConfigUiValues(pluginProps, typeId, devId)
        self._j("getDeviceConfigUiValues", id=devId, typeId=typeId, props=props,
                returned=rc.to_plain(result))
        return result

    def validateDeviceConfigUi(self, valuesDict, typeId, devId):
        self._j("validateDeviceConfigUi", id=devId, typeId=typeId,
                values=rc.to_plain(valuesDict))
        return True, valuesDict

    def closedDeviceConfigUi(self, valuesDict, userCancelled, typeId, devId):
        self._j("closedDeviceConfigUi", id=devId, typeId=typeId,
                cancelled=bool(userCancelled), values=rc.to_plain(valuesDict))

    def dynamicList(self, filter="", valuesDict=None, typeId="", targetId=0):
        self._j("dynamicList", filter=filter, typeId=typeId, id=targetId,
                values=rc.to_plain(valuesDict))
        return [("none", "- none -"), ("alpha", "Alpha"), ("beta", "Beta")]

    def choiceChanged(self, valuesDict, typeId="", devId=0):
        self._j("choiceChanged", typeId=typeId, id=devId, values=rc.to_plain(valuesDict))
        return valuesDict

    def buttonPressed(self, valuesDict, typeId="", devId=0):
        self._j("buttonPressed", typeId=typeId, id=devId, values=rc.to_plain(valuesDict))
        valuesDict["note"] = f"button pressed {datetime.now():%H:%M:%S}"
        return valuesDict

    def recordValues(self, valuesDict, typeId="", devId=0):
        """The U1/U2 'Record values' button: journal what the dialog holds right now and hand
        it back unchanged (a button's returned dict replaces the dialog's values)."""
        self._j("recordValues", typeId=typeId, id=devId, values=rc.to_plain(valuesDict),
                types={k: type(valuesDict[k]).__name__ for k in valuesDict.keys()})
        return valuesDict

    def makeDialogDevice(self, valuesDict=None, typeId=None):
        for dev in indigo.devices.iter("self"):
            if dev.name == f"{PROBE_PREFIX}_dialog":
                self.logger.info(f"dialog test device already exists (id {dev.id})")
                return
        dev = indigo.device.create(protocol=indigo.kProtocol.Plugin, name=f"{PROBE_PREFIX}_dialog",
                                   deviceTypeId="probeCustom", props={"note": ""})
        self.logger.info(f"dialog test device created (id {dev.id}): open it, change something, "
                         f"press the button, pick from the list, then Save")

    def removeDialogDevice(self, valuesDict=None, typeId=None):
        gone = 0
        for dev in list(indigo.devices.iter("self")):
            if dev.name.startswith(f"{PROBE_PREFIX}_dialog"):
                indigo.device.delete(dev.id, autoDeleteSiblingDevices=False)
                gone += 1
        self.logger.info(f"dialog test device removed ({gone})")

    # The event (trigger) dialog of probeEvent / probeEvent2, for the client probes M-1..M-4.

    def getEventConfigUiValues(self, pluginProps, typeId, eventId):
        props = rc.to_plain(pluginProps)
        result = super().getEventConfigUiValues(pluginProps, typeId, eventId)
        self._j("getEventConfigUiValues", id=eventId, typeId=typeId, props=props,
                returned=rc.to_plain(result))
        return result

    def validateEventConfigUi(self, valuesDict, typeId, eventId):
        self._j("validateEventConfigUi", typeId=typeId, id=eventId,
                values=rc.to_plain(valuesDict))
        return True, valuesDict

    def closedEventConfigUi(self, valuesDict, userCancelled, typeId, eventId):
        self._j("closedEventConfigUi", id=eventId, typeId=typeId,
                cancelled=bool(userCancelled), values=rc.to_plain(valuesDict))

    # --------------------------------------------------------
    # Actions sent to our probe devices
    # --------------------------------------------------------

    def _apply(self, dev, updates):
        if self.action_mode != "obey" or not updates:
            return
        dev.updateStatesOnServer([{"key": k, "value": v} for k, v in updates.items()])

    def actionControlDevice(self, action, dev):
        self._j("actionControlDevice", id=dev.id, action=action_summary(action))
        a, kda = action.deviceAction, indigo.kDeviceAction
        if a == kda.TurnOn:
            self._apply(dev, {"onOffState": True})
        elif a == kda.TurnOff:
            self._apply(dev, {"onOffState": False})
        elif a == kda.Toggle:
            self._apply(dev, {"onOffState": not dev.onState})
        elif a == kda.SetBrightness:
            self._apply(dev, {"brightnessLevel": int(action.actionValue)})
        elif a == kda.BrightenBy:
            self._apply(dev, {"brightnessLevel": min(100, dev.brightness + int(action.actionValue))})
        elif a == kda.DimBy:
            self._apply(dev, {"brightnessLevel": max(0, dev.brightness - int(action.actionValue))})

    def actionControlDimmerRelay(self, action, dev):
        self._j("actionControlDimmerRelay", id=dev.id, action=action_summary(action))
        self.actionControlDevice(action, dev)

    def actionControlSensor(self, action, dev):
        self._j("actionControlSensor", id=dev.id, action=action_summary(action))
        a, ksa = action.sensorAction, indigo.kSensorAction
        if a == ksa.TurnOn:
            self._apply(dev, {"onOffState": True})
        elif a == ksa.TurnOff:
            self._apply(dev, {"onOffState": False})
        elif a == ksa.Toggle:
            self._apply(dev, {"onOffState": not dev.onState})

    def actionControlThermostat(self, action, dev):
        self._j("actionControlThermostat", id=dev.id, action=action_summary(action))
        a, kta = action.thermostatAction, indigo.kThermostatAction
        if a == kta.SetHeatSetpoint:
            self._apply(dev, {"setpointHeat": action.actionValue})
        elif a == kta.SetHvacMode:
            self._apply(dev, {"hvacOperationMode": action.actionMode})

    def actionControlUniversal(self, action, dev):
        self._j("actionControlUniversal", id=dev.id, action=action_summary(action))

    def actionControlSpeedControl(self, action, dev):
        self._j("actionControlSpeedControl", id=dev.id, action=action_summary(action))

    # --------------------------------------------------------
    # Probe runner (Actions.xml + menu) - runs on its own thread so the callbacks it
    # provokes can be delivered while it waits for them
    # --------------------------------------------------------

    def runProbesAction(self, *args, **kwargs):
        self._j("runProbesAction", nargs=len(args))
        return self._start_probes()

    def runProbesMenu(self, valuesDict=None, typeId=None):
        self._start_probes()

    def probeStatusAction(self, *args, **kwargs):
        return dict(self.probe_state)

    def _start_probes(self):
        if not self._claim_slot({"running": True, "last": None, "started": time.time()}):
            return {"started": False, "reason": "already running"}
        threading.Thread(target=self._run_probes, name="conformance-probes", daemon=True).start()
        return {"started": True}

    def _run_probes(self):
        try:
            probes_plugin = self._probes_module()
            # A log watcher may excuse the errors a probe run provokes on purpose (an invalid
            # enum value, say) only when THIS line is in the log just before them: keep the
            # words.
            self.logger.info("probes started")
            out = _os.path.join(self._results_dir(),
                                f"plugin-probes-{indigo.server.version.rsplit('.', 1)[0]}.json")
            summary = probes_plugin.run(self, out)
            self.logger.info(f"probes finished: {summary}")
            state = {"running": False, "last": summary, "out": out}
        except Exception as exc:
            self.logger.exception(exc)
            state = {"running": False, "last": f"failed: {type(exc).__name__}: {exc}"}
        self._end_job(state)

    def echoAction(self, action, dev=None, callerWaitingForResult=None):
        """Hidden action reached at /message/<pluginId>/echo/. Records what Indigo's web
        server passes a plugin and replies in the form the `mode` query argument asks for,
        so the dispatch and every reply shape can be measured."""
        props = action.props
        query = props.get("url_query_args") or {}
        mode = str(query.get("mode", "dict"))
        seen = {"action_class": type(action).__name__, "dev": None if dev is None else str(dev),
                "callerWaitingForResult": callerWaitingForResult,
                "thread": threading.current_thread().name,
                "props_types": {k: type(v).__name__ for k, v in props.items()},
                "props": rc.to_plain(props)}
        # Never record a bearer token or API key, which arrive in headers and query args.
        hdrs = seen["props"].get("headers") or {}
        for k in list(hdrs):
            if k.lower() in ("authorization", "cookie"):
                hdrs[k] = "<redacted>"
        for k in list((seen["props"].get("url_query_args") or {})):
            if "key" in k.lower():
                seen["props"]["url_query_args"][k] = "<redacted>"
        self._j("echoAction", mode=mode, seen=seen)
        if mode == "sleep":
            time.sleep(min(float(query.get("s", "2")), 20))
        if mode == "raise":
            raise RuntimeError("zzConformanceProbe deliberate failure")
        if mode == "none":
            return None
        if mode == "string":
            return json.dumps(seen)
        if mode == "status":
            return {"status": int(query.get("code", "418")), "content": json.dumps({"mode": mode})}
        if mode == "text":
            return {"status": 200, "headers": {"Content-Type": "text/plain"}, "content": "plain"}
        if mode == "empty":
            return {"status": 202, "content": ""}
        if mode == "space":
            return {"status": 202, "content": " "}
        if mode == "int":
            return 5
        if mode == "dictcontent":
            return {"status": 200, "content": {"a": 1}}
        if mode == "indigodict":
            return indigo.Dict({"status": 200, "content": json.dumps({"mode": mode})})
        if mode == "file":
            return indigo.utils.return_static_file(_os.path.join(_os.getcwd(), "Actions.xml"),
                                                   status=200, path_is_relative=False)
        return {"content": json.dumps(seen)}

    def runMessageProbesAction(self, *args, **kwargs):
        """The /message/ probes, as a separate process (see runHttpProbesAction)."""
        self._j("runMessageProbesAction")
        if not self._claim_slot({"running": True, "last": None, "started": time.time()}):
            return {"started": False, "reason": "already running"}
        threading.Thread(target=self._run_script_probe, args=("message_probes.py", "message"),
                         name="conformance-message-probes", daemon=True).start()
        return {"started": True}

    def _not_run(self, label, why):
        """A probe that needs what is not there: say so plainly, run nothing, and give the slot
        back."""
        self.logger.warning(f"{label} probes not run: {why}")
        self._end_job({"running": False, "last": {"not_run": why}})

    def _script_done(self, label, summary, out):
        """The end of a run of a capture script: a warning when it did not work, which a zero
        exit code and a clean clean-up say it did, then the slot given back."""
        clean = summary.get("rc") == 0 and not summary.get("cleanup")
        say = self.logger.info if clean else self.logger.warning
        say(f"{label} probes finished{'' if clean else ' with problems'}: {summary}")
        self._end_job({"running": False, "last": summary, "out": out})

    def _capture_ready(self, label, script_name):
        """(script, python) for a capture script, or None after saying what is missing."""
        cap = self._capture()
        why = loc.capture_missing(cap, script_name)
        if why:
            self._not_run(label, why)
            return None
        python = loc.python_path()
        if python is None:
            self._not_run(label, "no Python interpreter was found beside the one this plugin "
                                 "runs on, to run the capture tools with")
            return None
        return loc.capture_file(cap, script_name), python

    def _run_script_probe(self, script_name, label):
        ready = self._capture_ready(label, script_name)
        if ready is None:
            return
        script, python = ready
        out = _os.path.join(self._results_dir(),
                            f"{label}-{indigo.server.version.rsplit('.', 1)[0]}.json")
        self.logger.info("probes started")
        try:
            res = subprocess.run([python, script, out],
                                 capture_output=True, encoding="utf-8", errors="replace",
                                 timeout=600, env={"HOME": _os.path.expanduser("~"),
                                                   "PATH": "/usr/bin:/bin"})
            summary = {"rc": res.returncode, "stdout": res.stdout.strip()[-300:],
                       "stderr": res.stderr.strip()[-600:]}
        except Exception as exc:
            summary = {"failed": f"{type(exc).__name__}: {exc}"}
        self._script_done(label, summary, out)

    def runHttpProbesAction(self, *args, **kwargs):
        """HTTP API probes. They must run as a separate process: a request made from
        inside a web-server dispatch queues behind that dispatch and times out."""
        self._j("runHttpProbesAction")
        if not self._claim_slot({"running": True, "last": None, "started": time.time()}):
            return {"started": False, "reason": "already running"}
        threading.Thread(target=self._run_http_probes, name="conformance-http-probes",
                         daemon=True).start()
        return {"started": True}

    def _run_http_probes(self):
        ready = self._capture_ready("http", "http_probes.py")
        if ready is None:
            return
        script, python = ready
        out = _os.path.join(self._results_dir(),
                            f"http-{indigo.server.version.rsplit('.', 1)[0]}.json")
        # A log watcher may excuse the Web Server's refusals of these deliberately bad
        # commands only when this line precedes them.
        self.logger.info("probes started")
        folder = var_id = None
        summary = None
        try:
            folder = indigo.variables.folder.create(f"{PROBE_PREFIX}_http").id
            var_id = indigo.variable.create(f"{PROBE_PREFIX}_http", value="start",
                                            folder=folder).id
            any_dev = next(iter(indigo.devices)).id
            # The host's environment is nearly empty and decodes as ASCII; pass both.
            res = subprocess.run([python, script, str(var_id), str(any_dev), out],
                                 capture_output=True, encoding="utf-8", errors="replace",
                                 timeout=300, env={"HOME": _os.path.expanduser("~"),
                                                   "PATH": "/usr/bin:/bin"})
            summary = {"rc": res.returncode, "stdout": res.stdout.strip()[-300:],
                       "stderr": res.stderr.strip()[-600:]}
        except Exception as exc:
            summary = {"failed": f"{type(exc).__name__}: {exc}"}
        finally:
            for fn, arg in ((indigo.variable.delete, var_id),
                            (indigo.variables.folder.delete, folder)):
                if arg is not None:
                    try:
                        fn(arg)
                    except Exception as exc:
                        summary = dict(summary or {}, cleanup=str(exc))
            self._script_done("http", summary, out)

    # --------------------------------------------------------
    # Edit probes (edit_probes.py). Results go to the data folder,
    # plugin-recordings/edit-probes-<date>_<time>.json, private like the journal beside it.
    # --------------------------------------------------------

    def runEditProbesAction(self, action=None, dev=None, callerWaitingForResult=None):
        """Hidden action runEditProbes. Optional props: only = "P-T1,P-S2" to run a subset,
        restart = "false" to leave out P-T9 (which restarts this plugin)."""
        props = getattr(action, "props", None) or {}
        only = str(props.get("only", "") or "")
        restart = str(props.get("restart", "true")).strip().lower() not in ("false", "0", "no")
        self._j("runEditProbesAction", only=only, restart=restart)
        return self._start_edit_job("run", only=only, restart=restart)

    def runEditProbesMenu(self, valuesDict=None, typeId=None):
        self._start_edit_job("run", only="", restart=True)

    def makeEditFixturesMenu(self, valuesDict=None, typeId=None):
        self._start_edit_job("fixtures")

    def cleanupEditProbesAction(self, action=None, dev=None, callerWaitingForResult=None):
        """Hidden action cleanupEditProbes: delete every zzConformanceProbe_edit... object and
        folder (with props fixtures = "true", the hand-made fixtures too)."""
        props = getattr(action, "props", None) or {}
        fixtures = str(props.get("fixtures", "false")).strip().lower() in ("true", "1", "yes")
        self._j("cleanupEditProbesAction", fixtures=fixtures)
        return self._start_edit_job("cleanup", fixtures=fixtures)

    def cleanupEditProbesMenu(self, valuesDict=None, typeId=None):
        self._start_edit_job("cleanup", fixtures=False)

    def cleanupEditFixturesMenu(self, valuesDict=None, typeId=None):
        """Leftovers AND every zzConformanceProbe_fixture... object: for after the database
        check has read the holders a run kept (the hand work has to be done again)."""
        self._start_edit_job("cleanup", fixtures=True)

    def _edit_module(self):
        """edit_probes, reloaded so a changed file takes effect without a plugin restart, and
        given the database reader from the capture tools folder ("" when none is set). A
        method, so the tests can hand the jobs a module of their own."""
        import importlib
        import edit_probes
        mod = importlib.reload(edit_probes)
        mod.INDIDB_PY = loc.capture_file(self._capture(), "indidb.py")
        return mod

    def _probes_module(self):
        """probes_plugin, reloaded as edit_probes is."""
        import importlib
        import probes_plugin
        return importlib.reload(probes_plugin)

    def _claim_slot(self, state):
        """Take the one probe-job slot: True and the state set, or False when a job runs."""
        with self._job_lock:
            if self.probe_state.get("running"):
                return False
            self.probe_state = state
            return True

    def _end_job(self, state):
        """A probe job's last act: record how it ended, then start the job that was waiting
        for the slot, if any."""
        with self._job_lock:
            self.probe_state = state
            nxt = self._queued_jobs.pop(0) if self._queued_jobs else None
        if nxt is not None:
            what, fn = nxt
            self._j("job_dequeued", job=what)
            try:
                fn()
            except Exception as exc:
                self.logger.exception(exc)

    def _queue_job(self, what, fn):
        """Run fn when the probe job now running ends - or now, if it already has."""
        with self._job_lock:
            busy = bool(self.probe_state.get("running"))
            if busy:
                self._queued_jobs.append((what, fn))
        if busy:
            self._j("job_queued", job=what)
        else:
            fn()

    def _start_edit_job(self, job, **kwargs):
        # Every job runs on its own thread: the edits it makes come back as callbacks on the
        # main thread, which must be free to deliver them.
        if not self._claim_slot({"running": True, "last": None, "started": time.time(), "job": job}):
            return {"started": False, "reason": "already running"}
        self._edit_thread = threading.Thread(target=self._run_edit_job, args=(job, kwargs),
                                             name=f"conformance-edit-{job}", daemon=True)
        self._edit_thread.start()
        return {"started": True}

    def _log_edit_summary(self, edit_probes, summary):
        """INFO when the run was clean; WARNING naming what went wrong or was left behind
        when not; then what to do with any holders kept for the database check."""
        problems = edit_probes.problems(summary)
        if problems:
            self.logger.warning(f"edit probes finished with problems: {' | '.join(problems)}. "
                                f"Summary: {summary}")
        else:
            self.logger.info(f"edit probes finished: {summary}")
        line = edit_probes.db_check_instructions(summary)
        if line:
            self.logger.info(line)

    def _run_edit_job(self, job, kwargs):
        summary = None
        try:
            edit_probes = self._edit_module()
            if job == "run":
                # A log watcher may excuse the errors a probe run provokes on purpose only when
                # this line is in the log just before them - keep the wording exactly.
                self.logger.info("probes started")
                summary = edit_probes.run(self, self.rec_dir, only=kwargs.get("only", ""),
                                          restart=kwargs.get("restart", True),
                                          recorder_dir=self.recorder_dir)
                if summary.get("restarting"):
                    self.logger.info("edit probes: P-T9 restarts the plugin now. The run "
                                     "finishes in the new process")
                else:
                    self._log_edit_summary(edit_probes, summary)
            elif job == "fixtures":
                summary = edit_probes.make_fixtures(self)
                self.logger.info(f"edit probe fixtures: made {len(summary['made'])}, "
                                 f"{len(summary['existing'])} already there. Now add by hand:")
                for line in summary["by_hand"]:
                    self.logger.info(f"  {line}")
            elif job == "cleanup":
                self.logger.info("probes started")
                done = (edit_probes.sweep(include_fixtures=kwargs.get("fixtures", False)) +
                        self._probes_module().tidy())
                summary = {"swept": done}
                self.logger.info(f"edit probe leftovers removed: {len(done)} "
                                 f"({'; '.join(done) if done else 'nothing to do'})")
            elif job == "tidy":
                # What a run that died left (a plugin or server stop mid-run): an enabled
                # fixture schedule or trigger, zzConformanceProbe_edit... objects, and what Run
                # Probes makes.
                self.logger.info("probes started")
                done = edit_probes.tidy() + self._probes_module().tidy()
                summary = {"tidied": done}
                self.logger.warning("probe leftovers found at start (what a run that did "
                                    f"not finish leaves) and tidied: {'; '.join(done)}")
        except Exception as exc:
            summary = f"failed: {type(exc).__name__}: {exc}"
            self.logger.exception(exc)
        self._end_job({"running": False, "last": summary, "job": job})

    def _resume_edit_probes(self):
        """Called at the end of startup(): when an edit-probe run restarted this plugin
        (P-T9), finish it here, on a worker thread, once the new process has settled. With
        no run to finish, tidy what a run that died left, if anything."""
        try:
            edit_probes = self._edit_module()
            pending = edit_probes.read_pending(self.rec_dir)
        except Exception as exc:
            self._j("edit_resume_failed", error=f"{type(exc).__name__}: {exc}")
            return
        if not pending:
            try:
                todo = edit_probes.tidy(dry_run=True) + self._probes_module().tidy(dry_run=True)
            except Exception as exc:
                self._j("edit_tidy_failed", error=f"{type(exc).__name__}: {exc}")
                return
            if todo:
                self._j("edit_tidy", todo=todo)
                self._start_edit_job("tidy")
            return
        self._j("edit_resume", t_restart=pending.get("t_restart"))
        self.probe_state = {"running": True, "last": None, "started": time.time(),
                            "job": "resume"}

        def resume():
            summary = None
            try:
                # The run's second half: cleanup and the feed read happen here, so the
                # excuse window has to start again in this process.
                self.logger.info("probes started")
                summary = edit_probes.resume_pending(self, self.rec_dir, pending,
                                                     recorder_dir=self.recorder_dir)
                self._log_edit_summary(edit_probes, summary)
            except Exception as exc:
                self.logger.exception(exc)
                reason = f"{type(exc).__name__}: {exc}"
                try:
                    # Rebuild the run from what the old process saved and clean up as it
                    # would have, the fixtures it used included.
                    summary = edit_probes.abandon_pending(self, self.rec_dir, pending, reason,
                                                          recorder_dir=self.recorder_dir)
                    self._log_edit_summary(edit_probes, summary)
                except Exception as exc2:
                    summary = f"failed: {reason}; clean-up failed: {type(exc2).__name__}: {exc2}"
                    self.logger.exception(exc2)
                    try:
                        _os.remove(edit_probes.pending_path(self.rec_dir))
                    except OSError:
                        pass
            self._end_job({"running": False, "last": summary, "job": "resume"})
        self._edit_thread = threading.Thread(target=resume, name="conformance-edit-resume",
                                             daemon=True)
        self._edit_thread.start()

    # --------------------------------------------------------
    # Automation probes (probe C5; automation_runner.py and the capture tools'
    # capture/automation_probes.py). Results go to the data folder,
    # plugin-recordings/automation-probes-<date>_<time>.json, private like the journal.
    # --------------------------------------------------------

    def runAutomationProbesAction(self, action=None, dev=None, callerWaitingForResult=None):
        """Hidden action runAutomationProbes. Optional prop restart = "false" leaves out the
        plugin.restart of Conformance itself (the run's last probe)."""
        props = getattr(action, "props", None) or {}
        restart = str(props.get("restart", "true")).strip().lower() not in ("false", "0", "no")
        self._j("runAutomationProbesAction", restart=restart)
        return self._start_automation_job("run", restart=restart)

    def runAutomationProbesMenu(self, valuesDict=None, typeId=None):
        self._start_automation_job("run", restart=True)

    def markZWaveStickSessionMenu(self, valuesDict=None, typeId=None):
        """One line under this plugin's name and nothing else. Work on a Z-Wave stick outside
        Indigo writes nothing to Indigo's log, so this line is what a log watcher can explain
        Indigo's Z-Wave interface complaints by, for a while after it. Alone on purpose: a
        watcher may fold lines of one source written together into one record and match the
        line whole, so the words are kept exactly."""
        self.logger.info(ZWAVE_STICK_SESSION)

    # --------------------------------------------------------
    # Probe C21 (c21.py, and the guide's Probe C21 page). Five menu items and five actions of the same names,
    # so the steps can also run from an action group. C21 1 has a dialog (the action has the
    # same fields as settings) where the devices it may touch are chosen; nothing is chosen
    # for anyone. Each answers at once: steps 2 and 3 run on their own thread. None of them
    # raises into Indigo.
    # --------------------------------------------------------

    def _c21(self, method, *args):
        try:
            return getattr(self.c21, method)(*args)
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
            self.logger.warning(f"C21 {method} failed: {reason}")
            return {"started": False, "reason": reason}

    @staticmethod
    def _c21_choice(values):
        """The dialog's two values: the dimmer or relay's id and the plug's (or "none")."""
        def get(key):
            try:
                return values[key]
            except Exception:
                return ""
        return get(c21.SENDER_FIELD), get(c21.PLUG_FIELD)

    @staticmethod
    def _errors_dict(errors):
        out = indigo.Dict()
        for key, text in errors.items():
            out[key] = text
        return out

    def c21StartMenu(self, valuesDict=None, typeId=None):
        """C21 1's dialog: closes when the run opens; stays open naming the field when the
        choice cannot be used. Other refusals close it with a Warning saying why."""
        res = self._c21("start", *self._c21_choice(valuesDict or {}))
        errors = res.get("errors") if isinstance(res, dict) else None
        if errors:
            return False, valuesDict, self._errors_dict(errors)
        return True

    def c21StartAction(self, action=None, dev=None, callerWaitingForResult=None):
        props = getattr(action, "props", None) or {}
        return self._c21("start", *self._c21_choice(props))

    def validateActionConfigUi(self, valuesDict, typeId, devId):
        """The C21 1 action's settings are checked as the menu's dialog is; every other action
        has no settings."""
        if typeId == "c21Start":
            try:
                _devices, errors = self.c21.check_choice(*self._c21_choice(valuesDict))
            except Exception as exc:
                errors = {c21.SENDER_FIELD: f"could not be checked ({type(exc).__name__})"}
            if errors:
                return False, valuesDict, self._errors_dict(errors)
        return True, valuesDict

    def c21SenderList(self, filter="", valuesDict=None, typeId="", targetId=0):
        try:
            return self.c21.sender_list()
        except Exception:
            return []

    def c21PlugList(self, filter="", valuesDict=None, typeId="", targetId=0):
        try:
            return self.c21.plug_list()
        except Exception:
            return [(c21.NO_PLUG, "- none: skip the meter reset -")]

    def c21DisabledMenu(self, valuesDict=None, typeId=None):
        self._c21("step_disabled")

    def c21DisabledAction(self, action=None, dev=None, callerWaitingForResult=None):
        return self._c21("step_disabled")

    def c21EnabledMenu(self, valuesDict=None, typeId=None):
        self._c21("step_enabled")

    def c21EnabledAction(self, action=None, dev=None, callerWaitingForResult=None):
        return self._c21("step_enabled")

    def c21RestartMenu(self, valuesDict=None, typeId=None):
        self._c21("before_restart")

    def c21RestartAction(self, action=None, dev=None, callerWaitingForResult=None):
        return self._c21("before_restart")

    def c21FinishMenu(self, valuesDict=None, typeId=None):
        self._c21("finish")

    def c21FinishAction(self, action=None, dev=None, callerWaitingForResult=None):
        return self._c21("finish")

    def automationEchoAction(self, action, dev=None, callerWaitingForResult=None, event_data=None):
        """Hidden action automationEcho, for plugin.executeAction over the HTTP API (U14, U7):
        the documented signature with event_data, journalled with everything it was handed.
        Props: probe (a label), sleep (seconds, at most 3), ret = dict (the default),
        indigodict, none or string. Returns a dict that names itself, so a reply that carries
        the return value can be told from one that does not. It never raises on purpose: the
        traceback Indigo would log comes from this plugin, which a log watcher has no reason
        to excuse, so it would be reported as a fault."""
        props = getattr(action, "props", None)
        try:
            get = props.get
            get("probe")
        except Exception:
            get = (lambda key, default=None: default)
        seq = self._j("automationEchoAction", props=rc.to_plain(props),
                      props_type=type(props).__name__, dev=None if dev is None else str(dev),
                      callerWaitingForResult=rc.to_plain(callerWaitingForResult),
                      event_data=rc.to_plain(event_data),
                      event_data_type=type(event_data).__name__,
                      action_class=type(action).__name__)
        try:
            time.sleep(min(max(float(get("sleep", 0) or 0), 0.0), 3.0))
        except (TypeError, ValueError):
            pass
        source = ""
        try:
            source = str(event_data["source"]) if event_data is not None else ""
        except Exception:
            source = ""
        reply = {"zzConformanceProbe": "automationEcho", "probe": str(get("probe", "") or ""),
                 "seq": seq, "callerWaitingForResult": bool(callerWaitingForResult),
                 "eventDataSource": source}
        ret = str(get("ret", "dict") or "dict")
        if ret == "none":
            return None
        if ret == "string":
            return "zzConformanceProbe automationEcho"
        if ret == "indigodict":
            return indigo.Dict(reply)
        return reply

    def _automation_module(self):
        """automation_runner, reloaded so a changed file takes effect without a restart, and
        given the capture tools folder and the Python to run them with. A method, so the
        tests can hand the jobs a module of their own."""
        import importlib
        import automation_runner
        mod = importlib.reload(automation_runner)
        mod.configure(self._capture(), loc.python_path())
        return mod

    def _start_automation_job(self, job, **kwargs):
        # On its own thread, like the edit jobs: the callbacks the probes provoke (and the
        # automationEcho calls) arrive on the main thread, which must stay free.
        if not self._claim_slot({"running": True, "last": None, "started": time.time(),
                                 "job": f"automation-{job}"}):
            return {"started": False, "reason": "already running"}
        self._automation_thread = threading.Thread(target=self._run_automation_job,
                                                   args=(job, kwargs),
                                                   name=f"conformance-automation-{job}",
                                                   daemon=True)
        self._automation_thread.start()
        return {"started": True}

    def _log_automation_summary(self, runner, summary, results=None):
        """INFO when the run was clean, WARNING naming the trouble when not; then one line per
        hand-built object the run could not use, saying what to do."""
        problems = runner.problems(summary)
        if problems:
            self.logger.warning(f"automation probes finished with problems: {' | '.join(problems)}. "
                                f"Summary: {summary}")
        else:
            self.logger.info(f"automation probes finished: {summary}")
        for key, text in sorted(((results or {}).get("needs_client") or {}).items()):
            self.logger.info(f"  needs client ({key}): {text}")

    def _run_automation_job(self, job, kwargs):
        summary = None
        try:
            runner = self._automation_module()
            # A log watcher may excuse the errors these probes provoke on purpose only when
            # this line is in the log just before them - keep the wording exactly.
            self.logger.info("probes started")
            if job == "run":
                summary = runner.run(self, self.rec_dir, restart=kwargs.get("restart", True))
                self._log_automation_summary(runner, summary, _read_json(summary.get("results")))
            elif job == "tidy":
                done = runner.tidy()
                summary = {"tidied": done}
                self.logger.warning("automation-probe leftovers found at start (what a run that "
                                    f"did not finish leaves) and tidied: {'; '.join(done)}")
        except Exception as exc:
            summary = f"failed: {type(exc).__name__}: {exc}"
            self.logger.exception(exc)
        self._end_job({"running": False, "last": summary, "job": f"automation-{job}"})

    def _resume_automation_probes(self):
        """Called at the end of startup(), after _resume_edit_probes: when an automation run
        restarted this plugin, finish it here, on a worker thread. With none to finish, tidy
        what a run that died left. Either waits for an edit-probe job that start-up already
        began; an enabled stealth trigger cannot wait (it runs at the next server start), so
        it is disabled at once."""
        try:
            runner = self._automation_module()
            pending = runner.read_pending(self.rec_dir)
        except Exception as exc:
            self._j("automation_resume_failed", error=f"{type(exc).__name__}: {exc}")
            return
        if not pending:
            try:
                gone = runner.remove_working_files(self.rec_dir)
                if gone:
                    self._j("automation_files_removed", files=gone)
                todo = runner.tidy(dry_run=True)
            except Exception as exc:
                self._j("automation_tidy_failed", error=f"{type(exc).__name__}: {exc}")
                return
            if not todo:
                return
            self._j("automation_tidy", todo=todo)
            if self._start_automation_job("tidy").get("started"):
                return
            try:
                done = runner.make_safe(also_own=True)
            except Exception as exc:
                done = [f"failed: {type(exc).__name__}: {exc}"]
            self.logger.warning("automation-probe leftovers found at start, while another probe "
                                "job runs: the tidy waits for it to end. Disabled now: "
                                f"{'; '.join(done) if done else 'nothing was enabled'}")
            self._queue_job("automation-tidy", self._automation_tidy_turn)
            return
        self._j("automation_resume", t_restart=pending.get("t_restart"))
        if self.probe_state.get("running"):
            self.logger.info("automation probes: the run that restarted this plugin finishes "
                             "when the probe job now running ends")
        self._queue_job("automation-resume",
                        lambda: self._begin_automation_resume(runner, pending))

    def _automation_tidy_turn(self):
        """The waiting tidy's turn; when another job took the slot first, it waits again."""
        if not self._start_automation_job("tidy").get("started"):
            self._queue_job("automation-tidy", self._automation_tidy_turn)

    def _begin_automation_resume(self, runner, pending):
        """The resume's thread, once the slot is free (see _resume_automation_probes)."""
        if not self._claim_slot({"running": True, "last": None, "started": time.time(),
                                 "job": "automation-resume"}):
            self._queue_job("automation-resume",
                            lambda: self._begin_automation_resume(runner, pending))
            return

        def resume():
            summary = None
            try:
                # The run's last part (the restart's record, cleanup) happens here, so the
                # excuse window has to start again in this process.
                self.logger.info("probes started")
                summary = runner.resume_pending(self, self.rec_dir, pending)
            except Exception as exc:
                self.logger.exception(exc)
                reason = f"{type(exc).__name__}: {exc}"
                try:
                    summary = runner.abandon_pending(self, self.rec_dir, pending, reason)
                except Exception as exc2:
                    summary = f"failed: {reason}; clean-up failed: {type(exc2).__name__}: {exc2}"
                    self.logger.exception(exc2)
                    try:
                        _os.remove(runner.pending_path(self.rec_dir))
                    except OSError:
                        pass
            if isinstance(summary, dict):
                self._log_automation_summary(runner, summary, _read_json(summary.get("results")))
            self._end_job({"running": False, "last": summary, "job": "automation-resume"})
        self._automation_thread = threading.Thread(target=resume,
                                                   name="conformance-automation-resume",
                                                   daemon=True)
        self._automation_thread.start()

    # --------------------------------------------------------
    # Menu handlers
    # --------------------------------------------------------

    def showPluginInfo(self, valuesDict=None, typeId=None):
        if log_startup_banner:
            record, days, mask, _problem = self._settings()
            trouble = self._trouble
            log_startup_banner(self.pluginId, self.pluginDisplayName, self.pluginVersion, extras=[
                ("Data folder:", self.rec_dir),
                ("Recording:", ((f"on, keeping {days} days" if days and not self.carried
                                 else "on, keeping every day")
                                + (", masked" if mask else ", unmasked")
                                + (f", but NOT being written ({trouble['why']})" if trouble
                                   else "")) if record else "off"),
                ("Records written:", str(self.writer.count)),
                ("Capture tools:", self._capture() or "none set"),
            ])
        else:
            indigo.server.log(f"{self.pluginDisplayName} v{self.pluginVersion}")
