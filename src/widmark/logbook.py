"""A drinking session without a window: the saved state, logged drinks, the estimate and how
it's worded, and checking what's typed into a form.

Shared by the desktop app (app.py, Tk) and the phone app (mobile/widmark_mobile, Toga), so
nothing here may import a GUI toolkit. Estimate only: never use it to decide whether you're
fit to drive.
"""
import json
import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from widmark import bac, roadside

CATALOGUE = Path(__file__).parent / "drinks.json"
STATE = Path.home() / ".widmark" / "state.json"
OLD_STATE = Path.home() / ".boozer-calc" / "state.json"  # before the rename to Widmark
LOG_HOURS = 24  # drinks older than this drop off the log
PLAN_DAYS = 7  # how far ahead a session can be planned
MAX_QTY = 24
PACE_MINUTES = 30  # default gap between drinks when a qty of them is logged at once
AGE = (18, 120)
HEIGHT_CM = (100, 250)
# How much you usually drink picks your elimination rate: regular heavy drinking clears alcohol
# faster. The rates are sourced (see bac.ELIM_RATES), but the link from a weekly band to a rate
# is a rough rule of thumb: Jones gives no rate for light drinkers, so slow is the fasting low end.
# "very heavy" is the same weekly drinking as heavy, without the conditions that slow elimination:
# Jokipii (1951) found cirrhosis, hepatitis, diabetes and obesity barely changed the rate, but
# portal hypertension and malnutrition put it under 0.010, below even a light drinker's. So it
# means heavy drinking and a liver that isn't holding it back, not heavier drinking than heavy.
DRINKER_LEVELS = {"light": "slow", "moderate": "typical",
                  "heavy": "fast", "very heavy": "very_fast"}  # lightest first
DEFAULT_LEVEL = "moderate"
LIGHT_MAX_WEEKLY = 4  # standard drinks in a usual week
# NZ low-risk drinking advice, standard drinks a week (info.health.nz, December 2026).
LOW_RISK_WEEKLY = {"male": 15, "female": 10}
CUSTOM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*ml\s+(\d+(?:\.\d+)?)\s*%", re.IGNORECASE)
GREEN, ORANGE, RED = "#2e7d32", "#d35400", "#c0392b"
OTHER = "other amount"
DEFAULT_SERVE_TYPES = ("beer", "cider")  # types whose serve can be set as the one picked first
TYPES = {"All": "", "Beer": "beer", "Cider": "cider", "Wine": "wine", "RTDs": "rtd", "Spirits": "spirit"}


class StateError(Exception):
    """state.json couldn't be read; it has been moved aside so nothing overwrites it."""


class NothingPicked(ValueError):
    """The add form has no drink picked from the list and no custom drink typed."""

    def __init__(self):
        super().__init__("Pick a drink from the list, or type one like 500ml 6%.")


class NoAbv(ValueError):
    """The picked drink has no known ABV, so it can't be logged until one is set."""

    def __init__(self, drink):
        super().__init__(f"{drink['name']} has no ABV yet.")
        self.drink = drink


def load_catalogue(path=CATALOGUE):
    return json.loads(path.read_text(encoding="utf-8"))["drinks"]


def load_state(path=STATE):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
    except FileNotFoundError:
        data = {}
    except ValueError as e:  # includes JSONDecodeError and UnicodeDecodeError
        backup = path.with_name(f"{path.stem}.unreadable-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}")
        path.replace(backup)
        raise StateError(f"{path} couldn't be read ({e}), so it was moved to {backup.name} "
                         f"and the app started with an empty profile and log.") from e
    log = data.get("log", [])
    for entry in log:  # older versions had one meal setting for the whole log
        entry.setdefault("food", data.get("food", False))
    return {"profile": data.get("profile", {}), "log": log, "plan": data.get("plan", []),
            "favourites": data.get("favourites", []),
            "roadside_check": data.get("roadside_check", data.get("cop_stop", True)),  # its name before Widmark
            "default_serves": data.get("default_serves", {}), "default_pour": data.get("default_pour"),
            "chart_hidden": [k for k in data.get("chart_hidden", []) if k in DRINKER_LEVELS]}


