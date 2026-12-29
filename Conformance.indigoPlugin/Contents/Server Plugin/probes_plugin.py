#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    probes_plugin.py
# Description: Probes that need a device's OWNER: create probe devices, write their states
#              with every value type, send them actions, fire device-state triggers, change
#              props, disable and delete them - recording each return value, error, the
#              callbacks Indigo makes to the plugin and their order and timing. Runs on its
#              own thread inside the Conformance plugin. Everything it makes is named
#              zzConformanceProbe... and is deleted in a finally block.
# Author:      CliveS & Claude Opus 5.5
# Date:        05-10-2026 14:40 BST; 29-12-2026 only what these probes make is deleted, by exact
#              name, and what a run that died left is tidied first
# Version:     0.2.0

import datetime
import json
import os
import threading
import time
import traceback

import indigo

import recorder_core as rc

PREFIX = "zzConformanceProbe"
SETTLE = 0.8

PROPS = {
    "probeRelay":      {},
    "probeDimmer":     {},
    "probeSensor":     {"SupportsSensorValue": True, "SupportsOnState": True},
    "probeThermostat": {"NumTemperatureInputs": 1, "NumHumidityInputs": 0,
                        "SupportsHeatSetpoint": True, "SupportsCoolSetpoint": False,
                        "SupportsHvacOperationMode": True, "SupportsHvacFanMode": False},
    "probeCustom":     {},
}


def obs(value):
    out = {"type": type(value).__name__}
    if isinstance(value, (bool, int, float, str, type(None))):
        out["value"] = value
    else:
        out["value"] = rc.to_plain(value)
    return out


def attempt(fn):
    try:
        return {"ok": obs(fn())}
    except Exception as exc:
        return {"raised": type(exc).__name__, "msg": str(exc)[:300]}


class Runner:
    def __init__(self, plugin):
        self.plugin     = plugin
        self.devs       = {}
        self.triggers   = []
        self.dev_folder = None
        self.trig_folder = None
        self.results    = {}

    # -- journal helpers -------------------------------------------------------------

    def mark(self):
        return self.plugin.last_seq(), time.time()

    def settle(self, secs=SETTLE):
        indigo.server.waitUntilIdle()
        time.sleep(secs)

    def calls(self, mark, ids=None, skip=("getDeviceStateList", "eventLogLineReceived")):
        """Callbacks since mark that concern our probe devices, in order, timed in ms."""
        seq, t0 = mark
        mine = set(self.devs.values()) if ids is None else set(ids)
        out = []
        for rec in self.plugin.journal_since(seq):
            if rec["cb"] in skip:
                continue
            rid = rec.get("id")
            if rid is not None and rid not in mine:
                continue
            if rid is None and rec["cb"].startswith(("variable", "trigger", "schedule",
                                                      "actionGroup", "controlPage")):
                continue
            item = {"cb": rec["cb"], "ms": round((rec["t"] - t0) * 1000),
                    "thread": "main" if rec["thr"] == "MainThread" else rec["thr"]}
            for k in ("action", "diff", "result", "props_diff", "enabled", "configured"):
                if k in rec:
                    item[k] = rec[k]
            out.append(item)
        return out

    def log_since(self, t0, needle=PREFIX):
        indigo.server.waitUntilIdle()
        out = []
        for e in indigo.server.getEventLogList(returnAsList=True, lineCount=400):
            ts = e.get("TimeStamp")
            stamp = ts.timestamp() if hasattr(ts, "timestamp") else None
            msg = str(e.get("Message", ""))
            if needle in msg and (stamp is None or stamp >= t0 - 0.5):
                out.append({"type": e.get("TypeStr"), "message": msg.replace(PREFIX + "_", "")})
        return out

    def dev(self, type_id):
        return indigo.devices[self.devs[type_id]]

    def state_view(self, dev):
        return {k: obs(v) for k, v in sorted(dev.states.items())}


# -------------------------------------------------------------------------------------
# Probes
# -------------------------------------------------------------------------------------

