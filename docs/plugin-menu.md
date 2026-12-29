---
title: The plugin menu
nav_order: 3
---

# The plugin menu

**Plugins → Conformance**

Only one probe run goes at a time. Choosing another while one is running does nothing, so wait for the first to finish.

## Run Probes

Makes a test device of each kind the plugin owns — relay, dimmer, sensor, thermostat and custom — in a `zzConformanceProbe_devices` folder, with test triggers in a `zzConformanceProbe_triggers` folder. It then writes their states with every kind of value, sends them actions, fires the triggers, changes their settings, disables them and deletes them, and writes down what each call returned or raised, and which callbacks Indigo made to the plugin and when. Everything it made is deleted at the end, even if a probe fails.

The event log says `probes started` first and `probes finished:` last, with how many probes ran, which failed and any trouble cleaning up. The results file is `plugin-probes-<Indigo version>.json`, and each run replaces the last.

## Create Dialog Test Device and Remove Dialog Test Device

**Create Dialog Test Device** makes a device called `zzConformanceProbe_dialog`. Open it, change something, press its button, pick from its list and click **Save**: the plugin records what the dialog handed it at each step. **Remove Dialog Test Device** deletes it, and the `zzConformanceProbe_dialog_new` device described in [Settings](settings.md).

## Run Edit Probes

Creates, edits, moves and deletes test triggers, schedules, variables, devices, action groups and folders through Indigo's scripting interface, one probe at a time, and records what each edit caused: the callbacks, the event log lines and, if a feed recorder is running, what Indigo's WebSocket feeds said. It takes a few minutes. The results keep every event log line logged while it runs, from any plugin. A line whose source has the word Lock in it has its text masked.

- Its last probe **restarts the plugin**. The new process finishes the run, cleans up and logs `edit probes finished`.
- With **Record** unticked, the restart probe keeps only the new process's callbacks, because the old process's last ones were never written down, and the last line warns that it ran only in part.
- Everything it makes is named starting `zzConformanceProbe_edit` and sits in `zzConformanceProbe_edit` folders. It deletes them and touches nothing else.
- The last line is a plain line when the run was clean, and a warning naming the trouble when it was not. Without a feed recorder, which is one of the capture tools, the warning says no feed was read.
- If the plugin or Indigo stopped part way, the next start tidies up by itself and says so in a warning.

The results file is `edit-probes-<date>_<time>.json`.

## Create Edit Probe Fixtures

Six of the edit probes need objects with action steps or conditions, which Indigo's scripting interface cannot write. This item makes those objects, named starting `zzConformanceProbe_fixture_`, and logs exactly what to add to each one by hand in Indigo. Until you have added it, those probes record "needs client" and the run carries on.

One probe, P-S6, runs its fixtures, so before it does it checks the database Indigo last saved, and that needs the capture tools. Without them P-S6 records "needs client" and runs nothing.

When fixtures exist, the run keeps the objects whose steps or conditions pointed at what it deleted, so a later look at the saved database can show what Indigo did to them. Its last line says so.

## Remove Edit Probe Leftovers

Deletes what a **Run Probes**, an HTTP-probe or an edit-probe run that stopped part way left behind. The next start of the plugin does this by itself anyway.

## Remove Edit Probe Leftovers and Fixtures

The same, and deletes the fixtures and the objects a run kept, so the next run needs the hand work again.

## Run Automation Probes

Sends Indigo's automation commands — run an action group, trigger or schedule, enable one, write to the event log, run a plugin action and restart a plugin — over Indigo's web interfaces to test objects, and records each reply, the event log lines that follow (from any plugin, and a line whose source has the word Lock in it has its text masked), and what a script step was handed. It **needs the capture tools**, and without them it says so and runs nothing. It also needs a few objects built by hand, and logs "needs client" with what to build for each one that is missing or wrong. It restarts the plugin part way, and the new process finishes the run. With **Record** unticked it reads the plugin's own memory instead of the recording files, and warns when that does not reach back to Indigo's last save of the database, or holds only the new process's side of the restart.

## Mark Z-Wave Stick Session

Writes one line, `zwave stick session started`, to the event log, and does nothing else. When the Z-Wave stick is being worked on outside Indigo, Indigo's Z-Wave interface complains, and nothing else in the log says why. A log watcher can use this line to explain those complaints. Keep the words as they are, because a watcher matches them exactly.

## C21 1 to C21 5

Probe C21, five steps run in order around switching the Z-Wave interface off and on again. [Probe C21](c21.md) gives the steps.

## Show Plugin Info

Writes the plugin's name, version and identifier, Indigo's version, the Mac's processor type and the Python and macOS versions, then the plugin's data folder, whether it is recording, for how many days and with masking on or off, how many records it has written and the capture tools folder, to the event log.
