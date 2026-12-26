"""Phone app: your profile, the drinks you've had in the last 24 hours and your estimated BAC.

Toga, built for Android by Briefcase (android.bat). The estimate, its wording and the checks on
what's typed all come from logbook.py, shared with the desktop app, so the two agree. The drink
list is the drinks.json the app was built with; ABVs, serves and drinks changed or added here are
kept apart in list_edits.json and laid over it (list_edits.py) until the desktop app imports
them (Import from phone) and a new build has them. Estimate only: never use it to decide
whether you're fit to drive.
"""
import asyncio
import json
import textwrap

import toga
from toga.constants import Baseline

from widmark import bac, list_edits, logbook, roadside

# Mid-tones, so text and the chart read on Android's light and dark themes alike.
SHADES = {logbook.GREEN: "#43a047", logbook.ORANGE: "#fb8c00", logbook.RED: "#e53935"}
LEVEL = {"clear": logbook.GREEN, "infringement": logbook.ORANGE, "court": logbook.RED}
# AMBER is the icon's, and BLUE its navy lightened until it shows on a dark theme. The buttons and switches
# get theirs from primary_color in pyproject.toml.
GREY, BLUE, AMBER = "#8a8a8a", "#5a86b8", "#ffb300"
FAINT = BLUE + "80"  # the chart's lines for the other drinker levels, at 50% opacity
FILL = AMBER + "40"  # under your own level's line, at 25%
CHAR_PX = 6.4  # about how wide a character of label text is, for wrapping long lines (6.0 on the phone)
BOLD, TITLE = 1.15, 1.8  # how much wider bold and title (16) characters are
LIST_TITLE, LIST_INDENT = 1.6, 90  # a drink list title's characters, and the room the list keeps left of it
MAX_LISTED = 60  # drinks listed at once: building a long list is slow on a phone
TICK_SECONDS = 30
TILE_BG, TILE_PAD = "#8a8a8a1f", 10  # a tile's fill, and the margin standing in for its padding
TILE_WRAP = 32 + 2 * TILE_PAD  # text inside a tile wraps narrower by that margin on either side
CHART_LEFT, CHART_RIGHT = 34, 22  # the chart's room either side of its time axis
LABEL_PX = 34  # the room a "00:00" label needs on the time axis, at font size 9
SLIDER_INSET = 22  # how far in from its sides a Material slider's thumb travels (measured on the phone)
REMOVE, EDIT, MEAL, ANOTHER = "−", "✎", "🍔", "+"  # the buttons on each logged drink
MEAL_ON, REMOVE_ARMED = AMBER, "#e53935"  # their highlights: had with a meal, tap again to remove
REMOVE_SECONDS = 4  # how long a tapped - waits for the second tap
# Left alone, a Material button is at least 88 wide, and four of those don't fit across a tile. Its
# text has 24 of padding either side, so this leaves an icon 24.
ICON_BUTTON = {"width": 72, "font_size": 13, "font_weight": "bold"}
ROADSIDE_NOTE = "NZ law as of October 2026, for a first offence. Not legal advice."
DISCLAIMER = "Estimate only. Individual BAC varies widely; don't drive on these numbers."
NO_ABV = "{name} has no ABV yet. Set it from its label with Edit ABV or serves."
EDITS_NOTE = ("Kept on this phone until the desktop app's Import from phone (over USB) adds it to the "
              "drink list for everyone.")
SERVES_HINT = "A name and ml each, split by ;  like: can 330; pint 568. The first is picked first."
POUR_HINT = "Quick picks for the pour, a name and ml each, split by ;  like: shot 15; double 30"


def paint(label, colour):
    """Colour a label with one of logbook's colours, or "" for the theme's text colour."""
    if colour:
        label.style.color = SHADES.get(colour, colour)
    else:
        del label.style.color


def show(widget, visible):
    widget.style.display = "pack" if visible else "none"


def tile(*children):
    """A tinted card holding children in a column.

    Toga 0.6 has no padding, border or corner radius, so a tile is a filled Box and its padding
    is a margin on the column inside it. The fill is grey at 12%, which darkens a light theme and
    lightens a dark one, so the app still needn't know which it's on (see SHADES).
    """
    return toga.Box(direction="column", background_color=TILE_BG, children=[
        toga.Box(direction="column", gap=6, margin=TILE_PAD, children=list(children))])


def keep_drags(widget):
    """Let widget keep a drag that starts on it, on Android. Toga's ScrollContainer always has a
    HorizontalScrollView inside, even when it can't scroll sideways, and it takes a sideways drag
    from a slider before the slider asks it not to; so ask on touch down instead."""
    if toga.platform.current_platform != "android":
        return
    from android.view import MotionEvent, View
    from java import dynamic_proxy

    class Keep(dynamic_proxy(View.OnTouchListener)):
        def onTouch(self, view, event):
            if event.getActionMasked() == MotionEvent.ACTION_DOWN:
                view.getParent().requestDisallowInterceptTouchEvent(True)
            return False  # the widget still handles the touch itself

    widget.keep_drags = Keep()  # held here too, so Python doesn't collect it
    widget._impl.native.setOnTouchListener(widget.keep_drags)


def no_inset_padding(tabs):
    """Stop the tab bar padding itself clear of the phone's navigation bar. Briefcase's activity
    already keeps the whole window clear of it, but passes the insets on, so Material's
    BottomNavigationView added the nav bar's height again as an empty band under the tabs."""
    if toga.platform.current_platform != "android":
        return
    from android.view import View
    from java import dynamic_proxy

    class Ignore(dynamic_proxy(View.OnApplyWindowInsetsListener)):
        def onApplyWindowInsets(self, view, insets):
            return insets  # in place of Material's listener, which pads the bar by them

    tabs.no_inset_padding = Ignore()  # held here too, so Python doesn't collect it
    tabs._impl.native_navigationview.setOnApplyWindowInsetsListener(tabs.no_inset_padding)


def handle_back(app):
    """Send Android's Back button to app.back. Toga registers a back callback but leaves it off,
    and then Back closes the app: on reopening, Python starts it again in the same process and
    its refresh loop breaks (its Future belongs to the old event loop)."""
    if toga.platform.current_platform == "android":
        app._impl.android_handleOnBackPressed = app.back
        app._impl.back_callback.setEnabled(True)


