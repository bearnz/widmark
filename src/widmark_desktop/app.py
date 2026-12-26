"""Desktop app: save your profile, log drinks as you go, watch your estimated BAC, and plan
a session on its own tab.

Your profile, the last 24 hours of drinks and your plan are kept in ~/.widmark/state.json.
Estimate only: never use it to decide whether you're fit to drive.
"""
import ctypes
import os
import sys
import tkinter as tk
import webbrowser
from datetime import date, timedelta
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from widmark import bac, roadside
from widmark_desktop import build_drinks, phone, publish
from widmark.logbook import (CATALOGUE, CUSTOM_RE, DEFAULT_SERVE_TYPES, GREEN, MAX_QTY, ORANGE, OTHER, RED,
                     STATE, TYPES, NoAbv, NothingPicked, StateError, amount, at_time, bac_colour, chart_legend,
                     chart_levels, chart_line, chart_span, chart_top, check_profile, DRINKER_LEVELS, drinker_guide, drinker_level,
                     body_water, describe, entry_grams, entry_time, first_serve, format_duration,
                     fmt_num, load_catalogue, load_state, make_entry, matching_drinks, move_old_state,
                     optional_abv, recent, save_state, suggested_over, summarise, unit_text)

HINT = "#666"
EDITED = "#b8860b"  # dark yellow: a drink added or edited here and not yet committed
# The icon's colours (mobile/icons/build_icons.py). Green, orange and red are kept for what a BAC means (logbook.py).
NAVY, AMBER = "#14304f", "#ffb300"
FILL, FAINT = "#ffe7b0", "#8a9bb0"  # the chart: under your drinker level's line, and the other levels' lines
SEARCH_HINT = "Search, or type a custom drink like 500ml 6%"
NOT_LISTED_HINT = "Not listed? Add to list… saves it for next time"


