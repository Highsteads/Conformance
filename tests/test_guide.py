#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_guide.py
# Description: The guide in docs/ matches the plugin: every Plugins menu item is on the menu
#              page, every setting is on the settings page, the C21 page gives the five steps
#              in the order they are followed and says to reload the plugin after the last,
#              every page carries a title and its own place in the menu, and no prose in the
#              README or the guide uses a semicolon.
#              1.1: the words the guide says make a name a credential's are the ones the
#              plugin matches, and the README and the guide say where things go with a capture
#              tools folder set and on an install that recorded before 0.2.0.
#              1.2: getting started names every setting too; the words a name is a
#              credential's by wherever they are in it are the plugin's own; the guide covers
#              variables, a state's display copy and Z-Wave lines; the README, the version
#              history, the settings page and the dialog describe the mask alike; what the guide
#              says C21 5 logs, and quotes from its summary, is what it writes.
# Author:      CliveS & Claude Opus 5.5
# Date:        20-11-2026; 20-11-2026 17:50 GMT 1.1; 20-11-2026 18:45 GMT 1.2
# Version:     1.2

import glob
import os
import re
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SP = os.path.join(REPO, "Conformance.indigoPlugin", "Contents", "Server Plugin")
DOCS = os.path.join(REPO, "docs")
if SP not in sys.path:
    sys.path.insert(0, SP)

import locations            # noqa: E402
import recorder_core as rc  # noqa: E402


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as fh:
        return fh.read()


def menu_names():
    root = ET.parse(os.path.join(SP, "MenuItems.xml")).getroot()
    return {item.get("id"): item.findtext("Name") for item in root.findall("MenuItem")
            if item.get("isSeparator") != "true"}


def test_every_menu_item_is_on_the_menu_page():
    page = read(DOCS, "plugin-menu.md")
    names = menu_names()
    assert names, "MenuItems.xml lists no items"
    c21 = [n for i, n in names.items() if i.startswith("c21")]
    missing = [n for i, n in names.items() if not i.startswith("c21") and n not in page]
    assert missing == [], missing
    assert len(c21) == 5 and "C21 1 to C21 5" in page


def test_every_setting_is_on_the_settings_page():
    root = ET.parse(os.path.join(SP, "PluginConfig.xml")).getroot()
    ids = [f.get("id") for f in root.findall("Field")]
    settings = root.findall("Field")[ids.index("sepSettings") + 1:ids.index("sepU")]
    labels = [f.findtext("Label").rstrip(":") for f in settings
              if f.get("type") in ("checkbox", "textfield", "menu")]
    assert labels == ["Record", "Mask credentials", "Keep recordings for (days)",
                      "Capture tools folder"]
    for name in ("settings.md", "getting-started.md"):
        page = read(DOCS, name)
        assert [label for label in labels if f"**{label}**" not in page] == [], name


def test_the_c21_page_gives_the_steps_in_the_order_they_are_followed():
    names = menu_names()
    page = read(DOCS, "c21.md")
    steps = page[page.index("## The steps"):]
    order = [steps.find(names[k]) for k in ("c21Start", "c21Disabled", "c21Restart",
                                             "c21Enabled", "c21Finish")]
    assert -1 not in order and order == sorted(order), order
    assert steps.find("Interfaces → Z-Wave → Disable") < order[1]
    assert steps.find("Reload") > order[-1]


def test_every_page_has_a_title_and_its_own_place_in_the_menu():
    seen = {}
    for path in sorted(glob.glob(os.path.join(DOCS, "*.md"))):
        text = read(path)
        front = re.match(r"---\ntitle: (.+)\nnav_order: (\d+)\n---\n", text)
        assert front, os.path.basename(path)
        seen.setdefault(int(front.group(2)), []).append(os.path.basename(path))
    assert all(len(v) == 1 for v in seen.values()), seen


def test_no_prose_uses_a_semicolon():
    found = []
    for path in [os.path.join(REPO, "README.md")] + sorted(glob.glob(os.path.join(DOCS, "*.md"))):
        for number, line in enumerate(read(path).splitlines(), 1):
            if ";" in re.sub(r"`[^`]*`", "", line):
                found.append(f"{os.path.relpath(path, REPO)}:{number}")
    assert found == [], found


