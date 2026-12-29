---
title: What it records
nav_order: 6
---

# What it records

## Where it goes

Unless said below, everything goes in one folder in your home folder:

`Library/Application Support/Conformance/plugin-recordings`

With a **Capture tools folder** set, the results of **Run Probes**, and of the hidden HTTP and message probes, go in that folder's `data/golden` instead, beside the files the capture tools compare them with. The edit-probe, automation and C21 results always go in the folder above.

An install that recorded with a version before 0.2.0 keeps the folder it already had, `Library/Application Support/IndigoConformance/plugin-recordings`, so nothing in it has to move. It goes on recording there, unmasked, until you change **Record** or **Mask credentials** in **Configure**, and no setting of **Keep recordings for (days)** deletes anything from it. No version before 0.2.0 was published, so a new install never does this.

The recording files, the edit-probe and automation results and the C21 reports are readable by you only, and while **Record** is ticked the folder is closed to other users of the Mac. The **Run Probes** results file is written with your Mac's usual permissions. **Show Plugin Info** writes the folder's full path, and the capture tools folder, to the event log.

| File | What it is |
|---|---|
| `<date>.jsonl` | One recording file a day while **Record** is ticked, named by its date. Once the day is over it is compressed and gains `.gz`. One that cannot be compressed is kept as it is, with a warning, and tried again every hour. |
| `plugin-probes-<Indigo version>.json` | The results of **Run Probes**. Each run replaces the last. |
| `edit-probes-<date>_<time>.json` | The results of an edit-probe run. |
| `c21-<date>_<time>.json` and `c21-<date>_<time>-journal.jsonl` | The report and journal of a C21 run. |

The automation probes write their results there too. While a run is part way, a small file such as `edit-probes-pending.json` or `c21-open.json` holds where it has got to, so a restart can finish or tidy it. A folder called `recordings` beside `plugin-recordings` is where the edit probes look for what a WebSocket feed recorder wrote, if one is running. The plugin itself never writes there.

## What a recording holds

With **Record** ticked, the plugin writes, as one line each:

- at start, and when you tick **Record**, a full copy of every device, variable, trigger, schedule, action group and control page, hidden ones included, and each kind's folder list
- every change Indigo tells it about any of those, with what changed
- on Indigo 2026.1, every folder and tag made, changed or deleted. Indigo 2025.2 does not tell a plugin about those
- every line in the event log
- every callback Indigo makes to the plugin, such as a dialog opening or a trigger starting, with the values it was given

That is a copy of your whole house, other plugins' settings included. While **Mask credentials** is ticked, as it is to start with, four kinds of thing are masked before they reach the disk:

- **Values with a credential's name**, in settings, states, variables and what a callback is handed. The value is replaced with `<masked>`. Capitals aside, a name counts when it:
  - has password, passwd, passphrase, passcode, passkey, pwd, secret, credential, bearer, cookie, authorization or authorisation anywhere in it, or is pass
  - ends in token, or in token value
  - ends in psk, as in wifiPsk or noise_psk
  - ends in key straight after one of the key words below, or is key
  - ends in the word PIN, PIN code or PIN number, that is the whole name, after an underscore or a hyphen, or with a capital P, as in pin1, alarm_pin or userPin, but not spin or pinned
  - ends in pin, pin code or pin number straight after one of the code words below
  - ends in code straight after one of the code words below or QR, or is code
  - is msgUser

  The key words are api, auth, access, private, encryption, network, security, user, app, s0, s2, psk, local, shared, license and licence. The code words are user, lock, door, access, master, entry, keypad, alarm, arm, disarm, security, installer, panel, garage, gate, duress, pairing, setup, homekit, auth, verification and unlock. An underscore or a hyphen may come between the words, as in api_key, api-key or gate_code. A name ending in key, token, PIN or code may end in s as well, and any of these names in a number, as in apiKeys, userCodes or code_2.

  Everything held under such a name is masked too, value by value, and a list or group of settings keeps its shape. So is a change to anything held under one. A state's display copy, its name followed by `.ui` as in `userCode.ui`, is masked with it. A variable counts by its own name: one called `alarm_code` has its value masked, and so does every change to it. A blank value or a tick box is left as it is, so you can still see whether the setting is used, and so is a number under a name ending in token or tokens, which is a count.
- **Values with a personal name**, in the same places and in the same way. A name counts when it has latitude, longitude, coordinates or coords in it, unless they are a colour's, or when its last word is one of these:
  - lat, lng, lon, lat long, GPS, GPS location or GPS position, as in homeLat or home_lon
  - email, email to, email from, email address or mail address, as in notifyEmail, when the value has an @ in it
  - phone, phone number, mobile number or cell number, when the value has five digits or more, so a presence variable called BobsPhone that says home or away is kept
  - street, street address, home address, postal address, mailing address, billing address or delivery address, postcode or zip code

  A device's own `address`, which is its Z-Wave node or its place on your network, is not masked, because a recording says little without it.
- **Event log lines whose source has the word Lock in it.** The line is kept but its text is replaced, because lock plugins can log door codes. A lock plugin whose name does not have the word Lock in it is not caught.
- **Runs of bytes in event log lines from Z-Wave**, that is lines whose source starts with Z-Wave. With Z-Wave debug logging on, Indigo prints the frames it sends and receives, and a lock's frames can carry a door code. A run of bytes that holds 0x63 or 0x98, in hex or as decimal numbers, or a whole frame of a kind that can carry a door code or key material, is written `**`. The rest of the line is kept, which also means an ordinary reading that happens to hold 63 or 98 is masked, and a code printed in words or digits rather than as frame bytes is not. A Z-Wave frame printed by any other source is not caught.

The masking goes by these names only, so a credential kept under any other name, such as sessionId, hash or login, is written as it is, and so are a person's name and the words of an ordinary event log line. Treat the recording files as private.

## What probe results hold

The edit-probe and automation results keep every event log line logged while the probes run, from any plugin, whether **Record** is ticked or not. A line whose source has the word Lock in it has its text replaced there too, and so does each run of bytes in a Z-Wave line that could hold a door code, whatever **Mask credentials** says. Apart from those lines, the results hold what concerns the probes' own test objects and the plugin itself.

## How long it keeps them

**Keep recordings for (days)** in **Configure** sets how many days of recording files to keep, 30 to start with. Older ones are deleted at start, when you click **Save**, and every hour, whether **Record** is ticked or not. 0 keeps every day. Of these files only the dated recordings are ever deleted. Probe results and C21 reports stay until you delete them. The working files of an automation-probe run that stopped part way, named with `.spec`, `.part-run` or `.part-restart`, are removed at the next start.

## Stopping it and removing it

- To stop recording, untick **Record** in **Configure** and click **Save**. The event log says `recording switched off: nothing more is written`.
- To remove everything the plugin has written, delete the `Conformance` folder in `Library/Application Support` in your home folder. With a **Capture tools folder** set, the results of **Run Probes** and of the HTTP and message probes are in its `data/golden`, and an install from before 0.2.0 keeps its files in the older folder named above.
- The probes' test objects are deleted by the probes themselves. If a run stopped part way, see [When something goes wrong](troubleshooting.md).
