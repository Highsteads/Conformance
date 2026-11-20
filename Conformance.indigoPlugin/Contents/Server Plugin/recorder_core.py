#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    recorder_core.py
# Description: The parts of the Conformance recorder that need no Indigo: turning Indigo
#              objects into plain JSON-able data, diffing two snapshots, appending records
#              to one private JSON-lines file per day, reading a time range back out of
#              those files (the plugin's own and the WebSocket recorder's), and writing a
#              private results file.
#              1.2 (Conformance 0.2.0): Recording, the day journal as a person controls it:
#              written only while switched on, each record masked first (props and states
#              whose names look like a credential, and lock plugins' log lines), and day
#              files older than a limit removed (prune_days). The functions above are as they
#              were. Masking can be switched off (Recording's mask), for the install that
#              recorded before 0.2.0 and compares its recordings with the real values.
#              1.3: everything under a credential name is masked, a list or group of settings
#              value by value with its shape kept, and a diff path counts when any part of it
#              is a credential name; names may end in more than one and a number; more code
#              words, and code on its own.
#              1.4: a dict key counts as a diff path does, by its parts between dots, so a
#              state's display copy (userCode.ui) is masked too; a variable's value is masked
#              when its name is a credential's, and so is a change to it; in a line from
#              Z-Wave each run of bytes that could hold a door code is masked; pwd, bearer,
#              cookie and authorisation anywhere in a name, psk at its end, local, shared and
#              licence keys, and a hyphen wherever an underscore may be.
# Author:      CliveS & Claude Opus 5.5
# Date:        05-10-2026 14:00 BST; 07-10-2026 16:58 BST trigger_info, read_day_records,
#              write_private_json; 20-11-2026 15:10 GMT Recording, masking, prune_days;
#              20-11-2026 16:30 GMT the review's findings: masking a setting, credential names
#              matched more narrowly; 20-11-2026 17:10 GMT the second review's: a PIN as a
#              word at the end of any name, alarm and panel codes, a token count left as it
#              is, writes_to_disk and records_since for readers of the day files while Record
#              is off; 20-11-2026 17:50 GMT 1.3, the third review's; 20-11-2026 18:15 GMT
#              1.4, the fourth review's
# Version:     1.4

import datetime
import gzip
import json
import os
import re
import shutil
import threading

MAX_DEPTH = 8


def to_plain(value, depth=0):
    """Convert an Indigo value (Dict, List, enum, datetime...) into JSON-able data.

    indigo.Dict and indigo.List are not dict/list subclasses, so they are recognised by
    the methods they carry. Enum members carry an int and a type name starting with k.
    """
    if depth > MAX_DEPTH:
        return repr(value)[:200]
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, float) and value != value:   # NaN is not valid JSON
            return "NaN"
        return value
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    tname = type(value).__name__
    if isinstance(value, dict) or (hasattr(value, "keys") and hasattr(value, "__getitem__")):
        try:
            return {str(k): to_plain(value[k], depth + 1) for k in value.keys()}
        except Exception:
            return repr(value)[:200]
    if isinstance(value, (list, tuple, set)) or tname == "List":
        try:
            return [to_plain(v, depth + 1) for v in value]
        except Exception:
            return repr(value)[:200]
    if tname.startswith("k") and hasattr(value, "__int__"):
        try:
            return {"enum": tname, "name": str(value).split(".")[-1], "value": int(value)}
        except Exception:
            pass
    return repr(value)[:200]


def snapshot(elem):
    """dict(elem) of an Indigo object, made plain. Returns {} if it cannot be read."""
    try:
        return to_plain(dict(elem))
    except Exception:
        return {}


def trigger_info(trigger):
    """What a trigger's owner decides on, made plain: its class, name, enabled, folder, and -
    for a plugin event trigger - the owning plugin, the event type and pluginProps.

    Attributes a trigger class does not have (a variable trigger has no pluginTypeId) are
    left out rather than guessed.
    """
    out = {"class": type(trigger).__name__}
    for name in ("name", "enabled", "configured", "folderId", "pluginId", "pluginTypeId"):
        try:
            out[name] = to_plain(getattr(trigger, name))
        except Exception:
            continue
    try:
        out["pluginProps"] = to_plain(trigger.pluginProps)
    except Exception as exc:
        out["pluginProps"] = f"raises {type(exc).__name__}"
    return out