def section(text, heading):
    """The part of text from heading to the next heading of the same level."""
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start:] if end == -1 else text[start:end]


def listed(part, lead):
    """The words of "<lead> a, b and c." in part, as a set."""
    m = re.search(re.escape(lead) + r" ([^.]+)\.", part)
    assert m, lead
    return set(re.split(r", | and | or ", m.group(1)))


def test_the_guide_names_the_words_the_masking_matches():
    """What it records says what is masked, no more: its lists of the words before key and
    before code or pin are the plugin's own."""
    part = section(read(DOCS, "what-it-records.md"), "## What a recording holds")
    assert listed(part, "The code words are") == set(rc.CODE_WORDS)
    assert listed(part, "The key words are") == set(rc.KEY_WORDS)
    assert "and the like" not in part
    m = re.search(r"has ([^.]+?) anywhere in it", part)
    assert m and set(re.split(r", | or ", m.group(1))) == set(rc.ANY_WORDS)


def test_the_guides_personal_names_are_the_ones_masked():
    part = section(read(DOCS, "what-it-records.md"), "## What a recording holds")
    part = part[part.index("**Values with a personal name**"):part.index("A device's own `address`")]
    for name in ("latitude", "longitude", "coordinates", "coords", "lat", "lng", "lon", "lat long",
                 "GPS", "GPS location", "GPS position", "homeLat", "home_lon", "email",
                 "email to", "email from", "email address", "mail address", "notifyEmail", "phone", "phone number", "mobile number", "cell number",
                 "street", "street address", "home address", "postal address", "mailing address",
                 "billing address", "delivery address", "postcode", "zip code"):
        assert name in part, name
        for sep in ("_", "-", ""):
            assert rc.is_private_key(name.replace(" ", sep)), (name, sep)
    assert not rc.is_private_key("address")


def test_the_guide_says_what_else_is_masked():
    """A variable by its name, a state's display copy and the runs of bytes in Z-Wave's
    lines, in a recording, and Z-Wave's lines in probe results too."""
    page = read(DOCS, "what-it-records.md")
    part = section(page, "## What a recording holds")
    assert "variables" in part and "`.ui`" in part and "Z-Wave" in part and "`**`" in part
    assert "Z-Wave" in section(page, "## What probe results hold")


def test_every_description_of_the_mask_says_the_same():
    import xml.etree.ElementTree as ET
    root = ET.parse(os.path.join(SP, "PluginConfig.xml")).getroot()
    help_text = next(f.findtext("Label") for f in root.findall("Field")
                     if f.get("id") == "maskHelp")
    for name, text in (("README.md", read(REPO, "README.md")),
                       ("changelog.md", read(DOCS, "changelog.md")),
                       ("settings.md", read(DOCS, "settings.md")),
                       ("maskHelp", help_text)):
        low = text.lower()
        assert "settings, states and variables whose names look like" in low, name
        assert "the word lock" in low and "z-wave" in low, name


def test_what_the_guide_says_c21_5_logs_is_what_it_writes():
    """C21 5 names the report and sums the run up in the event log, and the words the
    guide quotes from that summary are ones summary_line writes."""
    import c21
    names = menu_names()
    page = read(DOCS, "c21.md")
    steps = page[page.index("## The steps"):]
    finish = steps[steps.index(names["c21Finish"]):].split("\n")[0]
    assert "names the report file and sums the run up" in finish
    empty = {"is_enabled_timeline": [], "steps": [], "restart": [], "frames_received": 0,
             "frames": [], "dropped": {}, "lines": [], "steps_started_not_ended": []}
    quoted = "no Z-Wave frames were received"
    assert quoted in c21.summary_line(empty, "c21.json")
    assert f'"{quoted}"' in page and f'"{quoted}"' in read(DOCS, "troubleshooting.md")


def test_where_it_goes_covers_a_capture_tools_folder_and_an_install_from_before_0_2_0():
    old = os.path.join(locations.OLD_BASE, locations.RECORDINGS)
    for name, heading in (("README.md", "## What it writes to disk"),
                          (os.path.join("docs", "what-it-records.md"), "## Where it goes")):
        part = section(read(REPO, name), heading)
        assert "Capture tools folder" in part, name
        assert re.search(r"Run Probes[^.]*`data/golden`", part), name
        assert "before 0.2.0" in part and old in part, name
