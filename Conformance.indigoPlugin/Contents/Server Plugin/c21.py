#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    c21.py
# Description: Probe C21: Indigo's Z-Wave senders and its disabled interface, measured during
#              a Z-Wave controller backup. A person runs it from five menu items (or the five
#              actions of the same names):
#                1 start watching: the devices C21 may touch are chosen in its dialog (a
#                  mains-powered Z-Wave dimmer or relay, and optionally a Z-Wave plug with an
#                  energy meter; no defaults), then isEnabled() is sampled every 0.2 s and
#                  every Z-Wave frame in and out and every Z-Wave and Conformance log line
#                  journalled, for 30 minutes at most;
#                2 senders while disabled: each harmless indigo.zwave sender called once;
#                3 sends while enabled: four Basic Gets (sendMode 0 and 1, waited and not), a
#                  Configuration Get read before any Set and a Set only of the value the device
#                  and Indigo already agree on, ping, beep, and one meter reset on the chosen
#                  plug, only when Indigo holds its total as 0.0 and its meter then reads 0 kWh;
#                4 before a restart: noted, so the next start records isEnabled() at once and
#                  after 60 s, and Indigo's two Z-Wave debug flags as booleans only;
#                5 finish: the report, plugin-recordings/c21-<date>_<time>.json (0600),
#                  and the line that sums it up, which goes in the event log too.
#              It acts only on the devices chosen at C21 1, checked again by id and node each
#              time a step runs. Nothing here raises into Indigo: every call is caught and
#              journalled.
#              Never journalled, counted only: frames of classes that can carry a door code or
#              key material (User Code, Security, Security 2, Transport Service, Door Lock
#              Logging, Entry Control, User Credential, or a Notification holding 0x63 or
#              0x98), Z-Wave Lock Manager's lines and lines naming a lock; codes in a line are
#              masked in any byte form. Every other frame to or from a lock, or a node whose
#              traffic Indigo encrypts with S0 (both found at C21 1, whatever their node, from
#              either of a device's two props sources; a device whose props cannot be read
#              stops C21 1), is kept with its decrypted payload masked, and the report says so;
#              in a line, such a frame's bytes, and every run of bytes in a line naming such a
#              node, are masked too. While a step runs only Indigo's own sources and
#              Conformance are kept.
#              The step start line is "C21 <n>: ... starting", never "probes started", which a
#              log watcher may excuse errors by.
# Author:      CliveS & Claude Opus 5.5
# Date:        19-11-2026 10:10 GMT; 19-11-2026 10:31 GMT the review's findings;
#              20-11-2026 15:10 GMT 2.0: the devices chosen in a dialog, no house built in,
#              lock and S0 frames kept with the payload masked; 20-11-2026 16:50 GMT the
#              review's findings: lock and S0 frames masked in lines too, the lock check reads
#              both props sources and refuses when it cannot read either; 20-11-2026
#              17:20 GMT the second review's: a frame in a line read from every 0x01 in
#              its run, decimals between spaces, a node in hex or after from or to;
#              20-11-2026 17:50 GMT two comments reworded; 20-11-2026 18:30 GMT 2.1, the
#              fourth review's: the chosen dimmer or relay is "sender" in the run and the
#              report, the summary is "summary" and is logged as well, a battery device is
#              refused as the plug too, and log lines split where a semicolon joined them
# Version:     2.1

import datetime
import json
import os
import re
import threading
import time

try:
    import indigo
except ImportError:      # the tests load this module with a stand-in for indigo
    indigo = None

import recorder_core as rc

# ============================================================
# Constants
# ============================================================

HOLD_SECONDS     = 30 * 60   # a run closes itself this long after it opened
SAMPLE_SECONDS   = 0.2       # how often isEnabled() is read
AFTER_SECONDS    = 3.0       # frames and lines kept with a call: this long after it returned
REPORT_WAIT      = 10.0      # how long step 3 waits for the 70 06 report
RESTART_RECHECK  = 60.0      # after a restart, isEnabled() is read again this much later
CALL_TIMEOUT     = 30.0      # a call that has not returned by then is recorded and left behind
JOURNAL_SIZE_CAP = 200000    # records kept in memory; the journal file keeps every one

OPEN_NAME        = "c21-open.json"
ZWAVE_PLUGIN_ID  = "com.perceptiveautomation.indigoplugin.zwave"   # a name, never opened
# Indigo's own Z-Wave prefs file, under getInstallFolderPath(). It also holds the network key,
# so only read_debug_flags() opens it, and that keeps two booleans and nothing else.
ZWAVE_PREFS      = os.path.join("Preferences", "Plugins", f"{ZWAVE_PLUGIN_ID}.indiPref")
DEBUG_FLAGS      = ("mainDebugLogging", "moreDebugLogging")

# The two devices C21 may touch, chosen in C21 1's dialog (no defaults) and kept for the run
# by id, name and node, under these keys in the run and the report. "sender" is the dimmer or
# relay the Basic Gets, the configuration read and write, ping and beep go to. "plug" is the
# metered plug of the meter reset, and is optional.
SENDER       = "sender"
PLUG         = "plug"
SENDER_FIELD = "c21Sender"     # the dialog's fields (MenuItems.xml, Actions.xml)
PLUG_FIELD   = "c21Plug"
NO_PLUG      = "none"          # the plug list's first item: skip the meter reset

BASIC_GET    = [0x20, 0x02]
CONFIG_PARAM = 1
CONFIG_GET   = [0x70, 0x05, CONFIG_PARAM]
# Meter Get for the kWh total (scale 0, rate type not given). Indigo's accumEnergyTotal is the
# last reading it heard, and with energy polling off on a plug it can be old, so the reset waits
# for the meter's own answer.
METER_GET    = [0x32, 0x01, 0x00]
METER_KWH    = 0           # the electric meter's kWh scale
ELECTRIC     = 0x01        # the electric meter type
# A reading's rate type: 0 not given, 1 import, 2 export. An exported total of 0 says nothing
# about what the plug has passed to its load, so it is not taken.
IMPORT_RATES = (0, 1)
# The size used for the one Set sent while Z-Wave is disabled, when there is no report to read
# it from. A Configuration Set carries the value as a number of that many bytes, so a send that
# did slip through writes the same number, Indigo's stored value, whatever the size.
DISABLED_PARAM_SIZE = 1

# (sendMode, waitUntilAck) for the four Basic Gets of step 3, in order.
BASIC_GET_MODES = ((0, True), (0, False), (1, True), (1, False))

# Every indigo.zwave method that sends something (Indigo 2025.2's module). Step 2
# calls the four whose effect is harmless if it did go out, or went out later on Enable (a
# sender may queue). The other three change the network if they ever reach the stick, so they
# are never called, and the report says why.
SENDERS = (
    ("sendRaw", True, "a Basic Get to the chosen dimmer or relay"),
    ("sendConfigParm", True, "parameter 1 of the chosen dimmer or relay set to the value "
                             "Indigo stores for it"),
    ("exitInclusionExclusionMode", True, "ends a mode that is not running"),
    ("stopNetworkOptimize", True, "stops an optimisation that is not running"),
    ("enterInclusionMode", False, "not called: it would let a device join the network if it "
                                  "went out, now or queued until Enable"),
    ("enterExclusionMode", False, "not called: it would let a device be removed if it went "
                                  "out, now or queued until Enable"),
    ("startNetworkOptimize", False, "not called: it rewrites the routes around a node if it "
                                    "went out, now or queued until Enable"),
)

# Command classes never journalled, wrapped or not. Counted only. User Code carries door codes
# and Security the S0 lock's encrypted traffic and nonces (the decision's two). The rest can
# carry a code or key material with no 0x63 byte in sight: Security 2's encrypted traffic and
# nonces; a Transport Service segment of any long command (a later segment holds only its
# middle); a Door Lock Logging record (it holds the code used); Entry Control's keypad digits;
# User Credential's credentials.
DROP_CLASSES = {0x63: "0x63 User Code", 0x98: "0x98 Security", 0x9F: "0x9F Security 2",
                0x55: "0x55 Transport Service", 0x4C: "0x4C Door Lock Logging",
                0x6F: "0x6F Entry Control", 0x83: "0x83 User Credential"}
# The two bytes a door code travels behind. A frame that cannot be read class by class is
# dropped, and a run of bytes in a line masked, when one of them appears in it anywhere.
CODE_BYTES = (0x63, 0x98)
# Classes whose parameters can hold a whole other command (a keypad Notification's event
# parameters can be a User Code Report): such a frame is dropped when 0x63 or 0x98 appears
# anywhere in its command.
SCAN_CLASSES = {0x71: "0x71 Notification"}
# No lock is built in. C21 1 finds every lock and every node whose traffic Indigo encrypts with
# S0, whatever its node, and keeps their nodes and names for the run: every frame to or from one
# of them is kept with its payload masked (what Indigo hands a plugin is the decrypted command),
# lines naming one are dropped, and in other lines a run of bytes holding such a frame, or every
# run of bytes in a line that names one of their nodes, is masked (mask_line). When it cannot
# look, or cannot read a Z-Wave device's settings to tell, C21 1 refuses to start.
MASKED       = "**"
MASK_REASON  = "a lock or an S0 node: payload masked"
MASKING_NOTE = ("Every frame to or from a lock, or a node whose traffic Indigo encrypts with S0 "
                "(found at C21 1, whatever their node), is kept with its decrypted payload "
                "masked: bytes is null and hex and command are \"**\". In a log line, a run of "
                "bytes (hex, or decimals between commas or spaces) that holds such a frame "
                "anywhere in it, and every run of bytes in a line that names such a node "
                "(\"node <n>\", \"node 0x<nn>\", \"from <n>\" or \"to <n>\"), is \"**\" too. "
                "Frames of classes that can carry a door code or key material are dropped and "
                "only counted.")