def move_old_state(old=OLD_STATE, new=STATE):
    """Carry state.json over from the folder the app used before it was renamed Widmark."""
    if old.exists() and not new.exists():
        new.parent.mkdir(parents=True, exist_ok=True)
        old.replace(new)


def save_state(data, path=STATE):
    """Write via a temporary file, so a crash mid-write can't leave a half-written state.json."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def entry_time(entry):
    """A logged drink's time as an aware local datetime (entries from older versions are naive)."""
    return datetime.fromisoformat(entry["time"]).astimezone()


def recent(log, now):
    cutoff = now.astimezone() - timedelta(hours=LOG_HOURS)
    return [e for e in log if entry_time(e) >= cutoff]


def entry_grams(entry):
    return bac.alcohol_grams(entry["ml"], entry["abv"], entry["count"])


def entry_drinks(entry):
    """One log entry as bac.Drinks: qty drinks spread evenly from its time over spread_minutes."""
    count = entry["count"]
    gap = timedelta(minutes=entry.get("spread_minutes", 0)) / (count - 1) if count > 1 else timedelta(0)
    absorb = bac.ABSORB_MINUTES_FOOD if entry.get("food") else bac.ABSORB_MINUTES
    grams = bac.alcohol_grams(entry["ml"], entry["abv"])
    return [bac.Drink(entry_time(entry) + i * gap, grams, absorb) for i in range(count)]


def body_water(profile):
    """(Widmark r, how it was worked out) for a saved profile."""
    default = bac.WIDMARK_R[profile["sex"]]
    if not (profile.get("age") and profile.get("height")):
        return default, "default for sex; add age and height for a closer fit"
    r = bac.watson_r(profile["sex"], profile["age"], profile["height"], profile["weight"])
    if not bac.PLAUSIBLE_R[0] <= r <= bac.PLAUSIBLE_R[1]:
        return default, f"default for sex: Watson gave an implausible {r:.2f}, check age, height and weight"
    return r, "Watson, from age and height"


def profile_r(profile):
    return body_water(profile)[0]


@dataclass
class Estimate:
    """BAC over time at each drinker level's elimination rate, and which level is yours."""
    by_level: dict  # level -> [(datetime, bac)], lightest first
    level: str

    @property
    def own(self):
        return self.by_level[self.level]

    @property
    def lightest(self):
        return next(iter(self.by_level.values()))

    def lighter(self):
        """[(level, series)] for the levels lighter than yours, nearest first. They clear alcohol
        more slowly, so a heavier drinker should know their later times; a lighter drinker has
        no use for a heavier one's."""
        levels = list(self.by_level)
        return [(k, self.by_level[k]) for k in reversed(levels[:levels.index(self.level)])]


def drinker_level(profile):
    level = profile.get("drinker")
    return level if level in DRINKER_LEVELS else DEFAULT_LEVEL


def drinker_guide(sex):
    """How to pick a drinker level, from the standard drinks in a usual week."""
    limit = LOW_RISK_WEEKLY[sex]
    rate = {k: bac.ELIM_RATES[v] for k, v in DRINKER_LEVELS.items()}
    return (f"Standard drinks in a usual week: light up to {LIGHT_MAX_WEEKLY}, moderate "
            f"{LIGHT_MAX_WEEKLY + 1} to {limit} (NZ's low-risk limit for {'men' if sex == 'male' else 'women'}), "
            f"heavy more than {limit}. Regular heavy drinking clears alcohol faster: light is estimated at "
            f"{rate['light']:.3f}% an hour, moderate {rate['moderate']:.3f}%, heavy {rate['heavy']:.3f}%. "
            f"Very heavy ({rate['very heavy']:.3f}%) is heavy drinking with nothing slowing it down: pick it "
            f"only if you have no liver, thyroid or nutrition problem, and expect the earliest times of all.")