def p_create(r):
    out = {}
    for type_id, props in PROPS.items():
        m = r.mark()
        dev = indigo.device.create(protocol=indigo.kProtocol.Plugin, name=f"{PREFIX}_{type_id}",
                                   deviceTypeId=type_id, props=props, folder=r.dev_folder)
        r.devs[type_id] = dev.id
        at_return = r.calls(m, ids=[dev.id])
        r.settle()
        fresh = indigo.devices[dev.id]
        out[type_id] = {
            "returned_class":   type(dev).__name__,
            "callbacks_before_create_returned": at_return,
            "callbacks":        r.calls(m, ids=[dev.id]),
            "states":           r.state_view(fresh),
            "displayStateId":   obs(fresh.displayStateId),
            "configured":       obs(fresh.configured),
            "enabled":          obs(fresh.enabled),
            "protocol":         obs(fresh.protocol),
            "subType":          obs(getattr(fresh, "subType", None)),
            "model":            obs(fresh.model),
            "address":          obs(fresh.address),
            "pluginProps":      rc.to_plain(fresh.pluginProps),
            "snapshot_keys":    sorted(rc.snapshot(fresh).keys()),
            "onState":          attempt(lambda: fresh.onState),
            "sensorValue":      attempt(lambda: fresh.sensorValue),
            "brightness":       attempt(lambda: fresh.brightness),
        }
    return out


def p_create_unconfigured(r):
    out = {}
    m = r.mark()
    dev = indigo.device.create(protocol=indigo.kProtocol.Plugin, name=f"{PREFIX}_unconfigured",
                               deviceTypeId="probeRelay", folder=r.dev_folder, configured=False)
    r.devs["unconfigured"] = dev.id
    r.settle()
    out["callbacks"]         = r.calls(m, ids=[dev.id])
    out["in_by_id"]          = dev.id in indigo.devices
    out["listed_when_iterating"] = any(d.id == dev.id for d in indigo.devices)
    out["listed_by_plugin_iter"] = any(d.id == dev.id for d in indigo.devices.iter("self"))
    out["len_counts_it"]     = None
    out["lookup"]            = attempt(lambda: indigo.devices[dev.id].configured)
    return out


STATE_KEYS   = ("sInt", "sNum", "sReal", "sStr", "sBoolTF", "sBoolOO", "sBoolYN", "sBool10",
                "sEnum")
STATE_VALUES = (("int", 5), ("float", 2.75), ("str_num", "7"), ("str_float", "2.5"),
                ("str_word", "abc"), ("true", True), ("false", False), ("none", None),
                ("empty", ""), ("enum_member", "beta"), ("str_true", "true"), ("str_on", "on"))


def p_state_writes(r):
    dev = r.dev("probeCustom")
    out = {"declared_states": sorted(dev.states.keys())}
    grid = {}
    for key in STATE_KEYS:
        row = {}
        for label, value in STATE_VALUES:
            res = attempt(lambda key=key, value=value: dev.updateStateOnServer(key, value))
            fresh = indigo.devices[dev.id]
            res["stored"] = obs(fresh.states.get(key))
            if f"{key}.ui" in fresh.states:
                res["ui"] = obs(fresh.states.get(f"{key}.ui"))
            row[label] = res
        grid[key] = row
    out["grid"] = grid
    out["unknown_key"]   = attempt(lambda: dev.updateStateOnServer("noSuchState", 1))
    out["uiValue"]       = attempt(lambda: (dev.updateStateOnServer("sNum", 21.456, uiValue="21.5 C"),
                                            dict(indigo.devices[dev.id].states))[1].get("sNum.ui"))
    out["decimalPlaces"] = attempt(lambda: (dev.updateStateOnServer("sReal", 3.14159, decimalPlaces=2),
                                            (indigo.devices[dev.id].states.get("sReal"),
                                             indigo.devices[dev.id].states.get("sReal.ui")))[1])
    out["batch"]         = attempt(lambda: (dev.updateStatesOnServer([
        {"key": "sInt", "value": 11}, {"key": "sStr", "value": "x", "uiValue": "X!"}]),
        {k: indigo.devices[dev.id].states.get(k) for k in ("sInt", "sStr", "sStr.ui")})[1])
    out["batch_bad_entry"] = attempt(lambda: dev.updateStatesOnServer([{"key": "sInt"}]))
    out["stale_object_after_write"] = obs(dev.states.get("sInt"))
    out["enum_substates_after_beta"] = attempt(lambda: (
        dev.updateStateOnServer("sEnum", "beta"),
        {k: v for k, v in indigo.devices[dev.id].states.items() if k.startswith("sEnum")})[1])
    out["display_value"] = attempt(lambda: (dev.updateStateOnServer("sStr", "shown"),
                                            indigo.devices[dev.id].displayStateValUi)[1])
    return out


