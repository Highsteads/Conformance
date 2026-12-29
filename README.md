# Conformance for Indigo

**A developer's tool that records exactly how Indigo behaves towards a plugin, and runs probes that make it show you.**

**Version:** 0.2.1 | **Author:** CliveS & Claude | **Tested on:** Indigo 2025.2 and 2026.1

**[Read the full guide](https://highsteads.github.io/Conformance/)** — what each probe does, every setting, what it writes to disk, and what to do when something goes wrong.

---

## Who it is for

This is not a plugin for running a house. I wrote it to find out, by measuring rather than guessing, what [Indigo](https://www.indigodomo.com) hands a plugin and in what order — every callback, every change to every device, variable, trigger, schedule, action group and control page, and every line in the event log — and what Indigo does when a plugin asks it to create, change, run or delete something. If you write Indigo plugins and want the same answers on your own server, it may help you. If you do not, you will not need it.

## Before you install

- **It creates and deletes test objects.** The probe runs make their own devices, variables, triggers, schedules, action groups and folders, all named starting `zzConformanceProbe`, and delete them when they finish. Apart from C21, below, they change nothing else.
- **It causes errors on purpose.** Some probes ask Indigo for things it refuses, to record how it refuses, so the event log shows errors while they run. Every probe run except C21 writes `probes started` first.
- **Probe C21 sends real Z-Wave commands** — Basic Gets, a configuration read and write of the value already stored, a ping, a beep and, only when the meter reads zero, an energy meter reset — but only to the dimmer or relay and the plug you choose when you start it and, while Z-Wave is off, two commands to the controller that end modes that are not running. The configuration write sent while Z-Wave is off is not checked against the device. It never offers a lock, a device using S0 security or a battery device.
- **Recording is off until you switch it on.** Ticked, it keeps a copy of every object and every event log line on your Mac — your whole house, other plugins' settings included.
- **Probe results keep the event log.** The edit and automation probes keep every event log line logged while they run, from any plugin, whether **Record** is ticked or not. Lines whose source has the word Lock in it are masked there too, and so are the runs of bytes in Z-Wave's lines that could hold a door code.
- **Some probes need capture tools that are not published.** Without them those probes say what they need and run nothing.

## What it does

- **Journals every callback** Indigo makes to the plugin, with the values it was given, in the order they arrived.
- **Records the house** to disk, one file a day, when **Record** is ticked — a full copy of every object at start and when you tick it, then every change and every event log line, and on Indigo 2026.1 every change to a folder or a tag. Settings, states and variables whose names look like a password, key, token, PIN or code, or like a latitude or longitude, a street address, an email address or a phone number, every event log line whose source has the word Lock in it, and the runs of bytes in Z-Wave's lines that could hold a door code, are masked before a recording is written, unless you untick **Mask credentials**.
- **Runs probes** from the Plugins menu that make test objects, change them and delete them, and write down what Indigo returned, raised, logged and called back.
- **Tests dialog behaviour** with fields in its own Configure dialog and a test device, recording what each dialog hands back.
- **Writes one marker line** to the event log on request, for a log watcher to explain Z-Wave's complaints by while the Z-Wave stick is being worked on outside Indigo.

## Installing

1. Go to the [Releases page](https://github.com/Highsteads/Conformance/releases/latest) and download `Conformance.indigoPlugin.zip`
2. Unzip the downloaded file — you will get `Conformance.indigoPlugin`
3. Double-click `Conformance.indigoPlugin` — Indigo will install it automatically

## Setting it up

1. Open **Plugins → Conformance → Configure**. The fields at the top are a dialog test and do nothing else. The settings are under **Settings**.
2. Tick **Record** only if you want a copy of the house on disk, leave **Mask credentials** ticked, and set **Keep recordings for (days)** — 30 unless you change it, 0 keeps every day.
3. Leave **Capture tools folder** blank unless you have the capture tools.
4. Click **Save**, then choose **Plugins → Conformance → Run Probes** and watch the event log for `probes finished`.

## The Plugins menu

| Item | What it does |
|---|---|
| **Run Probes** | Makes test devices of each kind, writes their states, sends them actions, fires their triggers, changes their settings, disables and deletes them, and writes down what happened. |
| **Create Dialog Test Device** | Makes `zzConformanceProbe_dialog`, a device whose settings dialog records what it hands back. |
| **Remove Dialog Test Device** | Deletes the dialog test devices. |
| **Run Edit Probes** | Creates, edits, moves and deletes test objects and folders through Indigo's scripting interface, and records what each edit caused. It restarts the plugin at the end. |
| **Create Edit Probe Fixtures** | Makes the test objects six of the edit probes need, and logs the steps and conditions you have to add to them by hand. |
| **Remove Edit Probe Leftovers** | Deletes what a **Run Probes** or edit-probe run that stopped part way left behind. |
| **Remove Edit Probe Leftovers and Fixtures** | The same, and deletes the fixtures too. |
| **Run Automation Probes** | Sends Indigo's automation commands to test action groups, triggers and schedules over its web interfaces, and records each reply. Needs the capture tools and some objects built by hand. |
| **Mark Z-Wave Stick Session** | Writes `zwave stick session started` to the event log, and nothing else. |
| **C21 1** to **C21 5** | Probe C21, five steps run in order around switching the Z-Wave interface off and on again. The [guide](https://highsteads.github.io/Conformance/c21.html) gives the steps. |
| **Show Plugin Info** | Writes the plugin's version, its data folder, whether it is recording, and the capture tools folder to the event log. |

## What it writes to disk

Unless said below, everything goes in `Library/Application Support/Conformance/plugin-recordings` in your home folder:

- one recording file a day, named by its date, while **Record** is ticked, compressed once the day is over
- a results file from each probe run
- a report and a journal for each C21 run

With a **Capture tools folder** set, the results of **Run Probes** and of the HTTP and message probes go in that folder's `data/golden` instead. The edit-probe, automation and C21 results stay in the folder above.

An install that recorded with a version before 0.2.0 keeps its old folder, `Library/Application Support/IndigoConformance/plugin-recordings`, and goes on recording there, unmasked, until you change **Record** or **Mask credentials** in **Configure**. No recording file is ever deleted from that folder. No version before 0.2.0 was published.

The recordings, the edit-probe and automation results and the C21 reports are readable by you only.

To stop recording, untick **Record** and click **Save**. Nothing more is written from then on. Recording files older than the number of days you set are deleted at start, when you click Save, and every hour. To remove everything, delete the folder, and any results in the capture tools folder's `data/golden`.

## What's new

**v0.2.1** — Tested on Indigo 2026.1, and a round of faults mended. A record that cannot be written is now said in a warning instead of being lost quietly, **Run Probes** deletes only what it made itself, latitudes and longitudes, street addresses, email addresses and phone numbers are masked along with the passwords, and the automation results no longer keep a lock plugin's words.

**v0.2.0** — First public release.

Every version is listed in the [version history](https://highsteads.github.io/Conformance/changelog.html).

## Authors & licence

Vibed into existence by **CliveS**, who knew what he wanted, argued until he got it, and tested it on a real house. Typed at inhuman speed by **Claude** (Anthropic), who mostly did as it was told.

© 2026 CliveS · [MIT licence](LICENSE) — copy it, fork it, bend it, break it, fix it, ship it. If it breaks, you get to keep both pieces.