def work_area(root):
    """The screen's usable height in pixels: on Windows the space above the taskbar, elsewhere a guess."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return rect.bottom - rect.top
    return root.winfo_screenheight() - 80


class AlreadyOpen(Exception):
    """Another window is already using this state.json."""


class StateLock:
    """An OS lock on state.json.lock, held while a window is open.

    Two windows on the same state.json would each save their own copy, the last one
    overwriting drinks added in the other, so a second window refuses to open. The OS
    releases the lock when the process ends, even after a crash, so it can't go stale.
    """

    def __init__(self, state_path):
        path = state_path.with_name(state_path.name + ".lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(path, "a+")  # noqa: SIM115 - held open for the life of the window
        try:
            if os.name == "nt":
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            raise AlreadyOpen("Widmark is already open. Use that window, or close it first, "
                              "so the two don't overwrite each other's drinks.") from None

    def release(self):
        self.file.close()


class App(tk.Tk):
    """The window: your profile, then a tab for the drinks you're having and a tab for a plan.

    The two tabs are separate sessions: each has its own drinks (the "log" and "plan" lists
    in the state) and its own estimate, so a plan never adds to tonight's BAC or vice versa.
    """

    def __init__(self, state_path=STATE, catalogue=None, catalogue_path=CATALOGUE, sources=build_drinks.SOURCES):
        """catalogue overrides the drinks read from catalogue_path (tests use it); Set ABV writes
        to sources (the ABV table) and rebuilds catalogue_path."""
        lock = StateLock(state_path)  # raises AlreadyOpen before any window appears
        super().__init__()
        self._lock = lock
        use_icon(self)
        use_palette(self)
        self.catalogue_path = catalogue_path
        self.sources = sources
        self.title("Widmark: blood alcohol estimator")
        self.state_path = state_path
        try:
            self.data = load_state(state_path)
        except StateError as e:
            self.data = load_state(state_path)
            warning = str(e)
            self.after(200, lambda: messagebox.showwarning("Saved data", warning, parent=self))
        if catalogue is None:
            self.reload_catalogue()
        else:
            self.catalogue, self.edited = catalogue, set()
        self.roadside_on = tk.BooleanVar(value=self.data["roadside_check"])
        self._build_profile()
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.current = Session(self.tabs, self, "log")
        self.plan = Session(self.tabs, self, "plan")
        self.tabs.add(self.current, text="Current session")
        self.tabs.add(self.plan, text="Plan a session")
        self.sessions = (self.current, self.plan)
        self.bind_all("<MouseWheel>", self._wheel)
        self._tick()
        # Never grow past the bottom of the screen: on a short one the drink list shrinks and the
        # estimate side scrolls instead. 40 leaves room for the title bar and borders, which Tk's
        # sizes don't include. Open at the top, as the window grows once there are drinks.
        self.maxsize(self.winfo_screenwidth(), work_area(self) - 40)
        self.update_idletasks()
        for s in self.sessions:
            s.right.fit()
        self.update_idletasks()
        self.geometry(f"+{max(0, (self.winfo_screenwidth() - self.winfo_reqwidth()) // 2)}+0")

    def _wheel(self, event):
        """Scroll the area under the pointer, unless it's a list that scrolls itself."""
        w = event.widget
        if isinstance(w, str) or w.winfo_class() in ("Listbox", "Treeview"):
            return
        while w is not None and not isinstance(w, Scrolled):
            w = w.master
        if w is not None:
            w.scroll(-event.delta // 120)

    def _build_profile(self):
        box = ttk.LabelFrame(self, text="Profile", padding=8)
        box.pack(fill="x", padx=8, pady=8)
        p = self.data["profile"]
        self.sex = tk.StringVar(value=p.get("sex", "male"))
        self.age = tk.StringVar(value=fmt_num(p.get("age")))
        self.weight = tk.StringVar(value=fmt_num(p.get("weight")))
        self.height = tk.StringVar(value=fmt_num(p.get("height")))
        self.drinker = tk.StringVar(value=drinker_level(p))
        rows = [
            ("Sex", ttk.Combobox(box, textvariable=self.sex, values=list(bac.WIDMARK_R), state="readonly", width=8)),
            ("Age", ttk.Entry(box, textvariable=self.age, width=6)),
            ("Weight (kg)", ttk.Entry(box, textvariable=self.weight, width=6)),
            ("Height (cm)", ttk.Entry(box, textvariable=self.height, width=6)),
            ("Drinker", ttk.Combobox(box, textvariable=self.drinker, values=list(DRINKER_LEVELS),
                                     state="readonly", width=9)),
        ]
        for i, (label, widget) in enumerate(rows):
            ttk.Label(box, text=label).grid(row=0, column=2 * i, sticky="w", padx=(12 if i else 0, 4))
            widget.grid(row=0, column=2 * i + 1, sticky="w")
        ttk.Button(box, text="Save profile", command=self.save_profile).grid(row=0, column=2 * len(rows), padx=(12, 0))
        self.r_label = ttk.Label(box, foreground=HINT)
        self.r_label.grid(row=1, column=0, columnspan=2 * len(rows) + 1, sticky="w", pady=(4, 0))
        self.drinker_guide = ttk.Label(box, foreground=HINT, wraplength=760, justify="left")
        self.drinker_guide.grid(row=2, column=0, columnspan=2 * len(rows) + 1, sticky="w", pady=(2, 0))
        self.sex.trace_add("write", lambda *a: self._show_drinker_guide())
        self._show_drinker_guide()
        # Which drinker levels' lines the charts draw, saved with the profile. The level picked
        # in Drinker is always drawn, so its box stays ticked and can't be unticked.
        lines = ttk.Frame(box)
        lines.grid(row=3, column=0, columnspan=2 * len(rows) + 1, sticky="w", pady=(4, 0))
        ttk.Label(lines, text="Lines on the chart:").pack(side="left")
        self.line_shown, self.line_boxes = {}, {}
        for level in DRINKER_LEVELS:
            self.line_shown[level] = tk.BooleanVar(value=level not in self.data["chart_hidden"])
            self.line_boxes[level] = ttk.Checkbutton(lines, text=level, variable=self.line_shown[level])
            self.line_boxes[level].pack(side="left", padx=(6, 0))
        ttk.Label(lines, text="(your own level's line is always drawn)", foreground=HINT).pack(side="left", padx=(8, 0))
        self.drinker.trace_add("write", lambda *a: self._show_own_line())
        self._show_own_line()

    def _show_own_line(self):
        """Tick and lock the box for the drinker level picked in the form; a box that was locked
        goes back to the saved setting."""
        for level, check in self.line_boxes.items():
            own = level == self.drinker.get()
            if own:
                self.line_shown[level].set(True)
            elif check.instate(["disabled"]):
                self.line_shown[level].set(level not in self.data["chart_hidden"])
            check.state(["disabled"] if own else ["!disabled"])

    def _show_drinker_guide(self):
        """The weekly drinks guide for the drinker level, for the sex picked in the form."""
        self.drinker_guide["text"] = "Drinker level: " + drinker_guide(self.sex.get())

    def destroy(self):
        super().destroy()
        self._lock.release()

    def save_profile(self):
        try:
            self.data["profile"] = check_profile(self.sex.get(), self.age.get(), self.weight.get(), self.height.get(),
                                                 self.drinker.get())
        except ValueError as e:
            messagebox.showerror("Profile", str(e), parent=self)
            return
        self.data["chart_hidden"] = [k for k, shown in self.line_shown.items() if not shown.get()]
        self.save()

    def reload_catalogue(self):
        """Read the drink list again, and which drinks were added or edited since the last commit."""
        self.catalogue = load_catalogue(self.catalogue_path)
        self.edited = publish.edited_drinks(sources=self.sources)

    def refilter(self):
        """Re-list the drinks on every tab (after a favourite or ABV change), keeping each selection."""
        for s in self.sessions:
            selected = s._selected()
            s._filter(keep=selected and selected["name"])

    def publish_list(self):
        """Push the drink list changes made here (Set ABV, Add to list, CSV edits) to today's
        chore/data- branch and open or update its PR, after showing what will go."""
        title = "Publish list changes"
        try:
            changes = publish.local_changes()
            if not changes:
                messagebox.showinfo(title, "Nothing to publish: the drink list hasn't changed since the "
                                    "last commit.", parent=self)
                return
            stale = publish.stale_prs()
        except publish.PublishError as e:
            messagebox.showerror(title, str(e), parent=self)
            return
        lines = "\n".join(f"• {line}" for line in publish.describe_all(changes))
        text = (f"Push these to {publish.branch_for(date.today())} on GitHub and open or update "
                f"its PR into main?\n\n{lines}")
        if stale:
            days = ", ".join(f"#{p['number']} ({p['headRefName'][len(publish.BRANCH_PREFIX):]})" for p in stale)
            text += (f"\n\nStill open from an earlier day: {days}. It didn't merge itself, so its "
                     "secret scan may have failed: check it, or its changes go into today's PR too.")
        if not messagebox.askyesno(title, text, parent=self):
            return
        self.configure(cursor="watch")
        self.update_idletasks()
        try:
            url, pushed = publish.publish(changes)
        except publish.PublishError as e:
            messagebox.showerror(title, str(e), parent=self)
            return
        finally:
            self.configure(cursor="")
        done = "Pushed. The PR is" if pushed else "Nothing new since the last publish. The PR is"
        if messagebox.askyesno(title, f"{done} {url}\n\nIt merges into main by itself once its secret scan passes. Open it?", parent=self):
            webbrowser.open(url)

    def import_from_phone(self):
        """Read the drink list edits made on the phone (over adb) into the ABV table, after
        showing them, so they show up as edits here for Publish to push."""
        title = "Import from phone"
        self.configure(cursor="watch")
        self.update_idletasks()
        try:
            edits = phone.fetch()
            lines = build_drinks.apply_phone_edits(edits, self.sources, self.catalogue_path, dry_run=True)
        except (phone.PhoneError, build_drinks.BuildError) as e:
            messagebox.showerror(title, str(e), parent=self)
            return
        finally:
            self.configure(cursor="")
        new = [line for line in lines if not line.endswith("left out")]
        if not new:
            text = "The phone has no drink list edits." if not edits else "This list already has every edit made on the phone."
            if lines:
                text += "\n\n" + "\n".join(f"• {line}" for line in lines)
            messagebox.showinfo(title, text, parent=self)
            return
        listed = "\n".join(f"• {line}" for line in lines)
        if not messagebox.askyesno(title, f"Write these phone edits into the drink list?\n\n{listed}\n\n"
                                   "Publish list changes… then pushes them to GitHub.", parent=self):
            return
        try:
            build_drinks.apply_phone_edits(edits, self.sources, self.catalogue_path)
        except build_drinks.BuildError as e:
            messagebox.showerror(title, str(e), parent=self)
            return
        self.reload_catalogue()
        self.refilter()
        messagebox.showinfo(title, f"Imported {len(new)} edit{'s' if len(new) > 1 else ''}; they're listed in "
                            "dark yellow until published. The phone keeps them until its next build has them.",
                            parent=self)

    def _roadside_changed(self):
        self.data["roadside_check"] = self.roadside_on.get()
        self.save()

    def save(self):
        save_state(self.data, self.state_path)
        self.refresh()

    def _tick(self):
        self.refresh()
        self.after(60_000, self._tick)

    def refresh(self):
        p = self.data["profile"]
        if p.get("weight"):
            r, how = body_water(p)
            self.r_label["text"] = f"Body water factor r = {r:.2f} ({how})"
        else:
            self.r_label["text"] = "Fill in at least sex and weight, then save."
        for s in self.sessions:
            s.refresh()


class Scrolled(ttk.Frame):
    """A frame whose contents (in .body) scroll up and down when the window is too short for them.

    It asks for the body's full size, so on a tall screen it looks like a plain frame and the
    scrollbar only appears once the window can't grow any taller (App caps it at the screen).
    """

    def __init__(self, parent, padding=0):
        super().__init__(parent)
        background = ttk.Style(self).lookup("TFrame", "background")
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, background=background)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.body = ttk.Frame(self.canvas, padding=padding)
        self._item = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self._refit_pending = None
        self.body.bind("<Configure>", self.fit)
        self.canvas.bind("<Configure>", self.fit)

    def fit(self, _=None):
        """Ask for the body's size, stretch it over the view, and show the scrollbar if it doesn't fit."""
        need_w, need_h = self.body.winfo_reqwidth(), self.body.winfo_reqheight()
        self.canvas.configure(width=need_w, height=need_h)  # ask for it all; the window decides
        view_w, view_h = self.canvas.winfo_width(), self.canvas.winfo_height()
        # Stretch the body to fill the view, but never squash it below the size it needs.
        w, h = max(need_w, view_w), max(need_h, view_h)
        self.canvas.itemconfigure(self._item, width=w, height=h)
        self.canvas.configure(scrollregion=(0, 0, w, h))
        if need_h > view_h > 1:
            self.bar.grid(row=0, column=1, sticky="ns")
        else:
            self.bar.grid_remove()
            self.canvas.yview_moveto(0)

    def changed(self):
        """Call after the body's contents change size: once the body has been given a size, Tk
        sends no event when what's in it asks for more (or less)."""
        if not self._refit_pending:
            self._refit_pending = self.after_idle(self._refit)

    def _refit(self):
        self._refit_pending = None
        self.update_idletasks()  # let the new sizes settle first
        self.fit()

    def destroy(self):
        if self._refit_pending:
            self.after_cancel(self._refit_pending)
        super().destroy()

    def scroll(self, units):
        if self.bar.winfo_ismapped():
            self.canvas.yview_scroll(units, "units")


