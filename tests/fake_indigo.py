#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    fake_indigo.py
# Description: Test helper (not a test): a small stand-in for the `indigo` module, enough to
#              run the Conformance plugin's edit probes and its callbacks with no Indigo. It is
#              STRICT: it carries only names the real module has (test_fake_is_strict checks
#              every one against data/surface), so code that names something Indigo lacks
#              fails here as it would live. It is not a model of Indigo's behaviour - where
#              Indigo's answer is what the probes are FOR (what a folder delete does to its
#              members, whether a cascade happens) it does something simple and says so.
#              It records every change it is asked to make, so a test can prove no probe
#              touched an object that is not a probe object.
#              1.1: the action steps and conditions a person builds in the client are held in
#              Store.structure and written, with every object, to a saved database file in
#              Indigo's own format (getDbFilePath), as the server's periodic save would.
#              1.2: Store.structure may also carry "fields", top-level keys of the stored
#              object (Class, Stealth, Enabled), for the automation probes' checks.
#              1.3: an Updated notification carries the diff of what changed, in the
#              plugin's journal shape ([op, path, old, new]), as the plugin records it.
#              1.4 (probe C21): indigo.zwave with its ten surface methods, indigo.device's
#              ping, beep and resetEnergyAccumTotal, kProtocol.ZWave and
#              server.getInstallFolderPath. The Z-Wave side is a script, not a radio: a test
#              sets _enabled and _radio (what a call answers, and which frames it hands the
#              plugin) and reads _calls. Every control a test sets starts with "_", so the
#              strictness check passes over it.
#              1.5 (Conformance 0.2.0): indigo.DimmerDevice and indigo.RelayDevice, so a test
#              can make a device of either class (Store.add(..., cls=...)) for C21's device
#              lists and checks; every other stored object is still a plain Elem.
#              Public copy: the saved-database writer (write_db, getDbFilePath with a path
#              set) needs the capture tools' indidb.py, which is not published here, so it
#              is loaded only when asked for and refuses plainly when it is not there.
# Author:      CliveS & Claude Opus 5.5
# Date:        07-10-2026 17:10 BST; 07-10-2026 18:15 BST; 08-10-2026 22:45 BST;
#              09-10-2026 00:05 BST; 19-11-2026 10:10 GMT indigo.zwave and the device commands;
#              20-11-2026 GMT DimmerDevice and RelayDevice
# Version:     1.5

import copy
import importlib.util
import itertools
import os
import time
import types

_INDIDB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "capture", "indidb.py")
_LOADED = {}


def _indidb():
    """The capture tools' database reader and writer, loaded the first time it is needed."""
    if "mod" not in _LOADED:
        if not os.path.isfile(_INDIDB):
            raise RuntimeError("the saved-database writer needs capture/indidb.py from the "
                               "capture tools, which this repo does not hold")
        spec = importlib.util.spec_from_file_location("indidb_for_fake", _INDIDB)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _LOADED["mod"] = mod
    return _LOADED["mod"]

KINDS = ("devices", "variables", "triggers", "schedules", "actionGroups", "controlPages")
SINGULAR = {"devices": "device", "variables": "variable", "triggers": "trigger",
            "schedules": "schedule", "actionGroups": "actionGroup",
            "controlPages": "controlPage"}
FEED_OF = {"devices": "device", "variables": "variable", "triggers": "trigger",
           "schedules": "schedule", "actionGroups": "action", "controlPages": "page"}