def diff(old, new, path=""):
    """List of [op, path, old, new] changes between two plain values.

    op is "change", "add" or "remove". Dicts are compared key by key; lists and scalars
    are compared whole, which is what a state or prop list needs.
    """
    out = []
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(set(old) | set(new)):
            p = f"{path}.{key}" if path else key
            if key not in old:
                out.append(["add", p, None, new[key]])
            elif key not in new:
                out.append(["remove", p, old[key], None])
            else:
                out.extend(diff(old[key], new[key], p))
        return out
    if old != new or type(old) is not type(new):
        out.append(["change", path, old, new])
    return out


class DayWriter:
    """Appends records as JSON lines to <dir>/<YYYY-MM-DD>.jsonl; gzips earlier days.

    Files are created 0600 in a 0700 folder: device snapshots carry other plugins'
    settings, some of them credentials. Thread-safe; callbacks arrive on several threads.
    """

    def __init__(self, out_dir, today=None):
        self.out_dir = out_dir
        self._today  = today or (lambda: datetime.date.today().isoformat())
        self._lock   = threading.Lock()
        self._day    = None
        self._fh     = None
        self.count   = 0
        os.makedirs(out_dir, mode=0o700, exist_ok=True)
        os.chmod(out_dir, 0o700)

    def write(self, record):
        line = json.dumps(record, separators=(",", ":"), ensure_ascii=False,
                          default=lambda v: repr(v)[:200])
        with self._lock:
            day = self._today()
            if day != self._day:
                self._roll(day)
            self._fh.write(line + "\n")
            self.count += 1

    def flush(self):
        with self._lock:
            if self._fh:
                self._fh.flush()

    def close(self):
        with self._lock:
            if self._fh:
                self._fh.close()
                self._fh = None

    def _roll(self, day):
        if self._fh:
            self._fh.close()
        path = os.path.join(self.out_dir, f"{day}.jsonl")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self._fh  = os.fdopen(fd, "a", encoding="utf-8")
        self._day = day
        self._compress_before(day)

    def _compress_before(self, day):
        for name in os.listdir(self.out_dir):
            if not name.endswith(".jsonl") or name[:10] >= day:
                continue
            src = os.path.join(self.out_dir, name)
            dst = src + ".gz"
            fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with open(src, "rb") as fin, os.fdopen(fd, "wb") as raw, \
                    gzip.GzipFile(fileobj=raw, mode="wb") as fout:
                shutil.copyfileobj(fin, fout)
            os.remove(src)


# A day-file line starts with the record's time: {"t":1759853000.123,... (both the plugin's
# DayWriter and the WebSocket recorder put "t" first). Reading it from the prefix skips the
# full parse of the many lines outside the range - the recorder's file runs to 100 MB a day.
_T_PREFIX = re.compile(r'^\{"t":(-?[0-9.eE+]+)[,}]')


def _days_between(t_from, t_to):
    day = datetime.date.fromtimestamp(t_from)
    end = datetime.date.fromtimestamp(t_to)
    while day <= end:
        yield day.isoformat()
        day += datetime.timedelta(days=1)


def read_day_records(out_dir, t_from, t_to):
    """Every record with t_from <= t <= t_to, in file order, from the day files the range
    touches (<day>.jsonl, or <day>.jsonl.gz once the day has been compressed).

    A line another process is still writing may be cut short; it is skipped, never fatal.
    """
    out = []
    for day in _days_between(t_from, t_to):
        for name in (f"{day}.jsonl.gz", f"{day}.jsonl"):
            path = os.path.join(out_dir, name)
            if not os.path.exists(path):
                continue
            opener = gzip.open if name.endswith(".gz") else open
            with opener(path, "rt", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    m = _T_PREFIX.match(line)
                    if m:
                        try:
                            t = float(m.group(1))
                        except ValueError:
                            t = None
                        if t is not None and not t_from <= t <= t_to:
                            continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    t = rec.get("t") if isinstance(rec, dict) else None
                    if isinstance(t, (int, float)) and t_from <= t <= t_to:
                        out.append(rec)
    return out


def write_private_json(path, data):
    """Write data as JSON to path, readable by this user only (0600), replacing it whole.

    The temporary file is created 0600 before anything is written, so the result never
    exists with a wider mode, even for a moment (os.replace keeps the new file's mode).
    """
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, mode=0o700, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, sort_keys=True, default=lambda v: repr(v)[:200])
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ============================================================
# What reaches disk: masking and the retention limit (1.2)
# ============================================================