class Session(ttk.Frame):
    """One tab: a form to add drinks, the estimate and chart, and the session's drinks.

    key is the state list it keeps its drinks in: "log" for drinks you've had (times in the
    past), "plan" for drinks you mean to have (times usually in the future).
    """

    def __init__(self, parent, app, key):
        super().__init__(parent, padding=8)
        self.app = app
        self.key = key
        self.planning = key == "plan"
        self.editing = None  # the entry the form is editing, or None when it adds a new one
        left = ttk.Frame(self)
        left.grid(row=0, column=0, sticky="ns")
        # The estimate, chart and drinks can be taller than a small screen, so they scroll.
        self.right = Scrolled(self, padding=(8, 0, 0, 0))
        self.right.grid(row=0, column=1, sticky="nsew")
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_add(left)
        self._build_estimate(self.right.body)
        self._build_log(self.right.body)

    @property
    def entries(self):
        return self.app.data[self.key]

    # --- layout ---

    def _build_add(self, parent):
        self.add_box = ttk.LabelFrame(parent, text=self._add_title(), padding=8)
        box = self.add_box
        box.pack(fill="both", expand=True)
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self._filter())
        ttk.Entry(box, textvariable=self.search).pack(fill="x")
        self.hint = ttk.Label(box, foreground=HINT)
        self.hint.pack(anchor="w")
        self.kind = tk.StringVar(value="")  # drink type to list, "" for all of them
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(4, 0))
        for label, kind in TYPES.items():
            ttk.Radiobutton(row, text=label, value=kind, variable=self.kind, style="Toolbutton",
                            command=self._filter).pack(side="left", expand=True, fill="x")
        # Everything under the list goes in one frame packed before the list, so when the window
        # is too short for the form it's the list that gets shorter, not the rows under it.
        lower = ttk.Frame(box)
        lower.pack(side="bottom", fill="x")
        self.listbox = tk.Listbox(box, height=12, width=44, exportselection=False,
                                  selectbackground=NAVY, selectforeground="white")
        self.listbox.pack(fill="both", expand=True, pady=4)
        self.listbox.bind("<<ListboxSelect>>", lambda _: self._show_serve())
        box = lower
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(0, 4))
        self.fav_button = ttk.Button(row, command=self.toggle_favourite)
        self.fav_button.pack(side="left")
        self.abv_button = ttk.Button(row, text="Set ABV…", command=self.set_abv)
        self.abv_button.pack(side="left", padx=6)
        ttk.Button(row, text="Add to list…", command=self.new_drink).pack(side="left")
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(0, 4))
        ttk.Button(row, text="Import from phone…", command=self.app.import_from_phone).pack(side="left")
        ttk.Button(row, text="Publish list changes…", command=self.app.publish_list).pack(side="left", padx=6)

        # How it was served: one of the drink's units, or for spirits the mL poured plus mixer.
        # A beer or cider starts on the serve saved as the default for its type.
        serve = ttk.Frame(box)
        serve.pack(fill="x", pady=(0, 4))
        self.unit_row = ttk.Frame(serve)
        line = ttk.Frame(self.unit_row)
        line.pack(fill="x")
        self.unit = tk.StringVar()
        self.other_ml = tk.StringVar()
        ttk.Label(line, text="Serve").pack(side="left")
        self.unit_pick = ttk.Combobox(line, textvariable=self.unit, state="readonly", width=24)
        self.unit_pick.pack(side="left", padx=(4, 8))
        self.unit_pick.bind("<<ComboboxSelected>>", lambda _: self._unit_changed())
        self.other_entry = ttk.Entry(line, textvariable=self.other_ml, width=6)
        self.other_entry.pack(side="left")
        ttk.Label(line, text="ml").pack(side="left", padx=(2, 0))
        self.default_button = ttk.Button(self.unit_row, command=self.toggle_default)
        self.pour_row = ttk.Frame(serve)
        self.spirit_ml = tk.StringVar()
        self.mixer_ml = tk.StringVar()
        for label, var in (("Spirit", self.spirit_ml), ("Mixer", self.mixer_ml)):
            line = ttk.Frame(self.pour_row)
            line.pack(fill="x", pady=1)
            ttk.Label(line, text=label, width=6).pack(side="left")
            ttk.Entry(line, textvariable=var, width=6).pack(side="left")
            ttk.Label(line, text="ml").pack(side="left", padx=(2, 0))
            if label == "Spirit":  # quick picks for the spirit, e.g. shot 15 / double 30
                self.quick = ttk.Frame(self.pour_row)
                self.quick.pack(anchor="w", pady=(0, 2))
            var.trace_add("write", lambda *_: self._pour_changed())
        # Any spirit starts on the pour (spirit and mixer mL) saved as the default.
        self.pour_button = ttk.Button(self.pour_row, command=self.toggle_default_pour)
        self.pour_button.pack(anchor="w", pady=(2, 0))

        # Qty over 1 spreads the drinks evenly from When across "over".
        row = ttk.Frame(box)
        row.pack(fill="x")
        self.qty = tk.StringVar(value="1")
        self.over = tk.StringVar()
        self.when = tk.StringVar(value="now")
        ttk.Label(row, text="Qty").pack(side="left")
        ttk.Spinbox(row, from_=1, to=MAX_QTY, textvariable=self.qty, width=4).pack(side="left", padx=(4, 8))
        ttk.Label(row, text="over").pack(side="left")
        self.over_entry = ttk.Entry(row, textvariable=self.over, width=9)
        self.over_entry.pack(side="left", padx=4)
        self._over_typed = False  # once the user types a span, stop suggesting one
        self.over_entry.bind("<Key>", lambda _: setattr(self, "_over_typed", True))
        self.qty.trace_add("write", lambda *_: self._qty_changed())
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(2, 0))
        ttk.Label(row, text="When").pack(side="left")
        ttk.Entry(row, textvariable=self.when, width=16).pack(side="left", padx=4)
        examples = "9pm, sat 8pm, tomorrow 6pm, in 2h" if self.planning else "now, 9pm, ~21:30, 1h30m ago"
        ttk.Label(box, text=f"(the first one) e.g. {examples}", foreground=HINT).pack(anchor="w")
        self.food = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, text="With a meal (slower absorption)", variable=self.food).pack(anchor="w", pady=(4, 0))
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(6, 0))
        # Not ttk: Windows draws those buttons itself and ignores a colour.
        self.add_button = tk.Button(row, text="Add drink", command=self.add_drink, relief="flat", font="TkDefaultFont",
                                    background=AMBER, foreground=NAVY, activebackground=FILL, activeforeground=NAVY)
        self.add_button.pack(side="left", fill="x", expand=True)
        self.cancel_button = ttk.Button(row, text="Cancel edit", command=self.cancel_edit)
        self._qty_changed()
        self._filter()

    def _add_title(self):
        return "Edit a drink" if self.editing else "Add a planned drink" if self.planning else "Add a drink"

    def _build_estimate(self, parent):
        box = ttk.LabelFrame(parent, text="Plan estimate" if self.planning else "Estimate", padding=8)
        box.pack(fill="x")
        self.now_label = ttk.Label(box, font=("Segoe UI", 22, "bold"))
        self.now_label.pack(anchor="w")
        self.legal_label = ttk.Label(box, font=("Segoe UI", 11, "bold"), wraplength=590, justify="left")
        self.legal_label.pack(anchor="w", pady=(0, 4))
        self.detail_label = ttk.Label(box, justify="left")
        self.detail_label.pack(anchor="w")

        # Roadside check: what NZ law would do if you were stopped driving at the current
        # BAC, or for a plan at its peak.
        check = ttk.Frame(box)
        check.pack(fill="x", pady=(8, 0))
        moment = "at your peak" if self.planning else "now"
        ttk.Checkbutton(check, text=f"Roadside check: what if you were stopped driving {moment}?",
                        variable=self.app.roadside_on, command=self.app._roadside_changed).pack(anchor="w")
        self.roadside_headline = ttk.Label(check, font=("Segoe UI", 10, "bold"), wraplength=590, justify="left")
        self.roadside_details = ttk.Label(check, wraplength=590, justify="left")
        self.chart = tk.Canvas(box, width=600, height=230, background="white", highlightthickness=0)
        self.chart.pack(anchor="w", pady=(8, 0))
        # A slider along the chart's time axis reads off the estimate at any time on it.
        self.probe = None  # the time picked on the slider; None follows now (a plan: its peak)
        self._placing_probe = False
        self.probe_row = ttk.Frame(box)
        self.probe_scale = ttk.Scale(self.probe_row, orient="horizontal", command=self._probe_moved)
        self.probe_scale.pack(anchor="w")
        self.legend_label = ttk.Label(self.probe_row, foreground=HINT)
        self.legend_label.pack(anchor="w")
        line = ttk.Frame(self.probe_row)
        line.pack(anchor="w")
        self.probe_label = ttk.Label(line, font=("Segoe UI", 10, "bold"))
        self.probe_label.pack(side="left")
        # A plan is usually ahead of now, off its chart, so its slider goes back to the peak.
        self.probe_reset = ttk.Button(line, text="Back to peak" if self.planning else "Back to now",
                                      command=self.reset_probe)
        self.probe_reset.pack(side="left", padx=(8, 0))
        # The roadside check at the picked time, once the slider has been moved off now (a plan: its peak).
        self.probe_roadside_headline = ttk.Label(self.probe_row, font=("Segoe UI", 10, "bold"),
                                                 wraplength=590, justify="left")
        self.probe_roadside_details = ttk.Label(self.probe_row, wraplength=590, justify="left")
        ttk.Label(box, text="Estimate only. Individual BAC varies widely; don't drive on these numbers.",
                  foreground="#a33").pack(anchor="w", pady=(6, 0))

    def _build_log(self, parent):
        box = ttk.LabelFrame(parent, text="Planned drinks" if self.planning else "Last 24 hours", padding=8)
        box.pack(fill="both", expand=True, pady=(8, 0))
        cols = ("time", "drink", "qty", "grams")
        self.tree = ttk.Treeview(box, columns=cols, show="headings", height=7)
        for col, text, width in zip(cols, ("When", "Drink", "Qty", "Alcohol"), (90, 360, 40, 70)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True)
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="Edit selected", command=self.edit_selected).pack(side="left")
        ttk.Button(row, text="Remove selected", command=self.remove_selected).pack(side="left", padx=6)
        ttk.Button(row, text="With/without a meal", command=self.toggle_meal).pack(side="left")
        ttk.Button(row, text="Clear all", command=self.clear_log).pack(side="left", padx=6)

    # --- actions ---

    def add_drink(self):
        """Add the drink in the form, or save it over the one being edited."""
        d = self._selected()
        if d and d["pour"]:
            serve = {"spirit_ml": self.spirit_ml.get(), "mixer_ml": self.mixer_ml.get()}
        elif self.unit.get() == OTHER:
            serve = {"unit": OTHER, "other_ml": self.other_ml.get()}
        else:
            serve = {"unit": self.unit_pick.current()}
        try:
            entry = make_entry(d, serve, self.search.get(), self.qty.get(), self.over.get(), self.when.get(),
                               self.food.get(), bac.now_local(), self.planning, self.editing)
        except NoAbv:
            messagebox.showinfo("Add a drink", f"{d['name']} has no ABV yet. Use Set ABV… to enter the "
                                "one on its label, then add it.", parent=self.app)
            return
        except NothingPicked as e:
            messagebox.showinfo("Add a drink", str(e), parent=self.app)
            return
        except ValueError as e:
            messagebox.showerror("Edit a drink" if self.editing else "Add a drink", str(e), parent=self.app)
            return
        at = next((i for i, e in enumerate(self.entries) if e is self.editing), None)
        if at is None:
            self.entries.append(entry)
        else:
            self.entries[at] = entry
        self.entries.sort(key=entry_time)
        self._reset_form()
        self.app.save()

    def edit_selected(self):
        """Load the selected drink into the form, where Save changes puts it back changed."""
        selected = self.tree.selection()
        if len(selected) != 1:
            messagebox.showinfo("Edit a drink", "Select one drink to edit.", parent=self.app)
            return
        e = self.editing = self.entries[int(selected[0])]
        known = any(d["name"] == e["name"] for d in self.app.catalogue)
        self.search.set(e["name"] if known else f"{e['ml']:g}ml {e['abv']:g}%")
        self._filter(keep=e["name"])
        d = self._selected()
        if d and d["pour"]:
            self.spirit_ml.set(f"{e['ml']:g}")
            self.mixer_ml.set(f"{e['mixer']:g}" if e.get("mixer") else "")
        elif d:
            labels = [(u["label"], u["ml"]) for u in d["units"]]
            if (e.get("unit"), e["ml"]) in labels:
                self.unit_pick.current(labels.index((e["unit"], e["ml"])))
            else:
                self.unit.set(OTHER)
                self.other_ml.set(f"{e['ml']:g}")
            self._unit_changed()
        self._over_typed = True
        self.qty.set(str(e["count"]))
        self.over.set(format_duration(e.get("spread_minutes", 0)) if e["count"] > 1 else "")
        t = entry_time(e)
        # Written so this tab's When reads it back: a plan's day, or the most recent HH:MM.
        self.when.set(f"{bac.DAYS[t.weekday()].title()} {t:%H:%M}" if self.planning else f"{t:%H:%M}")
        self.food.set(bool(e.get("food")))
        self.add_box["text"] = self._add_title()
        self.add_button["text"] = "Save changes"
        self.cancel_button.pack(side="left", padx=(6, 0))

    def cancel_edit(self):
        self._reset_form()

    def _reset_form(self):
        """Back to adding a new drink. A plan keeps its When, as the next drink is often near it."""
        self.editing = None
        self.add_box["text"] = self._add_title()
        self.add_button["text"] = "Add drink"
        self.cancel_button.pack_forget()
        self._over_typed = False
        self.qty.set("1")
        if not self.planning:
            self.when.set("now")

    def _qty_changed(self):
        """Over only applies to a qty above 1; suggest one drink per PACE_MINUTES until the user types."""
        try:
            count = int(self.qty.get())
        except ValueError:
            count = 1
        self.over_entry.configure(state="normal" if count > 1 else "disabled")
        if not self._over_typed:
            self.over.set(suggested_over(count))

    def toggle_meal(self):
        for iid in self.tree.selection():
            entry = self.entries[int(iid)]
            entry["food"] = not entry.get("food")
        self.app.save()

    def remove_selected(self):
        for iid in sorted(self.tree.selection(), key=int, reverse=True):
            if self.entries[int(iid)] is self.editing:
                self._reset_form()
            del self.entries[int(iid)]
        self.app.save()

    def clear_log(self):
        what = "planned" if self.planning else "logged"
        if self.entries and messagebox.askyesno("Clear all", f"Remove every {what} drink?", parent=self.app):
            self.entries.clear()
            if self.editing:
                self._reset_form()
            self.app.save()

    def set_abv(self):
        """Ask for the selected drink's ABV and save it in the ABV table's manual column."""
        d = self._selected()
        if not d:
            return
        if d["abv"] is None:
            now = "no ABV yet" + (f" (old guess {d['guess']:g}%)" if d.get("guess") else "")
        else:
            now = f"{d['abv']:g}% ({d['source']})"
        prompt = f"{d['name']}: {now}.\n\nABV % from the label:"
        if d["source"] == "manual":
            prompt += "\n(Leave blank to go back to the retailers' and brewery's values.)"
        text = simpledialog.askstring("Set ABV", prompt, parent=self.app)
        if text is None:
            return
        text = text.strip().rstrip("%").strip()
        if not text and d["source"] != "manual":
            return
        try:
            abv = bac.check_abv(float(text)) if text else None
            build_drinks.set_manual(d["name"], abv, self.app.sources, self.app.catalogue_path)
        except (ValueError, build_drinks.BuildError) as e:
            messagebox.showerror("Set ABV", str(e) if text else f"Couldn't clear it: {e}", parent=self.app)
            return
        self.app.reload_catalogue()
        self.app.refilter()
        new = self._selected()
        # Logged and planned drinks keep the ABV they were added with unless the user says
        # otherwise, and never lose it (clearing a manual value can leave the drink with no ABV).
        stale = [e for e in self.app.data["log"] + self.app.data["plan"]
                 if new and new["abv"] is not None and e["name"] == d["name"] and e["abv"] != new["abv"]]
        if stale and messagebox.askyesno(
                "Set ABV", f"Update the {len(stale)} {d['name']} already logged or planned to {new['abv']:g}% too?",
                parent=self.app):
            for e in stale:
                e["abv"] = new["abv"]
            self.app.save()

    def new_drink(self):
        """Add a drink that isn't listed to the drink list for good, starting from the search.

        It goes into the ABV table as a new row, like Set ABV, so it shows up in git to commit.
        """
        search = " ".join(self.search.get().split())
        kind = self.kind.get() or "beer"
        values = {"name": "" if CUSTOM_RE.fullmatch(search) else search, "type": kind,
                  "abv": "", "units": build_drinks.DEFAULT_UNITS[kind]}
        while True:  # on a mistake, ask again with what was typed
            values = ask_new_drink(self.app, values)
            if values is None:
                return
            try:
                name = build_drinks.add_drink(values["name"], values["type"], optional_abv(values["abv"]),
                                              values["units"], self.app.sources, self.app.catalogue_path)
                break
            except (ValueError, build_drinks.BuildError) as e:
                messagebox.showerror("Add to list", str(e), parent=self.app)
        self.app.reload_catalogue()
        self.app.refilter()
        if self.kind.get() not in ("", values["type"]):
            self.kind.set("")
        self.search.set(name)
        self._filter(keep=name)

    def toggle_favourite(self):
        d = self._selected()
        if not d:
            return
        favourites = self.app.data["favourites"]
        if d["name"] in favourites:
            favourites.remove(d["name"])
        else:
            favourites.append(d["name"])
        save_state(self.app.data, self.app.state_path)
        self.app.refilter()

    def toggle_default(self):
        """Make the chosen serve the default for this drink's type, or unset it if it already is."""
        d, unit = self._selected(), self._picked_unit()
        if not (d and unit):
            return
        defaults = self.app.data["default_serves"]
        if defaults.get(d["type"]) == unit["ml"]:
            del defaults[d["type"]]
        else:
            defaults[d["type"]] = unit["ml"]
        save_state(self.app.data, self.app.state_path)
        for s in self.app.sessions:
            s._unit_changed()

    def toggle_default_pour(self):
        """Make the spirit and mixer mL in the form the default pour, or unset it if they already are."""
        pour = self._typed_pour()
        if pour is None:
            return
        self.app.data["default_pour"] = None if pour == self.app.data["default_pour"] else pour
        save_state(self.app.data, self.app.state_path)
        for s in self.app.sessions:
            s._pour_changed()

    def _typed_pour(self):
        """The spirit and mixer mL typed in the form as {"ml", "mixer"}, or None if not valid amounts."""
        try:
            return {"ml": amount(self.spirit_ml.get(), "Spirit", 500),
                    "mixer": amount(self.mixer_ml.get() or "0", "Mixer", 2000, least=0)}
        except ValueError:
            return None

    def _pour_changed(self):
        pour = self._typed_pour()
        is_default = pour is not None and pour == self.app.data["default_pour"]
        self.pour_button.configure(
            text="★ Default pour (click to unset)" if is_default else "☆ Make this my default pour",
            state="normal" if pour else "disabled")

    def _filter(self, keep=None):
        """List the drinks of the chosen type matching the search, favourites pinned first;
        reselect `keep` if listed.

        The serve choices reset only if that changes which drink is selected, so re-listing
        (after a favourite or ABV change) doesn't undo a half-filled form.
        """
        before = self._selected()
        favourites = set(self.app.data["favourites"])
        self.matches = matching_drinks(self.app.catalogue, self.search.get(), self.kind.get(), favourites)
        search = self.search.get().strip()
        not_listed = search and not self.matches and not CUSTOM_RE.fullmatch(search)
        self.hint["text"] = NOT_LISTED_HINT if not_listed else SEARCH_HINT
        self.listbox.delete(0, "end")
        for i, d in enumerate(self.matches):
            star = "★ " if d["name"] in favourites else ""
            abv = "no ABV yet" if d["abv"] is None else f"{d['abv']:g}%"
            self.listbox.insert("end", f"{star}{d['name']}  ({abv})")
            if d["name"] in self.app.edited:
                self.listbox.itemconfigure(i, foreground=EDITED)
            elif d["abv"] is None:
                self.listbox.itemconfigure(i, foreground=HINT)
            if d["name"] == keep:
                self.listbox.selection_set(i)
                self.listbox.see(i)
        after = self._selected()
        if before and after and before["name"] == after["name"]:
            self._show_buttons()
        else:
            self._show_serve()

    def _selected(self):
        selected = self.listbox.curselection()
        return self.matches[selected[0]] if selected else None

    def _show_buttons(self):
        d = self._selected()
        favourite = d is not None and d["name"] in self.app.data["favourites"]
        self.fav_button.configure(text="★ Unpin favourite" if favourite else "☆ Pin as favourite",
                                  state="normal" if d else "disabled")
        self.abv_button.configure(state="normal" if d else "disabled")

    def _show_serve(self):
        """Show the serve choices for the selected drink: its units, or spirit and mixer mL."""
        self._show_buttons()
        d = self._selected()
        self.unit_row.pack_forget()
        self.pour_row.pack_forget()
        if d and d["pour"]:
            for button in self.quick.winfo_children():
                button.destroy()
            for u in d["units"]:
                ttk.Button(self.quick, text=f"{u['label']} {u['ml']:g}", width=10,
                           command=lambda ml=u["ml"]: self.spirit_ml.set(f"{ml:g}")).pack(side="left", padx=1)
            pour = self.app.data["default_pour"]
            if pour:
                self.spirit_ml.set(f"{pour['ml']:g}")
                self.mixer_ml.set(f"{pour['mixer']:g}" if pour["mixer"] else "")
            else:
                self.spirit_ml.set(f"{d['units'][0]['ml']:g}")
            self.pour_row.pack(fill="x")
        else:
            units = d["units"] if d else []
            first = first_serve(d, self.app.data["default_serves"])
            self.unit_pick["values"] = [unit_text(u) for u in units] + [OTHER]
            self.unit.set(unit_text(first) if first else OTHER)
            self.unit_row.pack(fill="x")
            self._unit_changed()

    def _picked_unit(self):
        """The selected drink's unit chosen in Serve, or None for an other amount or no drink."""
        d = self._selected()
        i = self.unit_pick.current()
        return d["units"][i] if d and not d["pour"] and 0 <= i < len(d["units"]) else None

    def _unit_changed(self):
        self.other_entry.configure(state="normal" if self.unit.get() == OTHER else "disabled")
        d, unit = self._selected(), self._picked_unit()
        if not (d and d["type"] in DEFAULT_SERVE_TYPES):
            self.default_button.pack_forget()
            return
        is_default = unit is not None and self.app.data["default_serves"].get(d["type"]) == unit["ml"]
        self.default_button.configure(
            text=f"★ Default {d['type']} serve (click to unset)" if is_default else f"☆ Make this my default {d['type']} serve",
            state="normal" if unit else "disabled")
        self.default_button.pack(anchor="w", pady=(2, 0))

    # --- display ---

    def refresh(self):
        now = bac.now_local()
        # The list is rebuilt every minute; keep whatever rows were selected for Remove.
        log = self.entries
        selected = [log[int(iid)] for iid in self.tree.selection() if int(iid) < len(log)]
        self.app.data[self.key] = log = recent(log, now)
        self.tree.delete(*self.tree.get_children())
        for i, e in enumerate(log):
            self.tree.insert("", "end", iid=str(i), values=(
                bac.fmt(entry_time(e)), describe(e), e["count"], f"{entry_grams(e):.0f} g"))
            if any(e is s for s in selected):
                self.tree.selection_add(str(i))
        self.right.changed()  # the estimate's lines and roadside check come and go
        self.chart.delete("all")
        self.probe_row.pack_forget()
        s = summarise(self.app.data["profile"], log, now, self.planning)
        self.now_label.configure(text=s.headline, foreground=s.colour or NAVY)
        self.legal_label.configure(text=s.legal_text, foreground=s.legal_colour)
        self.detail_label["text"] = s.details
        self._show_roadside(s.roadside_bac)
        if s.series is None:
            return
        hidden = self.app.data["chart_hidden"]
        self.draw_chart(s.series, now, s.legal_time, hidden)
        self.legend_label["text"] = chart_legend(s.series, hidden)
        self._estimate = s.series
        t0, t1 = self._chart[:2]
        if self.probe is not None and not t0 <= self.probe <= t1:
            self.probe = None  # the drinks changed and the picked time is off the chart
        self.probe_row.pack(anchor="w", after=self.chart)
        self._probe_default = s.peak_time if self.planning else now
        self._place_probe(self.probe or self._probe_default)

    def reset_probe(self):
        """Put the slider back on now (a plan: its peak), following it again as time passes."""
        self.probe = None
        self._place_probe(self._probe_default)

    def _place_probe(self, t):
        """Put the slider on time t without counting it as a pick, and show the estimate there."""
        t0, t1 = self._chart[:2]
        self._placing_probe = True
        self.probe_scale.configure(to=(t1 - t0) / bac.MINUTE)
        self.probe_scale.set((t - t0) / bac.MINUTE)
        self._placing_probe = False
        self._show_probe(t)

    def _probe_moved(self, value):
        if self._placing_probe:
            return
        self.probe = self._chart[0] + round(float(value)) * bac.MINUTE
        self._show_probe(self.probe)

    def _show_probe(self, t):
        """Mark time t on the chart and give the estimate then, with the fast-slow range."""
        x, y, top, bottom = self._chart[2:]
        b, text = at_time(self._estimate, t)
        c = self.chart
        c.delete("probe")
        c.create_line(x(t), top, x(t), bottom, fill=NAVY, tags="probe")
        c.create_oval(x(t) - 4, y(b) - 4, x(t) + 4, y(b) + 4, fill=AMBER, outline=NAVY, width=1.5, tags="probe")
        self.probe_label.configure(foreground=bac_colour(b) or NAVY, text=text)
        picked = self.probe is not None
        self.probe_reset.state(["!disabled"] if picked else ["disabled"])
        # The main roadside check already covers now (a plan: its peak), with the law note.
        self._fill_roadside(self.probe_roadside_headline, self.probe_roadside_details, b if picked else None,
                       prefix=f"Stopped at {bac.fmt(t)}: ")
        self.right.changed()

    def _show_roadside(self, bac_percent):
        """Show what a stop would mean at bac_percent, or hide it (toggle off, or no profile yet)."""
        self._fill_roadside(self.roadside_headline, self.roadside_details, bac_percent,
                       note=["NZ law as of October 2026, for a first offence. Not legal advice."])

    def _fill_roadside(self, headline, details, bac_percent, prefix="", note=()):
        """Fill a roadside check's headline and details labels for bac_percent, or hide them when it's
        None or the roadside check is off."""
        headline.pack_forget()
        details.pack_forget()
        if bac_percent is None or not self.app.roadside_on.get():
            return
        stop = roadside.check(bac_percent, self.app.data["profile"].get("age"))
        colour = {"clear": GREEN, "infringement": ORANGE, "court": RED}[stop.level]
        headline.configure(text=prefix + stop.headline, foreground=colour)
        details["text"] = "\n".join(stop.details + list(note))
        headline.pack(anchor="w", pady=(2, 0))
        if details["text"]:
            details.pack(anchor="w")

    def draw_chart(self, estimate, now, legal=None, hidden=()):
        """The estimate at your drinker level bold and filled, like the icon, with the other levels' lines faint."""
        c = self.chart
        w, h = int(c["width"]), int(c["height"])
        left, right, top, bottom = 44, w - 12, 12, h - 22
        t0, t1 = chart_span(estimate, now, hidden)
        span = (t1 - t0).total_seconds() or 1
        ymax = chart_top(estimate, hidden)

        def x(t):
            return left + (t - t0).total_seconds() / span * (right - left)

        def y(b):
            return bottom - b / ymax * (bottom - top)

        small = ("Segoe UI", 8)
        def plot(series, colour, width):
            c.create_line(*[v for t, b in chart_line(series) for v in (x(t), y(b))], fill=colour, width=width)

        own = [v for t, b in chart_line(estimate.own) for v in (x(t), y(b))]
        c.create_polygon(own[0], bottom, *own, own[-2], bottom, fill=FILL)
        for level in chart_levels(estimate, hidden):
            if level != estimate.level:
                plot(estimate.by_level[level], FAINT, 1.5)
        c.create_line(left, bottom, right, bottom, fill="#999")
        c.create_line(left, top, left, bottom, fill="#999")
        c.create_text(left - 4, bottom, text="0", anchor="e", font=small, fill=HINT)
        for th, colour in ((0.08, RED), (0.05, ORANGE)):
            if th < ymax:
                c.create_line(left, y(th), right, y(th), fill=colour, dash=(4, 3))
                c.create_text(left - 4, y(th), text=f"{th:.2f}", anchor="e", font=small, fill=colour)
        step = timedelta(hours=1 if span <= 12 * 3600 else 2)
        tick = t0.replace(minute=0) + timedelta(hours=1)
        while tick < t1:
            c.create_line(x(tick), bottom, x(tick), bottom + 4, fill="#999")
            c.create_text(x(tick), bottom + 6, text=tick.astimezone().strftime("%H:%M"), anchor="n", font=small, fill=HINT)
            tick += step
        plot(estimate.own, NAVY, 2.5)
        if legal and t0 <= legal <= t1:
            c.create_line(x(legal), top, x(legal), bottom, fill=GREEN, dash=(2, 2))
            c.create_text(x(legal) + 3, top + 12, text="legal to drive", anchor="nw", font=small, fill=GREEN)
        if t0 <= now <= t1:
            c.create_line(x(now), top, x(now), bottom, fill="#333", dash=(2, 2))
            c.create_text(x(now) + 3, top, text="now", anchor="nw", font=small)
        self._chart = t0, t1, x, y, top, bottom
        # Line the slider up under the time axis.
        self.probe_scale.configure(length=right - left)
        self.probe_scale.pack_configure(padx=(left, 0))


