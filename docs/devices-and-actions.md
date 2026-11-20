---
title: Devices, events and actions
nav_order: 7
---

# Devices, events and actions

## Devices

The plugin owns six device types. The probes make and delete five of them themselves, and you cannot create those by hand.

| Device type | Made by |
|---|---|
| **Probe Relay**, **Probe Dimmer**, **Probe Sensor** and **Probe Thermostat** | **Run Probes**, which deletes them again |
| **Probe Custom** | **Run Probes**, and **Create Dialog Test Device**, which makes `zzConformanceProbe_dialog` |
| **U1 New Device Probe** | You, for the dialog test described in [Settings](settings.md). Name it `zzConformanceProbe_dialog_new` so that **Remove Dialog Test Device** deletes it. |

## Events

**Probe Event** and **Probe Event 2** exist so that a trigger can belong to this plugin, which is the only way Indigo will tell the plugin when such a trigger starts, stops or changes. The plugin never fires them. The edit probes make and delete triggers of these types.

## Actions you can use

The five steps of [Probe C21](c21.md) are actions as well as menu items, with the same names, so they can go in an action group. **C21 1: start watching** takes the same two settings as its dialog, and the others take none.

## Hidden actions, for scripts

These do not appear in Indigo's action lists. A script reaches them with the plugin's `executeAction`, using the identifier in the first column, and the plugin's identifier is `com.clives.indigoplugin.conformance`.

| Identifier | What it does |
|---|---|
| `runProbes` | The same as **Run Probes**. Answers whether it started. |
| `probeStatus` | Answers whether a probe run is going, and the summary of the last one. |
| `runEditProbes` | The same as **Run Edit Probes**. Setting `only` to a list such as `P-T1,P-S2` runs just those probes, and `restart` set to `false` leaves out the probe that restarts the plugin. |
| `cleanupEditProbes` | The same as **Remove Edit Probe Leftovers**. Setting `fixtures` to `true` removes the fixtures as well. |
| `runAutomationProbes` | The same as **Run Automation Probes**. `restart` set to `false` leaves out the restart. Needs the capture tools. |
| `runHttpProbes` and `runMessageProbes` | Run the capture tools' probes of Indigo's web interfaces. Need the capture tools. |
| `echo` | Answers a request to the plugin through Indigo's web server in the form the request asks for, and records what the web server passed it. Reached at `/message/com.clives.indigoplugin.conformance/echo/` on Indigo's web server by anyone with an API key. A mode in the query can make it wait up to 20 seconds, raise an error on purpose or return a file from the plugin. |
| `automationEcho` | Records everything it was handed, including the event data a trigger or schedule passes, and answers with a dict that names itself. It never raises an error on purpose. |