def on_long_press(detailed_list, handler):
    """Call handler(row) when a row of detailed_list is pressed and held, on Android. It replaces
    Toga's own long press, which selects the row (opening the drink, here) before it offers the
    list's actions. The rows are made anew whenever the data changes, so call it after each change."""
    if toga.platform.current_platform != "android":
        return
    from android.view import HapticFeedbackConstants, View
    from java import dynamic_proxy

    class Hold(dynamic_proxy(View.OnLongClickListener)):
        def __init__(self, row):
            super().__init__()
            self.row = row

        def onLongClick(self, view):
            view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
            handler(self.row)
            return True  # handled: no tap follows

    rows = detailed_list._impl._linear_layout
    for i, row in enumerate(detailed_list.data):
        rows.getChildAt(i).setOnLongClickListener(Hold(row))


def unlisted(entry):
    """A stand-in drink for a logged entry whose drink isn't in the list (renamed, or logged
    from another list), so editing it keeps its name, ABV and how it was served."""
    poured = entry["unit"] == "poured"
    units = [] if poured or entry["unit"] == "other" else [{"label": entry["unit"], "ml": entry["ml"]}]
    return {"name": entry["name"], "type": "", "abv": entry["abv"], "pour": poured, "units": units, "unlisted": True}


class Widmark(toga.App):
    def __init__(self, *args, state_path=None, catalogue=None, **kwargs):
        """state_path and catalogue override the phone's own (tests use them)."""
        self._state_path, self._catalogue = state_path, catalogue
        super().__init__(*args, **kwargs)

    def startup(self):
        self.state_path = self._state_path or self.paths.data / "state.json"
        self.warning = None
        try:
            self.data = logbook.load_state(self.state_path)
        except logbook.StateError as e:
            self.data = logbook.load_state(self.state_path)
            self.warning = str(e)
        self.base_catalogue = self._catalogue if self._catalogue is not None else logbook.load_catalogue()
        # Drink list edits made here, beside state.json; those this build already has are dropped.
        self.edits_path = self.state_path.with_name(list_edits.FILE)
        saved = list_edits.load(self.edits_path)
        self.edits = list_edits.prune(saved, self.base_catalogue)
        if self.edits != saved:
            list_edits.save(self.edits, self.edits_path)
        self.catalogue = list_edits.apply(self.base_catalogue, self.edits)
        self.main_window = toga.MainWindow(title=self.formal_name)
        self.tonight = Tonight(self)
        self.profile = Profile(self)
        self.picker = Picker(self)
        self.serve = Serve(self)
        self.list_edit = ListEdit(self)
        self.tabs = toga.OptionContainer(content=[("Tonight", self.tonight.root), ("Profile", self.profile.root)])
        no_inset_padding(self.tabs)
        self.page = None  # the page shown in place of the tabs
        handle_back(self)
        self.main_window.content = self.tabs
        self.main_window.on_gain_focus = lambda window, **kw: self.refresh()  # back from another app
        self.main_window.on_resize = lambda window, **kw: self.loop.call_soon(self.rewrap)
        self.wrapped_at = None  # the width (in characters) the text was last wrapped to
        self.main_window.show()
        if not self.data["profile"].get("weight"):
            self.tabs.current_tab = "Profile"
        self.refresh()

    async def on_running(self):
        if self.warning:
            await self.main_window.dialog(toga.InfoDialog("Saved data", self.warning))
        while True:
            await asyncio.sleep(TICK_SECONDS)
            self.refresh()

    def wrap(self, text, scale=1.0, margin=32):
        """text with its lines wrapped to the window's width (Android labels don't wrap). scale
        is how much wider than plain label text its characters are: BOLD, or TITLE. margin is the
        room taken either side of it: TILE_WRAP for text inside a tile."""
        chars = self.fits(scale, margin)
        return "\n".join(textwrap.fill(line, chars) if line else "" for line in text.split("\n"))

    def fits(self, scale=1.0, margin=32):
        """How many characters fit across the window (less margin) at scale."""
        return max(16, int((self.main_window.size[0] - margin) / (CHAR_PX * scale)))

    def rewrap(self):
        """Wrap the text again if the window's width has changed: at startup it's laid out before
        the window has its real size. Android calls on_resize after every layout pass, and before
        it stores the new size, hence call_soon; refreshing at the same width would lay out again
        and call on_resize forever."""
        if self.fits() != self.wrapped_at:
            self.refresh()

    def save(self):
        logbook.save_state(self.data, self.state_path)
        self.refresh()

    def refresh(self):
        self.wrapped_at = self.fits()
        self.tonight.refresh()
        self.profile.refresh()

    def go(self, page):
        """Show a page in place of the tabs (None for the tabs again)."""
        self.page = page
        self.main_window.content = page.root if page else self.tabs

    def back(self):
        """Android's Back button: back to the page before, Profile back to Tonight, and from
        Tonight to the home screen."""
        if self.page is self.serve:
            self.serve.back(None)
        elif self.page is self.list_edit:
            self.list_edit.back(None)
        elif self.page is not None:
            self.go(None)
        elif self.tabs.current_tab.text != "Tonight":
            self.tabs.current_tab = "Tonight"
        else:
            self.leave()

    def leave(self):
        """Go to the home screen, leaving the app running as it is, as Android 12 on does for
        an app's first screen."""
        if toga.platform.current_platform == "android":
            self._impl.native.moveTaskToBack(True)

    def toggle_favourite(self, name):
        """Pin a drink to the top of the list, or unpin it."""
        favourites = self.data["favourites"]
        if name in favourites:
            favourites.remove(name)
        else:
            favourites.append(name)
        logbook.save_state(self.data, self.state_path)

    def save_edits(self):
        """Save the drink list edits and lay them over the list again."""
        list_edits.save(self.edits, self.edits_path)
        self.catalogue = list_edits.apply(self.base_catalogue, self.edits)

    async def tell(self, title, text, error=False):
        dialog = toga.ErrorDialog if error else toga.InfoDialog
        await self.main_window.dialog(dialog(title, self.wrap(text)))