class Elem:
    """A stored object. Reads hand out copies; replaceOnServer writes a copy back."""

    def __init__(self, store, kind, oid, name, folderId=0, **attrs):
        self._store = store
        self._kind = kind
        self.id = oid
        self.name = name
        self.folderId = folderId
        self.enabled = True
        self.remoteDisplay = True
        self.description = ""
        self.pluginProps = {}
        for key, val in attrs.items():
            setattr(self, key, val)

    def _fields(self):
        return {k: v for k, v in vars(self).items() if not k.startswith("_")}

    def keys(self):
        return list(self._fields())

    def __getitem__(self, key):
        return self._fields()[key]

    def replaceOnServer(self):
        self._store.replace(self)

    def replacePluginPropsOnServer(self, props):
        self._store.change(self._kind, self.id, pluginProps=dict(props))

    def refreshFromServer(self):
        fresh = self._store.get(self._kind, self.id)
        self.__dict__.update(fresh.__dict__)


class DimmerDevice(Elem):
    """A stored device of Indigo's dimmer class (isinstance(dev, indigo.DimmerDevice))."""


class RelayDevice(Elem):
    """A stored device of Indigo's relay class (isinstance(dev, indigo.RelayDevice))."""


class Folder:
    def __init__(self, store, kind, fid, name):
        self._store, self._kind = store, kind
        self.id, self.name, self.remoteDisplay = fid, name, True

    def replaceOnServer(self):
        self._store.rename_folder(self._kind, self.id, self.name)