def p_error_state(r):
    dev = r.dev("probeRelay")
    out = {}

    def err():
        return obs(indigo.devices[dev.id].errorState)
    out["initial"] = err()
    out["set"] = attempt(lambda: dev.setErrorStateOnServer("probe fault"))
    out["after_set"] = err()
    out["after_set_onState"] = obs(indigo.devices[dev.id].onState)
    dev.updateStateOnServer("onOffState", True)
    out["after_plain_write"] = err()
    dev.setErrorStateOnServer("probe fault")
    dev.updateStateOnServer("onOffState", False, clearErrorState=False)
    out["after_write_clearErrorState_False"] = err()
    dev.updateStatesOnServer([{"key": "onOffState", "value": True}], clearErrorState=False)
    out["after_batch_clearErrorState_False"] = err()
    out["set_none"] = attempt(lambda: dev.setErrorStateOnServer(None))
    out["after_none"] = err()
    dev.setErrorStateOnServer("again")
    out["set_empty"] = attempt(lambda: dev.setErrorStateOnServer(""))
    out["after_empty"] = err()
    return out


def p_device_updated(r):
    dev = r.dev("probeRelay")
    dev.updateStateOnServer("onOffState", False)
    r.settle()
    m = r.mark()
    t0 = time.time()
    dev.updateStateOnServer("onOffState", True)
    returned_ms = round((time.time() - t0) * 1000)
    immediately = r.calls(m, ids=[dev.id])
    r.settle()
    return {"write_returned_ms": returned_ms, "callbacks_at_return": immediately,
            "callbacks": r.calls(m, ids=[dev.id]),
            "same_value_write": _same_value(r, dev)}


def _same_value(r, dev):
    m = r.mark()
    dev.updateStateOnServer("onOffState", True)
    r.settle()
    return r.calls(m, ids=[dev.id])


def _cmd(r, label, fn, ids, settle=SETTLE):
    m = r.mark()
    res = attempt(fn)
    r.settle(settle)
    res["callbacks"] = r.calls(m, ids=ids)
    return label, res


def p_actions(r):
    out = {}
    relay, dimmer = r.devs["probeRelay"], r.devs["probeDimmer"]
    sensor, thermo = r.devs["probeSensor"], r.devs["probeThermostat"]
    for mode in ("obey", "ignore"):
        r.plugin.action_mode = mode
        indigo.devices[relay].updateStateOnServer("onOffState", False)
        indigo.devices[dimmer].updateStatesOnServer([{"key": "onOffState", "value": False},
                                                     {"key": "brightnessLevel", "value": 0}])
        r.settle()
        res = {}
        for label, fn, ids in (
                ("relay_turnOn", lambda: indigo.device.turnOn(relay), [relay]),
                ("relay_turnOff", lambda: indigo.device.turnOff(relay), [relay]),
                ("relay_toggle", lambda: indigo.device.toggle(relay), [relay]),
                ("relay_turnOn_updateStatesOnly",
                 lambda: indigo.device.turnOn(relay, updateStatesOnly=True), [relay]),
                ("dimmer_setBrightness_40", lambda: indigo.dimmer.setBrightness(dimmer, value=40),
                 [dimmer]),
                ("dimmer_brighten_10", lambda: indigo.dimmer.brighten(dimmer, by=10), [dimmer]),
                ("dimmer_dim_5", lambda: indigo.dimmer.dim(dimmer, by=5), [dimmer]),
                ("dimmer_turnOn", lambda: indigo.device.turnOn(dimmer), [dimmer]),
                ("sensor_setOnState", lambda: indigo.sensor.setOnState(sensor, value=True),
                 [sensor]),
                ("sensor_turnOn", lambda: indigo.device.turnOn(sensor), [sensor]),
                ("thermo_setHeatSetpoint", lambda: indigo.thermostat.setHeatSetpoint(thermo,
                                                                                     value=21.5),
                 [thermo]),
                ("thermo_setHvacMode", lambda: indigo.thermostat.setHvacMode(
                    thermo, value=indigo.kHvacMode.Heat), [thermo]),
                ("statusRequest", lambda: indigo.device.statusRequest(relay), [relay]),
                ("beep", lambda: indigo.device.beep(relay), [relay]),
                ("ping", lambda: indigo.device.ping(relay), [relay]),
                ("lock_on_relay", lambda: indigo.device.lock(relay), [relay]),
        ):
            label, rr = _cmd(r, label, fn, ids)
            dev = indigo.devices[ids[0]]
            rr["after"] = {"onState": attempt(lambda: dev.onState),
                           "brightness": attempt(lambda: dev.brightness),
                           "heatSetpoint": attempt(lambda: dev.heatSetpoint),
                           "hvacMode": attempt(lambda: dev.hvacMode)}
            res[label] = rr
        out[mode] = res
    r.plugin.action_mode = "obey"
    # delay and duration: when do the callbacks arrive?
    indigo.devices[relay].updateStateOnServer("onOffState", False)
    r.settle()
    m = r.mark()
    indigo.device.turnOn(relay, delay=2)
    r.settle(3.2)
    out["turnOn_delay_2"] = r.calls(m, ids=[relay])
    m = r.mark()
    indigo.device.turnOn(relay, duration=2)
    r.settle(3.2)
    out["turnOn_duration_2"] = r.calls(m, ids=[relay])
    m = r.mark()
    indigo.device.turnOff(relay, delay=3)
    time.sleep(0.5)
    out["removeDelayedActions"] = attempt(lambda: indigo.device.removeDelayedActions(relay))
    r.settle(3.5)
    out["after_removeDelayedActions"] = r.calls(m, ids=[relay])
    return out