MASK = "<masked>"
LOCK_LINE_MASK = "<masked: a lock plugin's line>"
ZWAVE_LINE_MASK = "<masked: a Z-Wave line that could not be checked>"
# A prop or state whose name looks like a credential. Matched against the key alone (or each
# part of a diff path), ignoring case except where said. Losing a harmless value is the safe
# mistake, but a name only has to look like one in the way credentials are named. Every name
# below may end in more than one (pins, userCodes, apiKeys) and then a number (key2,
# userCode_1). PIN is a word at the end of the name: the whole name, after an underscore or a
# hyphen, or a capital P in camelCase (alarmPin, installerPin, pin1, pin_code, pinCodes, not
# spin, spins, pinned or pingInterval, and mapPin is lost harmlessly); case counts in that
# branch so spin stays clear. It is also caught run on after a code word (userpin). A code is
# one after a code word (userCode1, keypadCode, alarm_code_2, garageCode), or code on its own.
# A hyphen may stand wherever an underscore may (api-key, gate-code). A name ending in token or
# tokens is TOKEN_KEY, below. The guide's What it records page lists the same words. "unlock"
# adds nothing to "lock" (the words are not anchored) but is listed, as the guide lists it, and
# "licence" is the UK spelling of "license".
KEY_WORDS = ("api", "auth", "access", "private", "encryption", "network", "security", "user",
             "app", "s0", "s2", "psk", "local", "shared", "license", "licence")
CODE_WORDS = ("user", "lock", "door", "access", "master", "entry", "keypad", "alarm", "arm",
              "disarm", "security", "installer", "panel", "garage", "gate", "duress", "pairing",
              "setup", "homekit", "auth", "verification", "unlock")
# Words that make a name a credential's wherever they are in it.
ANY_WORDS = ("password", "passwd", "passphrase", "passcode", "passkey", "pwd", "secret",
             "credential", "bearer", "cookie", "authorization", "authorisation")
_KEY_WORDS = "|".join(KEY_WORDS)
_CODE_WORDS = "(" + "|".join(CODE_WORDS)
_ANY_WORDS = "|".join(ANY_WORDS)
_SEP = "[_-]?"              # an underscore or a hyphen between two words, or nothing
_END = rf"s?{_SEP}\d*$"     # more than one, then a number, at the end of the name
CREDENTIAL_KEY = re.compile(
    rf"(?i)({_ANY_WORDS}|^pass{_SEP}\d*$"
    rf"|psk{_END}"
    rf"|tokens?{_SEP}value{_END}"
    rf"|({_KEY_WORDS}){_SEP}key{_END}"
    rf"|^key{_END}"
    r"|(?-i:(?:^|[_-]|(?<=[a-z0-9])(?=P))[Pp][Ii][Nn](?:[_-]?(?:[Cc]ode|CODE|[Nn]umber|NUMBER))?"
    r"[Ss]?[_-]?\d*$)"
    rf"|{_CODE_WORDS}){_SEP}pin(code|number)?{_END}"
    rf"|{_CODE_WORDS}|qr){_SEP}code{_END}|^code{_END}|^msguser{_SEP}\d*$)")