class Store:
    def __init__(self, hook=None, feed=None, db_path=None):
        self.objs = {kind: {} for kind in KINDS}
        self.folders = {kind: {} for kind in KINDS}
        self.ops = []          # (op, kind, id): every change asked for
        self.created = []      # (kind, id, name, folderId, by)
        self.names = {}        # id -> name at creation (also for deleted objects)
        self.refs = {}         # (kind, id) -> [(holder kind, holder id)] - hand-built steps
        # (kind, id) -> {"steps": [...], "conditions": [...], "logic": 0|1, "fields": {...}}:
        # what a person built in the client ("fields": top-level stored keys such as Class).
        # Nothing here removes or rewrites it when what it names is deleted - whether Indigo
        # does is what the probes and the database check find out.
        self.structure = {}
        self.db_path = db_path
        self.db_frozen = False  # True: getDbFilePath stops re-saving (a save that lags)
        self._ids = itertools.count(1001)
        self._hidden = itertools.count(1)
        self.hook = hook or (lambda *a, **k: None)
        self.feed = feed or (lambda *a, **k: None)
        self.install_folder = "/nonexistent/zzConformanceProbe-Indigo"
        self.zwave_radio = None   # set by make_module: the ZWaveCmds the device commands use

    # -- helpers ---------------------------------------------------------------------

    def _id(self, ref):
        return ref.id if hasattr(ref, "id") else int(ref)

    def _notify(self, kind, what, elem, **extra):
        snap = {k: v for k, v in elem._fields().items()}
        self.hook(f"{SINGULAR[kind]}{what}", id=elem.id, obj={"name": elem.name, **snap}, **extra)
        self.feed(kind, what, elem)

    def add(self, kind, name, folder=None, by="probe", cls=None, **attrs):
        if any(o.name == name for o in self.objs[kind].values()):
            raise ValueError("NameNotUniqueError")
        fid = self._id(folder) if folder not in (None, 0) else 0
        elem = (cls or Elem)(self, kind, next(self._ids), name, fid, **attrs)
        self.objs[kind][elem.id] = elem
        self.names[elem.id] = name
        self.created.append((kind, elem.id, name, fid, by))
        self.ops.append(("create", kind, elem.id))
        self._notify(kind, "Created", elem)
        return copy.copy(elem)

    def get(self, kind, oid):
        oid = self._id(oid)
        if oid not in self.objs[kind]:
            raise KeyError(f"key id {oid} not found in database")
        return copy.copy(self.objs[kind][oid])

    def require(self, kind, ref):
        oid = self._id(ref)
        if oid not in self.objs[kind]:
            raise ValueError(f"ElementNotFoundError -- could not find element ID {oid}")
        return self.objs[kind][oid]

    def change(self, kind, ref, op="update", **fields):
        elem = self.require(kind, ref)
        self.ops.append((op, kind, elem.id))
        diff = []
        for key, val in fields.items():
            old = getattr(elem, key, None)
            if old != val:
                diff.append(["change", key, old, val])
            setattr(elem, key, val)
        self._notify(kind, "Updated", elem, diff=diff)

    def replace(self, copy_elem):
        self.change(copy_elem._kind, copy_elem.id, op="replace",
                    **{k: v for k, v in copy_elem._fields().items() if k != "id"})
        if "name" in copy_elem._fields():
            self.names.setdefault(copy_elem.id, copy_elem.name)

    def delete(self, kind, ref):
        elem = self.require(kind, ref)
        self.ops.append(("delete", kind, elem.id))
        del self.objs[kind][elem.id]
        self._notify(kind, "Deleted", elem)

    def touch(self, op, kind, ref):
        elem = self.require(kind, ref)
        self.ops.append((op, kind, elem.id))
        return elem

    def deps(self, kind, ref):
        oid = self._id(ref)
        out = {k: [] for k in ("actionGroups", "controlPages", "devices", "schedules",
                               "triggers", "variables")}
        for hkind, hid in self.refs.get((kind, oid), []):
            if hid in self.objs[hkind]:
                out[hkind].append({"ID": hid, "Name": self.objs[hkind][hid].name})
        for trig in self.objs["triggers"].values():
            if getattr(trig, "variableId", None) == oid or getattr(trig, "deviceId", None) == oid:
                out["triggers"].append({"ID": trig.id, "Name": trig.name})
        return out

    def device_cmd(self, name, ref, **kwargs):
        elem = self.require("devices", ref)
        self.ops.append((name, "devices", elem.id))
        zw = self.zwave_radio
        if zw is not None:
            zw._calls.append((name, dict(kwargs, device=elem.id)))
            if zw._radio is not None:
                return zw._radio(name, dict(kwargs, device=elem.id))
        return None

    def hidden_schedule(self):
        """What a delayed command leaves behind: Indigo's own hidden schedule, made and
        removed by the server, not by a probe."""
        elem = self.add("schedules", f"_delayed_action_{next(self._hidden)}", by="server")
        self.delete("schedules", elem.id)

    # -- the saved database ------------------------------------------------------------

    def write_db(self, path):
        """Write every object, folder and hand-built step or condition to path in the
        .indiDb format (only the keys the probes and the checks read)."""
        tags = {"devices": "Device", "variables": "Variable", "triggers": "Trigger",
                "schedules": "TDTrigger", "actionGroups": "ActionGroup",
                "controlPages": "ControlPage"}
        indidb = _indidb()
        db = {}
        for kind in KINDS:
            items = []
            for elem in self.objs[kind].values():
                item = {"ID": elem.id, "Name": elem.name, "FolderID": elem.folderId}
                built = self.structure.get((kind, elem.id)) or {}
                item.update(built.get("fields") or {})
                steps = [("Action", dict(step)) for step in built.get("steps", [])]
                conds = [("Condition", dict(c)) for c in built.get("conditions", [])]
                if kind == "actionGroups":
                    item["ActionSteps"] = steps
                elif kind in ("triggers", "schedules"):
                    item["ActionGroup"] = {"ActionSteps": steps}
                    item["Condition"] = {"Type": 100 if conds else 0,
                                         "ConditionList": {"Logic": built.get("logic", 1),
                                                           "Conditions": conds}}
                items.append((tags[kind], item))
            db[indidb.LISTS[kind]] = items
            db[indidb.FOLDER_LISTS[kind]] = [("Folder", {"ID": f.id, "Name": f.name})
                                             for f in self.folders[kind].values()]
        indidb.dump(path, "Database", db)

    # -- folders ---------------------------------------------------------------------

    def add_folder(self, kind, name, by="probe"):
        if any(f.name == name for f in self.folders[kind].values()):
            raise ValueError("NameNotUniqueError")
        folder = Folder(self, kind, next(self._ids), name)
        self.folders[kind][folder.id] = folder
        self.names[folder.id] = name
        self.created.append((f"{kind}.folders", folder.id, name, 0, by))
        self.ops.append(("create", f"{kind}.folders", folder.id))
        return copy.copy(folder)

    def delete_folder(self, kind, ref, deleteAllChildren=False):
        fid = self._id(ref)
        if fid not in self.folders[kind]:
            raise ValueError(f"ElementNotFoundError -- could not find folder ID {fid}")
        self.ops.append(("delete", f"{kind}.folders", fid))
        for elem in list(self.objs[kind].values()):
            if elem.folderId == fid:
                if deleteAllChildren:
                    self.delete(kind, elem.id)
                else:              # what Indigo really does is P-F1's question
                    self.change(kind, elem.id, op="refolder", folderId=0)
        del self.folders[kind][fid]

    def rename_folder(self, kind, fid, name):
        self.ops.append(("rename", f"{kind}.folders", fid))
        self.folders[kind][fid].name = name

    def folder_display(self, kind, ref, value):
        fid = self._id(ref)
        self.ops.append(("display", f"{kind}.folders", fid))
        self.folders[kind][fid].remoteDisplay = bool(value)