def p_device_triggers(r):
    custom, relay = r.devs["probeCustom"], r.devs["probeRelay"]
    ksc = indigo.kStateChange
    made = {}
    for label, dev_id, sel, change, value in (
            ("int_changes", custom, "sInt", ksc.Changes, None),
            ("int_gt_3", custom, "sInt", ksc.BecomesGreaterThan, "3"),
            ("str_eq_go", custom, "sStr", ksc.BecomesEqual, "go"),
            ("booltf_true", custom, "sBoolTF", ksc.BecomesTrue, None),
            ("enum_eq_beta", custom, "sEnum", ksc.BecomesEqual, "beta"),
            ("relay_on_true", relay, "onOffState", ksc.BecomesTrue, None),
            ("relay_on_changes", relay, "onOffState", ksc.Changes, None)):
        t = indigo.devStateChange.create(f"{PREFIX}_{label}", folder=r.trig_folder)
        r.triggers.append(t.id)
        t.deviceId = dev_id
        t.stateSelector = sel
        t.stateChangeType = change
        if value is not None:
            t.stateValue = value
        t.suppressLogging = False
        t.replaceOnServer()
        made[label] = t.id
    first = indigo.triggers[made["int_gt_3"]]
    out = {"fields": sorted(n for n in dir(first) if not n.startswith("_")),
           "stateSelectorIndex": obs(first.stateSelectorIndex)}
    dev = indigo.devices[custom]
    rel = indigo.devices[relay]
    dev.updateStatesOnServer([{"key": "sInt", "value": 0}, {"key": "sStr", "value": ""},
                              {"key": "sBoolTF", "value": False}, {"key": "sEnum", "value": "alpha"}])
    rel.updateStateOnServer("onOffState", False)
    r.settle()
    seq = []
    for label, target, key, value in (
            ("int_0_to_0", dev, "sInt", 0), ("int_to_2", dev, "sInt", 2),
            ("int_to_5", dev, "sInt", 5), ("int_to_9", dev, "sInt", 9),
            ("int_to_1", dev, "sInt", 1), ("int_to_4", dev, "sInt", 4),
            ("str_to_go", dev, "sStr", "go"), ("str_go_again", dev, "sStr", "go"),
            ("str_to_GO", dev, "sStr", "GO"), ("booltf_true", dev, "sBoolTF", True),
            ("booltf_true_again", dev, "sBoolTF", True), ("enum_beta", dev, "sEnum", "beta"),
            ("enum_gamma", dev, "sEnum", "gamma"), ("relay_on", rel, "onOffState", True),
            ("relay_on_again", rel, "onOffState", True), ("relay_off", rel, "onOffState", False)):
        t0 = time.time()
        target.updateStateOnServer(key, value)
        time.sleep(0.6)
        fired = sorted(e["message"] for e in r.log_since(t0) if "Trigger" in (e["type"] or ""))
        seq.append({"step": label, "value": value, "fired": fired})
    out["sequence"] = seq
    # a state change made with the command's updateStatesOnly flag
    t0 = time.time()
    indigo.device.turnOff(relay, updateStatesOnly=True)
    time.sleep(0.6)
    out["updateStatesOnly_off_fires"] = sorted(e["message"] for e in r.log_since(t0)
                                               if "Trigger" in (e["type"] or ""))
    return out