def estimate(profile, log):
    """The logged drinks' Estimate at every drinker level's elimination rate."""
    drinks = [d for e in log for d in entry_drinks(e)]
    r = profile_r(profile)
    return Estimate({k: bac.simulate(drinks, profile["weight"], r, bac.ELIM_RATES[v])
                     for k, v in DRINKER_LEVELS.items()}, drinker_level(profile))


def for_lighter(estimate, value):
    """"moderate drinker X, light drinker Y": value(series) for each level lighter than yours,
    or "" if there are none."""
    return ", ".join(f"{k} drinker {value(series)}" for k, series in estimate.lighter())


def legal_to_drive(estimate, age, now=None):
    """(time, text, colour): when BAC is back under the NZ limit for your age at your drinker
    level's elimination rate, and how to say it, giving the later times of lighter drinkers too.

    Each time comes with the wait until it: from now, or for a plan (now is None, as it
    hasn't happened yet) from the first drink. time is None if never over the limit.
    """
    limit = roadside.legal_limit(age)
    what = limit_words(age)
    t = bac.time_below(estimate.own, limit)
    when = "now" if now is not None else "the whole time"

    def passed(time):
        return time is None or (now is not None and time <= now)

    def at(time):
        wait = time_until(time, now or estimate.own[0][0])
        return f"{bac.fmt(time)} ({'in ' + wait if now else wait + ' after your first drink'})"

    later = [(k, lt) for k, lt in ((k, bac.time_below(s, limit)) for k, s in estimate.lighter()) if not passed(lt)]
    later_text = and_list(f"{at(lt)} for a {k} drinker" for k, lt in later)
    if passed(t) and not later:
        return t, f"Legal to drive {when}: under {what}", GREEN
    if passed(t):
        return t, f"Probably legal to drive {when}, under {what}, but not until {later_text}", ORANGE
    return t, f"Legal to drive again from about {at(t)}" + (f", or {later_text}" if later else ""), RED


def limit_words(age):
    """The NZ limit for age, as legal_to_drive says it."""
    limit = roadside.legal_limit(age)
    return "zero, the limit under 20" if not limit else (
        f"the {limit:.2f}% adult limit" + (" (assuming you're 20 or over)" if age is None else ""))


def time_until(time, start):
    """'2h50m': from start to time, rounded up so the wait never ends before the clock time shown."""
    return format_duration(math.ceil((time - start) / bac.MINUTE))


def bac_colour(b):
    """RED from the 0.08% criminal limit, ORANGE from the 0.05% adult limit, else "" (the default colour)."""
    return RED if b >= 0.08 else ORANGE if b >= 0.05 else ""


def and_list(items):
    """"a", "a and b", "a, b and c": readable now that four levels can be listed at once."""
    items = list(items)
    return " and ".join(filter(None, [", ".join(items[:-1]), items[-1]])) if items else ""


def chart_levels(estimate, hidden=()):
    """The drinker levels whose lines the chart draws, lightest first: yours always, and the
    others unless hidden (the state's chart_hidden)."""
    return [k for k in estimate.by_level if k == estimate.level or k not in hidden]


def chart_span(estimate, now, hidden=()):
    """(start, end) of the chart: from the first drink until the slowest line drawn is back to
    zero, or until now if that's later."""
    end = max(estimate.by_level[k][-1][0] for k in chart_levels(estimate, hidden))
    return estimate.own[0][0], max(end, now)


def chart_top(estimate, hidden=()):
    """The BAC at the top of the chart: room above the highest line drawn, and at least 0.1%."""
    return max(0.1, max(b for k in chart_levels(estimate, hidden) for _, b in estimate.by_level[k]) * 1.15)


def chart_line(series):
    """Every fifth minute of a series and its last, enough points to draw it smoothly."""
    return series[::5] + [series[-1]]