class NewDrinkDialog(simpledialog.Dialog):
    """Asks for a drink to add to the list: its name, type, ABV and how it's served."""

    def __init__(self, parent, values):
        self.values = values
        super().__init__(parent, "Add to list")

    def body(self, master):
        self.vars = {k: tk.StringVar(value=self.values.get(k, "")) for k in ("name", "type", "abv", "units")}
        name = ttk.Entry(master, textvariable=self.vars["name"], width=40)
        kind = ttk.Combobox(master, textvariable=self.vars["type"], values=build_drinks.TYPE_ORDER,
                            state="readonly", width=10)
        kind.bind("<<ComboboxSelected>>", lambda _: self._type_changed())
        self.shown_type = self.vars["type"].get()
        rows = [("Name", name, None), ("Type", kind, None),
                ("ABV %", ttk.Entry(master, textvariable=self.vars["abv"], width=8),
                 "from the label; leave blank if you don't know it yet"),
                ("Serves", ttk.Entry(master, textvariable=self.vars["units"], width=40),
                 "each a name and ml, e.g. can 440; pint 568")]
        for i, (label, widget, hint) in enumerate(rows):
            ttk.Label(master, text=label).grid(row=2 * i, column=0, sticky="w", padx=(0, 6), pady=(4, 0))
            widget.grid(row=2 * i, column=1, sticky="w", pady=(4, 0))
            if hint:
                ttk.Label(master, text=hint, foreground=HINT).grid(row=2 * i + 1, column=1, sticky="w")
        return name

    def _type_changed(self):
        """Swap in the new type's usual serves, unless they've been changed from the old type's."""
        if self.vars["units"].get().strip() == build_drinks.DEFAULT_UNITS.get(self.shown_type):
            self.vars["units"].set(build_drinks.DEFAULT_UNITS[self.vars["type"].get()])
        self.shown_type = self.vars["type"].get()

    def apply(self):
        self.result = {k: v.get() for k, v in self.vars.items()}


def ask_new_drink(parent, values):
    """The values entered in the Add to list box, starting from `values`; None if cancelled."""
    return NewDrinkDialog(parent, values).result


def use_icon(root):
    """Widmark's icon on root and every window it opens, in place of Tk's feather."""
    if sys.platform == "win32":  # .ico files are Windows only
        root.iconbitmap(default=str(Path(__file__).with_name("widmark.ico")))


def use_palette(root):
    """The icon's navy on box titles and the selected drink in the log."""
    style = ttk.Style(root)
    style.configure("TLabelframe.Label", foreground=NAVY)
    style.map("Treeview", background=[("selected", NAVY)], foreground=[("selected", "white")])


def main():
    if sys.platform == "win32":  # its own taskbar button, with its own icon, rather than Python's
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("nz.bearnz.widmark")
    move_old_state()
    try:
        window = App()
    except AlreadyOpen as e:
        root = tk.Tk()
        use_icon(root)
        root.withdraw()
        messagebox.showinfo("Widmark", str(e), parent=root)
        root.destroy()
        return 1
    window.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