def p_props(r):
    dev = r.dev("probeRelay")
    out = {"before": rc.to_plain(dev.pluginProps)}
    m = r.mark()
    props = dev.pluginProps
    props["note"] = "changed"
    out["replace"] = attempt(lambda: dev.replacePluginPropsOnServer(props))
    r.settle()
    out["replace_callbacks"] = r.calls(m, ids=[dev.id])
    m = r.mark()
    out["replace_same"] = attempt(lambda: dev.replacePluginPropsOnServer(
        indigo.devices[dev.id].pluginProps))
    r.settle()
    out["replace_same_callbacks"] = r.calls(m, ids=[dev.id])
    m = r.mark()
    out["replace_dropping_keys"] = attempt(lambda: dev.replacePluginPropsOnServer({"other": "1"}))
    r.settle()
    out["after_dropping"] = rc.to_plain(indigo.devices[dev.id].pluginProps)
    out["dropping_callbacks"] = r.calls(m, ids=[dev.id])
    m = r.mark()
    d2 = indigo.devices[dev.id]
    d2.name = f"{PREFIX}_probeRelay_renamed"
    out["rename_replaceOnServer"] = attempt(lambda: d2.replaceOnServer())
    r.settle()
    out["rename_callbacks"] = r.calls(m, ids=[dev.id])
    return out


def p_enable_disable(r):
    relay = r.devs["probeRelay"]
    out = {}
    label, out["disable"] = _cmd(r, "disable", lambda: indigo.device.enable(relay, value=False),
                                 [relay])
    out["enabled_after"] = obs(indigo.devices[relay].enabled)
    out["write_while_disabled"] = attempt(lambda: indigo.devices[relay].updateStateOnServer(
        "onOffState", True))
    out["state_after_write"] = obs(indigo.devices[relay].states.get("onOffState"))
    label, out["turnOn_while_disabled"] = _cmd(r, "turnOn", lambda: indigo.device.turnOn(relay),
                                               [relay])
    label, out["enable"] = _cmd(r, "enable", lambda: indigo.device.enable(relay, value=True),
                                [relay])
    return out


def p_delete(r):
    dim = r.devs.pop("probeDimmer")
    out = {}
    label, out["delete"] = _cmd(r, "delete", lambda: indigo.device.delete(dim), [dim])
    out["lookup_after"] = attempt(lambda: indigo.devices[dim])
    out["delete_again"] = attempt(lambda: indigo.device.delete(dim))
    return out


def p_threads(r):
    seen = {}
    for rec in list(r.plugin.journal):
        seen.setdefault(rec["cb"], set()).add("main" if rec["thr"] == "MainThread" else rec["thr"])
    return {cb: sorted(t) for cb, t in sorted(seen.items())}


PROBES = (p_create, p_create_unconfigured, p_state_writes, p_error_state, p_device_updated,
          p_actions, p_device_triggers, p_props, p_enable_disable, p_delete, p_threads)


# Everything these probes make, by exact name. Nothing else is ever deleted: the edit probes'
# fixtures, the automation probes' hand-built objects and the dialog test device start with the
# same prefix, and a person may have made or changed them. A test holds these to the source.
TRIGGER_LABELS = ("int_changes", "int_gt_3", "str_eq_go", "booltf_true", "enum_eq_beta",
                  "relay_on_true", "relay_on_changes")