class Tonight:
    """The Tonight tab: the estimate, roadside check and chart, then the drinks you've had."""

    def __init__(self, app):
        self.app = app
        self.headline = toga.Label("", font_size=22, font_weight="bold")
        self.legal_cap = toga.Label("", color=GREY)
        self.legal = toga.Label("", font_size=16, font_weight="bold")
        self.details = toga.Label("")
        # The levels lighter than yours, one row each: they clear slower, so their times are later.
        # Built once (three at most) and filled in, as refresh runs every tick.
        self.lighter_cap = toga.Label("If you clear slower", font_weight="bold")
        header = self.level_row(color=GREY)
        for label, text in zip(header.children, ("", "Now", "Legal to drive")):
            label.text = text
        self.lighter_rows = [self.level_row() for _ in range(len(logbook.DRINKER_LEVELS) - 1)]
        self.lighter_box = toga.Box(direction="column", gap=4, children=[self.lighter_cap, header, *self.lighter_rows])
        self.roadside_on = toga.Switch("Roadside check, if stopped now", value=app.data["roadside_check"],
                                       on_change=self.roadside_changed)
        self.stop_headline = toga.Label("", font_weight="bold")
        self.stop_details = toga.Label("")
        self.chart = toga.Canvas(height=220, flex=1, on_resize=self.resized)
        self.size = (0, 0)
        self.plotted = None  # (logbook.Estimate, now, legal time) last drawn, to redraw on a resize
        # A slider along the chart's time axis reads off the estimate at any time on it.
        self.probe = None  # the time picked on the slider; None follows now
        self.marked = None  # the time marked on the chart
        self.placing = False  # moving the slider ourselves, which isn't a pick
        # Its thumb stops SLIDER_INSET in from each side, so these line it up with the time axis.
        self.slider = toga.Slider(min=0, max=1, on_change=self.slid,
                                  margin_left=CHART_LEFT - SLIDER_INSET, margin_right=CHART_RIGHT - SLIDER_INSET)
        keep_drags(self.slider)
        self.legend = toga.Label("", color=GREY)
        self.probe_label = toga.Label("", font_weight="bold")
        self.probe_reset = toga.Button("Back to now", on_press=self.reset_probe)
        self.probe_stop_headline = toga.Label("", font_weight="bold")
        self.probe_stop_details = toga.Label("")
        self.probe_box = toga.Box(direction="column", gap=6, children=[
            self.slider, self.legend, self.probe_label, self.probe_reset, self.probe_stop_headline, self.probe_stop_details])
        self.disclaimer = toga.Label("", color=GREY)
        self.log_box = toga.Box(direction="column", gap=10)
        self.clear_button = toga.Button("Clear all", on_press=self.clear_all)
        self.removing = None  # the - button waiting for its second tap, and the task that gives up on it
        self.logged = None  # the log and width the rows were built for, to rebuild them only when one changes
        # One tile per thing you'd look for: where you are, the session's numbers, the law, the
        # shape of the night, what you drank. The chart's tile goes once there's nothing to plot.
        self.chart_tile = tile(self.chart, self.probe_box)
        body = toga.Box(direction="column", margin=12, gap=10, children=[
            tile(self.headline, self.legal_cap, self.legal),
            tile(self.details, self.lighter_box),
            tile(self.roadside_on, self.stop_headline, self.stop_details),
            self.chart_tile,
            self.disclaimer,
            toga.Button("Add a drink", on_press=lambda w: app.picker.open()),
            tile(toga.Label("Last 24 hours", font_weight="bold"), self.log_box, self.clear_button),
        ])
        self.root = toga.ScrollContainer(content=body, horizontal=False)

    def wrap(self, text, scale=1.0):
        """Wrap for a label inside a tile: all of this tab's text but the disclaimer."""
        return self.app.wrap(text, scale, TILE_WRAP)

    @staticmethod
    def level_row(**style):
        """A row of the lighter levels' table: level, BAC, legal to drive. Its labels are short
        enough not to need wrapping."""
        return toga.Box(direction="row", gap=8, children=[
            toga.Label("", flex=2, **style), toga.Label("", flex=2, **style), toga.Label("", flex=4, **style)])

    def show_lighter(self, s, now):
        """Fill the lighter levels' table from Summary s, or hide it when there are none."""
        show(self.lighter_box, bool(s.lighter))
        rows = self.lighter_rows
        for row, level in zip(rows, s.lighter + [None] * len(rows)):
            show(row, level is not None)
            if level:
                name, b, legal = row.children
                name.text = level.level.capitalize()
                b.text = f"{level.bac:.3f}%"
                paint(b, logbook.bac_colour(level.bac))
                legal.text, colour = self.until(level.legal, now)
                paint(legal, colour)

    @staticmethod
    def until(legal, now):
        """(text, colour) for when you're legal to drive: a time and the wait for it, or Now."""
        if legal is None or legal <= now:
            return "Now", logbook.GREEN
        return f"{bac.fmt(legal)}, in {logbook.time_until(legal, now)}", logbook.RED

    def refresh(self):
        app, data = self.app, self.app.data
        now = bac.now_local()
        data["log"] = log = logbook.recent(data["log"], now)
        s = logbook.summarise(data["profile"], log, now)
        self.headline.text = s.headline
        paint(self.headline, s.colour)
        # Your own legal time big; the lighter levels' later ones go in their table below.
        show(self.legal_cap, bool(s.series))
        show(self.legal, bool(s.series))
        if s.series:
            age = data["profile"].get("age")
            self.legal_cap.text = self.wrap(f"Legal to drive: under {logbook.limit_words(age)}")
            self.legal.text, colour = self.until(s.legal_time, now)
            paint(self.legal, colour)
        self.details.text = self.wrap(s.about or s.details)
        self.show_lighter(s, now)
        self.disclaimer.text = app.wrap(DISCLAIMER)
        self.show_roadside(self.stop_headline, self.stop_details, s.roadside_bac, note=[ROADSIDE_NOTE])
        self.plotted = (s.series, now, s.legal_time) if s.series else None
        show(self.chart_tile, self.plotted is not None)
        if s.series:
            self.series, self.now = s.series, now
            hidden = data["chart_hidden"]
            self.span = logbook.chart_span(s.series, now, hidden)
            self.legend.text = self.wrap(logbook.chart_legend(s.series, hidden))
            if self.probe is not None and not self.span[0] <= self.probe <= self.span[1]:
                self.probe = None  # the drinks changed and the picked time is off the chart
            self.place_slider()
        else:
            self.probe = self.marked = None
            self.draw()
        logged = (json.dumps(log), app.wrapped_at)
        if logged != self.logged:
            self.logged = logged
            self.show_log(log)

    def show_roadside(self, headline, details, bac_percent, prefix="", note=()):
        """Fill a roadside check's labels for bac_percent, or hide them when it's None or the
        roadside check is off."""
        on = bac_percent is not None and self.app.data["roadside_check"]
        show(headline, on)
        show(details, on)
        if on:
            stop = roadside.check(bac_percent, self.app.data["profile"].get("age"))
            headline.text = self.wrap(prefix + stop.headline, BOLD)
            paint(headline, LEVEL[stop.level])
            details.text = self.wrap("\n".join(stop.details + list(note)))
            show(details, bool(details.text))

    def place_slider(self):
        """Put the slider on the picked time, or on now, without counting it as a pick."""
        t0, t1 = self.span
        self.placing = True
        self.slider.value = ((self.probe or self.now) - t0) / ((t1 - t0) or bac.MINUTE)  # clamped to 0-1
        self.placing = False
        self.show_probe()

    def slid(self, slider, **kw):
        if self.placing:
            return
        t0, t1 = self.span
        self.probe = t0 + round(slider.value * ((t1 - t0) / bac.MINUTE)) * bac.MINUTE
        self.show_probe()

    def reset_probe(self, button, **kw):
        self.probe = None
        self.place_slider()

    def show_probe(self):
        """Mark the picked time (or now) on the chart and give the estimate then. The roadside
        check above already covers now, so a picked time gets its own."""
        t = self.marked = self.probe or self.now
        b, text = logbook.at_time(self.series, t)
        self.probe_label.text = self.wrap(text, BOLD)
        paint(self.probe_label, logbook.bac_colour(b))
        self.probe_reset.enabled = self.probe is not None
        self.show_roadside(self.probe_stop_headline, self.probe_stop_details,
                           b if self.probe is not None else None, prefix=f"Stopped at {bac.fmt(t)}: ")
        self.draw()

    def roadside_changed(self, switch, **kw):
        if switch.value != self.app.data["roadside_check"]:
            self.app.data["roadside_check"] = switch.value
            self.app.save()

    def show_log(self, log):
        self.keep()
        self.log_box.clear()
        if not log:
            self.log_box.add(toga.Label("No drinks yet.", color=GREY))
        for entry in reversed(log):  # newest first
            when = f"{bac.fmt(logbook.entry_time(entry))} · {logbook.entry_grams(entry):.0f} g alcohol"
            if entry["count"] > 1:
                when += f" · {entry['count']} drinks"
            meal = toga.Button(MEAL, on_press=lambda w, e=entry: self.toggle_meal(e), **ICON_BUTTON)
            if entry.get("food"):
                meal.style.background_color = MEAL_ON
            self.log_box.add(toga.Box(direction="column", children=[
                toga.Label(self.wrap(logbook.describe(entry))),
                toga.Label(when, color=GREY),
                toga.Box(direction="row", gap=8, children=[
                    toga.Button(REMOVE, on_press=lambda w, e=entry: self.remove(e, w), **ICON_BUTTON),
                    toga.Button(EDIT, on_press=lambda w, e=entry: self.edit(e), **ICON_BUTTON),
                    meal,
                    toga.Button(ANOTHER, on_press=lambda w, e=entry: self.another(e), **ICON_BUTTON),
                ]),
            ]))
        show(self.clear_button, bool(log))

    def edit(self, entry):
        """Open the serve form on a logged drink, filled in, to change it."""
        drink = next((d for d in self.app.catalogue if d["name"] == entry["name"]), None)
        if drink is None and "unit" in entry:  # custom drinks have no unit
            drink = unlisted(entry)
        self.app.serve.open(drink, "" if drink else f"{entry['ml']:g}ml {entry['abv']:g}%", entry)

    def another(self, entry):
        """Log one more of a drink, had now."""
        log = self.app.data["log"]
        log.append(logbook.another(entry, bac.now_local()))
        log.sort(key=logbook.entry_time)
        self.app.save()

    def toggle_meal(self, entry):
        entry["food"] = not entry.get("food")
        self.app.save()

    def remove(self, entry, button):
        """Highlight a drink's - on the first tap, and remove the drink on a second one soon after."""
        armed = self.removing and self.removing[0]
        self.keep()
        if armed is not button:
            button.style.background_color = REMOVE_ARMED
            # A task, as Toga 0.6's Android loop doesn't wake up for a call_later made in a button press.
            self.removing = button, self.app.loop.create_task(self.give_up())
            return
        self.app.data["log"] = [e for e in self.app.data["log"] if e is not entry]
        self.app.save()

    async def give_up(self):
        await asyncio.sleep(REMOVE_SECONDS)
        self.keep()

    def keep(self):
        """Put back a - waiting for its second tap, if there is one."""
        if self.removing:
            button, task = self.removing
            task.cancel()
            del button.style.background_color
            self.removing = None

    async def clear_all(self, button, **kw):
        if await self.app.main_window.dialog(toga.ConfirmDialog("Clear all", "Remove every logged drink?")):
            self.app.data["log"] = []
            self.app.save()

    def resized(self, canvas, width, height, **kw):
        # Only redraw: changing labels here would lay the page out again and resize the chart.
        self.size = (width, height)
        self.draw()

    def draw(self):
        """The estimate over time at your drinker level bold, over the other levels' faint lines,
        with the 0.05% and 0.08% limits, now and legal to drive."""
        c = self.chart
        c.root_state.drawing_actions.clear()  # Toga 0.6 has no public way to wipe a canvas
        c.redraw()
        w, h = self.size
        if not self.plotted or w < 100 or h < 80:
            return
        estimate, now, legal = self.plotted
        left, right, top, bottom = CHART_LEFT, w - CHART_RIGHT, 10, h - 20
        hidden = self.app.data["chart_hidden"]
        t0, t1 = logbook.chart_span(estimate, now, hidden)
        span = (t1 - t0).total_seconds() or 1
        ymax = logbook.chart_top(estimate, hidden)
        font = toga.Font(toga.constants.SYSTEM, 9)

        def x(t):
            return left + (t - t0).total_seconds() / span * (right - left)

        def y(b):
            return bottom - b / ymax * (bottom - top)

        def line(x0, y0, x1, y1, colour, dash=None, width=1):
            c.begin_path()
            c.move_to(x0, y0)
            c.line_to(x1, y1)
            c.stroke(color=colour, line_dash=dash, line_width=width)

        def text(s, tx, ty, colour, baseline=Baseline.MIDDLE):
            c.fill_style = colour
            c.fill_text(s, tx, ty, font=font, baseline=baseline)

        def plot(series, colour, width):
            c.begin_path()
            c.move_to(x(series[0][0]), y(series[0][1]))
            for t, b in logbook.chart_line(series):
                c.line_to(x(t), y(b))
            c.stroke(color=colour, line_width=width)

        own = [(x(t), y(b)) for t, b in logbook.chart_line(estimate.own)]
        c.begin_path()  # filled under your own level's line, like the icon
        c.move_to(own[0][0], bottom)
        for point in own:
            c.line_to(*point)
        c.line_to(own[-1][0], bottom)
        c.fill(color=FILL)
        for level in logbook.chart_levels(estimate, hidden):
            if level != estimate.level:
                plot(estimate.by_level[level], FAINT, 1.5)
        line(left, bottom, right, bottom, GREY)
        line(left, top, left, bottom, GREY)
        text("0", 2, bottom, GREY)
        for th, colour in ((0.08, logbook.RED), (0.05, logbook.ORANGE)):
            if th < ymax:
                line(left, y(th), right, y(th), SHADES[colour], dash=[4, 3])
                text(f"{th:.2f}", 2, y(th), SHADES[colour])
        # Space the hours by how much room a label actually has: a long night on a narrow canvas
        # ran them into each other. Ticks land on multiples of the step, so they read off midnight.
        per_hour = (right - left) / max(span / 3600, 1)
        hours = next((s for s in (1, 2, 3, 6, 12) if per_hour * s >= LABEL_PX), 24)
        step = bac.MINUTE * 60 * hours
        tick = t0.replace(minute=0, second=0, microsecond=0) + bac.MINUTE * 60
        while tick.hour % hours:
            tick += bac.MINUTE * 60
        while tick < t1:
            line(x(tick), bottom, x(tick), bottom + 4, GREY)
            text(tick.astimezone().strftime("%H:%M"), x(tick) - 14, bottom + 6, GREY, Baseline.TOP)
            tick += step
        plot(estimate.own, BLUE, 2.5)
        if legal and t0 <= legal <= t1:
            line(x(legal), top, x(legal), bottom, SHADES[logbook.GREEN], dash=[2, 2])
            text("legal to drive", x(legal) + 3, top + 12, SHADES[logbook.GREEN], Baseline.TOP)
        if t0 <= now <= t1:
            line(x(now), top, x(now), bottom, GREY, dash=[2, 2])
            text("now", x(now) + 3, top, GREY, Baseline.TOP)
        if self.marked and t0 <= self.marked <= t1:
            t = self.marked
            line(x(t), top, x(t), bottom, BLUE, width=2)
            c.begin_path()
            c.arc(x(t), y(bac.bac_at(estimate.own, t)), 5)
            c.fill(color=AMBER)
            c.stroke(color=BLUE, line_width=2)