# Serial API frames: SOF, LEN, type, function. Where each function puts the node and the
# command, as (node index, length index); the command starts just after the length byte.
SERIAL_LAYOUTS = {
    0x04: (5, 6),    # APPLICATION_COMMAND_HANDLER: rxStatus, node, length, command
    0xA8: (6, 7),    # ..._BRIDGE: rxStatus, destination, node, length, command
    0x13: (4, 5),    # SEND_DATA: node, length, command, tx options, callback id
    0xA9: (5, 6),    # SEND_DATA_BRIDGE: source, node, length, command
}
# The way each layout travels. Only a request (type 0x00) going that way is read with it: the
# controller's SEND_DATA response (type 0x01) and its transmit-status callback (a request
# coming in) carry a callback id and a status where the layout expects a node and a command.
SERIAL_DIRECTION = {0x04: "in", 0xA8: "in", 0x13: "out", 0xA9: "out"}

# A run of two or more hex bytes in a log line ("[20 02]", "0x70, 0x05", "63-03", "63:03"),
# a run of hex digits with no separator ("630301"), a list of decimal bytes between commas
# ("99, 3, 1"), and five or more decimal bytes with only spaces between them ("1 9 0 4 0"),
# for masking. Each is read on the line as it came, and runs that overlap are masked as one.
_HEX_GROUP = re.compile(r"(?<![0-9A-Za-z])(?:0[xX])?[0-9A-Fa-f]{2}"
                        r"(?:[\s,:.\-]+(?:0[xX])?[0-9A-Fa-f]{2})+(?![0-9A-Za-z])")
_HEX_TOKEN = re.compile(r"(?:0[xX])?([0-9A-Fa-f]{2})")
_HEX_RUN   = re.compile(r"(?<![0-9A-Za-z])(?:0[xX])?([0-9A-Fa-f]{4,})(?![0-9A-Za-z])")
_DEC_LIST  = re.compile(r"(?<![0-9A-Za-z.])\d{1,3}(?:[ \t]*,[ \t]*\d{1,3})+(?![0-9A-Za-z.])")
_DEC_RUN   = re.compile(r"(?<![0-9A-Za-z.])\d{1,3}(?:[ \t]+\d{1,3}){4,}(?![0-9A-Za-z.])")
# A node named in a line as a number, decimal or hex ("node 12", "Node: 12", "nodeId 012",
# "node 0x0C", "from 12", "to 12"), for masking a line that names a lock's or an S0 node's.
# "from" and "to" can be followed by a number that is no node: the line's runs of bytes are
# then masked for nothing, the safe mistake.
_NODE_WORD = re.compile(r"(?i)(?<![0-9A-Za-z])(?:node\s*(?:id)?|from|to)\s*[:#=]?\s*"
                        r"(?:0x([0-9A-Fa-f]{1,2})|(\d{1,3}))(?![0-9A-Za-z])")

# The sources whose lines are journalled while step 2 or 3 runs: Indigo's own, wherever it
# writes a sender's line, and Conformance's. Others (plugins' debug output above all) can
# print a door code in any form, so they are left out even then.
STEP_SOURCES = frozenset(("Z-Wave", "Conformance", "Indigo Server", "Error", "Warning"))

# One of the two debug flags as Indigo writes a bool pref: <name type="bool">false</name>. The
# value group admits only true or false, so nothing else in the file can be captured by it.
_FLAG_LINE = re.compile(rb"<(mainDebugLogging|moreDebugLogging)(?:\s[^<>]*)?>\s*(true|false)\s*"
                        rb"</\1\s*>")

# Diff paths kept as a device's "state change": states, energy, error, stamps, config values.
STATE_SEGMENTS = frozenset((
    "states", "energyAccumTotal", "energyAccumTimeDelta", "energyAccumBaseTime",
    "energyCurLevel", "errorState", "lastChanged", "lastSuccessfulComm", "onState",
    "brightness", "zwConfigVals", "zwConfigValsStr", "AccumEnergyBaseTime",
))

# ============================================================
# Frames and lines, with no Indigo
# ============================================================


def as_byte_list(raw):
    """A frame's bytes as a list of ints 0-255, or None when they cannot be read as such."""
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        return list(raw)
    if isinstance(raw, str):
        tokens = [t for t in re.split(r"[\s,]+", raw.strip()) if t]
        out = []
        for tok in tokens:
            m = re.fullmatch(r"(?:0[xX])?([0-9A-Fa-f]{1,2})", tok)
            if not m:
                return None
            out.append(int(m.group(1), 16))
        return out or None
    try:
        out = []
        for v in raw:
            if isinstance(v, bool):
                return None
            n = int(v)
            if not 0 <= n <= 255:
                return None
            out.append(n)
        return out
    except Exception:
        return None


def serial_payload(frame, direction=None):
    """(node, command bytes) of a Serial API request whose layout is known and which travels
    the way that layout does ("in" or "out"; None takes either), else None."""
    if len(frame) < 4 or frame[0] != 0x01 or frame[2] != 0x00:
        return None
    layout = SERIAL_LAYOUTS.get(frame[3])
    if layout is None:
        return None
    if direction is not None and SERIAL_DIRECTION[frame[3]] != direction:
        return None
    node_at, len_at = layout
    if len(frame) <= len_at:
        return None
    n = frame[len_at]
    start = len_at + 1
    if n < 1 or start + n > len(frame):
        return None
    return frame[node_at], frame[start:start + n]


def command_classes(payload, depth=0):
    """(classes, complete): every command class in a command, encapsulated ones included
    (Multi Channel, Supervision, CRC-16, Multi Command). complete is False when a wrapper
    does not hold what its own bytes say it holds, so the caller can be careful."""
    if not payload:
        return set(), True
    cc = payload[0]
    out = {cc}
    if depth >= 6:
        return out, False
    cmd = payload[1] if len(payload) > 1 else None
    inners = None
    if cc == 0x60 and cmd == 0x0D:          # Multi Channel Command Encapsulation
        inners = [payload[4:]]
    elif cc == 0x60 and cmd == 0x06:        # Multi Instance Command Encapsulation (v1)
        inners = [payload[3:]]
    elif cc == 0x6C and cmd == 0x01:        # Supervision Get
        if len(payload) < 4 or 4 + payload[3] > len(payload):
            return out, False
        inners = [payload[4:4 + payload[3]]]
    elif cc == 0x56 and cmd == 0x01:        # CRC-16 Encapsulated Command
        inners = [payload[2:-2]]
    elif cc == 0x8F and cmd == 0x01:        # Multi Command Encapsulated
        if len(payload) < 3:
            return out, False
        inners, at = [], 3
        for _ in range(payload[2]):
            if at >= len(payload) or at + 1 + payload[at] > len(payload):
                return out, False
            inners.append(payload[at + 1:at + 1 + payload[at]])
            at += 1 + payload[at]
    if inners is None:
        return out, True
    complete = True
    for inner in inners:
        if not inner:
            return out, False
        got, ok = command_classes(inner, depth + 1)
        out |= got
        complete = complete and ok
    return out, complete


def innermost(payload, depth=0):
    """The command inside any Multi Channel, Supervision or CRC-16 wrapper."""
    if depth >= 6 or len(payload) < 2:
        return payload
    cc, cmd = payload[0], payload[1]
    if cc == 0x60 and cmd == 0x0D and len(payload) > 4:
        return innermost(payload[4:], depth + 1)
    if cc == 0x60 and cmd == 0x06 and len(payload) > 3:
        return innermost(payload[3:], depth + 1)
    if cc == 0x6C and cmd == 0x01 and len(payload) >= 4:
        return innermost(payload[4:4 + payload[3]], depth + 1)
    if cc == 0x56 and cmd == 0x01 and len(payload) > 4:
        return innermost(payload[2:-2], depth + 1)
    return payload


def secret_in(command):
    """Why a command must never be journalled, or None: a class of DROP_CLASSES anywhere in
    it, wrapped or not, or one of SCAN_CLASSES with 0x63 or 0x98 anywhere in its bytes."""
    classes, _complete = command_classes(command)
    hit = sorted(classes & set(DROP_CLASSES))
    if hit:
        return DROP_CLASSES[hit[0]]
    scan = sorted(classes & set(SCAN_CLASSES))
    if scan and set(command) & set(CODE_BYTES):
        return f"{SCAN_CLASSES[scan[0]]} holding 0x63 or 0x98"
    return None


def frame_verdict(raw, direction=None, lock_nodes=()):
    """("keep", node, payload, layout), ("mask", node, payload, layout) or ("drop", reason,
    None, None).

    A frame whose layout is known is dropped when secret_in() finds a reason in its command,
    and otherwise masked when it goes to or comes from one of lock_nodes (a lock or an S0
    node: the command is what Indigo decrypted). Bytes with no Serial API framing at all (not
    starting 0x01) are checked as a bare command the same way. A frame whose layout is not
    known, or whose wrapper does not add up, is dropped when 0x63 or 0x98 appears anywhere in
    it: losing a harmless frame is the safe mistake. Bytes that cannot be read at all are
    dropped too, since they cannot be checked."""
    frame = as_byte_list(raw)
    if frame is None:
        return "drop", "unreadable bytes", None, None
    parsed = serial_payload(frame, direction)
    if parsed is not None:
        node, payload = parsed
        why = secret_in(payload)
        if why:
            return "drop", why, None, None
        if node in lock_nodes:
            return "mask", node, payload, "serial"
        if command_classes(payload)[1]:
            return "keep", node, payload, "serial"
    elif frame and frame[0] != 0x01:
        why = secret_in(frame)
        if why:
            return "drop", f"{why} (no framing)", None, None
    hit = sorted(set(frame) & set(CODE_BYTES))
    if hit:
        return "drop", f"{DROP_CLASSES[hit[0]]} (unparsed frame)", None, None
    return "keep", None, None, "unparsed"


