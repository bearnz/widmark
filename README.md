# Widmark

A desktop app and command-line tool that estimate blood alcohol concentration (BAC)
over time from the drinks you've had, using the Widmark formula. It ships with a
New Zealand drink list sourced from retailers and breweries, says when you'd be back
under the legal driving limit, and shows what NZ drink-driving law would mean at a
given reading.

> **Estimate only.** Individual BAC varies widely. Never use this to decide whether
> you're fit to drive.

![The Widmark desktop app partway through an evening: a live BAC estimate, the time it's legal to drive again, the roadside check and a chart of BAC over time, with the drinker level's line bold over the other levels'](docs/screenshot.png)

## Features

- **Live estimate and chart.** Log drinks as you go and see your current BAC, the
  peak, and when it falls below 0.08%, 0.05% and zero, charted over time. Your
  drinker level's line is bold, with the other levels' lines faint behind it; the
  profile's Lines checkboxes hide any of those (never your own). A slider
  reads the estimate off any point on the chart.
- **Drinker level.** Light, moderate or heavy, picked in the profile from a guide to
  standard drinks in a usual week (NZ's low-risk limit, 10 for women and 15 for men,
  is the top of moderate). It sets how fast you clear alcohol, and every number
  follows it, with the later times and higher BACs of lighter drinkers alongside.
- **Legal-to-drive time.** When you'd be under the NZ limit for your age (0.05%, or
  zero under 20) at your drinker level's elimination rate, with the later times
  for lighter drinkers.
- **Roadside check.** The infringement or court outcome NZ law sets for a first
  offence at that BAC, from NZTA and Community Law pages (listed in `src/widmark/roadside.py`).
  Not legal advice.
- **Session planning.** A separate tab for drinks you mean to have (`sat 8pm`,
  `in 2h`, up to a week ahead), estimated on its own so it never mixes with what
  you've actually had.
- **NZ drink catalogue.** Beers, ciders, wines, RTDs and spirits with their serving
  sizes, built from the ABVs Liquorland, Woolworths, New World, PAK'nSAVE and the
  breweries themselves list. Conflicts between retailers are flagged, and a
  brewery's own figure (or one checked by hand) wins.
- **Forgiving input.** Times like `now`, `9pm`, `~21:30` or `1h30m ago`; drinks
  with food absorb more slowly; several of a drink can be spread over a time span.
- **Profile-aware.** With age and height, body water comes from the Watson formula
  rather than a fixed Widmark factor.
- **Maintainable data.** ABVs can be corrected and new drinks added in the app.
  Those edits become a reviewed pull request against the drink list, made in a
  separate git worktree so local work is never touched.

## How the estimate works

The Widmark formula gives the peak BAC from the grams of alcohol and the body
water that holds it:

```
BAC = alcohol (g) / (body weight (g) × r) × 100  −  elimination rate × hours
```

`r` is the fraction of body weight that is water: a fixed factor by sex, or from
the Watson formula when age and height are known. The app steps through time a
minute at a time: each drink is absorbed at a steady rate over 45 minutes (90 with
food), and the body clears a constant rate while BAC is above zero: 0.010% per
hour for a light drinker, 0.015% for a moderate one and 0.020% for a heavy one
(regular heavy drinking speeds elimination up). 0.015% is the commonly quoted
average, with most people somewhere in 0.010–0.025%, but the absorption times and
the link from a weekly drinks band to a rate are rules of thumb, not from a
source, which is one reason the app shows the lighter levels' numbers too.

## Getting started

