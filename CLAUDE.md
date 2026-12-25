# Widmark

Desktop app and CLI that estimate blood alcohol (BAC) over time from the drinks
you had, using the Widmark formula. Called boozer-calc before November 2026; the
app moves an old `~/.boozer-calc/state.json` to `~/.widmark` on first start.

## Running

Desktop app (profile, NZ drink list, live estimate and chart):

```
uv run widmark
```

Your profile, the last 24 hours of drinks and your plan are saved to
`~/.widmark/state.json`, outside the repo. Only one window can be open at a
time, so two can't overwrite each other's drinks. Times can be rough: `now`,
`9pm`, `~21:30`, `noon`, `1h30m ago`, `an hour ago`. With age and height in
the profile, body water comes from the Watson formula instead of the fixed
Widmark factor. The profile's drinker level (light, moderate, heavy or very
heavy, with a guide to standard drinks a week by sex; unset means moderate)
picks the elimination rate: slow, typical, fast or very fast. Very heavy is the
same weekly drinking as heavy with nothing slowing elimination down (no liver,
thyroid or nutrition problem), so it clears fastest and gives the earliest times
of any level; bac.py says what the research does and doesn't support about it.
Every number follows it, and also gives
the lighter levels' later times and higher BACs, never the heavier ones'. The
chart draws your level's line bold and the others faint. The profile's
Lines checkboxes (switches on the phone) hide other levels' lines from the chart
only, saved with Save profile as `chart_hidden` in state.json; your own level's
line can't be hidden.

Pick a drink, then how it was served: one of its units (can/bottle, handle,
pint, glass, bottle...) or any other amount in ml. Every beer and cider also
offers the common 440 ml and 500 ml cans/bottles. For a beer or cider, the
button under Serve makes the chosen size your default for that type, so it is
picked first from then on (click it again to unset). Spirits are logged by the ml
poured, with the mixer recorded alongside; only the spirit counts. The button
under the pour makes its spirit and mixer ml your default pour, which every
spirit starts on from then on (click it again to unset).
Pin drinks you have often as favourites: they stay at the top of the list.
The buttons above the list (All, Beer, Cider, Wine, RTDs, Spirits) show one type of drink.
Drinks with no known ABV are listed greyed out; select one and use Set ABV to
enter the ABV from its label (any drink's ABV can be corrected the same way).
That writes the manual column in data/abv_sources.csv and rebuilds drinks.json,
so the change shows up in git as an edit to commit.
A drink that isn't listed can be added for good: type its name in the search,
then Add to list asks for its type, ABV and serves. It becomes a new row in
data/abv_sources.csv (noted "Added in the app"), the same as a Set ABV edit.
Import from phone writes in the ABVs, serves and drinks changed or added on the
phone (read over adb; see "Android app"), after showing them, the same way.
Publish list changes pushes those edits to GitHub, after showing them: they go
on one `chore/data-YYYY-MM-DD` branch per day with a PR into main, so a day's
edits are one PR. It works in its own worktree (`~/.widmark/publish`), so
the checkout's branch and uncommitted files stay as they are (publish.py).
The PR merges into main by itself once its secret scan passes
(.github/workflows/automerge-data.yml): the edits shown before Publish pushes
are the review. A later Publish that day opens a new PR on the same branch.
Once the PR is merged and Publish says there's nothing new, the checkout's
copies of the CSV and drinks.json can be discarded and main pulled.
Until then, drinks added or edited since the last commit are listed in dark
yellow, so uncommitted edits stand out.
Roadside check (on by default) shows what NZ law would do if you were stopped
driving at your current BAC: the infringement or court penalty for your age,
from NZTA and Community Law (roadside.py lists the pages). Not legal advice.
A qty above 1 is spread evenly from When over the time you give (one every 30
minutes unless you change it). Tick "With a meal" for drinks had with food: they
absorb more slowly. The log's With/without a meal button changes it afterwards.

The window has two tabs, each its own session. Current session is the drinks
you've had; Plan a session is drinks you mean to have, at times like `9pm`,
`sat 8pm`, `tomorrow 6pm` or `in 2h` (up to a week ahead). Their drinks never
mix: a plan doesn't add to your BAC now, and tonight's drinks don't join the
plan. Edit selected loads a drink back into the form to change it; edited drinks
keep the ABV they were logged with. Both tabs say when you'd be legal to drive
again: back under the 0.05% adult limit (zero under 20) at your drinker
level's elimination rate, with the later times for lighter drinkers, and how long until each:
from now on the Current session tab, from the first drink on a plan.

The drink list (`src/widmark/drinks.json`) is generated from `data/abv_sources.csv`: one row
per product with its serving units, the ABV that Liquorland, Woolworths, New
World and PAK'nSAVE each list, the ABV the brewery itself lists (Garage Project,
Sawmill, and DB Breweries' brands; it wins over the retailers), all collected
October 2026, a `manual` column for checked values,
and a `status` column flagging conflicts and drinks with no retailer ABV. Edit
the CSV, then:

```
uv run widmark-build-drinks
```

One-off estimate from the command line:

```
uv run widmark-bac -w 80kg --sex male --at 08:00 -d "2x pint 5% @20:00" -d "glass 13% @22:30" -d "shot @00:30"
```

Drinks are `[N x] SIZE [ABV%] @HH:MM`; SIZE is mL, oz, or a preset (pint,
schooner, can, bottle, glass, shot). List them in the order you had them and
times roll past midnight. `--at` defaults to now; `--food` slows absorption;
`--chart` prints an hourly timeline. `uv run widmark-bac -h` lists everything.

It uses the Widmark formula with linear absorption and constant elimination.
The elimination rates are checked against Jones's forensic review (cited in
bac.py; only the abstracts were read); the other constants (r factors,
absorption times, preset sizes) are typical values that haven't been checked
against a source. It's an
estimate only: never use it to decide whether you're fit to drive.

