---
title: Settings
nav_order: 5
---

# Settings

**Plugins → Conformance → Configure**

The dialog has three parts: a dialog test at the top, the settings in the middle, and two more dialog tests at the bottom. Only the settings change what the plugin does.

## The settings

| Setting | What it does |
|---|---|
| **Record** | Keeps a copy of every object and every event log line on disk, one file a day. Off until you tick it. See [What it records](what-it-records.md). |
| **Mask credentials** | Ticked to start with. While it is, settings, states and variables whose names look like a password, key, token, PIN or code, or like a latitude or longitude, a street address, an email address or a phone number, every event log line whose source has the word Lock in it, and the runs of bytes in Z-Wave's lines that could hold a door code, are masked before a recording is written. [What it records](what-it-records.md) lists the names exactly. Untick it only if you need the real values in your own recordings. |
| **Keep recordings for (days)** | Recording files older than this are deleted at start, when you click **Save**, and every hour, whether **Record** is ticked or not. 30 to start with. 0 keeps every day. It must be a whole number, 0 or more, or **Save** refuses it, and an empty box counts as no number. |
| **Capture tools folder** | Optional. A folder holding the capture tools, which some probes run as separate programs. Leave it blank if you do not have them. A leading `~` means your home folder. **Save** refuses a folder that does not exist. |

Ticking **Record** and clicking **Save** starts recording at once, with a full copy of every object first. Unticking it stops at once, and the event log says `recording switched off: nothing more is written`.

If a record cannot be written, because the disk is full for instance, the event log says so in a warning and says how many were lost, and **Show Plugin Info** says that nothing is being written. Recording carries on by itself once the disk can be written to again.

### The capture tools

The capture tools are the author's own and are not published. With **Capture tools folder** blank:

- **Run Automation Probes** says what it needs and runs nothing.
- **Run Edit Probes** runs, but probe P-S6 records "needs client", and the run ends on a warning because no feed was read.
- The hidden actions **Run HTTP Probes** and **Run Message Probes** say what they need and run nothing.
- **Run Probes** writes its results to the data folder.

With it set, the results of **Run Probes** and of the HTTP and message probes go in the folder's `data/golden`, beside the files the tools compare them with. The edit, automation and C21 results always go in the data folder.

## The dialog tests

These fields do nothing but record what the dialog hands the plugin when it opens, when a field changes and when you click **Save**. They are there to measure how Indigo's dialogs behave.

| Field | What it is for |
|---|---|
| **Note**, **Flag**, **Choice** and **Press me** | A text box, a tick box, a list filled by the plugin and a button, the four kinds of field whose callbacks the plugin records. |
| **Static menu** (U1) | A list whose first choice has an empty value and whose default is empty. Before touching anything, note which item it shows and whether **None** is in the list, then press **Record values**. |
| **Binding box** and lines **A** and **B** (U2) | **A** is set to show when the box is ticked, **B** when it is not, written with a `!`. Tick and untick the box and note which lines show. |
| **Binding menu** and lines **C** and **D** (U2) | **C** is set to show at 0, **D** at not 0, written with a `!`. Set the menu to 0, 5 and 10 in turn and note which lines show. |
| **Record values** | Records what the dialog holds at that moment. |

To read U2: **B** shown only while the box is unticked means `!` reverses the match. **B** never shown means it does not. **D** shown at 5 and 10 means it reverses an exact match, at 5 only means it reverses Indigo's documented rule that a match is "contains" (10 contains 0), and never means no reversal. **C** shown at 0 and 10 confirms the "contains" rule for a plain value.

The same tests are on the dialog test device (**Plugins → Conformance → Create Dialog Test Device**), and U1 on a new device too: choose **New Device**, type **Conformance**, model **U1 New Device Probe**, name it `zzConformanceProbe_dialog_new`, and before touching anything note what **Static menu** shows, press **Record values** and click **Save**. **Remove Dialog Test Device** deletes both.
