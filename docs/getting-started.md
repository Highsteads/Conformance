---
title: Getting started
nav_order: 2
---

# Getting started

## Before you begin

- The plugin was built and tested on **Indigo 2025.2**, and has been tested on **Indigo 2026.1**, all but probe C21 and the few probes that need objects finished by hand.
- The probes make test objects and cause errors on purpose, so run them on a server where a burst of errors in the event log will not alarm anyone. A notification set up to watch the event log for errors will see them too.

## 1. Install the plugin

1. Go to the [Releases page](https://github.com/Highsteads/Conformance/releases/latest) and download `Conformance.indigoPlugin.zip`.
2. Unzip it. You will get `Conformance.indigoPlugin`.
3. Double-click `Conformance.indigoPlugin`. Indigo installs and starts it.

When it starts, the event log says `not recording: tick Record in Plugins > Conformance > Configure to keep a copy of every object and every log line`. That is what a new install should say.

## 2. Look at the settings

Open **Plugins → Conformance → Configure**.

- The fields at the top — **Note**, **Flag**, **Choice** and the button — are a dialog test. They record what the dialog hands back and do nothing else.
- The settings are under **Settings**: **Record**, **Mask credentials**, **Keep recordings for (days)** and **Capture tools folder**. Leave **Record** unticked unless you want a copy of the house on disk, leave **Mask credentials** ticked, and leave **Capture tools folder** blank unless you have the capture tools.
- The fields below those, starting **U1**, are two more dialog tests. [Settings](settings.md) explains them.

Click **Save**.

## 3. Run your first probe

Choose **Plugins → Conformance → Run Probes**. The event log says `probes started`, shows the errors the probes cause on purpose, and ends with `probes finished:` followed by how many probes ran, which failed, and any trouble cleaning up.

The results go in a file in `Library/Application Support/Conformance/plugin-recordings` in your home folder. See [What it records](what-it-records.md).

## 4. Check it is set up as you want

Choose **Plugins → Conformance → Show Plugin Info**. It writes the plugin's version, its data folder, whether it is recording, how many records it has written and the capture tools folder to the event log.