## Layout

- `src/widmark/`: bac.py, logbook.py, list_edits.py, roadside.py and the generated drinks.json.
  The shared code; Briefcase ships this whole folder to the phone, so keep it free
  of GUI and desktop-only code.
- `src/widmark_desktop/`: app.py (Tk), build_drinks.py, phone.py (reads the phone over adb), publish.py.
- `pyproject.toml` installs both packages into the venv (uv_build, editable) and
  defines the commands `widmark`, `widmark-bac` and `widmark-build-drinks`.
- Because the venv imports the checkout's `src`, publish.py runs the publishing
  worktree's build_drinks with `PYTHONPATH` set to that worktree's `src`.
  Without it the checkout's build_drinks would run and rewrite the checkout's
  own CSV.

## Android app

`mobile/widmark_mobile/` is a Toga phone app covering the Current session tab:
profile, drink picker, log (each drink has icon buttons: − remove, on a second tap
within 4 seconds, ✎ edit, 🍔 with/without a meal, highlighted when with, + another
one now; and Clear all), the estimate and
chart and its slider, legal to drive and the roadside check. Plan a session is
desktop-only so far. Edit opens a drink in the serve form; one no longer in
the list keeps its name and serve (the desktop edits it as a custom drink). Pressing and
holding a drink in the list pins or unpins it as a favourite (the serve form has the same button).
Back goes to the page before (serve form, drink list, Profile tab -> Tonight); only on Tonight
does it leave the app. Both apps get the estimate, its wording
and the form checks from `logbook.py`, which must never import a GUI toolkit.
Keep logic there rather than in the desktop app.py or the Toga UI, so the two can't drift.

`android.bat` runs Briefcase 0.4.8 through `uvx` on Python 3.12: Android gets
the Python Briefcase runs on, and the repo's 3.15 pin has no Android build.
`android run -d DEVICE` installs on a USB phone (Josh's is `RFCX20907PD`),
`android apk` builds only, `android dev` opens it in a window here, and
`android test` runs tests/test_mobile.py on Toga's dummy backend (plain
`uv run python -m unittest` skips them, as it has no Toga).