Needs Python 3.10+ with Tkinter and
[uv](https://docs.astral.sh/uv/). There are no third-party dependencies.

```
uv run widmark
```

On Windows, `widmark.bat` opens the app without a console window. Your profile,
the last 24 hours of drinks and your plan are saved to `~/.widmark/state.json`.

### Command line

```
uv run widmark-bac -w 80kg --sex male --at 08:00 -d "2x pint 5% @20:00" -d "glass 13% @22:30" -d "shot @00:30"
```

Drinks are `[N x] SIZE [ABV%] @HH:MM`, where SIZE is mL, oz or a preset (pint,
schooner, can, bottle, glass, shot). Times roll past midnight. `--food` slows
absorption and `--chart` prints an hourly timeline; `uv run widmark-bac -h` lists
everything.

### Android app

A phone version of the Current session: your profile, the drinks you've had in the
last 24 hours, the estimate and chart, the legal-to-drive time and the roadside
check. Edit on a logged drink opens it in the serve form to change it; like the
desktop, it keeps the ABV it was logged with. The slider under the chart reads off
the estimate and the roadside check at any time on it. Press and hold a drink in
the list to pin it as a favourite (or unpin it); favourites stay at the top. The
phone's Back button goes back a page, and from Profile to Tonight; only from
Tonight does it leave the app. Planning is desktop-only
for now. It
uses the same model and wording as the desktop app (`logbook.py`), with a
[Toga](https://toga.readthedocs.io/) interface built for Android by
[Briefcase](https://briefcase.readthedocs.io/).

`android.bat` runs Briefcase (0.4.8, on Python 3.12, through `uvx`):

```
android run -d DEVICE   build, install and start it on a phone plugged in over USB
android apk             build the debug APK only
android dev             run it in a window on this PC
android test            run its tests on Toga's dummy backend
```

The phone needs USB debugging on, and `adb devices` gives its DEVICE id.
Briefcase keeps its JDK, Android SDK and accepted SDK licences in
`%DEV_ROOT%\.briefcase` (set `BRIEFCASE_HOME` to use somewhere else). The first
build downloads nearly 3 GB of tools, and Google's SDK licences have to be
accepted once by hand.

The app is signed with the building PC's debug key (`~/.android/debug.keystore`).
Android only installs an update signed with the same key, and uninstalling wipes
the phone's saved drinks, so build it from one PC. A drink that isn't listed can be logged
as a custom one, like `500ml 6%`.

The icon is drawn by `mobile/icons/build_icons.py` (`uv run mobile/icons/build_icons.py`
rewrites the phone's and the desktop's). `android run` and `android apk` don't pick up
a changed icon on their own: delete `build/widmark_mobile/android` first, and the next
build starts afresh with it.

#### Drink list edits from the phone

The phone's drink list is the `drinks.json` it was built with, but it can be
corrected on the spot: tap a drink with no ABV (or Edit ABV or serves in the serve
form) to set its ABV from the label and change its serves, or search for a drink
that isn't listed and Add it to the list. The phone uses those edits straight
away and keeps them in `list_edits.json` beside its saved drinks.

To bring them into the list for good, plug the phone in (USB debugging on, as for
installing) and press **Import from phone…** in the desktop app. It reads the
edits over adb, shows what will change, and writes them into
`data/abv_sources.csv` like Set ABV and Add to list do; **Publish list changes…**
then pushes them as usual. The phone keeps its edits until a build whose
`drinks.json` has them (or has changed those drinks since) is installed.

No cable? Android's wireless debugging lets adb reach the phone over Wi-Fi:
pair it once (Developer options > Wireless debugging > Pair device with pairing
code, then `adb pair IP:PORT`), and after that `adb connect IP:PORT` before
importing. adb is in `%DEV_ROOT%\.briefcase\tools\android_sdk\platform-tools`.

## Project layout

`src/widmark/` is the shared code, which the phone app ships too; `src/widmark_desktop/`
is the desktop app and the drink list tools.

| File | What it does |
| --- | --- |
| `src/widmark/bac.py` | The model: Widmark and Watson, absorption and elimination, time parsing, and the CLI (`widmark-bac`) |
| `src/widmark/logbook.py` | A session without a window: saved state, log entries, the estimate and its wording, form checks. Shared by both apps |
| `src/widmark/list_edits.py` | Drink list edits made on the phone (an ABV, serves, a drink added), laid over its `drinks.json` |
| `src/widmark/roadside.py` | NZ limits and penalties for a given BAC and age |
| `src/widmark/drinks.json` | The drink list both apps read, generated from `data/abv_sources.csv` |
| `src/widmark_desktop/app.py` | The Tkinter desktop app (`widmark`) |
| `src/widmark_desktop/build_drinks.py` | Builds `drinks.json` from `data/abv_sources.csv`, reconciling the sources' ABVs (`widmark-build-drinks`) |
| `src/widmark_desktop/phone.py` | Reads the phone's list edits over adb, for Import from phone |
| `src/widmark_desktop/publish.py` | Turns drink list edits made in the app into a pull request |
| `mobile/widmark_mobile/` | The Toga phone app (Android, built by `android.bat`) |
| `mobile/icons/build_icons.py` | Draws the app icon: the phone's PNGs beside it and the desktop's `widmark.ico` |

## Testing

```
uv run python -m unittest
```

The suite covers the model, the time parser, the catalogue build, the penalty
rules, the publish flow (against throwaway git repos) and the app itself. The phone
app's tests (`tests/test_mobile.py`) need Toga, so they're skipped there and run with
`android test`.

## Licence

No licence is granted. The code is published to read, and all rights are reserved.
