import json
import shutil
import tempfile
import time
import tkinter as tk
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from widmark_desktop import app


class CatalogueTest(unittest.TestCase):
    def test_entries_are_sane(self):
        drinks = app.load_catalogue()
        self.assertGreater(len(drinks), 20)
        names = [d["name"] for d in drinks]
        self.assertEqual(len(names), len(set(names)))
        for d in drinks:
            self.assertTrue(d["abv"] is None or 0 < d["abv"] <= 60, d)
            self.assertTrue(d["units"], d)
            for u in d["units"]:
                self.assertTrue(u["label"] and 0 < u["ml"] <= app.build_drinks.MAX_UNIT_ML, d)
            self.assertEqual(d["pour"], d["type"] == "spirit", d)


class SetAbvTest(unittest.TestCase):
    """Set ABV and Add to list through the window, writing to a copy of the real ABV table."""

    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.sources, self.catalogue = tmp / "abv_sources.csv", tmp / "drinks.json"
        # The committed table, so drinks edited in this checkout don't start out marked as edited.
        self.sources.write_text(app.publish.git("show", f"HEAD:{app.publish.CSV_PATH}"), encoding="utf-8")
        app.build_drinks.build(self.sources, self.catalogue)
        try:
            self.window = app.App(tmp / "state.json", catalogue_path=self.catalogue, sources=self.sources)
        except tk.TclError as e:
            self.skipTest(f"no display: {e}")
        self.window.withdraw()
        self.messages = []
        self.answers = []  # what the Set ABV box will return, in order
        for name, fake in (("showerror", lambda title, text, **_: self.messages.append(text)),
                           ("showinfo", lambda title, text, **_: self.messages.append(text)),
                           ("askyesno", lambda title, text, **_: True)):
            patcher = mock.patch.object(app.messagebox, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(app.simpledialog, "askstring", lambda *a, **k: self.answers.pop(0))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.new_drinks = []  # what the Add to list box will return, in order
        self.offered = []  # what it was opened with
        patcher = mock.patch.object(app, "ask_new_drink",
                                    lambda parent, values: self.offered.append(values) or self.new_drinks.pop(0))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.window.destroy()

    def pick(self, name):
        w = self.window
        w.current.search.set(name)
        w.current.listbox.selection_set(0)
        w.current._show_serve()

    def colour(self, session, name):
        """The list's text colour for a drink (EDITED for one added or edited since the last commit)."""
        i = next(i for i, d in enumerate(session.matches) if d["name"] == name)
        return str(session.listbox.itemcget(i, "foreground"))

    def manual(self, drink):
        return {r["drink"]: r["manual"] for r in app.build_drinks.read(self.sources)[1]}[drink]

    def test_no_abv_drink_is_listed_set_then_cleared(self):
        w = self.window
        w.weight.set("80")
        w.save_profile()
        self.pick("big hoppa")
        self.assertEqual(w.current.listbox.get(0), "Mac's Big Hoppa IPA  (no ABV yet)")
        self.assertEqual(self.colour(w.current, "Mac's Big Hoppa IPA"), app.HINT)
        w.current.add_drink()
        self.assertEqual(w.data["log"], [])
        self.assertIn("has no ABV yet", self.messages[0])

        self.answers.append("5.7%")
        w.current.set_abv()
        self.assertEqual(self.manual("Mac's Big Hoppa IPA"), "5.7")
        saved = {d["name"]: d for d in app.load_catalogue(self.catalogue)}["Mac's Big Hoppa IPA"]
        self.assertEqual((saved["abv"], saved["source"]), (5.7, "manual"))
        self.assertEqual(w.current.listbox.get(w.current.listbox.curselection()[0]), "Mac's Big Hoppa IPA  (5.7%)")
        self.assertEqual(self.colour(w.current, "Mac's Big Hoppa IPA"), app.EDITED)
        w.current.add_drink()
        self.assertEqual(w.data["log"][0]["abv"], 5.7)

        self.answers.append("")  # blank clears the manual value
        w.current.set_abv()
        self.assertEqual(self.manual("Mac's Big Hoppa IPA"), "")
        self.assertEqual(w.current.listbox.get(w.current.listbox.curselection()[0]), "Mac's Big Hoppa IPA  (no ABV yet)")
        self.assertEqual(self.colour(w.current, "Mac's Big Hoppa IPA"), app.HINT)  # back as committed

    def test_correcting_an_abv_offers_to_update_logged_drinks(self):
        w = self.window
        w.weight.set("80")
        w.save_profile()
        self.pick("heineken silver")
        w.current.add_drink()
        self.answers.append("4.5")
        w.current.set_abv()
        self.assertEqual(w.data["log"][0]["abv"], 4.5)
        self.assertEqual(app.load_state(w.state_path)["log"][0]["abv"], 4.5)

    def test_impossible_abv_is_refused_and_nothing_changes(self):
        self.pick("big hoppa")
        before = self.sources.read_text(encoding="utf-8")
        for answer in ("150", "lots"):
            self.answers.append(answer)
            self.window.current.set_abv()
        self.assertEqual(len(self.messages), 2)
        self.assertEqual(self.sources.read_text(encoding="utf-8"), before)

    def test_unlisted_drink_is_added_from_the_search_for_good(self):
        w = self.window
        w.weight.set("80")
        w.save_profile()
        s = w.current
        s.kind.set("rtd")
        s.search.set("backyard lager")
        self.assertEqual(s.listbox.size(), 0)
        self.assertEqual(s.hint["text"], app.NOT_LISTED_HINT)
        typed = {"name": "Backyard Lager", "type": "beer", "abv": "4.6%", "units": "can 440; pint 568"}
        self.new_drinks += [dict(typed, abv="lots"), typed]  # a mistake first, then put right
        s.new_drink()
        self.assertEqual(self.offered[0], {"name": "backyard lager", "type": "rtd", "abv": "",
                                           "units": app.build_drinks.DEFAULT_UNITS["rtd"]})
        self.assertEqual(self.offered[1]["abv"], "lots")  # asked again with what was typed
        self.assertIn("isn't a number", self.messages[0])

        self.assertEqual(s.kind.get(), "")  # the rtd filter would hide the new beer
        self.assertEqual(s.listbox.get(s.listbox.curselection()[0]), "Backyard Lager  (4.6%)")
        self.assertEqual(s.hint["text"], app.SEARCH_HINT)
        self.assertEqual(s.unit_pick["values"][0], "can (440 ml)")
        s.add_drink()
        self.assertEqual((w.data["log"][0]["name"], w.data["log"][0]["abv"]), ("Backyard Lager", 4.6))
        self.assertIn("Backyard Lager", [d["name"] for d in app.load_catalogue(self.catalogue)])
        w.plan.search.set("backyard")  # the plan tab lists it too
        self.assertEqual([d["name"] for d in w.plan.matches], ["Backyard Lager"])
        self.assertEqual(self.colour(w.plan, "Backyard Lager"), app.EDITED)
        w.plan.search.set("heineken")
        self.assertEqual(self.colour(w.plan, "Heineken"), "")  # untouched drinks keep the usual colour

    def test_import_from_phone_shows_the_edits_then_writes_them(self):
        w = self.window
        edits = {"Mac's Big Hoppa IPA": {"abv": 5.7, "was": {"abv": None, "units": []}}}
        asked = []
        with mock.patch.object(app.phone, "fetch", return_value=edits), \
                mock.patch.object(app.messagebox, "askyesno", lambda title, text, **_: asked.append(text) or True):
            w.import_from_phone()
            self.assertIn("• Mac's Big Hoppa IPA: ABV none -> 5.7%", asked[0])
            self.assertEqual(self.manual("Mac's Big Hoppa IPA"), "5.7")
            self.pick("big hoppa")
            self.assertEqual(self.colour(w.current, "Mac's Big Hoppa IPA"), app.EDITED)
            w.import_from_phone()  # again: nothing new, and nothing asked
        self.assertEqual(len(asked), 1)
        self.assertIn("already has every edit", self.messages[-1])

    def test_import_from_phone_declined_or_failing_changes_nothing(self):
        w = self.window
        before = self.sources.read_text(encoding="utf-8")
        with mock.patch.object(app.phone, "fetch", return_value={"Heineken": {"abv": 5.5}}), \
                mock.patch.object(app.messagebox, "askyesno", return_value=False):
            w.import_from_phone()
        with mock.patch.object(app.phone, "fetch", side_effect=app.phone.PhoneError("No phone found.")):
            w.import_from_phone()
        self.assertEqual(self.messages[-1], "No phone found.")
        with mock.patch.object(app.phone, "fetch", return_value={}):
            w.import_from_phone()
        self.assertIn("no drink list edits", self.messages[-1])
        self.assertEqual(self.sources.read_text(encoding="utf-8"), before)

    def test_adding_a_listed_drink_or_cancelling_changes_nothing(self):
        before = self.sources.read_text(encoding="utf-8")
        self.window.current.search.set("500ml 6%")
        self.new_drinks += [{"name": "Heineken", "type": "beer", "abv": "5", "units": "pint 568"}, None]
        self.window.current.new_drink()
        self.assertEqual(self.offered[0]["name"], "")  # a custom drink isn't a name
        self.assertIn("already in the list", self.messages[0])
        self.assertEqual(self.sources.read_text(encoding="utf-8"), before)


class ShortScreenTest(unittest.TestCase):
    """On a screen too short for the window, it stops at the screen's bottom and nothing is cut off:
    the drink list shrinks to keep Add drink in view, and the estimate side scrolls."""

    def test_window_fits_and_everything_can_be_reached(self):
        state = Path(tempfile.mkdtemp()) / "state.json"
        now = datetime.now().astimezone()
        log = [{"time": (now - timedelta(minutes=30 * i)).isoformat(), "name": "Test Lager", "ml": 568,
                "abv": 5.0, "count": 1, "food": False} for i in range(6)]
        app.save_state({"profile": {"sex": "male", "age": 19, "weight": 80}, "log": log}, state)
        with mock.patch.object(app, "work_area", lambda root: 640):  # e.g. a 1280x720 screen less the taskbar
            try:
                w = app.App(state, catalogue=[])
            except tk.TclError as e:
                self.skipTest(f"no display: {e}")
        self.addCleanup(w.destroy)
        for _ in range(5):
            w.update()
        s, right = w.current, w.current.right
        self.assertLessEqual(w.winfo_height(), 600)
        bottom = w.winfo_rooty() + w.winfo_height()
        self.assertLessEqual(s.add_button.winfo_rooty() + s.add_button.winfo_height(), bottom)
        self.assertTrue(right.bar.winfo_ismapped())
        self.assertEqual(float(str(right.canvas["scrollregion"]).split()[3]), right.body.winfo_reqheight())
        right.canvas.yview_moveto(1)
        w.update()
        clear = s.tree.master.winfo_children()[-1].winfo_children()[-1]  # the log's last button
        self.assertEqual(clear["text"], "Clear all")
        self.assertLessEqual(clear.winfo_rooty() + clear.winfo_height(),
                             right.canvas.winfo_rooty() + right.canvas.winfo_height())


class AppSmokeTest(unittest.TestCase):
    def setUp(self):
        try:
            self.window = app.App(Path(tempfile.mkdtemp()) / "state.json", catalogue=[
                {"name": "Test Lager", "type": "beer", "abv": 5.0, "pour": False,
                 "units": [{"label": "can/bottle", "ml": 330}, {"label": "pint", "ml": 568}]},
                {"name": "Test Gin", "type": "spirit", "abv": 40.0, "pour": True,
                 "units": [{"label": "shot", "ml": 15}, {"label": "double", "ml": 30},
                           {"label": "family", "ml": 37.5}]},
            ])
        except tk.TclError as e:
            self.skipTest(f"no display: {e}")
        self.window.withdraw()
        self.messages = []
        for kind in ("showerror", "showinfo", "showwarning"):
            patcher = mock.patch.object(app.messagebox, kind, lambda title, text, **_: self.messages.append(text))
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self.window.destroy()

    def test_profile_then_drink_gives_an_estimate(self):
        w = self.window
        self.assertEqual(w.current.now_label["text"], "--")
        w.weight.set("80")
        w.age.set("35")
        w.height.set("180")
        w.save_profile()
        self.assertIn("Watson", w.r_label["text"])
        self.assertEqual(w.current.now_label["text"], "0.000%")

        w.current.listbox.selection_set(0)
        w.current._show_serve()
        w.current.qty.set("2")
        w.current.when.set("30 min ago")
        w.current.add_drink()
        self.assertEqual(len(w.data["log"]), 1)
        self.assertEqual(len(w.current.tree.get_children()), 1)
        self.assertRegex(w.current.now_label["text"], r"^0\.0\d\d% now$")
        self.assertNotEqual(w.current.now_label["text"], "0.000% now")
        self.assertGreater(len(w.current.chart.find_all()), 3)

        saved = app.load_state(w.state_path)
        self.assertEqual(saved["profile"]["weight"], 80)
        self.assertEqual(saved["log"][0]["count"], 2)

    def test_slider_reads_the_estimate_at_a_time_on_the_chart(self):
        w, s = self.window, self.window.current
        w.weight.set("80")
        w.save_profile()
        self.assertFalse(s.probe_row.winfo_ismapped() or s.probe_row.winfo_manager())  # no chart yet
        s.search.set("568ml 5%")
        s.when.set("1h ago")
        s.add_drink()
        self.assertEqual(s.probe_row.winfo_manager(), "pack")
        self.assertIsNone(s.probe)  # not touched: it sits on now
        now_bac = s.now_label["text"].split("%")[0]
        self.assertTrue(s.probe_label["text"].split(": ", 1)[1].startswith(now_bac + "%"), s.probe_label["text"])
        self.assertIn("Now for a lighter drinker: light drinker ", s.detail_label["text"])
        self.assertEqual(s.legend_label["text"], "Bold line: you, a moderate drinker. Faint: light above, heavy and very heavy below.")
        series, light = s._estimate.own, s._estimate.by_level["light"]
        self.assertLessEqual(app.bac.bac_at(series, series[30][0]), app.bac.bac_at(light, series[30][0]))

        s._probe_moved("30")  # what dragging the slider to 30 minutes in does
        t = series[0][0] + 30 * app.bac.MINUTE
        self.assertEqual(s.probe, t)
        b = app.bac.bac_at(series, t)
        self.assertEqual(s.probe_label["text"], f"At {app.bac.fmt(t)}: {b:.3f}%  (light drinker "
                         f"{app.bac.bac_at(light, t):.3f}%)")
        self.assertEqual(len(s.chart.find_withtag("probe")), 2)
        s.refresh()  # the minute tick keeps the picked time
        self.assertEqual(s.probe, t)
        self.assertTrue(s.probe_label["text"].startswith(f"At {app.bac.fmt(t)}:"))
        self.assertAlmostEqual(float(s.probe_scale.get()), 30)

    def test_slider_roadside_check_and_back_to_now(self):
        w, s = self.window, self.window.current
        w.weight.set("80")
        w.age.set("35")
        w.save_profile()
        s.search.set("568ml 5%")
        s.when.set("1h ago")
        s.add_drink()
        # On now: no second roadside check, and nothing to go back to.
        self.assertEqual(s.probe_roadside_headline.winfo_manager(), "")
        self.assertTrue(s.probe_reset.instate(["disabled"]))

        s._probe_moved("0")  # the first drink's start: nothing absorbed yet
        t0 = s._estimate.own[0][0]
        self.assertEqual(s.probe_roadside_headline.winfo_manager(), "pack")
        self.assertEqual(s.probe_roadside_headline["text"], f"Stopped at {app.bac.fmt(t0)}: No alcohol: free to go.")
        self.assertEqual(s.probe_roadside_details.winfo_manager(), "")  # free to go has no details
        self.assertFalse(s.probe_reset.instate(["disabled"]))
        peak_t = max(s._estimate.own, key=lambda p: p[1])[0]
        s._probe_moved(str((peak_t - t0) / app.bac.MINUTE))
        stop = app.roadside.check(app.bac.bac_at(s._estimate.own, peak_t), 35)
        self.assertEqual(s.probe_roadside_headline["text"], f"Stopped at {app.bac.fmt(peak_t)}: {stop.headline}")
        self.assertEqual(s.probe_roadside_details["text"], "\n".join(stop.details))

        w.roadside_on.set(False)
        w._roadside_changed()  # turning the roadside check off hides both
        self.assertEqual(s.probe_roadside_headline.winfo_manager(), "")
        self.assertEqual(s.roadside_headline.winfo_manager(), "")
        w.roadside_on.set(True)
        w._roadside_changed()
        self.assertEqual(s.probe_roadside_headline.winfo_manager(), "pack")

        s.reset_probe()
        self.assertIsNone(s.probe)
        self.assertEqual(s.probe_roadside_headline.winfo_manager(), "")
        self.assertTrue(s.probe_reset.instate(["disabled"]))
        now_bac = s.now_label["text"].split("%")[0]
        self.assertTrue(s.probe_label["text"].split(": ", 1)[1].startswith(now_bac + "%"), s.probe_label["text"])
        self.assertEqual(w.plan.probe_reset["text"], "Back to peak")

    def test_custom_drink_and_remove(self):
        w = self.window
        w.weight.set("70")
        w.save_profile()
        w.current.search.set("500ml 6%")
        w.current.add_drink()
        self.assertEqual(w.data["log"][0]["name"], "Custom 6%")
        self.assertEqual(w.data["log"][0]["ml"], 500)
        w.current.tree.selection_set("0")
        w.current.remove_selected()
        self.assertEqual(w.data["log"], [])

    def add_custom(self, text, qty="1", when="now"):
        w = self.window
        before = len(w.data["log"])
        self.messages.clear()
        w.current.search.set(text)
        w.current.qty.set(qty)
        w.current.when.set(when)
        w.current.add_drink()
        return len(w.data["log"]) - before

    def test_rejects_impossible_drinks_with_a_message(self):
        w = self.window
        w.weight.set("80")
        w.save_profile()
        for text, qty, when in (("500ml 150%", "1", "now"), ("0ml 5%", "1", "now"), ("330ml 5%", "25", "now"),
                                ("330ml 5%", "1", "25 hours ago")):
            self.assertEqual(self.add_custom(text, qty, when), 0, (text, qty, when))
            self.assertEqual(len(self.messages), 1, (text, qty, when))
        self.assertIn("more than 24 hours ago", self.messages[0])
        self.assertEqual(self.add_custom("330ml 5%", "24", "23 hours ago"), 1)

    def test_rejects_ages_outside_adult_range(self):
        w = self.window
        w.weight.set("80")
        w.height.set("180")
        for age in ("-5", "0", "400"):
            self.messages.clear()
            w.age.set(age)
            w.save_profile()
            self.assertEqual(len(self.messages), 1, age)
            self.assertNotIn("age", w.data["profile"])
        w.age.set("35")
        w.save_profile()
        self.assertEqual(w.data["profile"]["age"], 35)

    def test_drinker_level_is_saved_and_guided_by_sex(self):
        w = self.window
        self.assertEqual(w.drinker.get(), "moderate")
        self.assertIn("NZ's low-risk limit for men", w.drinker_guide["text"])
        w.sex.set("female")
        self.assertIn("moderate 5 to 10 (NZ's low-risk limit for women)", w.drinker_guide["text"])
        w.weight.set("60")
        w.drinker.set("heavy")
        w.save_profile()
        self.assertEqual(w.data["profile"]["drinker"], "heavy")
        self.add_custom("330ml 5%", when="1h ago")
        self.assertIn("as a heavy drinker", w.current.detail_label["text"])
        self.assertEqual(w.current.legend_label["text"],
                         "Bold line: you, a heavy drinker. Faint: light and moderate above, very heavy below.")

    def test_lines_are_hidden_from_the_profile_except_your_own(self):
        w = self.window
        w.weight.set("80")
        w.drinker.set("heavy")
        self.assertTrue(w.line_boxes["heavy"].instate(["disabled"]))  # follows the form before it's saved
        self.assertFalse(w.line_boxes["light"].instate(["disabled"]))
        w.save_profile()
        self.add_custom("568ml 5%", when="1h ago")
        s = w.current
        long_end = s._chart[1]
        w.line_shown["light"].set(False)
        self.assertEqual(w.data["chart_hidden"], [])  # nothing changes until the profile is saved
        w.refresh()  # and the minute tick leaves the form alone
        self.assertFalse(w.line_shown["light"].get())
        w.save_profile()
        self.assertEqual(w.data["chart_hidden"], ["light"])
        self.assertEqual(app.load_state(w.state_path)["chart_hidden"], ["light"])
        self.assertLess(s._chart[1], long_end)  # the chart now ends when the moderate drinker is back to zero
        self.assertEqual(s.legend_label["text"],
                         "Bold line: you, a heavy drinker. Faint: moderate above, very heavy below.")
        w.plan.search.set("568ml 5%")
        w.plan.when.set("in 2h")
        w.plan.add_drink()
        self.assertNotIn("light", w.plan.legend_label["text"])  # the plan tab's chart follows

        w.drinker.set("light")  # picking a level ticks and locks its box
        self.assertTrue(w.line_shown["light"].get())
        self.assertTrue(w.line_boxes["light"].instate(["disabled"]))
        self.assertFalse(w.line_boxes["heavy"].instate(["disabled"]))
        w.drinker.set("heavy")  # and a box that's no longer yours goes back to its saved setting
        self.assertFalse(w.line_shown["light"].get())
        self.assertFalse(w.line_boxes["light"].instate(["disabled"]))
        self.assertFalse(any(hasattr(x, "line_boxes") for x in w.sessions))  # no longer under the charts

    def test_log_selection_survives_the_minute_refresh(self):
        w = self.window
        w.weight.set("80")
        w.save_profile()
        self.add_custom("330ml 5%", when="2h ago")
        self.add_custom("330ml 5%", when="1h ago")
        w.current.tree.selection_set("1")
        w.refresh()
        self.assertEqual(w.current.tree.selection(), ("1",))

    def test_second_window_on_the_same_data_is_refused(self):
        with self.assertRaises(app.AlreadyOpen):
            app.App(self.window.state_path, catalogue=self.window.catalogue)
        self.window.destroy()  # closing the first window frees the data for the next one
        again = app.App(self.window.state_path, catalogue=self.window.catalogue)
        again.withdraw()
        self.window = again  # so tearDown closes it

    def test_main_explains_instead_of_opening_a_second_window(self):
        with mock.patch.object(app, "App", side_effect=app.AlreadyOpen("already open")):
            self.assertEqual(app.main(), 1)
        self.assertEqual(self.messages, ["already open"])

    def test_qty_suggests_a_spread_and_logs_it(self):
        w = self.window
        w.weight.set("80")
        w.save_profile()
        self.assertEqual(str(w.current.over_entry["state"]), "disabled")
        w.current.qty.set("4")
        self.assertEqual((str(w.current.over_entry["state"]), w.current.over.get()), ("normal", "1h30m"))
        self.assertEqual(self.add_custom("330ml 5%", qty="4", when="2h ago"), 1)
        e = w.data["log"][-1]
        self.assertEqual((e["count"], e["spread_minutes"]), (4, 90))
        self.assertIn("over 1h30m", w.current.tree.item("0")["values"][1])
        self.assertEqual(w.current.over.get(), "")  # back to qty 1

    def test_spread_running_past_now_is_refused(self):
        w = self.window
        w.weight.set("80")
        w.save_profile()
        w.current._over_typed = True
        w.current.over.set("3h")
        self.assertEqual(self.add_custom("330ml 5%", qty="4", when="1h ago"), 0)
        self.assertIn("after now", self.messages[0])
        w.current.over.set("soon")
        self.assertEqual(self.add_custom("330ml 5%", qty="4", when="1h ago"), 0)
        self.assertIn("how long", self.messages[0])

    def test_meal_is_per_drink_and_can_be_changed_later(self):
        w = self.window
        w.weight.set("80")
        w.save_profile()
        w.current.food.set(True)
        self.add_custom("330ml 5%", when="2h ago")
        w.current.food.set(False)
        self.add_custom("330ml 5%", when="1h ago")
        self.assertEqual([e["food"] for e in w.data["log"]], [True, False])
        self.assertTrue(w.current.tree.item("0")["values"][1].endswith(", with a meal"))
        w.current.tree.selection_set("1")
        w.current.toggle_meal()
        self.assertEqual([e["food"] for e in app.load_state(w.state_path)["log"]], [True, True])

    def test_warns_when_saved_data_was_unreadable(self):
        path = Path(tempfile.mkdtemp()) / "state.json"
        path.write_text("not json", encoding="utf-8")
        other = app.App(path, catalogue=self.window.catalogue)
        other.withdraw()
        deadline = time.monotonic() + 2
        while not self.messages and time.monotonic() < deadline:
            other.update()
        other.destroy()
        self.assertTrue(self.messages and "couldn't be read" in self.messages[0], self.messages)

    def pick(self, name):
        w = self.window
        w.current.search.set(name)
        w.current.listbox.selection_set(0)
        w.current._show_serve()

    def test_choosing_a_unit_or_other_amount(self):
        w = self.window
        self.pick("lager")
        self.assertEqual(list(w.current.unit_pick["values"]), ["can/bottle (330 ml)", "pint (568 ml)", app.OTHER])
        self.assertEqual(str(w.current.other_entry["state"]), "disabled")
        w.current.unit_pick.current(1)
        w.current._unit_changed()
        w.current.add_drink()
        self.assertEqual((w.data["log"][-1]["unit"], w.data["log"][-1]["ml"]), ("pint", 568))
        self.assertEqual(w.current.tree.item("0")["values"][1], "Test Lager, pint (568 ml)")

        w.current.unit_pick.current(2)
        w.current._unit_changed()
        self.assertEqual(str(w.current.other_entry["state"]), "normal")
        w.current.other_ml.set("400")
        w.current.add_drink()
        self.assertEqual((w.data["log"][-1]["unit"], w.data["log"][-1]["ml"]), ("other", 400))

    def test_default_serve_is_picked_first_and_remembered(self):
        w = self.window
        self.pick("lager")
        self.assertEqual(w.current.unit.get(), "can/bottle (330 ml)")  # no default: the first unit
        self.assertEqual(w.current.default_button["text"], "☆ Make this my default beer serve")
        w.current.unit_pick.current(1)
        w.current._unit_changed()
        w.current.default_button.invoke()
        self.assertEqual(w.data["default_serves"], {"beer": 568})
        self.assertEqual(app.load_state(w.state_path)["default_serves"], {"beer": 568})
        self.assertEqual(w.current.default_button["text"], "★ Default beer serve (click to unset)")

        for s in w.sessions:  # both tabs now start a beer on a pint
            s.search.set("")
            s.search.set("lager")
            s.listbox.selection_set(0)
            s._show_serve()
            self.assertEqual(s.unit.get(), "pint (568 ml)")
        w.current.unit_pick.current(2)  # other amount can't be a default
        w.current._unit_changed()
        self.assertEqual(str(w.current.default_button["state"]), "disabled")

        w.current.unit_pick.current(1)
        w.current._unit_changed()
        w.current.default_button.invoke()  # unset
        self.assertEqual(w.data["default_serves"], {})
        self.pick("gin")  # spirits are poured: no default serve
        self.assertFalse(w.current.default_button.winfo_manager())

    def test_publish_shows_what_will_go_then_publishes(self):
        w = self.window
        asked = []
        changes = {"Test Lager": ({"manual": "5.2"}, True)}
        stale = [{"number": 14, "url": "u", "headRefName": "chore/data-2026-11-04"}]
        with mock.patch.object(app.publish, "local_changes", return_value=changes),                 mock.patch.object(app.publish, "stale_prs", return_value=stale),                 mock.patch.object(app.publish, "publish", return_value=("https://example.test/pull/15", True)) as push,                 mock.patch.object(app.messagebox, "askyesno", lambda title, text, **_: asked.append(text) or True),                 mock.patch.object(app.webbrowser, "open") as browse:
            w.publish_list()
        self.assertIn("• Test Lager: ABV set to 5.2%", asked[0])
        self.assertIn("Still open from an earlier day: #14 (2026-11-04)", asked[0])
        push.assert_called_once_with(changes)
        self.assertIn("https://example.test/pull/15", asked[1])
        browse.assert_called_once_with("https://example.test/pull/15")

    def test_publish_with_nothing_changed_or_declined_pushes_nothing(self):
        w = self.window
        with mock.patch.object(app.publish, "local_changes", return_value={}),                 mock.patch.object(app.publish, "publish") as push:
            w.publish_list()
        self.assertIn("Nothing to publish", self.messages[-1])
        with mock.patch.object(app.publish, "local_changes", return_value={"A": ({"manual": "5"}, True)}),                 mock.patch.object(app.publish, "stale_prs", return_value=[]),                 mock.patch.object(app.messagebox, "askyesno", return_value=False),                 mock.patch.object(app.publish, "publish") as push:
            w.publish_list()
        push.assert_not_called()

    def test_favourites_are_pinned_and_remembered(self):
        w = self.window
        self.assertEqual(str(w.current.fav_button["state"]), "disabled")
        self.pick("gin")
        self.assertEqual(w.current.fav_button["text"], "☆ Pin as favourite")
        w.current.fav_button.invoke()
        self.assertEqual(w.data["favourites"], ["Test Gin"])
        self.assertEqual(w.current.fav_button["text"], "★ Unpin favourite")
        self.assertEqual(w.current._selected()["name"], "Test Gin")  # still selected after re-listing

        w.current.search.set("")
        self.assertEqual(w.current.listbox.get(0, "end"), ("★ Test Gin  (40%)", "Test Lager  (5%)"))

        self.assertEqual(app.load_state(w.state_path)["favourites"], ["Test Gin"])

        self.pick("gin")
        w.current.fav_button.invoke()
        w.current.search.set("")
        self.assertEqual(w.data["favourites"], [])
        self.assertEqual(w.current.listbox.get(0), "Test Lager  (5%)")

    def test_type_filter_narrows_the_list_and_keeps_the_search(self):
        w = self.window
        w.current.kind.set("spirit")
        w.current._filter()
        self.assertEqual(w.current.listbox.get(0, "end"), ("Test Gin  (40%)",))
        w.current.search.set("lager")
        self.assertEqual(w.current.listbox.size(), 0)
        w.current.kind.set("")
        w.current._filter()
        self.assertEqual(w.current.listbox.get(0, "end"), ("Test Lager  (5%)",))
        self.assertEqual(w.plan.listbox.size(), 2)  # each tab filters on its own

    def test_roadside_check_is_on_by_default_and_follows_the_bac(self):
        w = self.window
        self.assertTrue(w.roadside_on.get())
        self.assertFalse(w.current.roadside_headline.winfo_manager())  # no profile yet: nothing to say
        w.weight.set("80")
        w.age.set("35")
        w.save_profile()
        self.assertEqual(w.current.roadside_headline["text"], "No alcohol: free to go.")
        self.add_custom("1000ml 40%", when="1h ago")  # a litre of spirits: well over 80 mg
        self.assertTrue(w.current.roadside_headline["text"].startswith("Court:"))
        self.assertIn("28 days", w.current.roadside_details["text"])
        self.assertIn("Not legal advice", w.current.roadside_details["text"])

    def test_roadside_check_can_be_turned_off_and_stays_off(self):
        w = self.window
        w.weight.set("80")
        w.save_profile()
        w.roadside_on.set(False)
        w._roadside_changed()
        self.assertFalse(w.current.roadside_headline.winfo_manager())
        self.assertFalse(app.load_state(w.state_path)["roadside_check"])

    def test_plan_is_a_separate_session(self):
        w, p = self.window, self.window.plan
        w.weight.set("80")
        w.age.set("35")
        w.save_profile()
        self.assertEqual(p.now_label["text"], "--")
        p.search.set("500ml 5%")
        p.qty.set("2")
        p.when.set("tomorrow 9pm")
        p.add_drink()
        self.assertEqual(self.messages, [])
        self.assertEqual((len(w.data["plan"]), w.data["log"]), (1, []))
        self.assertTrue(p.now_label["text"].startswith("Peak 0.0"), p.now_label["text"])
        self.assertTrue(p.legal_label["text"].startswith("Legal to drive again from about"))
        self.assertEqual(p.when.get(), "tomorrow 9pm")  # kept for the next planned drink
        self.assertEqual(w.current.now_label["text"], "0.000%")  # the plan isn't drunk yet
        self.assertEqual(w.current.legal_label["text"], "")
        self.assertEqual(w.current.tree.get_children(), ())

        plan_estimate = p.detail_label["text"]
        self.add_custom("500ml 5%", when="1h ago")
        self.assertEqual(len(w.data["plan"]), 1)
        self.assertEqual(p.detail_label["text"], plan_estimate)  # tonight's drinks don't join the plan
        self.assertTrue(w.current.legal_label["text"].startswith("Legal to drive"))
        saved = app.load_state(w.state_path)
        self.assertEqual((len(saved["log"]), len(saved["plan"])), (1, 1))

    def test_plan_times_run_forward(self):
        w, p = self.window, self.window.plan
        w.weight.set("80")
        w.save_profile()
        p.search.set("330ml 5%")
        p.qty.set("4")
        p.when.set("in 1h")  # the last of these is hours from now: fine for a plan
        p.add_drink()
        self.assertEqual(len(w.data["plan"]), 1)
        p.when.set("in 200h")
        p.add_drink()
        self.assertIn("more than 7 days", self.messages[0])
        self.assertEqual(len(w.data["plan"]), 1)

    def test_edit_saves_over_the_drink(self):
        w, s = self.window, self.window.current
        w.weight.set("80")
        w.save_profile()
        self.pick("lager")
        s.unit_pick.current(1)
        s._unit_changed()
        s.when.set("2h ago")
        s.add_drink()
        self.add_custom("330ml 5%", when="1h ago")
        w.data["log"][0]["abv"] = 4.0  # logged before an ABV correction: editing keeps it
        before = dict(w.data["log"][0])

        s.tree.selection_set("0")
        s.edit_selected()
        self.assertEqual((s.add_box["text"], s.add_button["text"]), ("Edit a drink", "Save changes"))
        self.assertEqual((s._selected()["name"], s.unit.get()), ("Test Lager", "pint (568 ml)"))
        self.assertEqual(s.when.get(), app.entry_time(before).strftime("%H:%M"))
        s.add_drink()
        self.assertEqual(w.data["log"][0], before)  # saved unchanged, not added again
        self.assertEqual(len(w.data["log"]), 2)

        s.tree.selection_set("0")
        s.edit_selected()
        s.qty.set("2")
        s.over.set("30 min")
        s.food.set(True)
        s.add_drink()
        self.assertEqual(self.messages, [])
        e = app.load_state(w.state_path)["log"][0]
        self.assertEqual((e["count"], e["spread_minutes"], e["food"], e["unit"], e["abv"]), (2, 30, True, "pint", 4.0))
        self.assertEqual(len(w.data["log"]), 2)
        self.assertEqual((s.add_box["text"], s.add_button["text"], s.qty.get()), ("Add a drink", "Add drink", "1"))

    def test_edit_reads_back_pours_custom_drinks_and_plan_days(self):
        w = self.window
        w.weight.set("80")
        w.save_profile()
        self.pick("gin")
        w.current.spirit_ml.set("45")
        w.current.mixer_ml.set("150")
        w.current.add_drink()
        self.add_custom("500ml 6%", qty="3", when="2h ago")
        w.plan.search.set("440ml 7%")
        w.plan.when.set("tomorrow 9pm")
        w.plan.add_drink()
        for s, row in ((w.current, "0"), (w.current, "1"), (w.plan, "0")):
            before = [dict(e) for e in s.entries]
            s.tree.selection_set(row)
            s.edit_selected()
            s.add_drink()
            self.assertEqual(s.entries, before, (row, s.when.get()))
        self.assertEqual(self.messages, [])
        self.assertRegex(w.plan.when.get(), r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) 21:00$")

    def test_cancel_or_remove_ends_an_edit(self):
        w, s = self.window, self.window.current
        w.weight.set("80")
        w.save_profile()
        s.edit_selected()
        self.assertIn("Select one", self.messages[0])
        self.add_custom("330ml 5%", when="1h ago")
        before = dict(w.data["log"][0])
        s.tree.selection_set("0")
        s.edit_selected()
        s.cancel_edit()
        self.assertEqual((s.editing, s.add_button["text"]), (None, "Add drink"))
        self.assertEqual(w.data["log"], [before])
        s.tree.selection_set("0")
        s.edit_selected()
        s.remove_selected()
        self.assertEqual((s.editing, w.data["log"]), (None, []))

    def test_spirit_pour_counts_only_the_spirit(self):
        w = self.window
        self.pick("gin")
        self.assertTrue(w.current.pour_row.winfo_manager())
        self.assertFalse(w.current.unit_row.winfo_manager())
        self.assertEqual(w.current.spirit_ml.get(), "15")
        self.assertEqual([b["text"] for b in w.current.quick.winfo_children()], ["shot 15", "double 30", "family 37.5"])
        w.current.quick.winfo_children()[2].invoke()
        self.assertEqual(w.current.spirit_ml.get(), "37.5")
        w.current.spirit_ml.set("45")
        w.current.mixer_ml.set("150")
        w.current.add_drink()
        e = w.data["log"][-1]
        self.assertEqual((e["unit"], e["ml"], e["mixer"]), ("poured", 45, 150))
        self.assertAlmostEqual(app.entry_grams(e), 45 * 0.40 * 0.789)
        self.assertEqual(w.current.tree.item("0")["values"][1], "Test Gin, 45 ml + 150 ml mixer")

    def test_default_pour_fills_spirit_and_mixer_and_is_remembered(self):
        w, s = self.window, self.window.current
        self.pick("gin")
        self.assertEqual((s.spirit_ml.get(), s.pour_button["text"]), ("15", "☆ Make this my default pour"))
        s.spirit_ml.set("30")
        s.mixer_ml.set("200")
        s.pour_button.invoke()
        self.assertEqual(w.data["default_pour"], {"ml": 30, "mixer": 200})
        self.assertEqual(app.load_state(w.state_path)["default_pour"], {"ml": 30, "mixer": 200})
        self.assertEqual(s.pour_button["text"], "★ Default pour (click to unset)")
        s.mixer_ml.set("150")  # no longer the default pour
        self.assertEqual(s.pour_button["text"], "☆ Make this my default pour")
        s.spirit_ml.set("lots")  # not an amount: can't be a default
        self.assertEqual(str(s.pour_button["state"]), "disabled")

        for tab in w.sessions:  # both tabs now start a spirit on the default pour
            tab.search.set("")
            tab.search.set("gin")
            tab.listbox.selection_set(0)
            tab._show_serve()
            self.assertEqual((tab.spirit_ml.get(), tab.mixer_ml.get()), ("30", "200"))
            self.assertEqual(tab.pour_button["text"], "★ Default pour (click to unset)")
        s.add_drink()
        self.assertEqual((w.data["log"][-1]["ml"], w.data["log"][-1]["mixer"]), (30, 200))

        s.pour_button.invoke()  # unset
        self.assertIsNone(w.data["default_pour"])
        self.assertEqual(w.plan.pour_button["text"], "☆ Make this my default pour")
        s.search.set("")
        self.pick("gin")
        self.assertEqual(s.spirit_ml.get(), "15")  # back to the drink's first unit


if __name__ == "__main__":
    unittest.main()
