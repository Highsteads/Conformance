---
title: Version history
nav_order: 9
---

# Version history

The newest version is at the top.

## 0.2.1 — 29 December 2026

Tested on Indigo 2026.1. **Run Probes**, the HTTP and message probes, the edit probes and the automation probes were run on it, but for the few that need objects finished by hand. C21 has only been run on Indigo 2025.2.

**Recording**

- A record that could not be written, on a full disk for instance, was lost with nothing said. A warning now gives the reason and how many were lost, **Show Plugin Info** says so too, and recording carries on by itself once the disk can be written to.
- Half an emoji in a name or a value lost the record it was in.
- A finished day that could not be compressed kept every later day from being compressed too. The others are now done, and it is tried again every hour.
- A clock set back past midnight could replace the finished day's file with a new one.
- Ticking **Record** takes the full copy of every object at once, not at the next start.
- On Indigo 2026.1, every folder and tag made, changed or deleted is recorded.
- Settings, states and variables whose names look like a latitude or longitude, a street address, an email address or a phone number are masked, along with those that look like a password, key, token, PIN or code. As before, so are event log lines whose source has the word Lock in it and the runs of bytes in Z-Wave's lines that could hold a door code.

**Probes**

- **Run Probes** deleted every test device whose name starts `zzConformanceProbe`, the edit probes' fixtures and the dialog test device included. It now deletes only what it makes itself, and a folder only when it is empty.
- A **Run Probes** that stopped part way left its objects behind, and the next run failed on their names. The next start, the next run and **Remove Edit Probe Leftovers** now tidy them, and what the HTTP probes left as well.
- The automation results kept the text of a lock plugin's event log lines, which can hold a door code. It is masked now. Results files written by 0.2.0 may hold one, so delete any you do not need.
- A command that got no answer, or a call that raised an error, is counted as a failure in the automation probes' last line.
- A tidy asked for while **Run Probes** or the HTTP or message probes were running could be left waiting for good.
- Probe C21 no longer offers a plug that shares its Z-Wave node with other devices, since a meter reset might clear their totals too, and a first step that fails part way no longer blocks the next one.

## 0.2.0 — 20 November 2026

First public release. The versions before it were my own and never published.

- Records every callback Indigo makes to the plugin, and, when **Record** is ticked in **Configure**, a copy of every object and every event log line, one file a day. Settings, states and variables whose names look like credentials, event log lines whose source has the word Lock in it, and runs of bytes in Z-Wave's lines that could hold a door code, are masked before they reach the disk, unless you untick **Mask credentials**. Old recording files are deleted after the number of days you set.
- **Run Probes**, the edit probes and the automation probes, each making, changing and deleting their own `zzConformanceProbe` test objects.
- Dialog tests in **Configure**, on a test device and on a new device.
- **Mark Z-Wave Stick Session**, one line for a log watcher.
- Probe C21 in five steps, sending Z-Wave commands only to the dimmer or relay and the plug you choose at the start, and never to a lock, a device using S0 security or a battery device.
- A **Capture tools folder** setting for the probes that run the capture tools, which are not published.