class Profile:
    """The Profile tab: sex, age, weight and height, which the estimate needs, your drinker
    level, and which levels' lines the chart draws."""

    def __init__(self, app):
        self.app = app
        p = app.data["profile"]
        self.sex = toga.Selection(items=list(bac.WIDMARK_R), value=p.get("sex", "male"))
        self.age = toga.NumberInput(step=1, value=p.get("age"))
        self.weight = toga.NumberInput(step=0.1, value=p.get("weight"))
        self.height = toga.NumberInput(step=1, value=p.get("height"))
        self.drinker = toga.Selection(items=list(logbook.DRINKER_LEVELS), value=logbook.drinker_level(p))
        self.drinker_guide = toga.Label("", color=GREY)
        self.sex.on_change = lambda w, **kw: self.show_drinker_guide()
        # Which drinker levels' lines the chart draws, saved with the profile. The level picked
        # above is always drawn, so its switch stays on and can't be turned off.
        hidden = app.data["chart_hidden"]
        self.line_switches = {level: toga.Switch(level, value=level not in hidden) for level in logbook.DRINKER_LEVELS}
        self.drinker.on_change = lambda w, **kw: self.show_own_line()
        self.show_own_line()
        self.r_label = toga.Label("", color=GREY)
        self.root = toga.ScrollContainer(horizontal=False, content=toga.Box(direction="column", margin=12, gap=6, children=[
            toga.Label("Sex"), self.sex, toga.Label("Age (optional)"), self.age,
            toga.Label("Weight (kg)"), self.weight, toga.Label("Height in cm (optional)"), self.height,
            toga.Label("Drinker level"), self.drinker, self.drinker_guide,
            toga.Label("Lines on the chart", margin_top=8),
            toga.Label("Your own level's line is always drawn.", color=GREY), *self.line_switches.values(),
            toga.Button("Save profile", on_press=self.save, margin_top=8), self.r_label,
        ]))

    def show_own_line(self):
        """Turn on and lock the switch for the drinker level picked in the form; a switch that was
        locked goes back to the saved setting."""
        for level, switch in self.line_switches.items():
            own = level == self.drinker.value
            if own:
                switch.value = True
            elif not switch.enabled:
                switch.value = level not in self.app.data["chart_hidden"]
            switch.enabled = not own

    def show_drinker_guide(self):
        """The weekly drinks guide for the drinker level, for the sex picked in the form."""
        self.drinker_guide.text = self.app.wrap(logbook.drinker_guide(self.sex.value))

    def refresh(self):
        self.show_drinker_guide()
        p = self.app.data["profile"]
        if p.get("weight"):
            r, how = logbook.body_water(p)
            self.r_label.text = self.app.wrap(f"Body water factor r = {r:.2f} ({how})")
        else:
            self.r_label.text = self.app.wrap("Fill in at least sex and weight, then save.")

    async def save(self, button, **kw):
        def text(field):
            return "" if field.value is None else str(field.value)
        try:
            profile = logbook.check_profile(self.sex.value, text(self.age), text(self.weight), text(self.height),
                                            self.drinker.value)
        except ValueError as e:
            await self.app.tell("Profile", str(e), error=True)
            return
        self.app.data["profile"] = profile
        self.app.data["chart_hidden"] = [k for k, switch in self.line_switches.items() if not switch.value]
        self.app.save()
        self.app.tabs.current_tab = "Tonight"