# ------------------------------------------------------------------------------------------
# The module surface
# ------------------------------------------------------------------------------------------

class FolderCmds:
    def __init__(self, store, kind):
        self._s, self._k = store, kind

    def create(self, name):
        return self._s.add_folder(self._k, name)

    def delete(self, elem, deleteAllChildren=False):
        self._s.delete_folder(self._k, elem, deleteAllChildren)

    def displayInRemoteUI(self, elem, value):
        self._s.folder_display(self._k, elem, value)


class FolderList:
    def __init__(self, store, kind):
        self._s, self._k = store, kind

    def __iter__(self):
        return iter([copy.copy(f) for f in self._s.folders[self._k].values()])

    def __getitem__(self, fid):
        if fid not in self._s.folders[self._k]:
            raise KeyError(f"key id {fid} not found in database")
        return copy.copy(self._s.folders[self._k][fid])

    def __contains__(self, ref):
        return any(ref in (f.id, f.name) for f in self._s.folders[self._k].values())

    def subscribeToChanges(self):
        return None


class ObjList:
    def __init__(self, store, kind):
        self._s, self._k = store, kind
        self.folder = FolderCmds(store, kind)
        self.folders = FolderList(store, kind)

    def __iter__(self):
        return iter([copy.copy(o) for o in self._s.objs[self._k].values()])

    def iter(self, filter=""):
        return iter(self)

    def __getitem__(self, oid):
        if isinstance(oid, str):        # Indigo looks a name up too
            for obj in self._s.objs[self._k].values():
                if obj.name == oid:
                    return copy.copy(obj)
            raise KeyError(f"key name {oid} not found in database")
        return self._s.get(self._k, oid)

    def __contains__(self, oid):
        return oid in self._s.objs[self._k]

    def __len__(self):
        return len(self._s.objs[self._k])

    def subscribeToChanges(self):
        return None


class _Cmds:
    _kind = None

    def __init__(self, store):
        self._s = store

    def delete(self, elem):
        self._s.delete(self._kind, elem)

    def moveToFolder(self, elem, value):
        self._s.change(self._kind, elem, op="move", folderId=self._s._id(value))

    def displayInRemoteUI(self, elem, value):
        self._s.change(self._kind, elem, op="display", remoteDisplay=bool(value))

    def getDependencies(self, elem):
        self._s.require(self._kind, elem)
        return self._s.deps(self._kind, elem)


class _Enableable(_Cmds):
    def enable(self, elem, value, delay=0, duration=0):
        if delay or duration:
            self._s.require(self._kind, elem)
            self._s.hidden_schedule()
        self._s.change(self._kind, elem, op="enable", enabled=bool(value))

    def execute(self, elem, ignoreConditions=False, **kwargs):
        self._s.touch("execute", self._kind, elem)


