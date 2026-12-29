---
title: When something goes wrong
nav_order: 8
---

# When something goes wrong

Start with **Plugins → Conformance → Show Plugin Info**. It writes the data folder, whether the plugin is recording and the capture tools folder to the event log.

## The event log fills with errors during a probe run

That is the probes working. Some of them ask Indigo for things it refuses, to record how it refuses. Every probe run except C21 writes `probes started` just before, so a log watcher can tell these errors from real ones.

## A menu item does nothing

Only one probe run goes at a time, and choosing another while one is running does nothing. Wait for the `finished` line of the first, then choose it again.

## "no capture tools folder is set"

The HTTP, message and automation probes need the capture tools, which are not published. Without them they run nothing and say so, the automation probes in a warning that the run stopped. The other probes are not affected.

## "There is no such folder" when saving Configure

**Capture tools folder** names a folder that does not exist. Leave it blank if you do not have the capture tools.

## "is not a whole number of days" when saving Configure

**Keep recordings for (days)** must be a whole number, 0 or more. 0 keeps every day.

## The edit probes end on a warning saying no feed was read

The edit probes also read what Indigo's WebSocket feeds said about each edit, from a feed recorder, which is one of the capture tools. Without one the rest of the run is still recorded, and the warning says what is missing.

## An edit probe says "needs client"

That probe needs a fixture finished by hand in Indigo. Choose **Create Edit Probe Fixtures**, then add what the event log lists to each fixture. P-S6 also needs the capture tools, to check the saved database before it runs its fixtures.

## Test objects were left behind

A run that stopped part way can leave objects named starting `zzConformanceProbe`. The next start of the plugin tidies what it left, and says so in a warning. To do it yourself, choose **Remove Edit Probe Leftovers**, which covers **Run Probes** too. The fixtures, the objects built by hand for the automation probes and the dialog test device start with the same name, and are left alone.

## A C21 step refuses with a warning

Each C21 step can only be used at its point in the run, and the warning says why it refused. See the list at the end of the steps in [Probe C21](c21.md). If the 30 minutes have run out, the report has been written with what there was. Start again from **C21 1** for the rest.

## C21 says "no Z-Wave frames were received"

Indigo did not hand the plugin any Z-Wave frames. That is the answer to one of C21's questions, not a fault. See [Probe C21](c21.md).

## A warning says records are not being written

The plugin could not write to its recordings folder, most likely because the disk is full or the folder's permissions have changed. The warning gives the reason and how many records were lost. They cannot be got back, but recording carries on by itself once the cause is put right, and the event log says so.

## The recording files are larger than you want

Lower **Keep recordings for (days)**, or untick **Record**. See [What it records](what-it-records.md).
