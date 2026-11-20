---
title: Version history
nav_order: 9
---

# Version history

The newest version is at the top.

## 0.2.0 — 20 November 2026

First public release. The versions before it were my own and never published.

- Records every callback Indigo makes to the plugin, and, when **Record** is ticked in **Configure**, a copy of every object and every event log line, one file a day. Settings, states and variables whose names look like credentials, event log lines whose source has the word Lock in it, and runs of bytes in Z-Wave's lines that could hold a door code, are masked before they reach the disk, unless you untick **Mask credentials**. Old recording files are deleted after the number of days you set.
- **Run Probes**, the edit probes and the automation probes, each making, changing and deleting their own `zzConformanceProbe` test objects.
- Dialog tests in **Configure**, on a test device and on a new device.
- **Mark Z-Wave Stick Session**, one line for a log watcher.
- Probe C21 in five steps, sending Z-Wave commands only to the dimmer or relay and the plug you choose at the start, and never to a lock, a device using S0 security or a battery device.
- A **Capture tools folder** setting for the probes that run the capture tools, which are not published.