class TriggerCmds(_Enableable):
    _kind = "triggers"


class PluginEventCmds(TriggerCmds):
    def create(self, name="", description="", folder=None, pluginId="", pluginTypeId="",
               props=None, configured=True):
        return self._s.add("triggers", name, folder, description=description, pluginId=pluginId,
                           pluginTypeId=pluginTypeId, pluginProps=dict(props or {}),
                           configured=configured)


class DevStateChangeCmds(TriggerCmds):
    def create(self, name="", description="", folder=None):
        return self._s.add("triggers", name, folder, description=description, deviceId=0,
                           stateSelector="", stateChangeType=116, stateValue="")


class VarValueChangeCmds(TriggerCmds):
    def create(self, name="", description="", folder=None):
        return self._s.add("triggers", name, folder, description=description, variableId=0,
                           variableChangeType=6, variableValue="")


class ScheduleCmds(_Enableable):
    _kind = "schedules"

    def create(self, name="", description="", folder=None):
        return self._s.add("schedules", name, folder, description=description,
                           nextExecution=None, timeType=0, dateType=2, absoluteTime=None,
                           randomizeBy=0, suppressLogging=False)


class ActionGroupCmds(_Cmds):
    _kind = "actionGroups"

    def create(self, name="", description="", folder=None):
        return self._s.add("actionGroups", name, folder, description=description)

    def execute(self, elem, event_data=None):
        self._s.touch("execute", "actionGroups", elem)


class VariableCmds(_Cmds):
    _kind = "variables"

    def create(self, name="", value="", folder=None):
        return self._s.add("variables", name, folder, value=value)

    def updateValue(self, elem, value):
        self._s.change("variables", elem, op="value", value=value)


class DeviceCmds(_Cmds):
    _kind = "devices"

    def create(self, protocol, name="", description="", folder=None, address=None,
               deviceTypeId="", pluginId="", props=None, configured=True):
        return self._s.add("devices", name, folder, deviceTypeId=deviceTypeId,
                           pluginProps=dict(props or {}), configured=configured)

    def delete(self, elem, autoDeleteSiblingDevices=True):
        self._s.delete("devices", elem)

    def enable(self, elem, value, delay=0, duration=0):
        self._s.change("devices", elem, op="enable", enabled=bool(value))

    # The commands C21 sends to a device: each recorded in ops and passed to the Z-Wave
    # script (Store.zwave_radio), which answers for the radio.

    def ping(self, elem, suppressLogging=False):
        return self._s.device_cmd("ping", elem)

    def beep(self, device, suppressLogging=False):
        return self._s.device_cmd("beep", device)

    def resetEnergyAccumTotal(self, device, suppressLogging=False, updateStatesOnly=False):
        return self._s.device_cmd("resetEnergyAccumTotal", device,
                                  updateStatesOnly=updateStatesOnly)