def chart_legend(estimate, hidden=()):
    """What the chart's lines are: yours bold, the other drinker levels drawn faint."""
    levels = chart_levels(estimate, hidden)
    i = levels.index(estimate.level)
    faint = [f"{and_list(ks)} {where}" for ks, where in ((levels[:i], "above"), (levels[i + 1:], "below")) if ks]
    return f"Bold line: you, a {estimate.level} drinker." + (f" Faint: {', '.join(faint)}." if faint else "")


def at_time(estimate, t):
    """(BAC, text): the estimate at time t on the chart's slider, with lighter drinkers' too."""
    b = bac.bac_at(estimate.own, t)
    lighter = for_lighter(estimate, lambda s: f"{bac.bac_at(s, t):.3f}%")
    return b, f"At {bac.fmt(t)}: {b:.3f}%" + (f"  ({lighter})" if lighter else "")


@dataclass
class LevelRow:
    """One lighter drinker level's numbers, for an app that sets them out as a table."""
    level: str
    bac: float  # now, or a plan's peak
    legal: datetime | None  # back under the limit for your age; None if never over it


@dataclass
class Summary:
    """The estimate for a session, worded the same way in every app.

    roadside_bac is the BAC the roadside check is about (now, or a plan's peak), None when
    there's nothing to check yet. The rest after details is None (or empty) until there are
    drinks. about is the first lines of details, the drinks and how fast you clear them, and
    lighter the levels lighter than yours, nearest first: the phone shows those apart.
    """
    headline: str
    colour: str  # "" for the default text colour
    details: str
    roadside_bac: float | None
    legal_text: str = ""
    legal_colour: str = ""
    series: Estimate | None = None
    legal_time: datetime | None = None
    peak_time: datetime | None = None
    about: str = ""
    lighter: list[LevelRow] = field(default_factory=list)


def summarise(profile, log, now, planning=False):
    """The estimate for log (drinks had, or for a plan drinks to have) as a Summary."""
    if not profile.get("weight"):
        return Summary("--", "", "Set up your profile to get an estimate.", None)
    if not log and planning:
        return Summary("--", "", "Add the drinks you plan to have, e.g. 2 pints from 9pm.", None)
    if not log:
        return Summary("0.000%", "", "No drinks in the last 24 hours.", 0.0)

    est = estimate(profile, log)
    series = est.own
    current = bac.bac_at(series, now)
    grams = sum(entry_grams(e) for e in log)
    peak_t, peak = max(series, key=lambda s: s[1])
    shown = peak if planning else current  # what the headline and roadside check are about
    rate = bac.ELIM_RATES[DRINKER_LEVELS[est.level]]
    lines = [f"{grams:.0f} g alcohol ({grams / bac.STANDARD_DRINK_G:.1f} standard drinks)",
             f"Clearing {rate:.3f}% an hour, as a {est.level} drinker (set in your profile)"]
    if planning:
        headline = f"Peak {peak:.3f}% around {bac.fmt(peak_t)}"
        lighter = for_lighter(est, lambda s: f"{max(b for _, b in s):.3f}%")
        if lighter:
            lines.append(f"Peak for a lighter drinker: {lighter}")
    else:
        headline = f"{current:.3f}% now"
        lighter = for_lighter(est, lambda s: f"{bac.bac_at(s, now):.3f}%")
        if lighter:
            lines.append(f"Now for a lighter drinker: {lighter}")
        lines.append(f"Peak {peak:.3f}% around {bac.fmt(peak_t)}")
    legal, legal_text, legal_colour = legal_to_drive(est, profile.get("age"), None if planning else now)
    limit = roadside.legal_limit(profile.get("age"))
    for th in (0.08, 0.05):
        t = bac.time_below(series, th)
        if t and th != limit:  # the legal limit is in its own line
            lines.append(f"Below {th:.2f}%: {bac.fmt(t)}")
    lighter = for_lighter(est, lambda s: bac.fmt(s[-1][0]))
    lines.append(f"Zero: {bac.fmt(series[-1][0])}" + (f"  ({lighter})" if lighter else ""))
    rows = [LevelRow(k, max(b for _, b in s) if planning else bac.bac_at(s, now), bac.time_below(s, limit))
            for k, s in est.lighter()]
    return Summary(headline, bac_colour(shown), "\n".join(lines), shown, legal_text, legal_colour,
                   est, legal, peak_t, "\n".join(lines[:2]), rows)