# A name ending in token or tokens, numbered or not (accessToken, apiTokens, token1). Masked
# unless its value is a number: happyHourTokens is a count, and no token is kept as one.
TOKEN_KEY = re.compile(rf"(?i)tokens?{_SEP}\d*$")
# A log line's source that is a lock plugin ("Z-Wave Lock Manager", "Smart Lock Debug").
LOCK_SOURCE = re.compile(r"(?i)\block\b")
# A log line's source that is Indigo's Z-Wave interface ("Z-Wave", "Z-Wave Debug"), or any
# other whose name starts so. With Z-Wave debug logging on, Indigo prints the frames it sends
# and receives, and a lock's User Code frame holds a door code.
ZWAVE_SOURCE = re.compile(r"(?i)^\s*z-?wave")
_DIFF_OPS = ("change", "add", "remove")
# A day journal's name: <YYYY-MM-DD>.jsonl, gzipped once the day is over.
DAY_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.jsonl(\.gz)?$")


_NO_VALUE = object()


def is_credential_key(name, value=_NO_VALUE):
    """True when a prop or state called name, holding value, is to be masked. Given no value,
    the name alone decides. A token-shaped name holding a number (not a bool) is a count and
    is not masked; nothing else is let off for being a number, since a PIN can be one."""
    text = str(name)
    if CREDENTIAL_KEY.search(text):
        return True
    if not TOKEN_KEY.search(text):
        return False
    return not (isinstance(value, (int, float)) and not isinstance(value, bool))


def _masked(value):
    """MASK for a value that could hold a secret; None, "" and a bool are left as they are,
    since they hold none and show whether the setting is used."""
    if value is None or value == "" or isinstance(value, bool):
        return value
    return MASK


def credential_parts(name):
    """The credential names in name: the whole of it and each part between dots, so a state's
    display copy (userCode.ui, beside userCode in a states dict) and a diff path
    (states.userCode.ui) count as the name they hold does."""
    text = str(name)
    return tuple(part for part in dict.fromkeys([text] + text.split("."))
                 if is_credential_key(part))


def _source(entry):
    try:
        return str(entry.get("TypeStr", "") or "")
    except Exception:
        return ""


def _is_lock_line(entry):
    return bool(LOCK_SOURCE.search(_source(entry)))


def _is_zwave_line(entry):
    return bool(ZWAVE_SOURCE.search(_source(entry)))


def mask_zwave_message(message):
    """A Z-Wave log line's message with every run of bytes in it that could hold a door code
    or key material written "**": a run holding 0x63 or 0x98, in hex or decimals, or holding a
    whole Z-Wave frame of a class that can carry one (c21.mask_line, with no locks named).
    When that check cannot be made, the whole message is masked."""
    try:
        import c21      # beside this file; it imports this module, so not at the top
        return c21.mask_line(message)[0]
    except Exception:
        return ZWAVE_LINE_MASK


def _mask_leaves(value, names):
    """value, held under one or more credential names, with every value in it masked (at any
    depth, keys and shape kept), as each would be on its own under those names: a value is
    masked when any of the names masks it."""
    if isinstance(value, dict):
        return {k: _mask_leaves(v, names) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mask_leaves(v, names) for v in value]
    if any(is_credential_key(name, value) for name in names):
        return _masked(value)
    return value


def _is_diff_entry(value):
    return (isinstance(value, list) and len(value) == 4 and value[0] in _DIFF_OPS and
            isinstance(value[1], str))


def _value_names(record):
    """The credential names a {"name", "value"} pair (a variable, or a setting a plugin keeps
    that way) holds its value under: those in its name."""
    name = record.get("name")
    if "value" not in record or not isinstance(name, str):
        return ()
    return credential_parts(name)


def _diff_value_names(record):
    """For the record of a change to a named value (variableUpdated: the new object as obj,
    and the diff), the credential names its value was held under: those in its name now, and
    in its old and new names when the diff renames it."""
    obj, changes = record.get("obj"), record.get("diff")
    if not isinstance(obj, dict) or not isinstance(changes, list):
        return ()
    names = list(_value_names(obj))
    for entry in changes:
        if _is_diff_entry(entry) and entry[1] == "name":
            for name in entry[2:]:
                if isinstance(name, str):
                    names.extend(credential_parts(name))
    return tuple(dict.fromkeys(names))