class Picker:
    """Add a drink, step 1: find it in the list, or type a custom one like 500ml 6%."""

    def __init__(self, app):
        self.app = app
        self.search = toga.TextInput(placeholder="Search, or a custom drink like 500ml 6%", on_change=self.filter)
        self.kind = toga.Selection(items=list(logbook.TYPES), on_change=self.filter)
        self.hint = toga.Label("", color=GREY)
        self.custom = toga.Button("", on_press=lambda w: app.serve.open(None, self.search.value))
        self.add_to_list = toga.Button("", on_press=lambda w: app.list_edit.open_new(
            self.search.value, logbook.TYPES[self.kind.value]))
        self.drinks = toga.DetailedList(primary_action=None, secondary_action=None, on_select=self.picked, flex=1)
        self.root = toga.Box(direction="column", margin=12, gap=6, children=[
            toga.Box(direction="row", gap=8, children=[
                toga.Button("Back", on_press=lambda w: app.go(None)),
                toga.Label("Add a drink", font_size=16, font_weight="bold")]),
            self.search, self.kind, self.hint, self.custom, self.add_to_list, self.drinks,
        ])

    def open(self):
        self.search.value = ""
        self.filter()
        self.app.go(self)

    def filter(self, *args, **kw):
        favourites = set(self.app.data["favourites"])
        search = self.search.value.strip()
        matches = logbook.matching_drinks(self.app.catalogue, search, logbook.TYPES[self.kind.value], favourites)
        # A list row is one line high on Android, so a title that wrapped would overlap the next row.
        fits = self.app.fits(LIST_TITLE, LIST_INDENT)
        self.drinks.data = [{"title": textwrap.shorten(("★ " if d["name"] in favourites else "") + d["name"], fits,
                                                       placeholder="…"),
                             "subtitle": ("no ABV yet" if d["abv"] is None else f"{d['abv']:g}%") + f" · {d['type']}"
                                         + (" · edited here" if d.get("edited") else ""),
                             "drink": d} for d in matches[:MAX_LISTED]]
        on_long_press(self.drinks, lambda row: self.app.loop.call_soon(self.pin, row.drink))
        custom = logbook.CUSTOM_RE.fullmatch(search)
        show(self.custom, bool(custom))
        if custom:
            self.custom.text = f"Log a custom drink: {custom[1]} ml at {custom[2]}%"
        named = any(d["name"].lower() == " ".join(search.lower().split()) for d in self.app.catalogue)
        show(self.add_to_list, bool(search and not custom and not named))
        if search:
            self.add_to_list.text = textwrap.shorten(f"Add {' '.join(search.split())} to the list", self.app.fits(),
                                                     placeholder="…")
        if len(matches) > MAX_LISTED:
            hint = f"{len(matches)} drinks: showing the first {MAX_LISTED}. Type to narrow it down."
        elif search and not matches and not custom:
            hint = "Not listed? Add it to the list, or type its size and ABV, like 330ml 5%."
        else:
            hint = "Favourites (★) first. Tap a drink to add it, or one with no ABV to set it from its label."
        if matches:
            hint += " Press and hold a drink to pin it to the top, or unpin it."
        self.hint.text = self.app.wrap(hint)

    def pin(self, drink):
        """Pin a drink to the top of the list, or unpin it, and show the top of the list."""
        self.app.toggle_favourite(drink["name"])
        self.filter()
        if self.drinks.data:
            self.drinks.scroll_to_top()

    async def picked(self, widget, **kw):
        row = widget.selection
        if row is None:
            return
        if row.drink["abv"] is None:
            self.app.list_edit.open(row.drink, came_from=self)
            return
        self.app.serve.open(row.drink, "")