def hex_of(values):
    return " ".join(f"{v:02X}" for v in values)


def _run_readings(digits):
    """The byte lists a run of hex digits can stand for: its pairs from the start, and, when
    it has an odd number of digits, its pairs from the second digit as well."""
    starts = (0,) if len(digits) % 2 == 0 else (0, 1)
    return [[int(digits[i:i + 2], 16) for i in range(s, len(digits) - 1, 2)] for s in starts]


def _named_nodes(text):
    """Every node a line names (_NODE_WORD), as ints."""
    return [int(h, 16) if h else int(d) for h, d in _NODE_WORD.findall(text)]


def _group_bytes(m):
    return [[int(t, 16) for t in _HEX_TOKEN.findall(m.group(0))]]


def _decimal_bytes(m):
    return [[int(t) for t in re.findall(r"\d+", m.group(0))]]


# Each kind of run in a line, and how to read its bytes (a list of readings).
_RUNS = ((_HEX_GROUP, _group_bytes), (_HEX_RUN, lambda m: _run_readings(m.group(1))),
         (_DEC_LIST, _decimal_bytes), (_DEC_RUN, _decimal_bytes))


def mask_line(message, lock_nodes=()):
    """(message, runs masked): a run of bytes becomes "**" when 0x63 or 0x98 appears in it,
    so a line that carries a door code is never journalled, and when it holds, from any 0x01
    in it, a Serial API frame that frame_verdict() would drop or mask: one of a class that can
    carry a code or key material, or one to or from lock_nodes (the locks and S0 nodes found
    at C21 1). Reading from every 0x01 catches a frame with a byte printed before it in the
    same run (an ACK, a length, a time) or straight after another frame. In a line that names
    one of lock_nodes (_NODE_WORD: "node <n>", "node 0x<nn>", "from <n>", "to <n>"), every run
    becomes "**". A run is hex bytes with spaces, commas, colons, dots or hyphens between
    them, hex digits with nothing between them, decimal bytes between commas, or five or more
    decimal bytes between spaces (where 0x63 is 99 and 0x98 is 152). Every kind is read on the
    line as it came, and runs that overlap are masked as one. A frame printed some other way
    (a bare command beside a node named some other way) is not recognised: the lock's name in
    a line still drops the whole line (Runner.log_line)."""
    text = str(message)
    locks = tuple(lock_nodes or ())
    names_lock = bool(locks) and any(n in locks for n in _named_nodes(text))

    def as_frame(values):
        # Only a run that holds a whole Serial API frame, read from one of its 0x01 bytes: a
        # bare run of a few bytes is too easily something else (a time, an address, part of
        # a list of numbers). Trailing bytes after the frame are ignored by serial_payload.
        for at, value in enumerate(values):
            if value != 0x01:
                continue
            tail = values[at:]
            if serial_payload(tail) is not None and \
                    frame_verdict(tail, None, locks)[0] in ("drop", "mask"):
                return True
        return False

    def hit(readings):
        return names_lock or any(any(v in CODE_BYTES for v in values) or as_frame(values)
                                 for values in readings)

    spans = sorted([m.start(), m.end()] for pattern, read in _RUNS
                   for m in pattern.finditer(text) if hit(read(m)))
    merged = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    out, at = [], 0
    for start, end in merged:
        out += [text[at:start], MASKED]
        at = end
    out.append(text[at:])
    return "".join(out), len(merged)


def line_base(type_str):
    """The source of a log line without its level: "Z-Wave Error" -> "Z-Wave"."""
    src = str(type_str or "")
    return src.replace(" Error", "").replace(" Warning", "").replace(" Debug", "").strip()


def read_debug_flags(path):
    """Indigo's two Z-Wave debug flags from its prefs file, as booleans (None when absent,
    repeated with different values, or unreadable), with the file's state and when it was
    last saved. The file also holds the network key: it is read a line at a time, only a line
    holding one of the two elements is matched, and only a true or false is kept from it."""
    out = {"file": "missing", "saved_at": None}
    for name in DEBUG_FLAGS:
        out[name] = None
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return out
    except OSError:
        out["file"] = "unreadable"
        return out
    out["saved_at"] = datetime.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
    seen = {}
    try:
        with open(path, "rb") as fh:
            for line in fh:
                for m in _FLAG_LINE.finditer(line):
                    seen.setdefault(m.group(1).decode("ascii"), set()).add(m.group(2) == b"true")
    except OSError:
        out["file"] = "unreadable"
        return out
    out["file"] = "read"
    for name in DEBUG_FLAGS:
        values = seen.get(name)
        out[name] = next(iter(values)) if values and len(values) == 1 else None
    return out


def config_report(payload, param=CONFIG_PARAM):
    """(size, value) from a Configuration Report (70 06) for param, else None. The value is
    signed big-endian over size bytes, as the command class defines it."""
    cmd = innermost(payload)
    if len(cmd) < 5 or cmd[0] != 0x70 or cmd[1] != 0x06 or cmd[2] != param:
        return None
    size = cmd[3] & 0x07
    if size not in (1, 2, 4) or len(cmd) < 4 + size:
        return None
    value = int.from_bytes(bytes(cmd[4:4 + size]), "big", signed=True)
    return size, value


def meter_report(payload):
    """{"scale", "rate", "precision", "raw"} from an electric Meter Report (32 02), else None.
    The scale's third bit (version 4) sits in the top bit of the type byte and the rate type
    in its bits 5 and 6; raw is the reading as sent, signed big-endian, to be divided by
    10 ** precision."""
    cmd = innermost(payload)
    if len(cmd) < 5 or cmd[0] != 0x32 or cmd[1] != 0x02 or cmd[2] & 0x1F != ELECTRIC:
        return None
    size = cmd[3] & 0x07
    if size not in (1, 2, 4) or len(cmd) < 4 + size:
        return None
    scale = ((cmd[2] >> 7) & 0x01) << 2 | ((cmd[3] >> 3) & 0x03)
    raw = int.from_bytes(bytes(cmd[4:4 + size]), "big", signed=True)
    return {"scale": scale, "rate": (cmd[2] >> 5) & 0x03, "precision": cmd[3] >> 5, "raw": raw}


def kwh_report(payload):
    """meter_report() only when it is the kWh total taken in (not given, or import), else
    None: a W reading is no total, and an exported total of 0 says nothing of the other. Nor is
    one from an outlet of its own (Multi Channel, 60 0D, from an endpoint other than 0): the
    device chosen is the whole node."""
    if len(payload) > 2 and payload[0] == 0x60 and payload[1] == 0x0D and payload[2] & 0x7F:
        return None
    got = meter_report(payload)
    if got is None or got["scale"] != METER_KWH or got["rate"] not in IMPORT_RATES:
        return None
    return got


def _is_zero(value):
    """True for a number (not a bool) equal to 0, and nothing else."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0


def parse_config_str(text, param=CONFIG_PARAM):
    """param's value from zwConfigValsStr ("20:1 28:0 1:2 ..."), else None."""
    found = None
    for tok in str(text or "").split():
        key, sep, val = tok.partition(":")
        if sep and key == str(param):
            try:
                n = int(val)
            except ValueError:
                return None
            if found is not None and found != n:
                return None
            found = n
    return found


def _int_value(value):
    """An int setting as an int; anything else (a bool, text, a float) as None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _node_of(dev):
    """A Z-Wave device's node number (its address) as an int, else None."""
    try:
        return int(str(dev.address).strip())
    except Exception:
        return None


def _now_iso(t):
    return datetime.datetime.fromtimestamp(t).isoformat(timespec="milliseconds")


# ============================================================
# The run
# ============================================================


