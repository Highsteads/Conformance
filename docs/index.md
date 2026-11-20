---
title: Home
nav_order: 1
---

# Conformance for Indigo

Conformance is a developer's tool for [Indigo](https://www.indigodomo.com). It records what Indigo hands a plugin and in what order — every callback, every change to every device, variable, trigger, schedule, action group and control page, and every line in the event log — and it runs probes that create, change, run and delete test objects so you can see exactly what Indigo returns, raises, logs and calls back.

I wrote it to answer questions about Indigo by measuring rather than guessing. It does nothing for a house on its own, so if you do not write Indigo plugins you will not need it.

## Before you install

- **It creates and deletes test objects.** The probe runs make their own devices, variables, triggers, schedules, action groups and folders, all named starting `zzConformanceProbe`, and delete them when they finish. Apart from probe C21, they change nothing else.
- **It causes errors on purpose.** Some probes ask Indigo for things it refuses, to record how it refuses, so the event log shows errors while they run. Every probe run except C21 writes `probes started` first.
- **Probe C21 sends real Z-Wave commands**, but only to the dimmer or relay and the plug you choose when you start it and, while Z-Wave is off, two commands to the controller that end modes that are not running. See [Probe C21](c21.md).
- **Recording is off until you switch it on.** Ticked, it keeps a copy of your whole house on your Mac, other plugins' settings included. See [What it records](what-it-records.md).
- **Some probes need capture tools that are not published.** Without them those probes say what they need and run nothing.

## Where to go next

| If you want to... | Read |
|---|---|
| Install the plugin and run your first probe | [Getting started](getting-started.md) |
| Know what each item in the Plugins menu does | [The plugin menu](plugin-menu.md) |
| Run probe C21 on your Z-Wave network | [Probe C21](c21.md) |
| Know what every setting does | [Settings](settings.md) |
| Know what it writes to disk, and how to stop it | [What it records](what-it-records.md) |
| Know about its devices, events and actions | [Devices, events and actions](devices-and-actions.md) |
| Sort out a problem | [When something goes wrong](troubleshooting.md) |
| See what changed in each version | [Version history](changelog.md) |

## Download

The latest version is always on the [Releases page](https://github.com/Highsteads/Conformance/releases/latest).
