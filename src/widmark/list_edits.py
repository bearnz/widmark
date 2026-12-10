"""Drink list edits made on the phone: an ABV from a label, a drink's serves, a drink added.

The phone's drink list is the drinks.json it was built with, so its edits are kept apart, in
list_edits.json beside state.json, and laid over that list (apply). The desktop app's Import
from phone reads that file over adb and writes the edits into data/abv_sources.csv, from where
Publish takes them to GitHub like any other list edit. Once a phone build's drinks.json has a
drink's edit, or has changed that drink since it was edited, the edit is dropped (prune): the
list then wins.

The file is {drink name: edit}. An edit holds "abv" and/or "units" (what the drink is now),
"was" (the drink's abv and units in drinks.json when it was edited), and for a drink added
on the phone "added": true and its "type".

Shared by both apps, so nothing here may import a GUI toolkit.
"""
import json
import os
from datetime import datetime

from widmark import bac

FILE = "list_edits.json"
TYPES = ("beer", "cider", "rtd", "wine", "spirit")
# The biggest single serve a drink can list (the largest real one is a 1.3 L bottle);
# anything more, like a keg, is logged as an other amount.
MAX_UNIT_ML = 1500
# How a newly added drink is served until the user says otherwise: the commonest units for its type.
DEFAULT_UNITS = {"beer": "can/bottle 330; handle 425; pint 568", "cider": "can/bottle 330; handle 425; pint 568",
                 "rtd": "can/bottle 330", "wine": "glass 150; large glass 250; bottle 750",
                 "spirit": "shot 15; double 30; family 37.5"}


def parse_units(text):
    """'can/bottle 330; pint 568' -> [{'label': 'can/bottle', 'ml': 330.0}, ...]"""
    units = []
    for part in text.split(";"):
        label, _, ml = part.strip().rpartition(" ")
        if not label or not ml.replace(".", "", 1).isdigit():
            raise ValueError(f"can't read unit {part.strip()!r} in {text!r}; expected e.g. 'pint 568'")
        units.append({"label": label, "ml": float(ml)})
    return units


def units_text(units):
    """The other way: [{'label': 'pint', 'ml': 568.0}] -> 'pint 568'."""
    return "; ".join(f"{u['label']} {u['ml']:g}" for u in units)


def check_units(text):
    """The serves typed in a form, as parse_units gives them, or ValueError saying what's wrong."""
    text = " ".join(text.split()).strip(" ;")
    if not text:
        raise ValueError("Serves can't be empty: list at least one, like pint 568.")
    try:
        units = parse_units(text)
    except ValueError:
        raise ValueError("Serves are a name and ml each, split by ;, like: can 330; pint 568") from None
    for u in units:
        if not 0 < u["ml"] <= MAX_UNIT_ML:
            raise ValueError(f"{u['label']} {u['ml']:g} ml isn't a single serve (up to {MAX_UNIT_ML} ml). "
                             "Log anything bigger as an other amount.")
    return units


def parse_abv(text):
    """An ABV typed as '5.2' or '5.2%', or None if left blank; ValueError if it isn't one."""
    text = text.strip().rstrip("%").strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"ABV {text!r} isn't a number: type it like 5.2") from None
    return bac.check_abv(value)


def check_name(name, catalogue):
    """A new drink's name, tidied, or ValueError if it can't be added under it."""
    name = " ".join(name.split())
    if not name:
        raise ValueError("Give the drink a name.")
    if name[0] in "=+-@":
        raise ValueError(f"A name can't start with {name[0]}: spreadsheets read that as a formula.")
    listed = next((d["name"] for d in catalogue if d["name"].lower() == name.lower()), None)
    if listed:
        raise ValueError(f"{listed} is already in the list.")
    return name


def same_units(a, b):
    """Whether two lists of units are the same serves, with the same one first (the order of the
    rest doesn't matter: the build sorts them)."""
    def key(units):
        return (units[0]["label"], float(units[0]["ml"])) if units else None
    return key(a) == key(b) and {(u["label"], float(u["ml"])) for u in a} == {(u["label"], float(u["ml"])) for u in b}


def load(path):
    """The edits saved at path ({} if there are none, or the file can't be read)."""
    try:
        edits = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    return edits if isinstance(edits, dict) else {}


def save(edits, path):
    """Write via a temporary file, so a crash mid-write can't leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(edits, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def edit(edits, drink, abv, units, base):
    """Record a listed drink's ABV and serves, as typed in the phone's form.

    abv "" leaves the ABV as it is; units is the serves text. base is the list the phone was
    built with, which "was" is taken from. Raises ValueError, changing nothing, if either is wrong.
    """
    new_abv = parse_abv(abv)
    new_units = check_units(units)
    name = drink["name"]
    old = edits.get(name, {})
    if old.get("added"):  # still only on the phone: it's simply what was typed
        edits[name] = {**old, "abv": new_abv if new_abv is not None else old.get("abv"), "units": new_units,
                       "time": now()}
        return
    built = next((d for d in base if d["name"] == name), drink)
    entry = {"was": {"abv": built["abv"], "units": built["units"]}, "time": now()}
    abv_now = new_abv if new_abv is not None else old.get("abv", built["abv"])
    if abv_now != built["abv"]:
        entry["abv"] = abv_now
    if not same_units(new_units, built["units"]):
        entry["units"] = new_units
    if "abv" in entry or "units" in entry:
        edits[name] = entry
    else:
        edits.pop(name, None)  # back to what the list says


def add(edits, name, kind, abv, units, catalogue):
    """Add a drink that isn't listed; return its name as saved. Raises ValueError, changing
    nothing, if the name, type, ABV or serves are wrong. abv "" leaves it without one."""
    name = check_name(name, catalogue)
    if kind not in TYPES:
        raise ValueError(f"Pick a type: {', '.join(TYPES)}.")
    value = parse_abv(abv)
    edits[name] = {"added": True, "type": kind, "abv": value, "units": check_units(units), "time": now()}
    return name


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def apply(base, edits):
    """The drink list base with the edits laid over it, and drinks added on the phone at the end.
    Edited and added drinks are marked "edited": True."""
    drinks = []
    for d in base:
        e = edits.get(d["name"])
        if e and not e.get("added"):
            d = {**d, "abv": e.get("abv", d["abv"]), "units": e.get("units", d["units"]), "edited": True}
            if "abv" in e:
                d["source"] = "phone"
        drinks.append(d)
    names = {d["name"] for d in base}
    for name, e in edits.items():
        if e.get("added") and name not in names:
            drinks.append({"name": name, "type": e["type"], "abv": e.get("abv"), "units": e["units"],
                           "pour": e["type"] == "spirit", "source": "phone", "edited": True})
    return drinks


def prune(edits, base):
    """The edits still needed over base, a newer drinks.json: those it doesn't have yet, unless it
    has changed that drink since it was edited (the list wins)."""
    by_name = {d["name"]: d for d in base}
    kept = {}
    for name, e in edits.items():
        d = by_name.get(name)
        if e.get("added"):
            if d is None:
                kept[name] = e
            continue
        if d is None:
            continue  # no longer listed
        was = e.get("was", {})
        if d["abv"] != was.get("abv") or not same_units(d["units"], was.get("units", [])):
            continue  # changed since: the build has it, or something newer
        kept[name] = e
    return kept