- Briefcase's tools live in `%DEV_ROOT%\.briefcase` (`BRIEFCASE_HOME`), not
  its default `%LOCALAPPDATA%` cache. Claude's shells see a private copy of
  `%LOCALAPPDATA%`, so tools put there can't be reached from Josh's terminal.
- Google's SDK licence prompts are Josh's to accept, in his own terminal.
- Builds are signed with this PC's `~/.android/debug.keystore`. Build and
  install from the desktop only: an update signed with another key won't
  install, and uninstalling wipes the phone's saved drinks.
- The phone's drink list is the `drinks.json` it was built with, plus edits
  made on the phone (an ABV, serves, a drink added) kept apart in
  `list_edits.json` beside state.json and laid over it (`src/widmark/list_edits.py`).
  The desktop's Import from phone reads that file over adb
  (`adb shell run-as nz.bearnz.widmark_mobile cat files/data/list_edits.json`,
  which works because Briefcase builds are debuggable; `widmark_desktop/phone.py`)
  and writes it into the CSV (`build_drinks.apply_phone_edits`), so Publish takes
  it from there as usual. The phone drops an edit once its build's drinks.json has
  it or has changed that drink since (`list_edits.prune`). Wireless debugging
  (`adb pair`/`adb connect`) makes the same import work over Wi-Fi.
- Toga 0.6 on Android: labels don't wrap, so the UI wraps its own text
  (`Widmark.wrap`). `Canvas.clear()` removes child widgets, not the drawing,
  so the chart clears `root_state.drawing_actions`. A canvas resize handler
  must only redraw, never change labels, or the layout loops forever.
  DetailedList needs the swiperefreshlayout Gradle dependency. Its own long press selects the
  row (firing on_select) before offering actions, so the picker sets its own listener on each
  row (`on_long_press`) after every data change.
- Toga 0.6 registers an Android back callback but leaves it off, and Back then closes the
  activity. Reopened, Python starts the app again in the same process and the refresh loop in
  `on_running` dies ("attached to a different loop"). So `handle_back` keeps the callback on
  and routes it to `Widmark.back`, which on Tonight moves the app to the background
  (`moveTaskToBack`) instead. Toga's tab bar also fires `on_select` before it marks the new tab
  current.
- Toga 0.6's Android event loop doesn't wake up for a `loop.call_later` made in a button press or
  other native callback: it runs late, at the next tick (up to 30 s). Use `loop.create_task` and
  `asyncio.sleep`. Tests on the dummy backend don't show it.
- A ScrollContainer always holds a HorizontalScrollView, even with
  `horizontal=False`, and it steals a slider's sideways drags (taps still
  work); `keep_drags` fixes that. Setting `Slider.value` in code fires
  `on_change`, so the chart slider ignores changes it makes itself.

## Drink list PRs

Changes to the drink list (ABVs, new drinks, any edit to data/abv_sources.csv)
reach main only through the app's Publish button: one `chore/data-YYYY-MM-DD`
branch and PR per day. Don't fold them into feature PRs, and don't commit them
on a branch by hand; leave them uncommitted in the checkout for Publish.
These are the one kind of PR that merges without Josh: automerge-data.yml merges
a `chore/data-` PR once secret-scan passes on its head commit. Josh agreed to
this on 2026-11-06. Every other PR, `chore/` ones included, waits for him.

Before changing anything in the app, check for open data PRs:

```
gh pr list --state open --json number,headRefName,url
```

If a `chore/data-` PR from a day before today is open, it didn't merge itself
(usually a failed secret scan, or a head that moved after the scan). Tell Josh,
with its link and why it's stuck, and wait for him before making any changes.
Today's own data PR doesn't block anything.

## Testing

Tests live in `tests/`. From the repo root:

```
uv run python -m unittest
```

The phone app's tests need Toga: `android test`.

## Notes

Conventions are in ~/.claude/CLAUDE.md (feature branches -> PR -> main,
push only on approval, provenance labels).