class Runner:
    """One C21 run at a time. The plugin hands it frames, log lines and device changes; the
    menu items and actions call start, step_disabled, step_enabled, before_restart and
    finish. Every public method returns a dict and never raises."""

    def __init__(self, plugin, rec_dir):
        self.plugin   = plugin
        self.rec_dir  = rec_dir
        self.run      = None           # the open run's state, as saved in OPEN_NAME
        self.records  = []
        self.dropped  = {}             # frames never journalled, counted by why
        self.lines_dropped = {}        # lines never journalled, counted by why
        self.busy     = None           # the step now running on its own thread
        self._lock    = threading.RLock()
        self._seq     = 0
        self._fh      = None
        self._stop    = threading.Event()
        self._sampler = None
        self._last_enabled = ("unset",)
        self._expect  = None           # what step 3 is waiting for in the incoming frames
        self._subscribed = set()      # the subscriptions this process has made
        self._close_when_free = False
        # Seams for the tests: the clock, the waits, how threads start, and whether a call is
        # given its own thread with a time limit (None: called in line).
        self.clock        = time.time
        self.sleep        = time.sleep
        self.wait_event   = lambda event, seconds: event.wait(seconds)
        self.spawn        = self._spawn_thread
        self.call_timeout = CALL_TIMEOUT

    # --------------------------------------------------------
    # Small helpers
    # --------------------------------------------------------

    def _log(self, level, message):
        try:
            getattr(self.plugin.logger, level)(message)
        except Exception:
            pass

    def _spawn_thread(self, target, name):
        th = threading.Thread(target=target, name=name, daemon=True)
        th.start()
        return th

    def _open_path(self):
        return os.path.join(self.rec_dir, OPEN_NAME)

    def _save_state(self):
        if self.run is not None:
            rc.write_private_json(self._open_path(), self.run)

    def _remove_state(self, run):
        """Remove the open run's file when it is run's: another run may have opened since."""
        try:
            with open(self._open_path(), encoding="utf-8") as fh:
                if json.load(fh).get("stamp") != run["stamp"]:
                    return
        except FileNotFoundError:
            return
        except Exception:
            pass                    # it cannot be read, so it is no use to any run
        try:
            os.remove(self._open_path())
        except OSError:
            pass

    def _journal_path(self, run=None):
        run = run or self.run
        return os.path.join(self.rec_dir, f"c21-{run['stamp']}-journal.jsonl")

    def report_path(self, run=None):
        run = run or self.run
        return os.path.join(self.rec_dir, f"c21-{run['stamp']}.json")

    def _open_journal(self):
        os.makedirs(self.rec_dir, mode=0o700, exist_ok=True)
        fd = os.open(self._journal_path(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self._fh = os.fdopen(fd, "a", encoding="utf-8", errors="backslashreplace")

    def _close_journal(self):
        if self._fh is not None:
            try:
                self._fh.close()
            except Exception:
                pass
            self._fh = None

    def _j(self, kind, **info):
        """Append one record to the open run's journal (memory and file). No run, no record."""
        with self._lock:
            if self.run is None:
                return None
            self._seq += 1
            rec = {"t": self.clock(), "seq": self._seq, "kind": kind}
            rec.update(info)
            if len(self.records) < JOURNAL_SIZE_CAP:
                self.records.append(rec)
            try:
                if self._fh is not None:
                    self._fh.write(json.dumps(rec, separators=(",", ":"), ensure_ascii=False,
                                              default=lambda v: repr(v)[:200]) + "\n")
                    self._fh.flush()
            except Exception:
                pass
            return rec

    def _refuse(self, step, reason):
        self._log("warning", f"C21 {step} refused: {reason}")
        self._j("refused", step=step, reason=reason)
        return {"started": False, "reason": reason}

    def _enabled(self):
        """(isEnabled() as a bool, None) or (None, "Type: message")."""
        try:
            return bool(indigo.zwave.isEnabled()), None
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}"

    def _subscribe(self):
        """Both frame subscriptions, once per plugin process (Indigo offers no unsubscribe, so
        frames outside a run are let go in frame()). One that raised, say with Z-Wave not
        running after a restart, is tried again at the next step."""
        for name in ("subscribeToIncoming", "subscribeToOutgoing"):
            if name in self._subscribed:
                continue
            try:
                getattr(indigo.zwave, name)()
                self._subscribed.add(name)
                self._j("subscribed", call=name)
            except Exception as exc:
                self._j("subscribe_failed", call=name, error=f"{type(exc).__name__}: {exc}")

    # --------------------------------------------------------
    # The devices C21 may touch: chosen at C21 1, checked again at every step
    # --------------------------------------------------------

    def _device(self, value):
        """(device, None) for a device id from the dialog, (None, None) when nothing (or "no
        plug") was chosen, or (None, why)."""
        text = str(value if value is not None else "").strip()
        if not text or text == NO_PLUG:
            return None, None
        try:
            dev_id = int(text)
        except ValueError:
            return None, f'"{text}" is not a device id'
        dev = self._fresh(dev_id)
        if dev is None:
            return None, f"there is no device with id {dev_id}"
        return dev, None

    def usable(self, dev, role):
        """None when C21 may use dev as role (SENDER: a mains-powered Z-Wave dimmer or relay.
        PLUG: a mains-powered Z-Wave device with an energy meter), else why not, in plain words.
        Never a lock, a node whose traffic Indigo encrypts or a battery device, for either."""
        name = getattr(dev, "name", "?")
        if getattr(dev, "protocol", None) != indigo.kProtocol.ZWave:
            return f'"{name}" is not a Z-Wave device'
        try:
            lock = self._is_lock(dev)
        except Exception:
            return (f'"{name}" could not be checked for S0 security (its settings cannot be '
                    "read), so C21 will not send to it")
        if lock:
            return f'"{name}" is a lock or uses S0 security, and C21 never sends to either'
        if _node_of(dev) is None:
            return f'"{name}" has no Z-Wave node number'
        if getattr(dev, "batteryLevel", None) is not None:
            return (f'"{name}" runs on a battery: choose a mains-powered '
                    + ("dimmer or relay" if role == SENDER else "plug"))
        if role == SENDER:
            kinds = tuple(k for k in (getattr(indigo, "DimmerDevice", None),
                                      getattr(indigo, "RelayDevice", None)) if isinstance(k, type))
            if not kinds or not isinstance(dev, kinds):
                return f'"{name}" is not a dimmer or relay'
        elif getattr(dev, "energyAccumTotal", None) is None:
            return f'"{name}" has no energy meter'
        else:
            try:
                shared = self._shares_node(dev)
            except Exception as exc:
                return (f'what else is on the Z-Wave node of "{name}" (a lock or another outlet, '
                        f"say) could not be looked up: {type(exc).__name__}: {exc}")
            if shared:
                return (f'"{name}" shares its Z-Wave node with other devices, and a meter reset '
                        "might clear their totals too")
        return None

    def _shares_node(self, dev):
        """True when another Indigo device is on dev's node (one outlet of several, say)."""
        node = _node_of(dev)
        return any(other.id != dev.id and _node_of(other) == node
                   for other in indigo.devices.iter("indigo.zwave")
                   if getattr(other, "protocol", None) == indigo.kProtocol.ZWave)

    def check_choice(self, sender, plug):
        """(devices, errors) for the dialog's two values: devices as the run keeps them
        ({"sender": {"id", "name", "node"}, "plug": ...}), errors by field id."""
        devices, errors = {}, {}
        dev, why = self._device(sender)
        if dev is None:
            errors[SENDER_FIELD] = why or ("choose a Z-Wave dimmer or relay for the sender, ping "
                                           "and beep tests")
        else:
            why = self.usable(dev, SENDER)
            if why:
                errors[SENDER_FIELD] = why
            else:
                devices[SENDER] = {"id": dev.id, "name": dev.name, "node": _node_of(dev)}
        dev, why = self._device(plug)
        if why:
            errors[PLUG_FIELD] = why
        elif dev is not None:
            why = self.usable(dev, PLUG)
            if why:
                errors[PLUG_FIELD] = why
            elif SENDER in devices and dev.id == devices[SENDER]["id"]:
                errors[PLUG_FIELD] = "choose a different device for the meter reset, or none"
            else:
                devices[PLUG] = {"id": dev.id, "name": dev.name, "node": _node_of(dev)}
        return devices, errors

    def _candidates(self, role):
        out = []
        try:
            devs = list(indigo.devices.iter("indigo.zwave"))
        except Exception:
            return []
        for dev in devs:
            try:
                if self.usable(dev, role) is None:
                    out.append((str(dev.id), f"{dev.name} (node {_node_of(dev)})"))
            except Exception:
                continue
        return sorted(out, key=lambda item: item[1].lower())

    def sender_list(self):
        """The dialog's list for the dimmer or relay: every device C21 may use as one."""
        return self._candidates(SENDER)

    def plug_list(self):
        """The dialog's list for the plug: "none" first, then every Z-Wave meter C21 may use."""
        return [(NO_PLUG, "- none: skip the meter reset -")] + self._candidates(PLUG)

    def target(self, key):
        """(device, None) for the device chosen at C21 1 for key, read now and checked again
        (still there, still Z-Wave at the same node, still one C21 may use), or (None, why)."""
        chosen = ((self.run or {}).get("devices") or {}).get(key)
        if not chosen:
            return None, ("no plug was chosen at C21 1" if key == PLUG else
                          "no dimmer or relay was chosen at C21 1")
        name, node = chosen.get("name"), chosen.get("node")
        dev = self._fresh(chosen.get("id"))
        if dev is None:
            return None, f'"{name}" (id {chosen.get("id")}) is no longer there'
        if getattr(dev, "protocol", None) != indigo.kProtocol.ZWave or _node_of(dev) != node:
            return None, f'"{name}" is no longer a Z-Wave device at node {node}'
        why = self.usable(dev, key)
        if why:
            return None, why
        return dev, None

    def _fresh(self, dev_id):
        try:
            return indigo.devices[dev_id]
        except Exception:
            return None

    # --------------------------------------------------------
    # What the plugin hands over
    # --------------------------------------------------------

    def frame(self, direction, cmd, extra=None):
        """A frame from zwaveCommandReceived ("in") or zwaveCommandSent ("out"). extra names
        anything else Indigo passed with it (types and keyword names only)."""
        try:
            run = self.run
            if run is None:
                return
            locks = tuple(run.get("lock_nodes") or ())
            node_id = self._small(cmd, "nodeId")
            raw = None
            try:
                raw = cmd["bytes"]
            except Exception:
                raw = getattr(cmd, "bytes", None)
            verdict, a, payload, layout = frame_verdict(raw, direction, locks)
            if verdict == "drop":
                if a == "unreadable bytes":
                    # Where Indigo keeps the bytes is a guess (cmd["bytes"]): say what it did
                    # pass, by type and key names, never values, so a run that read nothing
                    # still shows why.
                    shape = self._shape(cmd)
                    a = f"unreadable bytes ({shape})"
                    self._j("frame_unreadable", dir=direction, shape=shape)
                self._count_drop(direction, a)
                return
            node = a
            if verdict == "mask" or (isinstance(node_id, int) and node_id in locks):
                # A lock's or an S0 node's frame: when, which way and which node, never what.
                info = {"dir": direction, "node": node, "nodeId": node_id,
                        "endpoint": self._small(cmd, "endpoint"), "bytes": None, "hex": MASKED,
                        "layout": layout, "cmd_type": type(cmd).__name__, "keys": self._keys(cmd),
                        "masked": MASK_REASON}
                if payload is not None:
                    info["command"] = MASKED
                if extra:
                    info["extra"] = extra
                self._j("frame", **info)
                return
            info = {"dir": direction, "node": node,
                    "nodeId": self._small(cmd, "nodeId"), "endpoint": self._small(cmd, "endpoint"),
                    "bytes": as_byte_list(raw), "hex": hex_of(as_byte_list(raw)),
                    "layout": layout, "cmd_type": type(cmd).__name__, "keys": self._keys(cmd)}
            if payload is not None:
                info["command"] = hex_of(payload)
            if extra:
                info["extra"] = extra
            self._j("frame", **info)
            exp = self._expect
            if exp is not None and direction == "in" and payload is not None and \
                    node == exp["node"] and not exp["event"].is_set():
                got = exp["parse"](payload)
                if got is not None:
                    exp["found"] = got
                    exp["event"].set()
        except Exception:
            pass

    def _count_drop(self, direction, why):
        with self._lock:
            key = f"{direction}: {why}"
            self.dropped[key] = self.dropped.get(key, 0) + 1

    @staticmethod
    def _shape(cmd):
        """A frame argument's type and sorted key names ("dict: data, nodeId"): names only."""
        name = type(cmd).__name__
        try:
            keys = sorted(str(k)[:40] for k in cmd.keys())
        except Exception:
            return name
        return f"{name}: {', '.join(keys[:12])}" if keys else name

    @staticmethod
    def _small(cmd, key):
        """cmd's nodeId or endpoint as an int or None; anything else as its type's name."""
        try:
            val = cmd[key]
        except Exception:
            val = getattr(cmd, key, None)
        if val is None or (isinstance(val, int) and not isinstance(val, bool)):
            return val
        return f"<{type(val).__name__}>"

    @staticmethod
    def _keys(cmd):
        try:
            return sorted(str(k) for k in cmd.keys())
        except Exception:
            return None

    def log_line(self, entry):
        """An event-log broadcast entry. Z-Wave and Conformance lines are journalled for the
        whole run, and while step 2 or 3 runs so are Indigo Server, Error and Warning lines,
        because what Indigo writes for a sender may not be under Z-Wave's name. Never
        journalled, only counted: Z-Wave Lock Manager's lines (that plugin logs door codes) and
        any line naming a lock found at C21 1."""
        try:
            run = self.run
            if run is None or entry is None:
                return
            def get(key, default=None):
                try:
                    return entry[key]
                except Exception:
                    return default
            type_str = get("TypeStr")
            base = line_base(type_str)
            if base == "Z-Wave Lock Manager":
                self._count_line_drop("Z-Wave Lock Manager")
                return
            if base not in ("Z-Wave", "Conformance") and not (
                    self.busy in ("2", "3") and base in STEP_SOURCES):
                return
            text = str(get("Message", ""))
            if any(name and name in text for name in run.get("lock_names") or ()):
                self._count_line_drop("names a lock")
                return
            message, masked = mask_line(text, run.get("lock_nodes") or ())
            info = {"typeStr": type_str, "typeVal": rc.to_plain(get("TypeVal")),
                    "timeStamp": rc.to_plain(get("TimeStamp")), "message": message}
            if masked:
                info["masked"] = masked
            self._j("line", **info)
        except Exception:
            pass

    def _count_line_drop(self, why):
        with self._lock:
            self.lines_dropped[why] = self.lines_dropped.get(why, 0) + 1

    def device_updated(self, dev_id, name, diff):
        """A change to one of the two devices: its states, energy, stamps and config values."""
        try:
            if self.run is None:
                return
            ids = {d.get("id") for d in (self.run.get("devices") or {}).values()}
            if dev_id not in ids:
                return
            kept = [d for d in (diff or [])
                    if set(str(d[1]).split(".")) & STATE_SEGMENTS]
            if kept:
                self._j("state", id=dev_id, name=name, diff=kept)
        except Exception:
            pass

    def callback_asked(self, name):
        """Indigo looked up a callback the plugin lacks; a Z-Wave-sounding name is kept, so a
        wrong guess at the outgoing callback's name still shows what Indigo calls."""
        try:
            if self.run is not None and "zwave" in str(name).lower():
                self._j("callback_asked", name=str(name))
        except Exception:
            pass

    # --------------------------------------------------------
    # isEnabled() sampling and the 30-minute close
    # --------------------------------------------------------

    def sample_once(self):
        """Read isEnabled(), journal a change, and close the run once its time is up."""
        if self.run is None:
            return
        enabled, error = self._enabled()
        now_value = (enabled, error)
        if now_value != self._last_enabled:
            self._last_enabled = now_value
            if error is None:
                self._j("enabled", enabled=enabled)
            else:
                self._j("enabled", enabled=None, error=error)
        run = self.run
        if run is not None and self.clock() >= run["deadline"]:
            with self._lock:
                if self.busy:
                    self._close_when_free = True
                    return
            self.finish(because="the 30 minutes were up")

    def _sampler_loop(self, stop):
        """Sample until this sampler's own stop is set. Each sampler has its own: one that
        finish() could not wait out must not carry on into the next run's."""
        while not stop.is_set():
            try:
                self.sample_once()
            except Exception:
                pass
            if self.run is None:
                return
            stop.wait(SAMPLE_SECONDS)

    def _start_sampler(self):
        stop = threading.Event()
        self._stop = stop
        self._last_enabled = ("unset",)
        self._sampler = self.spawn(lambda: self._sampler_loop(stop), "conformance-c21-sampler")

    # --------------------------------------------------------
    # Step 1: start watching
    # --------------------------------------------------------

    def start(self, sender=None, plug=None):
        """C21 1 with the dialog's two values (device ids as text; plug may be "none"). A
        refusal over the choice also carries "errors", by field id, for the dialog."""
        try:
            with self._lock:
                if self.run is not None:
                    return self._refuse("1", f"a run is already open, since "
                                             f"{self.run['opened_at']}. Choose C21 5 to finish "
                                             "it first")
            devices, errors = self.check_choice(sender, plug)
            if errors:
                res = self._refuse("1", ". ".join(errors[k] for k in sorted(errors)))
                res["errors"] = errors
                return res
            try:
                lock_nodes, lock_names = self.find_locks()
            except Exception as exc:
                return self._refuse("1", "could not check which Z-Wave nodes are locks or use S0 "
                                         f"security ({type(exc).__name__}: {exc}), so nothing "
                                         "was started")
            now = self.clock()
            with self._lock:
                if self.run is not None:
                    return self._refuse("1", "a run was opened meanwhile")
                self.records, self.dropped, self.lines_dropped, self._seq = [], {}, {}, 0
                self.run = {"stamp": datetime.datetime.fromtimestamp(now).strftime("%Y-%m-%d_%H%M%S"),
                            "opened": now, "opened_at": _now_iso(now),
                            "deadline": now + HOLD_SECONDS, "devices": devices, "done": [],
                            "ended": [], "lock_nodes": lock_nodes, "lock_names": lock_names,
                            "restart_coming": False, "restarts": 0,
                            "plugin_version": str(getattr(self.plugin, "pluginVersion", ""))}
                try:
                    self._open_journal()
                    self._save_state()
                except Exception:
                    # Left open it would have no sampler to close it, and refuse the next C21 1.
                    self._close_journal()
                    self._remove_state(self.run)
                    self.run = None
                    raise
            self._j("opened", devices=devices, deadline=_now_iso(self.run["deadline"]),
                    indigo_version=self._indigo_version())
            self._subscribe()
            self._start_sampler()
            until = datetime.datetime.fromtimestamp(self.run["deadline"]).strftime("%H:%M")
            self._log("info", f"C21 1: watching Z-Wave until C21 5, or {until} at the latest")
            return {"started": True, "report": self.report_path()}
        except Exception as exc:
            return self._failed("1", exc)

    @staticmethod
    def _prop(props, key):
        try:
            return props[key]
        except Exception:
            return None

    def _is_lock(self, dev):
        """A Z-Wave lock, or any node whose traffic Indigo encrypts: the lock device type, or
        either of its two props sources (ownerProps, and globalProps under the Z-Wave plugin)
        saying so (_props_say_lock). Raises ValueError when neither source can be read: C21
        cannot tell, so it must not take the device as safe."""
        if str(getattr(dev, "deviceTypeId", "") or "") == "zwLockType":
            return True
        sources = []
        for get in (lambda: dev.ownerProps, lambda: dev.globalProps[ZWAVE_PLUGIN_ID]):
            try:
                sources.append(get())
            except Exception:
                pass
        if not sources:
            raise ValueError(f'the settings of "{getattr(dev, "name", "?")}" cannot be read, so '
                             "whether it is a lock or uses S0 security is not known")
        return any(self._props_say_lock(props) for props in sources)

    def _props_say_lock(self, props):
        """A lock relay (IsLockSubType), a device driven through Door Lock (0x62), or a device
        with classes under S0 (zwEncryptClassCmdMap / ...Str, empty or "- none -" on a node
        that uses no encryption)."""
        if self._prop(props, "IsLockSubType") is True:
            return True
        if self._prop(props, "zwClassCmdBase") == 0x62:
            return True
        enc = self._prop(props, "zwEncryptClassCmdMap")
        try:
            if enc is not None and len(enc) > 0:
                return True
        except Exception:
            pass
        enc_str = str(self._prop(props, "zwEncryptClassCmdMapStr") or "").strip()
        return enc_str not in ("", "- none -")

    def find_locks(self):
        """(nodes, names) of every lock, and every node whose traffic Indigo encrypts, found
        now, whatever their node. Raises when the devices cannot be listed, a Z-Wave device's
        settings cannot be read, or a lock's node cannot be read: C21 1 then refuses, since it
        could not mask that device's frames."""
        nodes, names = set(), set()
        for dev in indigo.devices.iter("indigo.zwave"):
            if getattr(dev, "protocol", None) != indigo.kProtocol.ZWave:
                continue
            if not self._is_lock(dev):          # raises when it cannot tell
                continue
            node = _node_of(dev)
            if node is None:
                raise ValueError(f'the node of lock or S0 device "{getattr(dev, "name", "?")}" '
                                 "cannot be read")
            nodes.add(node)
            if str(dev.name).strip():
                names.add(str(dev.name))
        return sorted(nodes), sorted(names)

    def _indigo_version(self):
        try:
            return str(indigo.server.version)
        except Exception:
            return None

    def _failed(self, step, exc):
        reason = f"{type(exc).__name__}: {exc}"
        self._log("warning", f"C21 {step} stopped: {reason}")
        self._j("failed", step=step, error=reason)
        return {"started": False, "reason": reason}

    # --------------------------------------------------------
    # Steps 2 and 3 run on their own thread: the frames and lines they wait for arrive as
    # callbacks on the plugin's main thread, which must stay free.
    # --------------------------------------------------------

    def _begin(self, step, want_enabled, work):
        enabled, error = self._enabled()
        with self._lock:
            if self.run is None:
                return self._refuse(step, "no run is open: choose C21 1 first")
            if not (self.run.get("devices") or {}).get(SENDER):
                return self._refuse(step, "no dimmer or relay was chosen at C21 1: finish this "
                                          "run with C21 5, then start again with C21 1 and "
                                          "choose one")
            if self.busy:
                return self._refuse(step, f"C21 {self.busy} is still running")
            if step in self.run["done"]:
                return self._refuse(step, f"C21 {step} has already run in this run. Finish it "
                                          "with C21 5 and start again to repeat it")
            if enabled is not want_enabled:
                now = "unreadable (" + error + ")" if error else ("true" if enabled else "false")
                return self._refuse(step, f"isEnabled() is {now}, and this step needs it "
                                          f"{'true' if want_enabled else 'false'}")
            self.busy = step
            # Marked done on disk before anything is sent: Indigo kills a plugin about 22 s
            # after stopping it, so a restart in the middle of a step never reaches its end,
            # and the step must not then run a second time in the new process.
            self.run["done"].append(step)
            self._save_state()
        self._j("step_begin", step=step, enabled=enabled)
        self._subscribe()
        try:
            self.spawn(lambda: self._run_step(step, work), f"conformance-c21-step{step}")
        except Exception:
            with self._lock:
                self.busy = None
                if self.run is not None and step in self.run["done"]:
                    self.run["done"].remove(step)
                    self._save_state()
            raise
        return {"started": True}

    def _run_step(self, step, work):
        summary = None
        try:
            # Never "probes started": a log watcher may excuse some Indigo Server and Web Server
            # Errors for a while after that line, and C21 provokes none of them.
            self._log("info", f"C21 {step}: {'senders' if step == '2' else 'sends'} starting")
            summary = work()
        except Exception as exc:
            summary = f"stopped: {type(exc).__name__}: {exc}"
            self._j("failed", step=step, error=summary)
        finally:
            with self._lock:
                self.busy = None
                if self.run is not None:
                    self.run.setdefault("ended", []).append(step)
                try:
                    self._save_state()
                except Exception:
                    pass
                close = self._close_when_free or (self.run is not None and
                                                  self.clock() >= self.run["deadline"])
            self._j("step_end", step=step, summary=summary)
            self._log("info", f"C21 {step} done: {summary}")
            if close and self.run is not None:
                self.finish(because="the 30 minutes were up")

    def _call(self, step, label, fn_name, owner, kwargs, shown_args=None, pos=()):
        """Call owner.fn_name(*pos, **kwargs) once and journal it: the time sent, the time back,
        the answer or the exception (type and message), and isEnabled() just before."""
        enabled, _err = self._enabled()
        t0 = self.clock()
        result = {}
        try:
            fn = getattr(owner, fn_name)
        except Exception as exc:
            fn = None
            result = {"raised": {"type": type(exc).__name__, "message": str(exc)}}
        if fn is not None:
            if self.call_timeout is None:
                try:
                    result = {"returned": rc.to_plain(fn(*pos, **kwargs))}
                except Exception as exc:
                    result = {"raised": {"type": type(exc).__name__, "message": str(exc)}}
            else:
                # The answer and the decision that it came too late are handed over under one
                # lock, so an answer that lands as the wait ends is either the result or a
                # late_return record, never lost.
                box, handover = {}, threading.Lock()

                def target():
                    try:
                        out = {"returned": rc.to_plain(fn(*pos, **kwargs))}
                    except Exception as exc:
                        out = {"raised": {"type": type(exc).__name__, "message": str(exc)}}
                    with handover:
                        box.update(out)
                        late = box.get("late")
                    if late:
                        self._j("late_return", step=step, call=label, **out)
                th = threading.Thread(target=target, name="conformance-c21-call", daemon=True)
                th.start()
                th.join(self.call_timeout)
                with handover:
                    if "returned" in box or "raised" in box:
                        result = dict(box)
                    else:
                        box["late"] = True
                        result = {"timed_out": True}
        t1 = self.clock()
        rec = self._j("call", step=step, call=label, function=fn_name,
                      args=shown_args if shown_args is not None else rc.to_plain(kwargs),
                      enabled_before=enabled, t_call=t0, t_return=t1,
                      seconds=round(t1 - t0, 3), **result)
        self.sleep(AFTER_SECONDS)
        return rec or {}

    def _note(self, step, text, **info):
        self._j("note", step=step, text=text, **info)

    @staticmethod
    def _outcome(rec):
        if rec.get("timed_out"):
            return "no answer in time"
        if "raised" in rec:
            return f"raised {rec['raised']['type']}"
        return f"returned {rec.get('returned')!r}"

    def stored_param(self, dev_id, param=CONFIG_PARAM):
        """(value, where, candidates): the value Indigo stores for a configuration parameter
        of a device, read from the device now. Each source found is a candidate; the value
        is given only when every candidate agrees, else None, and never guessed."""
        dev = self._fresh(dev_id)
        cands = []
        if dev is None:
            return None, "the device could not be read", cands
        sources = (("ownerProps", lambda: dev.ownerProps),
                   (f"globalProps[{ZWAVE_PLUGIN_ID}]", lambda: dev.globalProps[ZWAVE_PLUGIN_ID]))
        for label, get in sources:
            try:
                props = get()
            except Exception:
                continue
            try:
                vals = props["zwConfigVals"]
                n = _int_value(vals[f"p{param}"])
                if n is not None:
                    cands.append({"from": f"{label}.zwConfigVals.p{param}", "value": n})
            except Exception:
                pass
            try:
                n = parse_config_str(props["zwConfigValsStr"], param)
                if n is not None:
                    cands.append({"from": f"{label}.zwConfigValsStr", "value": n})
            except Exception:
                pass
        if not cands:
            return None, "no stored value was found on the device", cands
        values = {c["value"] for c in cands}
        if len(values) != 1:
            return None, "the stored values disagree", cands
        return cands[0]["value"], cands[0]["from"], cands

    # --------------------------------------------------------
    # Step 2: each harmless sender once, while Z-Wave is disabled
    # --------------------------------------------------------

    def step_disabled(self):
        try:
            return self._begin("2", False, self._work_disabled)
        except Exception as exc:
            return self._failed("2", exc)

    def _work_disabled(self):
        sender, why = self.target(SENDER)
        if sender is None:
            self._note("2", f"stopped before any call: {why}")
            return f"nothing called: {why}"
        node = _node_of(sender)
        stored, where, cands = self.stored_param(sender.id)
        self._note("2", "stored value of parameter 1", value=stored, source=where,
                   candidates=cands)
        self._note("2", "senders", senders=[{"name": n, "called": c, "why": w}
                                            for n, c, w in SENDERS])
        plan = [("sendRaw", {"device": sender, "cmdBytes": list(BASIC_GET)},
                 {"device": f"{sender.name} ({sender.id})", "cmdBytes": hex_of(BASIC_GET)})]
        if stored is not None and not -128 <= stored <= 127:
            # A value outside one signed byte would be cut short or refused, so a send that
            # slipped through could write a different number.
            self._note("2", f"sendConfigParm not called: Indigo stores {stored}, which does not "
                            "fit the one byte this step sends")
        elif stored is not None:
            kw = {"nodeId": node, "paramIndex": CONFIG_PARAM, "paramSize": DISABLED_PARAM_SIZE,
                  "paramValue": stored}
            plan.append(("sendConfigParm", kw, dict(kw)))
        else:
            self._note("2", f"sendConfigParm not called: {where}")
        plan.append(("exitInclusionExclusionMode", {}, {}))
        plan.append(("stopNetworkOptimize", {}, {}))
        done = []
        for fn_name, kwargs, shown in plan:
            enabled, error = self._enabled()
            if enabled is not False:
                self._note("2", f"stopped before {fn_name}: isEnabled() is no longer false",
                           enabled=enabled, error=error)
                break
            rec = self._call("2", fn_name, fn_name, indigo.zwave, kwargs, shown)
            done.append(f"{fn_name} {self._outcome(rec)}")
        return "; ".join(done) if done else "nothing called"

    # --------------------------------------------------------
    # Step 3: the sends while Z-Wave is enabled
    # --------------------------------------------------------

    def step_enabled(self):
        try:
            return self._begin("3", True, self._work_enabled)
        except Exception as exc:
            return self._failed("3", exc)

    def _still_enabled(self, before):
        enabled, error = self._enabled()
        if enabled is True:
            return True
        self._note("3", f"stopped before {before}: isEnabled() is no longer true",
                   enabled=enabled, error=error)
        return False

    def _work_enabled(self):
        out = []
        sender, why = self.target(SENDER)
        if sender is None:
            self._note("3", f"stopped before any call: {why}")
            return f"nothing sent: {why}"
        node = _node_of(sender)

        # a. Four Basic Gets to the dimmer or relay.
        for mode, ack in BASIC_GET_MODES:
            if not self._still_enabled(f"Basic Get sendMode {mode}"):
                return "; ".join(out + ["stopped: Z-Wave not enabled"])
            rec = self._call("3", f"Basic Get sendMode {mode} waitUntilAck {ack}", "sendRaw",
                             indigo.zwave, {"device": sender, "cmdBytes": list(BASIC_GET),
                                            "sendMode": mode, "waitUntilAck": ack},
                             {"device": f"{sender.name} ({sender.id})",
                              "cmdBytes": hex_of(BASIC_GET), "sendMode": mode,
                              "waitUntilAck": ack})
            out.append(f"Basic Get {mode}/{ack} {self._outcome(rec)}")

        # b. Read before writing: the device's own value of parameter 1 first.
        if not self._still_enabled("the configuration read"):
            return "; ".join(out + ["stopped: Z-Wave not enabled"])
        out.append(self._read_then_write(sender, node))

        # c. Ping and beep on the dimmer or relay.
        for fn_name in ("ping", "beep"):
            if not self._still_enabled(fn_name):
                return "; ".join(out + ["stopped: Z-Wave not enabled"])
            rec = self._call("3", fn_name, fn_name, indigo.device, {},
                             {"device": f"{sender.name} ({sender.id})"}, pos=(sender.id,))
            out.append(f"{fn_name} {self._outcome(rec)}")

        # d. One meter reset, only on a plug whose total is 0 in Indigo and on the meter.
        if not self._still_enabled("the meter read"):
            return "; ".join(out + ["stopped: Z-Wave not enabled"])
        out.append(self._reset_if_zero())
        return "; ".join(out)

    def _ask(self, label, node, parse, kwargs, shown):
        """Send a Get through sendRaw and wait up to REPORT_WAIT for its report: an incoming
        frame from node that parse() reads. What parse() returned, or None."""
        exp = {"node": node, "parse": parse, "event": threading.Event(), "found": None}
        self._expect = exp
        try:
            self._call("3", label, "sendRaw", indigo.zwave, kwargs, shown)
            if not exp["event"].is_set():
                self.wait_event(exp["event"], REPORT_WAIT)
        finally:
            self._expect = None
        return exp["found"]

    def _read_then_write(self, sender, node):
        stored, where, cands = self.stored_param(sender.id)
        found = self._ask("Configuration Get", node, lambda p: config_report(p, CONFIG_PARAM),
                          {"nodeId": node, "cmdBytes": list(CONFIG_GET), "sendMode": 0,
                           "waitUntilAck": True},
                          {"nodeId": node, "cmdBytes": hex_of(CONFIG_GET), "sendMode": 0,
                           "waitUntilAck": True})
        read = {"stored": stored, "stored_from": where, "candidates": cands,
                "reported": None, "reported_size": None, "set_sent": False}
        if found is None:
            read["why_no_set"] = (f"no 70 06 report for parameter {CONFIG_PARAM} from node {node} "
                                  f"within {REPORT_WAIT:g} s")
        else:
            read["reported_size"], read["reported"] = found
            if stored is None:
                read["why_no_set"] = f"Indigo's stored value is not known: {where}"
            elif found[1] != stored:
                read["why_no_set"] = (f"the device reports {found[1]} and Indigo stores {stored}, "
                                      "so nothing is written")
        self._j("config_read", step="3", **read)
        if "why_no_set" in read:
            return f"configuration not written: {read['why_no_set']}"
        size, value = found
        if not self._still_enabled("the configuration write"):
            return "configuration not written: Z-Wave not enabled"
        kw = {"nodeId": node, "paramIndex": CONFIG_PARAM, "paramSize": size,
              "paramValue": value, "waitUntilAck": True}
        rec = self._call("3", "Configuration Set (same value)", "sendConfigParm", indigo.zwave,
                         kw, dict(kw))
        self._j("config_write", step="3", value=value, size=size)
        return f"parameter {CONFIG_PARAM} read {value}, stored {stored}, rewritten: {self._outcome(rec)}"

    def _plug_view(self, dev_id):
        dev = self._fresh(dev_id)
        if dev is None:
            return None
        view = {}
        for name in ("energyAccumTotal", "energyAccumTimeDelta", "energyAccumBaseTime"):
            try:
                view[name] = rc.to_plain(getattr(dev, name))
            except Exception as exc:
                view[name] = f"raises {type(exc).__name__}"
        try:
            states = dev.states
        except Exception:
            states = {}
        for name in ("accumEnergyTotal", "accumEnergyTimeDelta", "curEnergyLevel"):
            try:
                view[f"states.{name}"] = rc.to_plain(states[name])
            except Exception:
                view[f"states.{name}"] = "absent"
        return view

    def _reset_if_zero(self):
        """One meter reset on the chosen plug, only when nothing is lost by it: Indigo's state
        and its device property both hold the total as 0, and the meter itself, asked now with a
        Meter Get, reports 0 kWh. Indigo's two are only the last reading it heard (energy
        polling may be off), so the meter's own answer decides. No plug chosen, no reset."""
        plug, why = self.target(PLUG)
        if plug is None:
            self._note("3", f"meter reset not sent: {why}")
            return f"meter reset not sent: {why}"
        node = _node_of(plug)
        before = self._plug_view(plug.id)
        dev = self._fresh(plug.id)
        try:
            total = dev.states["accumEnergyTotal"]
        except Exception:
            total = None
        try:
            prop = dev.energyAccumTotal
        except Exception:
            prop = None
        shown = "absent" if total is None else repr(rc.to_plain(total))
        prop_shown = "absent" if prop is None else repr(rc.to_plain(prop))
        why_not = None
        if not _is_zero(total):
            why_not = f"accumEnergyTotal is {shown}, not 0.0"
        elif not _is_zero(prop):
            why_not = f"energyAccumTotal is {prop_shown}, not 0.0"
        else:
            found = self._ask("Meter Get (kWh)", node, kwh_report,
                              {"device": plug, "cmdBytes": list(METER_GET), "sendMode": 0,
                               "waitUntilAck": True},
                              {"device": f"{plug.name} ({plug.id})",
                               "cmdBytes": hex_of(METER_GET), "sendMode": 0,
                               "waitUntilAck": True})
            self._j("meter_read", step="3", node=node, reported=found)
            if found is None:
                why_not = f"no kWh meter report from node {node} within {REPORT_WAIT:g} s"
            elif found["raw"] != 0:
                why_not = f"the meter reads {found['raw'] / 10 ** found['precision']:g} kWh"
        if why_not is not None:
            self._j("reset_skipped", step="3", accumEnergyTotal=shown,
                    energyAccumTotal=prop_shown, why=why_not, before=before)
            return f"meter reset not sent: {why_not}"
        if not self._still_enabled("the meter reset"):
            return "meter reset not sent: Z-Wave not enabled"
        rec = self._call("3", "resetEnergyAccumTotal", "resetEnergyAccumTotal", indigo.device,
                         {}, {"device": f"{plug.name} ({plug.id})"}, pos=(plug.id,))
        self._j("reset_done", step="3", before=before, after=self._plug_view(plug.id))
        return f"meter reset {self._outcome(rec)}"

    # --------------------------------------------------------
    # Step 4 and the start that follows a restart
    # --------------------------------------------------------

    def before_restart(self):
        try:
            with self._lock:
                if self.run is None:
                    return self._refuse("4", "no run is open: choose C21 1 first")
                if self.busy:
                    return self._refuse("4", f"C21 {self.busy} is still running. Choose C21 4 "
                                             "again when it has finished")
            enabled, error = self._enabled()
            flags = self._flags()
            with self._lock:
                if self.run is None:
                    return self._refuse("4", "the run closed meanwhile")
                if self.busy:
                    return self._refuse("4", f"C21 {self.busy} started meanwhile")
                self.run["restart_coming"] = True
                self.run["restart_noted"] = self.clock()
                self._save_state()
            self._j("restart_coming", enabled=enabled, error=error, debug_flags=flags)
            self._log("info", "C21 4: noted. Restart Indigo now, leaving Z-Wave as it is. The "
                              "plugin records Z-Wave's state when it starts and a minute later")
            return {"started": True}
        except Exception as exc:
            return self._failed("4", exc)

    def _flags(self):
        try:
            base = indigo.server.getInstallFolderPath()
        except Exception as exc:
            return {"file": f"install folder not known ({type(exc).__name__})"}
        try:
            return read_debug_flags(os.path.join(base, ZWAVE_PREFS))
        except Exception as exc:
            return {"file": f"not read ({type(exc).__name__})"}

    def on_startup(self):
        """At the plugin's start: carry on an open run, and finish step 4's half of it."""
        try:
            try:
                with open(self._open_path(), encoding="utf-8") as fh:
                    state = json.load(fh)
            except FileNotFoundError:
                return
            if not isinstance(state, dict) or "stamp" not in state or "deadline" not in state:
                return
            with self._lock:
                self.run = state
                self.records = self._reload()
                self._seq = max([r.get("seq", 0) for r in self.records] or [0])
                # the counts the stopping process journalled, so the report still counts
                # every frame and line dropped before the restart
                counts = next((r for r in reversed(self.records)
                               if r.get("kind") == "drop_counts"), {})
                self.dropped = dict(counts.get("frames") or {})
                self.lines_dropped = dict(counts.get("lines") or {})
                self._open_journal()
            enabled, error = self._enabled()
            coming = bool(state.get("restart_coming"))
            if coming:
                self.run["restart_coming"] = False
                self.run["restarts"] = int(self.run.get("restarts", 0)) + 1
                self._save_state()
                self._j("restart_start", enabled=enabled, error=error,
                        debug_flags=self._flags())
                self._log("info", "C21 4: Indigo restarted during a C21 run. Z-Wave's state is "
                                  "recorded now, and again in a minute")
            else:
                self._j("plugin_started", enabled=enabled, error=error,
                        note="the plugin started again without C21 4 first")
            self._subscribe()
            self._start_sampler()
            if coming:
                with self._lock:
                    self.busy = "4"
                self.spawn(self._after_restart, "conformance-c21-restart")
            elif self.clock() >= self.run["deadline"]:
                self.finish(because="the 30 minutes ran out while the plugin was stopped")
        except Exception as exc:
            self._log("warning", f"C21 could not carry on its open run: {type(exc).__name__}: {exc}")

    def _reload(self):
        out = []
        try:
            with open(self._journal_path(), encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(rec, dict):
                        out.append(rec)
        except OSError:
            pass
        return out

    def _after_restart(self):
        try:
            self.sleep(RESTART_RECHECK)
            enabled, error = self._enabled()
            self._j("restart_minute", enabled=enabled, error=error)
            self._log("info", f"C21 4: a minute after the start isEnabled() is {_word(enabled)}")
        except Exception as exc:
            self._j("failed", step="4", error=f"{type(exc).__name__}: {exc}")
        finally:
            with self._lock:
                self.busy = None
                close = self.run is not None and (self._close_when_free or
                                                  self.clock() >= self.run["deadline"])
            if close:
                self.finish(because="the 30 minutes were up")

    def on_shutdown(self):
        try:
            self._stop.set()
            self._j("plugin_stopping", busy=self.busy)
            with self._lock:
                self._j("drop_counts", frames=dict(self.dropped), lines=dict(self.lines_dropped))
            with self._lock:
                self._close_journal()
        except Exception:
            pass

    # --------------------------------------------------------
    # Step 5: finish and write the report
    # --------------------------------------------------------

    def finish(self, because="C21 5 was chosen"):
        try:
            with self._lock:
                if self.run is None:
                    if because != "C21 5 was chosen":
                        # the sampler and a step's end can both find the time up; whichever
                        # comes second finds the run closed, and nobody chose C21 5
                        return {"report": None, "reason": "the run was already closed"}
                    return self._refuse("5", "no run is open")
                if self.busy and because == "C21 5 was chosen":
                    return self._refuse("5", f"C21 {self.busy} is still running. Choose C21 5 "
                                             "again when it has finished")
                self._j("closed", because=because)
                run, records, dropped = self.run, list(self.records), dict(self.dropped)
                lines_dropped = dict(self.lines_dropped)
                self.run = None
                self._close_when_free = False
                self._stop.set()
                self._close_journal()
            sampler = self._sampler
            if sampler is not None and sampler is not threading.current_thread() and \
                    hasattr(sampler, "join"):
                sampler.join(2 * SAMPLE_SECONDS + 1)
            path = self.report_path(run)
            report = build_report(run, records, dropped, path, self._journal_path(run),
                                  lines_dropped)
            rc.write_private_json(path, report)
            with self._lock:
                self._remove_state(run)
            self._log("info", f"C21 report written to {path}")
            self._log("info", report["summary"])
            return {"report": path, "summary": report["summary"]}
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
            self._log("warning", f"C21 5 could not write the report: {reason}")
            return {"report": None, "reason": reason}


# ============================================================
# The report
# ============================================================


def _window(records, t_from, t_to, kinds=("frame", "frame_unreadable", "line", "state")):
    return [r for r in records if r.get("kind") in kinds and
            isinstance(r.get("t"), (int, float)) and t_from <= r["t"] <= t_to]


def build_report(run, records, dropped, path, journal_path, lines_dropped=None):
    """The report: the isEnabled() timeline, each step's calls with the frames, lines and
    state changes in the AFTER_SECONDS after each, the frames (bar the dropped ones, and those
    of locks and S0 nodes with the payload masked) and lines, the dropped counts, what is
    masked, and one line that sums the run up."""
    timeline = [{"t": r["t"], "at": _now_iso(r["t"]), "enabled": r.get("enabled"),
                 **({"error": r["error"]} if r.get("error") else {})}
                for r in records if r.get("kind") == "enabled"]
    steps = {}
    for r in records:
        step = r.get("step")
        if step is None or r.get("kind") in ("frame", "frame_unreadable", "line", "state"):
            continue
        entry = steps.setdefault(str(step), {"step": str(step), "records": []})
        item = dict(r)
        if r.get("kind") == "call":
            t_to = (r.get("t_return") or r["t"]) + AFTER_SECONDS
            item["after"] = _window(records, r.get("t_call", r["t"]), t_to)
        entry["records"].append(item)
    frames = [r for r in records if r.get("kind") == "frame"]
    lines = [r for r in records if r.get("kind") == "line"]
    states = [r for r in records if r.get("kind") == "state"]
    restart = [r for r in records if r.get("kind") in ("restart_coming", "restart_start",
                                                        "restart_minute", "plugin_started")]
    closed = next((r for r in reversed(records) if r.get("kind") == "closed"), {})
    report = {
        "probe": "C21",
        "settles": ("what Indigo's Z-Wave senders do while the interface is disabled and "
                    "enabled, what isEnabled() says through Disable, Enable and a restart, and "
                    "what a meter reset writes"),
        "plugin_version": run.get("plugin_version"),
        "opened": run.get("opened_at"),
        "closed": _now_iso(closed["t"]) if closed.get("t") else None,
        "closed_because": closed.get("because"),
        "journal_file": journal_path,
        "devices": run.get("devices"),
        "senders": [{"name": n, "called_while_disabled": c, "why": w} for n, c, w in SENDERS],
        "is_enabled_timeline": timeline,
        "steps": [steps[k] for k in sorted(steps)],
        "restart": restart,
        # Every frame Indigo handed over, kept or dropped. Indigo's scripting docs say these
        # subscriptions are for Insteon and X10, and which Z-Wave frames arrive, either way,
        # is not settled. So none at all is a finding, not a fault in this run.
        "frames_received": len(frames) + sum(dropped.values()),
        "frames": frames,
        "lines": lines,
        "state_changes": states,
        "dropped": dropped,
        "lines_dropped": dict(lines_dropped or {}),
        "locks": {"nodes": run.get("lock_nodes"), "names": run.get("lock_names")},
        "masking": MASKING_NOTE,
        "masked_frames": sum(1 for f in frames if f.get("masked")),
        "steps_started_not_ended": sorted(set(run.get("done") or []) -
                                          set(run.get("ended") or [])),
        "callback_names_asked": sorted({r.get("name") for r in records
                                        if r.get("kind") == "callback_asked"}),
    }
    report["summary"] = summary_line(report, path)
    return report


def _n(count, word):
    """"1 frame", "3 frames"."""
    return f"{count} {word}{'' if count == 1 else 's'}"


def _word(value):
    """true, false or unknown, as a person would write them."""
    return "unknown" if value is None else str(bool(value)).lower()


def summary_line(report, path):
    """One plain line saying what the run found, for the person who ran it to pass on."""
    parts = []
    tl = report["is_enabled_timeline"]
    if tl:
        seen = " then ".join("unreadable" if e["enabled"] is None else _word(e["enabled"])
                             for e in tl[:6])
        parts.append(f"isEnabled() read {seen}{' and more' if len(tl) > 6 else ''}")
    for step in report["steps"]:
        calls = [r for r in step["records"] if r.get("kind") == "call"]
        ends = [r for r in step["records"] if r.get("kind") == "step_end"]
        refused = [r for r in step["records"] if r.get("kind") == "refused"]
        if calls or ends:
            answered = sum(1 for c in calls if "returned" in c)
            raised = sum(1 for c in calls if "raised" in c)
            late = sum(1 for c in calls if c.get("timed_out"))
            parts.append(f"step {step['step']} made {_n(len(calls), 'call')}: {answered} returned, "
                         f"{raised} raised and {late} had no answer in time")
        elif refused:
            parts.append(f"step {step['step']} was refused {_n(len(refused), 'time')}")
    cfg = next((r for s in report["steps"] for r in s["records"] if r.get("kind") == "config_read"),
               None)
    if cfg:
        parts.append(f"parameter 1 read {cfg.get('reported')} against {cfg.get('stored')} stored, "
                     + ("so it was written back unchanged" if "why_no_set" not in cfg
                        else "so nothing was written"))
    for r in report["restart"]:
        if r.get("kind") == "restart_start":
            flags = r.get("debug_flags") or {}
            parts.append(f"after the restart isEnabled() was {_word(r.get('enabled'))} at start, "
                         f"mainDebugLogging {_word(flags.get('mainDebugLogging'))} and "
                         f"moreDebugLogging {_word(flags.get('moreDebugLogging'))}")
        if r.get("kind") == "restart_minute":
            parts.append(f"and {_word(r.get('enabled'))} a minute later")
    received = report["frames_received"]
    if received == 0:
        parts.append("no Z-Wave frames were received at all (Indigo's docs say these "
                     "subscriptions are for Insteon and X10, so that may be the answer)")
    else:
        masked = report.get("masked_frames") or 0
        kept = f"{len(report['frames'])} kept" + (f" ({masked} with the payload masked)"
                                                  if masked else "")
        parts.append(f"{_n(received, 'Z-Wave frame')} received: {kept} and "
                     f"{sum(report['dropped'].values())} dropped")
    parts.append(f"{_n(len(report['lines']), 'line')} kept")
    if report["steps_started_not_ended"]:
        parts.append("step " + " and ".join(report["steps_started_not_ended"]) +
                     " started but never ended")
    return f"C21: {'; '.join(parts)}. The report is {path}."