TRIGGER_NAMES  = tuple(f"{PREFIX}_{label}" for label in TRIGGER_LABELS)
DEVICE_NAMES   = tuple(f"{PREFIX}_{name}" for name in (*PROPS, "unconfigured",
                                                       "probeRelay_renamed"))
DEVICE_FOLDER  = f"{PREFIX}_devices"
TRIGGER_FOLDER = f"{PREFIX}_triggers"
HTTP_NAME      = f"{PREFIX}_http"       # the HTTP probes' variable and its folder (plugin.py)


def _own_folder(coll, name):
    """The id of these probes' folder in coll, made when it is not there: one that a run which
    died left, or that somebody has put something in, is used again."""
    for folder in list(coll.folders):
        if folder.name == name:
            return folder.id
    return coll.folder.create(name).id


def tidy(dry_run=False, devs=()):
    """Delete what these probes and the HTTP probes make, by exact name: triggers first, then
    devices and the variable, then their folders when empty. devs: ids of devices this run
    made, deleted whether or not their names find them. Touches nothing else. Returns what it did, or with dry_run what it
    would do (an empty list: nothing to do); an entry that does not start "deleted" is
    something it could not do."""
    done = []
    for label, coll, cmd, names, only_this in (
            ("trigger", indigo.triggers, indigo.trigger, TRIGGER_NAMES, {}),
            # Indigo deletes every device grouped with this one too unless told not to.
            ("device", indigo.devices, indigo.device, DEVICE_NAMES,
             {"autoDeleteSiblingDevices": False}),
            ("variable", indigo.variables, indigo.variable, (HTTP_NAME,), {})):
        for name in (*names, *(devs if label == "device" else ())):
            # By name: a device not yet configured is not in the list when it is gone through.
            try:
                oid = coll[name].id
            except Exception:
                continue
            if dry_run:
                done.append(f"{label} {name}")
                continue
            try:
                cmd.delete(oid, **only_this)
                done.append(f"deleted {label} {name}")
            except Exception as exc:
                done.append(f"{label} {name}: {type(exc).__name__}: {exc}")
    for label, coll, name, own in (
            ("trigger", indigo.triggers, TRIGGER_FOLDER, TRIGGER_NAMES),
            ("device", indigo.devices, DEVICE_FOLDER, DEVICE_NAMES),
            ("variable", indigo.variables, HTTP_NAME, (HTTP_NAME,))):
        for folder in list(coll.folders):
            if folder.name != name:
                continue
            members = [o.name for o in list(coll) if o.folderId == folder.id]
            if dry_run:
                if all(member in own for member in members):
                    done.append(f"{label} folder {name}")
            elif members:
                done.append(f"{label} folder {name} still holds {len(members)}: left alone")
            else:
                try:
                    coll.folder.delete(folder.id)
                    done.append(f"deleted {label} folder {name}")
                except Exception as exc:
                    done.append(f"{label} folder {name}: {type(exc).__name__}: {exc}")
    return done


def cleanup(r):
    r.plugin.action_mode = "obey"
    return [note for note in tidy(devs=tuple(r.devs.values())) if not note.startswith("deleted")]


def run(plugin, out_path):
    r = Runner(plugin)
    results = {"indigo_version": indigo.server.version, "api_version": indigo.server.apiVersion,
               "run_at": datetime.datetime.now().isoformat(timespec="seconds"),
               "probe_thread": threading.current_thread().name, "probes": {}}
    try:
        tidy()              # what a run that died left, whose names this one needs
        r.dev_folder  = _own_folder(indigo.devices, DEVICE_FOLDER)
        r.trig_folder = _own_folder(indigo.triggers, TRIGGER_FOLDER)
        for probe in PROBES:
            try:
                results["probes"][probe.__name__] = probe(r)
            except Exception as exc:
                results["probes"][probe.__name__] = {
                    "probe_failed": f"{type(exc).__name__}: {exc}",
                    "trace": traceback.format_exc()[-1500:]}
    finally:
        results["cleanup_problems"] = cleanup(r)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=1, sort_keys=True, default=repr)
    failed = [k for k, v in results["probes"].items() if "probe_failed" in v]
    return {"probes": len(results["probes"]), "failed": failed,
            "cleanup": results["cleanup_problems"]}