def check_profile(sex, age, weight, height, drinker=DEFAULT_LEVEL):
    """The profile from what's typed in the form, or ValueError saying what's wrong with it."""
    try:
        weight = float(weight)
        age = float(age) if age.strip() else None
        height = float(height) if height.strip() else None
    except ValueError:
        raise ValueError("Age, weight and height must be numbers.") from None
    problems = []
    if not bac.WEIGHT_KG[0] <= weight <= bac.WEIGHT_KG[1]:
        problems.append(f"Weight is in kg, between {bac.WEIGHT_KG[0]} and {bac.WEIGHT_KG[1]}.")
    if age is not None and not AGE[0] <= age <= AGE[1]:
        problems.append(f"Age must be between {AGE[0]} and {AGE[1]}.")
    if height is not None and not HEIGHT_CM[0] <= height <= HEIGHT_CM[1]:
        problems.append(f"Height is in cm, between {HEIGHT_CM[0]} and {HEIGHT_CM[1]}.")
    if problems:
        raise ValueError("\n".join(problems))
    if drinker not in DRINKER_LEVELS:
        raise ValueError(f"Drinker level must be one of {', '.join(DRINKER_LEVELS)}.")
    return {"sex": sex, "age": age, "weight": weight, "height": height, "drinker": drinker}


def matching_drinks(catalogue, search, kind, favourites):
    """The drinks of type kind ("" for any) whose name and type contain every word of the
    search, favourites first."""
    words = search.lower().split()
    favourites = set(favourites)
    matches = [d for d in catalogue
               if kind in ("", d.get("type"))
               and all(w in f"{d['name']} {d.get('type', '')}".lower() for w in words)]
    return sorted(matches, key=lambda d: d["name"] not in favourites)


def first_serve(drink, default_serves):
    """The unit a listed drink starts on: its type's default serve if it has that size, else its
    first unit (None for no drink, or one without units)."""
    units = drink["units"] if drink else []
    default = default_serves.get(drink["type"]) if drink else None
    return next((u for u in units if u["ml"] == default), units[0] if units else None)


def make_entry(drink, serve, search, qty, over, when, food, now, planning=False, editing=None):
    """The log entry for what's in the add form, or ValueError with a message for the user.

    drink is the one picked from the list, or None to read a custom drink like 500ml 6% from
    search. serve says how a listed drink was served: {"spirit_ml", "mixer_ml"} for a spirit,
    {"unit": OTHER, "other_ml"} for any other amount, else {"unit": index into its units}.
    editing is the entry being changed, which keeps the ABV it was logged with. Raises
    NothingPicked or NoAbv (both ValueErrors) when there's nothing that can be logged.
    """
    custom = CUSTOM_RE.fullmatch(search.strip())
    abv = drink["abv"] if drink else None
    if drink and editing and drink["name"] == editing["name"]:
        abv = editing["abv"]  # an edited drink keeps the ABV it was logged with
    if drink and abv is None:
        raise NoAbv(drink)
    if drink and drink["pour"]:
        entry = {"name": drink["name"], "abv": abv, "unit": "poured",
                 "ml": amount(serve["spirit_ml"], "Spirit", 500),
                 "mixer": amount(serve.get("mixer_ml") or "0", "Mixer", 2000, least=0)}
    elif drink and serve["unit"] == OTHER:
        entry = {"name": drink["name"], "abv": abv, "unit": "other",
                 "ml": amount(serve["other_ml"], "Amount", 3000)}
    elif drink:
        unit = drink["units"][serve["unit"]]
        entry = {"name": drink["name"], "abv": abv, "unit": unit["label"], "ml": unit["ml"]}
    elif custom:
        abv = bac.check_abv(float(custom[2]))
        entry = {"name": f"Custom {abv:g}%", "abv": abv, "ml": amount(custom[1], "Drink size", 3000)}
    else:
        raise NothingPicked()
    entry["count"] = whole(qty)
    if planning:
        start = bac.parse_future_time(when, now)
        if start > now + timedelta(days=PLAN_DAYS):
            raise ValueError(f"That's more than {PLAN_DAYS} days away. Plan up to a week ahead.")
    else:
        start = bac.parse_approx_time(when, now)
    if start < now - timedelta(hours=LOG_HOURS):
        raise ValueError(f"That's more than {LOG_HOURS} hours ago, so it would drop straight off the log. "
                         "Drinks that long ago no longer change the estimate much.")
    if entry["count"] > 1:
        spread = bac.parse_duration(over)
        if spread is None or spread > timedelta(hours=LOG_HOURS):
            raise ValueError(f"Over must be how long the {entry['count']} drinks took, "
                             "e.g. 2h, 90 min or 1h30m (0 min if all at once).")
        if not planning and start + spread > now + timedelta(minutes=1):
            raise ValueError(f"The last of those would be at {bac.fmt(start + spread)}, after now. "
                             "Set When to when the first one was, or shorten Over.")
        entry["spread_minutes"] = spread / timedelta(minutes=1)
    entry["food"] = food
    entry["time"] = start.isoformat()
    return entry