def mask_record(value):
    """A copy of a journal record with everything held under a credential-shaped name masked:
    under a dict key, or a diff entry's path, any part of which (between dots) is such a name,
    and the value of a {"name", "value"} pair (a variable) whose name is one, with a change to
    it. A list or group of settings under one is masked value by value. The Message of every
    log line whose source is a lock plugin is masked whole, and in a line from Z-Wave each run
    of bytes that could hold a door code (mask_zwave_message). The record's shape is kept."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            names = credential_parts(k)
            out[k] = _mask_leaves(v, names) if names else mask_record(v)
        names = _value_names(value)
        if names:
            out["value"] = _mask_leaves(out["value"], names)
        names = _diff_value_names(value)
        if names:
            out["diff"] = [[e[0], e[1]] + [_mask_leaves(v, names) for v in e[2:]]
                           if _is_diff_entry(e) and e[1].split(".")[0] == "value" else e
                           for e in out["diff"]]
            if "value" in out["obj"]:      # renamed from a credential's name, value and all
                out["obj"]["value"] = _mask_leaves(out["obj"]["value"], names)
        if "TypeStr" in out and "Message" in out:
            if _is_lock_line(out):
                out["Message"] = LOCK_LINE_MASK
            elif _is_zwave_line(out) and isinstance(out["Message"], str) and out["Message"]:
                out["Message"] = mask_zwave_message(out["Message"])
        return out
    if isinstance(value, list):
        if _is_diff_entry(value):
            names = credential_parts(value[1])
            if names:
                return [value[0], value[1]] + [_mask_leaves(v, names) for v in value[2:]]
        return [mask_record(v) for v in value]
    return value


def prune_days(out_dir, keep_days, today=None):
    """Remove the day journals in out_dir dated more than keep_days days before today
    (keep_days 0 keeps every one). Nothing else in the folder is touched. Returns the names
    removed."""
    if not keep_days or keep_days < 0 or not os.path.isdir(out_dir):
        return []
    today = today or datetime.date.today()
    oldest = today - datetime.timedelta(days=keep_days)
    gone = []
    for name in sorted(os.listdir(out_dir)):
        m = DAY_FILE.match(name)
        if not m:
            continue
        try:
            when = datetime.date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if when < oldest:
            try:
                os.remove(os.path.join(out_dir, name))
                gone.append(name)
            except OSError:
                pass
    return gone


def writes_to_disk(writer):
    """True when writer puts records in the day files: a Recording while Record is on, or a
    bare DayWriter (always). A reader of the day files with this False reads nothing it can
    trust, so it uses the in-memory journal instead (records_since) and says so."""
    return bool(getattr(writer, "on", True))


def records_since(journal, t_from):
    """The records of an in-memory journal from t_from on, in order."""
    return [r for r in list(journal) if isinstance(r, dict) and
            isinstance(r.get("t"), (int, float)) and r["t"] >= t_from]


class Recording:
    """The plugin's day journal on disk, as Configure sets it: nothing is written (and no
    folder made) while it is off; while on, each record is masked (mask_record) before a
    DayWriter appends it, unless masking is off; prune() removes days older than the limit,
    on or off."""

    def __init__(self, out_dir, on=False, keep_days=30, today=None, mask=True):
        self.out_dir   = out_dir
        self.on        = bool(on)
        self.mask      = bool(mask)
        self.keep_days = keep_days
        self.count     = 0              # records written since the plugin started
        self._today    = today
        self._writer   = None
        self._lock     = threading.Lock()

    def set(self, on, keep_days, mask=True):
        with self._lock:
            self.on, self.keep_days, self.mask = bool(on), keep_days, bool(mask)
            if not self.on:
                self._drop_writer()

    def _drop_writer(self):
        if self._writer is not None:
            self._writer.close()
            self._writer = None

    def write(self, record):
        if not self.on:
            return
        line = mask_record(record) if self.mask else record
        with self._lock:
            if not self.on:
                return
            if self._writer is None:
                self._writer = DayWriter(self.out_dir, today=self._today)
            self._writer.write(line)
            self.count += 1

    def flush(self):
        with self._lock:
            if self._writer is not None:
                self._writer.flush()

    def close(self):
        with self._lock:
            self._drop_writer()

    def prune(self):
        today = None
        if self._today is not None:
            today = datetime.date.fromisoformat(self._today())
        return prune_days(self.out_dir, self.keep_days, today)