class ZWaveCmds:
    """indigo.zwave: the ten methods the surface lists, no more. _enabled is a bool or a
    callable; _radio(name, kwargs) answers each sender (return a value, raise, or call the
    plugin's zwaveCommandReceived first); _calls records (name, kwargs) in order."""

    def __init__(self, store):
        self._s = store
        self._enabled = True
        self._calls = []
        self._radio = None
        self._subscribed = []

    def _send(self, name, **kwargs):
        self._calls.append((name, kwargs))
        self._s.ops.append((name, "zwave", kwargs.get("nodeId") or
                            getattr(kwargs.get("device"), "id", kwargs.get("device"))))
        if self._radio is not None:
            return self._radio(name, kwargs)
        return None

    def isEnabled(self):
        return self._enabled() if callable(self._enabled) else self._enabled

    def subscribeToIncoming(self):
        self._subscribed.append("in")

    def subscribeToOutgoing(self):
        self._subscribed.append("out")

    def sendRaw(self, device=None, nodeId=None, endpoint=None, cmdBytes=None, sendMode=0,
                waitUntilAck=True):
        return self._send("sendRaw", device=device, nodeId=nodeId, endpoint=endpoint,
                          cmdBytes=cmdBytes, sendMode=sendMode, waitUntilAck=waitUntilAck)

    def sendConfigParm(self, device=None, nodeId=None, endpoint=None, paramIndex=None,
                       paramSize=None, paramValue=None, waitUntilAck=True):
        return self._send("sendConfigParm", device=device, nodeId=nodeId, endpoint=endpoint,
                          paramIndex=paramIndex, paramSize=paramSize, paramValue=paramValue,
                          waitUntilAck=waitUntilAck)

    def enterInclusionMode(self, useEncryption=False, waitUntilAck=True):
        return self._send("enterInclusionMode", useEncryption=useEncryption,
                          waitUntilAck=waitUntilAck)

    def enterExclusionMode(self, waitUntilAck=True):
        return self._send("enterExclusionMode", waitUntilAck=waitUntilAck)

    def exitInclusionExclusionMode(self, waitUntilAck=True):
        return self._send("exitInclusionExclusionMode", waitUntilAck=waitUntilAck)

    def startNetworkOptimize(self, nodeId=None, waitUntilAck=True):
        return self._send("startNetworkOptimize", nodeId=nodeId, waitUntilAck=waitUntilAck)

    def stopNetworkOptimize(self, waitUntilAck=True):
        return self._send("stopNetworkOptimize", waitUntilAck=waitUntilAck)


class PluginInfo:
    def __init__(self, store, plugin_id):
        self._s, self.pluginId = store, plugin_id

    def isEnabled(self):
        return True

    def restart(self, waitUntilDone=True):
        self._s.ops.append(("restart", "plugins", self.pluginId))


class ServerInfo:
    version = "2025.2.0"
    apiVersion = "3.8"

    def __init__(self, store):
        self._s = store

    def waitUntilIdle(self):
        return None

    def getInstallFolderPath(self):
        return self._s.install_folder

    def getDbFilePath(self):
        """The saved database: written now from the current state, as a prompt save would,
        unless the test froze it. With no path set, a path that does not exist."""
        if self._s.db_path is None:
            return "/nonexistent/zzConformanceProbe-fake.indiDb"
        if not self._s.db_frozen:
            self._s.write_db(self._s.db_path)
        return self._s.db_path

    def getPlugin(self, plugin_id):
        return PluginInfo(self._s, plugin_id)

    def log(self, message, level=None, type=None, isError=False):
        return None

    def subscribeToLogBroadcasts(self):
        return None