class Serve:
    """Add a drink, step 2: how it was served, how many, when, and with a meal or not. Also where
    a logged drink is edited, filled in from its entry."""

    def __init__(self, app):
        self.app = app
        self.drink, self.editing = None, None
        self.title = toga.Label("", font_size=16, font_weight="bold")
        # A custom drink: its size and ABV, as typed in the search (and changeable here).
        self.custom = toga.TextInput(placeholder="500ml 6%")
        self.custom_box = toga.Box(direction="column", gap=6, children=[toga.Label("Size and ABV"), self.custom])
        self.favourite = toga.Button("", on_press=self.toggle_favourite)
        self.edit_drink = toga.Button("Edit ABV or serves", on_press=lambda w: app.list_edit.open(self.drink, came_from=self))
        # A listed beer, wine...: one of its units or any other amount, in ml.
        self.unit = toga.Selection(on_change=self.unit_changed)
        self.other_ml = toga.TextInput(placeholder="ml")
        self.default_serve = toga.Button("", on_press=self.toggle_default_serve)
        self.units_box = toga.Box(direction="column", gap=6, children=[
            toga.Label("Serve"), self.unit, self.other_ml, self.default_serve])
        # A spirit: the ml poured, with the mixer alongside (only the spirit counts).
        self.quick = toga.Box(direction="row", gap=6)
        self.spirit_ml = toga.TextInput(on_change=self.pour_changed)
        self.mixer_ml = toga.TextInput(placeholder="0", on_change=self.pour_changed)
        self.default_pour = toga.Button("", on_press=self.toggle_default_pour)
        self.pour_box = toga.Box(direction="column", gap=6, children=[
            toga.Label("Spirit (ml)"), self.quick, self.spirit_ml, toga.Label("Mixer (ml)"), self.mixer_ml,
            self.default_pour])
        # Qty above 1 spreads the drinks evenly from When over Over.
        self.qty = toga.NumberInput(min=1, max=logbook.MAX_QTY, value=1, step=1, on_change=self.qty_changed)
        self.over = toga.TextInput(on_change=self.over_typed)
        self.over_label = toga.Label("Over (how long they took, e.g. 1h30m)")
        self.when = toga.TextInput(value="now")
        self.food = toga.Switch("With a meal (slower absorption)")
        self.add_button = toga.Button("", on_press=self.add, margin_top=8)
        self.root = toga.ScrollContainer(horizontal=False, content=toga.Box(direction="column", margin=12, gap=6, children=[
            toga.Button("Back", on_press=self.back), self.title, self.favourite, self.edit_drink, self.custom_box,
            self.units_box, self.pour_box, toga.Label("Qty"), self.qty, self.over_label, self.over,
            toga.Label("When (the first one): now, 9pm, ~21:30, 1h30m ago"), self.when, self.food,
            self.add_button,
        ]))

    def open(self, drink, search, editing=None):
        """Show the form for a listed drink, or for the custom drink typed in search (drink None).
        editing is a logged entry to fill the form in from, and to replace when it's saved."""
        self.drink, self.editing = drink, editing
        d, e, data = drink, editing, self.app.data
        abv = e["abv"] if e else d["abv"] if d else None  # an edited drink keeps the ABV it was logged with
        self.title.text = self.app.wrap(f"{'Edit: ' if e else ''}{d['name']} ({abv:g}%)" if d
                                        else "Edit a custom drink" if e else "Custom drink", TITLE)
        self.add_button.text = "Save changes" if e else "Add drink"
        self.custom.value = search.strip()
        show(self.custom_box, d is None)
        show(self.favourite, bool(d and not d.get("unlisted")))
        show(self.edit_drink, bool(d and not d.get("unlisted") and not e))
        show(self.units_box, bool(d and not d["pour"]))
        show(self.pour_box, bool(d and d["pour"]))
        if d and d["pour"]:
            self.quick.clear()
            for u in d["units"]:
                self.quick.add(toga.Button(f"{u['label']} {u['ml']:g}",
                                           on_press=lambda w, ml=u["ml"]: setattr(self.spirit_ml, "value", f"{ml:g}")))
            pour = data["default_pour"]
            self.spirit_ml.value = f"{pour['ml']:g}" if pour else f"{d['units'][0]['ml']:g}" if d["units"] else ""
            self.mixer_ml.value = f"{pour['mixer']:g}" if pour and pour["mixer"] else ""
        elif d:
            first = logbook.first_serve(d, data["default_serves"])
            self.unit.items = [logbook.unit_text(u) for u in d["units"]] + [logbook.OTHER]
            self.unit.value = logbook.unit_text(first) if first else logbook.OTHER
            self.other_ml.value = ""
        self._over_typed = False
        self.qty.value = 1
        self.qty_changed()
        self.when.value = "now"
        self.food.value = False
        if e:
            self.fill_in(e)
        self.show_buttons()
        self.app.go(self)

    def fill_in(self, e):
        """Set the form to what the logged entry e says."""
        d = self.drink
        if d and d["pour"]:
            self.spirit_ml.value = f"{e['ml']:g}"
            self.mixer_ml.value = f"{e['mixer']:g}" if e.get("mixer") else ""
        elif d:
            unit = next((u for u in d["units"] if (u["label"], u["ml"]) == (e.get("unit"), e["ml"])), None)
            self.unit.value = logbook.unit_text(unit) if unit else logbook.OTHER
            self.other_ml.value = "" if unit else f"{e['ml']:g}"
        self._over_typed = True
        self.qty.value = e["count"]
        self.qty_changed()
        self._setting_over = True
        self.over.value = logbook.format_duration(e.get("spread_minutes", 0)) if e["count"] > 1 else ""
        self._setting_over = False
        # The most recent HH:MM, which When reads back as the same time (to the minute).
        self.when.value = f"{logbook.entry_time(e):%H:%M}"
        self.food.value = bool(e.get("food"))

    def back(self, button, **kw):
        if self.editing:
            self.app.go(None)
        else:
            self.app.picker.open()

    def picked_unit(self):
        """The index of the drink's unit picked in Serve, or OTHER."""
        labels = [logbook.unit_text(u) for u in self.drink["units"]]
        return labels.index(self.unit.value) if self.unit.value in labels else logbook.OTHER

    def show_buttons(self):
        d, data = self.drink, self.app.data
        if d is None:
            return
        self.favourite.text = "★ Unpin favourite" if d["name"] in data["favourites"] else "☆ Pin as favourite"
        if d["pour"]:
            pour = self.typed_pour()
            self.default_pour.enabled = pour is not None
            self.default_pour.text = ("★ Default pour (tap to unset)" if pour and pour == data["default_pour"]
                                      else "☆ Make this my default pour")
        else:
            i = self.picked_unit()
            show(self.other_ml, i == logbook.OTHER)
            show(self.default_serve, d["type"] in logbook.DEFAULT_SERVE_TYPES)
            self.default_serve.enabled = i != logbook.OTHER
            is_default = i != logbook.OTHER and data["default_serves"].get(d["type"]) == d["units"][i]["ml"]
            self.default_serve.text = (f"★ Default {d['type']} serve (tap to unset)" if is_default
                                       else f"☆ Make this my default {d['type']} serve")

    def unit_changed(self, *args, **kw):
        if self.drink and not self.drink["pour"]:
            self.show_buttons()

    def pour_changed(self, *args, **kw):
        if self.drink and self.drink["pour"]:
            self.show_buttons()

    def typed_pour(self):
        try:
            return {"ml": logbook.amount(self.spirit_ml.value, "Spirit", 500),
                    "mixer": logbook.amount(self.mixer_ml.value or "0", "Mixer", 2000, least=0)}
        except ValueError:
            return None

    def toggle_favourite(self, button, **kw):
        self.app.toggle_favourite(self.drink["name"])
        self.show_buttons()

    def toggle_default_serve(self, button, **kw):
        d, defaults = self.drink, self.app.data["default_serves"]
        ml = d["units"][self.picked_unit()]["ml"]
        if defaults.get(d["type"]) == ml:
            del defaults[d["type"]]
        else:
            defaults[d["type"]] = ml
        logbook.save_state(self.app.data, self.app.state_path)
        self.show_buttons()

    def toggle_default_pour(self, button, **kw):
        pour = self.typed_pour()
        self.app.data["default_pour"] = None if pour == self.app.data["default_pour"] else pour
        logbook.save_state(self.app.data, self.app.state_path)
        self.show_buttons()

    def qty_changed(self, *args, **kw):
        """Over only applies to a qty above 1; suggest one drink per half hour until it's typed in."""
        count = int(self.qty.value or 1)
        show(self.over, count > 1)
        show(self.over_label, count > 1)
        if not self._over_typed:
            self._setting_over = True
            self.over.value = logbook.suggested_over(count)
            self._setting_over = False

    def over_typed(self, *args, **kw):
        if not getattr(self, "_setting_over", False):
            self._over_typed = True

    async def add(self, button, **kw):
        d = self.drink
        if d and d["pour"]:
            serve = {"spirit_ml": self.spirit_ml.value, "mixer_ml": self.mixer_ml.value}
        elif d and self.picked_unit() == logbook.OTHER:
            serve = {"unit": logbook.OTHER, "other_ml": self.other_ml.value}
        else:
            serve = {"unit": self.picked_unit()} if d else {}
        qty = "" if self.qty.value is None else str(int(self.qty.value))
        title = "Edit a drink" if self.editing else "Add a drink"
        try:
            entry = logbook.make_entry(d, serve, "" if d else self.custom.value, qty, self.over.value,
                                       self.when.value, self.food.value, bac.now_local(), editing=self.editing)
        except logbook.NoAbv:
            await self.app.tell(title, NO_ABV.format(name=d["name"]))
            return
        except ValueError as e:
            await self.app.tell(title, str(e), error=True)
            return
        log = self.app.data["log"]
        at = next((i for i, logged in enumerate(log) if logged is self.editing), None)
        if at is None:
            log.append(entry)
        else:
            log[at] = entry
        log.sort(key=logbook.entry_time)
        self.app.save()
        self.app.go(None)
        self.app.tabs.current_tab = "Tonight"