def another(entry, now):
    """One more of a logged drink, had now: the same drink, serve, ABV and meal. Just the one,
    even if entry was for several."""
    again = {**entry, "count": 1, "time": now.isoformat()}
    again.pop("spread_minutes", None)
    return again


def suggested_over(count):
    """What Over suggests for count drinks: one every PACE_MINUTES ("" for a single drink)."""
    return format_duration((count - 1) * PACE_MINUTES) if count > 1 else ""


def fmt_num(value):
    return "" if value is None else f"{value:g}"


def unit_text(unit):
    return f"{unit['label']} ({unit['ml']:g} ml)"


def describe(entry):
    """How a logged drink reads in the log, e.g. 'Heineken, pint (568 ml) over 2h, with a meal'."""
    if entry.get("unit") == "poured":
        mixer = f" + {entry['mixer']:g} ml mixer" if entry.get("mixer") else ""
        text = f"{entry['name']}, {entry['ml']:g} ml{mixer}"
    elif entry.get("unit"):
        text = f"{entry['name']}, {entry['unit']} ({entry['ml']:g} ml)"
    else:
        text = f"{entry['name']} ({entry['ml']:g} ml)"
    if entry.get("count", 1) > 1 and entry.get("spread_minutes"):
        text += f" over {format_duration(entry['spread_minutes'])}"
    return text + (", with a meal" if entry.get("food") else "")


def format_duration(minutes):
    """150 -> '2h30m', 60 -> '1h', 45 -> '45 min' (parse_duration reads all of them back)."""
    hours, mins = divmod(round(minutes), 60)
    return f"{hours}h{mins}m" if hours and mins else f"{hours}h" if hours else f"{mins} min"


def amount(text, what, most, least=0.1):
    """Parse a mL amount from a form field, or raise ValueError with a message for the user."""
    try:
        value = float(text)
    except ValueError:
        value = None
    if value is None or not least <= value <= most:
        raise ValueError(f"{what} must be an amount in ml, up to {most}.")
    return value


def optional_abv(text):
    """An ABV typed as '4.5' or '4.5%', or None if left blank."""
    text = text.strip().rstrip("%").strip()
    try:
        return float(text) if text else None
    except ValueError:
        raise ValueError(f"ABV {text!r} isn't a number, e.g. 4.5 (or leave it blank).") from None


def whole(text):
    try:
        count = int(text)
    except ValueError:
        count = 0
    if not 1 <= count <= MAX_QTY:
        raise ValueError(f"Qty must be a whole number from 1 to {MAX_QTY}.")
    return count