class FakePluginBase:
    """The parts of indigo.PluginBase the Conformance plugin calls through super(). The
    trigger defaults do what the documentation says they do (official-plugin-dev), so the
    plugin's *_return brackets can be checked: start/stop made INSIDE triggerUpdated land
    between triggerUpdated and triggerUpdated_return."""

    class StopThread(Exception):
        pass

    def __init__(self, pluginId, pluginDisplayName, pluginVersion, pluginPrefs):
        self.pluginId = pluginId
        self.pluginDisplayName = pluginDisplayName
        self.pluginVersion = pluginVersion
        self.pluginPrefs = pluginPrefs
        self.logger = types.SimpleNamespace(info=lambda *a, **k: None,
                                            debug=lambda *a, **k: None,
                                            exception=lambda *a, **k: None)

    def _owns(self, trigger):
        return getattr(trigger, "pluginId", "") == self.pluginId

    def triggerCreated(self, trigger):
        if self._owns(trigger) and trigger.enabled:
            self.triggerStartProcessing(trigger)

    def triggerUpdated(self, origTrigger, newTrigger):
        was = self._owns(origTrigger) and origTrigger.enabled
        now = self._owns(newTrigger) and newTrigger.enabled
        if was and not now:
            self.triggerStopProcessing(origTrigger)
        elif now and not was:
            self.triggerStartProcessing(newTrigger)
        elif was and now and self.didTriggerProcessingPropertyChange(origTrigger, newTrigger):
            self.triggerStopProcessing(origTrigger)
            self.triggerStartProcessing(newTrigger)

    def triggerDeleted(self, trigger):
        if self._owns(trigger):
            self.triggerStopProcessing(trigger)

    def didTriggerProcessingPropertyChange(self, origTrigger, newTrigger):
        return dict(origTrigger.pluginProps) != dict(newTrigger.pluginProps)

    def triggerStartProcessing(self, trigger):
        return None

    def triggerStopProcessing(self, trigger):
        return None

    def getPrefsConfigUiValues(self):
        return self.pluginPrefs

    def getDeviceConfigUiValues(self, pluginProps, typeId, devId):
        return (pluginProps, {})

    def getEventConfigUiValues(self, pluginProps, typeId, eventId):
        return (pluginProps, {})

    def didDeviceCommPropertyChange(self, origDev, newDev):
        return True

    def stopConcurrentThread(self):
        return None

    def sleep(self, seconds):
        return None


def _noop(self, *args, **kwargs):
    return None


for _name in ("deviceCreated", "deviceUpdated", "deviceDeleted", "variableCreated",
              "variableUpdated", "variableDeleted", "scheduleCreated", "scheduleUpdated",
              "scheduleDeleted", "actionGroupCreated", "actionGroupUpdated", "actionGroupDeleted",
              "controlPageCreated", "controlPageUpdated", "controlPageDeleted", "prepareToSleep",
              "wakeUp", "getDeviceStateList", "getDeviceDisplayStateId"):
    setattr(FakePluginBase, _name, _noop)


def make_module(hook=None, feed=None, db_path=None):
    """A fresh stand-in `indigo` module with an empty house, and its store."""
    store = Store(hook, feed, db_path)
    mod = types.ModuleType("indigo")
    mod.server = ServerInfo(store)
    for kind in KINDS:
        setattr(mod, kind, ObjList(store, kind))
    mod.device = DeviceCmds(store)
    mod.variable = VariableCmds(store)
    mod.trigger = TriggerCmds(store)
    mod.pluginEvent = PluginEventCmds(store)
    mod.devStateChange = DevStateChangeCmds(store)
    mod.varValueChange = VarValueChangeCmds(store)
    mod.schedule = ScheduleCmds(store)
    mod.actionGroup = ActionGroupCmds(store)
    mod.zwave = ZWaveCmds(store)
    store.zwave_radio = mod.zwave
    mod.kProtocol = types.SimpleNamespace(Plugin=999, ZWave=500)
    mod.kTimeType = types.SimpleNamespace(Absolute=0, Sunrise=1, Sunset=2, Countdown=3)
    mod.kDateType = types.SimpleNamespace(EveryDay=0, DaysOfWeek=1, Absolute=2)
    mod.kStateChange = types.SimpleNamespace(Changes=116)
    mod.kVarChange = types.SimpleNamespace(Changes=6)
    mod.PluginBase = FakePluginBase
    mod.Dict = dict
    mod.DimmerDevice = DimmerDevice
    mod.RelayDevice = RelayDevice
    return mod, store


def add_house(store):
    """A few objects that are NOT probe objects, one of each kind, some in a house folder.
    A probe that changes any of them has broken the rule."""
    house = {}
    for kind in ("devices", "variables", "triggers", "schedules", "actionGroups"):
        folder = store.add_folder(kind, f"House {kind}", by="house")
        house[kind] = store.add(kind, f"House {SINGULAR[kind]}", folder, by="house").id
        store.add(kind, f"House {SINGULAR[kind]} at root", by="house")
    store.ops.clear()
    return house


def now():
    return time.time()