class ListEdit:
    """Change a listed drink's ABV and serves, or add a drink that isn't listed. The edits are kept
    on the phone (list_edits.json) until the desktop app imports them, and used here meanwhile."""

    def __init__(self, app):
        self.app = app
        self.drink, self.came_from = None, None  # drink None: adding one
        self.title = toga.Label("", font_size=16, font_weight="bold")
        self.name = toga.TextInput(placeholder="Its name, as on the label")
        self.kinds = {label: kind for label, kind in logbook.TYPES.items() if kind}
        self.kind = toga.Selection(items=list(self.kinds), on_change=self.kind_changed)
        self.shown_kind = None
        self.new_box = toga.Box(direction="column", gap=6, children=[
            toga.Label("Name"), self.name, toga.Label("Type"), self.kind])
        self.now = toga.Label("", color=GREY)
        self.abv = toga.TextInput(placeholder="e.g. 5.2")
        self.units = toga.TextInput()
        self.units_hint = toga.Label("", color=GREY)
        self.note = toga.Label("", color=GREY)
        self.root = toga.ScrollContainer(horizontal=False, content=toga.Box(direction="column", margin=12, gap=6, children=[
            toga.Button("Back", on_press=self.back), self.title, self.new_box, self.now,
            toga.Label("ABV % from the label"), self.abv, toga.Label("Serves"), self.units, self.units_hint,
            toga.Button("Save", on_press=self.save, margin_top=8), self.note,
        ]))

    def open(self, drink, came_from):
        """Change a listed drink; Back and Save go back to came_from (the picker or serve form)."""
        self.drink, self.came_from = drink, came_from
        self.title.text = self.app.wrap(f"Edit: {drink['name']}", TITLE)
        if drink["abv"] is None:
            now = "No ABV yet" + (f" (an old guess was {drink['guess']:g}%)" if drink.get("guess") else "")
        else:
            now = f"Now {drink['abv']:g}%" + (f" ({drink['source']})" if drink.get("source") else "")
        self.now.text = self.app.wrap(now + ". Leave ABV blank to keep it.")
        self.abv.value = ""
        self.units.value = list_edits.units_text(drink["units"])
        self.show(drink["pour"], adding=False)

    def open_new(self, name, kind):
        """Add a drink that isn't listed, named as typed in the search."""
        self.drink, self.came_from = None, self.app.picker
        self.title.text = self.app.wrap("Add to the list", TITLE)
        self.name.value = " ".join(name.split()) if not logbook.CUSTOM_RE.fullmatch(name.strip()) else ""
        self.kind.value = next((label for label, k in self.kinds.items() if k == kind), "Beer")
        self.shown_kind = None
        self.kind_changed()
        self.abv.value = ""
        self.show(self.kinds[self.kind.value] == "spirit", adding=True)

    def show(self, pour, adding):
        show(self.new_box, adding)
        show(self.now, not adding)
        self.units_hint.text = self.app.wrap(POUR_HINT if pour else SERVES_HINT)
        self.note.text = self.app.wrap(EDITS_NOTE)
        self.app.go(self)

    def kind_changed(self, *args, **kw):
        """A new drink starts on its type's usual serves, unless they've been changed."""
        kind = self.kinds.get(self.kind.value)
        if self.shown_kind is None or self.units.value.strip() == list_edits.DEFAULT_UNITS.get(self.shown_kind):
            self.units.value = list_edits.DEFAULT_UNITS.get(kind, "")
        self.shown_kind = kind
        if self.drink is None and kind:
            self.units_hint.text = self.app.wrap(POUR_HINT if kind == "spirit" else SERVES_HINT)

    def back(self, button, **kw):
        if self.came_from is self.app.serve and self.drink:
            self.app.serve.open(self.drink, "")
        else:
            self.app.picker.open()

    async def save(self, button, **kw):
        app = self.app
        try:
            if self.drink:
                name = self.drink["name"]
                list_edits.edit(app.edits, self.drink, self.abv.value, self.units.value, app.base_catalogue)
            else:
                name = list_edits.add(app.edits, self.name.value, self.kinds[self.kind.value], self.abv.value,
                                      self.units.value, app.catalogue)
        except ValueError as e:
            await app.tell("Drink list", str(e), error=True)
            return
        app.save_edits()
        drink = next(d for d in app.catalogue if d["name"] == name)
        if drink["abv"] is None:
            app.picker.open()
        else:
            app.serve.open(drink, "")


def main():
    return Widmark()
