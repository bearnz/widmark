"""The phone app (mobile/widmark_mobile), driven on Toga's dummy backend: no phone or window.

Skipped unless toga and toga-dummy are installed. Run them with `android test`, or:

    uv run --no-project --python 3.12 --with toga-core==0.6.0 --with toga-dummy==0.6.0 python -m unittest tests.test_mobile
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ["TOGA_BACKEND"] = "toga_dummy"
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "mobile"), str(ROOT / "src")]  # android test runs with --no-project
try:
    import toga  # noqa: F401
    import toga_dummy  # noqa: F401
except ImportError:
    toga = None
else:
    from widmark_mobile import app as mobile

from widmark import bac, logbook, roadside

NOW = datetime(2026, 12, 5, 23, 0).astimezone()
CATALOGUE = [
    {"name": "Test Lager", "type": "beer", "abv": 5.0, "pour": False,
     "units": [{"label": "can/bottle", "ml": 330}, {"label": "pint", "ml": 568}]},
    {"name": "Test Gin", "type": "spirit", "abv": 40.0, "pour": True,
     "units": [{"label": "shot", "ml": 15}, {"label": "double", "ml": 30}]},
    {"name": "Mystery Ale", "type": "beer", "abv": None, "pour": False, "units": [{"label": "can", "ml": 330}]},
]
PROFILE = {"sex": "male", "age": 35.0, "weight": 80.0, "height": 180.0}


def flat(text):
    """text with the app's wrapping undone."""
    return " ".join(text.split())


def colour(text):
    """A colour as Toga keeps it in a style."""
    return toga.Box(background_color=text).style.background_color


@unittest.skipIf(toga is None, "needs toga-core and toga-dummy (android test)")
class MobileTest(unittest.TestCase):
    def start(self, state=None, catalogue=CATALOGUE):
        """Open the app on a fresh state.json holding `state`; dialogs land in self.told."""
        self.state = Path(tempfile.mkdtemp()) / "state.json"
        if state is not None:
            logbook.save_state(state, self.state)
        clock = mock.patch.object(bac, "now_local", lambda: NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.app = mobile.Widmark(formal_name="Widmark", app_id="nz.bearnz.widmark_mobile",
                                  state_path=self.state, catalogue=catalogue)
        self.told = []

        async def tell(title, text, error=False):
            self.told.append(text)
        self.app.tell = tell
        return self.app

    def run_async(self, coroutine):
        return self.app.loop.run_until_complete(coroutine)

    def saved(self):
        return json.loads(self.state.read_text(encoding="utf-8"))

    def button(self, row, icon):
        """The button showing icon on a drink in the log (row 0 is the newest)."""
        buttons = self.app.tonight.log_box.children[row].children[2].children
        return next(b for b in buttons if b.text == icon)

    def add(self, drink, **form):
        """Fill in step 2 of Add a drink for `drink` (a name, or a custom search) and press Add."""
        listed = next((d for d in CATALOGUE if d["name"] == drink), None)
        self.app.serve.open(listed, "" if listed else drink)
        for name, value in form.items():
            getattr(self.app.serve, name).value = value
        self.run_async(self.app.serve.add(None))

    def test_first_run_asks_for_a_profile_then_estimates(self):
        app = self.start()
        self.assertEqual(app.tabs.current_tab.text, "Profile")
        self.assertEqual(app.tonight.headline.text, "--")
        app.profile.weight.value = 80
        app.profile.age.value = 35
        self.run_async(app.profile.save(None))
        self.assertEqual(self.saved()["profile"], {"sex": "male", "age": 35.0, "weight": 80.0, "height": None,
                                                 "drinker": "moderate"})
        self.assertEqual(app.tabs.current_tab.text, "Tonight")
        self.assertEqual(app.tonight.headline.text, "0.000%")
        self.assertIn("default for sex", app.profile.r_label.text)

    def test_drinker_level_is_saved_and_guided_by_sex(self):
        app = self.start()
        self.assertEqual(app.profile.drinker.value, "moderate")
        self.assertIn("low-risk limit for men", flat(app.profile.drinker_guide.text))
        app.profile.sex.value = "female"
        self.assertIn("moderate 5 to 10 (NZ's low-risk limit for women)", flat(app.profile.drinker_guide.text))
        app.profile.weight.value = 60
        app.profile.drinker.value = "heavy"
        self.run_async(app.profile.save(None))
        self.assertEqual(self.saved()["profile"]["drinker"], "heavy")
        self.add("Test Lager", unit="pint (568 ml)", when="1h ago")
        self.assertIn("as a heavy drinker", flat(app.tonight.details.text))
        self.assertEqual(flat(app.tonight.legend.text),
                         "Bold line: you, a heavy drinker. Faint: light and moderate above, very heavy below.")

    def test_lines_are_hidden_from_the_profile_except_your_own(self):
        app = self.start({"profile": {**PROFILE, "drinker": "heavy"}})
        self.add("Test Lager", unit="pint (568 ml)", when="1h ago")
        t, profile = app.tonight, app.profile
        switches = profile.line_switches
        self.assertFalse(switches["heavy"].enabled)
        self.assertTrue(switches["light"].enabled and switches["light"].value)
        long_end = t.span[1]
        switches["light"].value = False
        self.assertEqual(self.saved()["chart_hidden"], [])  # nothing changes until the profile is saved
        self.run_async(profile.save(None))
        self.assertEqual(self.saved()["chart_hidden"], ["light"])
        self.assertLess(t.span[1], long_end)
        self.assertEqual(flat(t.legend.text),
                         "Bold line: you, a heavy drinker. Faint: moderate above, very heavy below.")
        app.refresh()  # the minute tick leaves the form alone
        self.assertFalse(switches["light"].value)

        profile.drinker.value = "light"  # picking a level locks its line on
        self.assertTrue(switches["light"].value)
        self.assertFalse(switches["light"].enabled)
        self.assertTrue(switches["heavy"].enabled and switches["heavy"].value)
        profile.drinker.value = "heavy"  # and a line that's no longer yours goes back to its saved setting
        self.assertFalse(switches["light"].value)
        self.assertTrue(switches["light"].enabled)
        self.assertNotIn("Lines", flat(" ".join(getattr(w, "text", "") for w in t.probe_box.children)))  # moved to Profile

    def test_a_bad_profile_is_explained_and_not_saved(self):
        app = self.start()
        app.profile.weight.value = 80
        app.profile.age.value = 16
        self.run_async(app.profile.save(None))
        self.assertIn("Age must be between 18 and 120.", self.told[0])
        self.assertFalse(self.state.exists())

    def test_logging_a_pint_gives_the_same_estimate_as_logbook(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Lager", unit="pint (568 ml)", when="30 min ago")
        log = self.saved()["log"]
        self.assertEqual([(e["name"], e["unit"], e["ml"]) for e in log], [("Test Lager", "pint", 568)])
        s = logbook.summarise(PROFILE, log, NOW)
        self.assertEqual(app.tonight.headline.text, s.headline)
        self.assertEqual(app.tonight.legal.text, app.tonight.until(s.legal_time, NOW)[0])
        rows = [[label.text for label in row.children] for row in app.tonight.lighter_rows
                if row.style.display != "none"]
        self.assertEqual([r[:2] for r in rows], [[x.level.capitalize(), f"{x.bac:.3f}%"] for x in s.lighter])
        self.assertIn("Roadside", app.tonight.roadside_on.text)
        self.assertNotEqual(app.tonight.stop_headline.style.display, "none")
        self.assertEqual(app.tonight.chart_tile.style.display, "pack")
        self.assertEqual(len(app.tonight.log_box.children), 1)

    def test_a_listed_drink_starts_on_the_default_serve_which_can_be_set(self):
        app = self.start({"profile": PROFILE})
        app.serve.open(CATALOGUE[0], "")
        self.assertEqual(app.serve.unit.value, "can/bottle (330 ml)")
        app.serve.unit.value = "pint (568 ml)"
        app.serve.toggle_default_serve(None)
        self.assertEqual(self.saved()["default_serves"], {"beer": 568})
        app.serve.open(CATALOGUE[0], "")
        self.assertEqual(app.serve.unit.value, "pint (568 ml)")
        self.assertIn("★ Default beer serve", app.serve.default_serve.text)

    def test_other_amount_and_spirit_pours(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Lager", unit=logbook.OTHER, other_ml="400")
        app.serve.open(CATALOGUE[1], "")
        self.assertEqual(app.serve.spirit_ml.value, "15")  # its first unit, with no default pour yet
        app.serve.spirit_ml.value, app.serve.mixer_ml.value = "30", "150"
        app.serve.toggle_default_pour(None)
        self.assertEqual(self.saved()["default_pour"], {"ml": 30, "mixer": 150})
        self.run_async(app.serve.add(None))
        log = self.saved()["log"]
        self.assertEqual([(e["unit"], e["ml"], e.get("mixer")) for e in log],
                         [("other", 400, None), ("poured", 30, 150)])
        app.serve.open(CATALOGUE[1], "")
        self.assertEqual((app.serve.spirit_ml.value, app.serve.mixer_ml.value), ("30", "150"))

    def test_custom_drink_from_the_search(self):
        app = self.start({"profile": PROFILE})
        app.picker.open()
        app.picker.search.value = "500ml 6%"
        app.picker.filter()
        self.assertEqual(app.picker.custom.style.display, "pack")
        self.assertIn("500 ml at 6%", app.picker.custom.text)
        self.add("500ml 6%")
        self.assertEqual(self.saved()["log"][0]["name"], "Custom 6%")

    def test_a_drink_with_no_abv_opens_set_abv_then_can_be_logged(self):
        app = self.start({"profile": PROFILE})
        row = mock.Mock(drink=CATALOGUE[2])
        self.run_async(app.picker.picked(mock.Mock(selection=row)))
        self.assertIs(app.main_window.content, app.list_edit.root)
        self.assertIn("No ABV yet", flat(app.list_edit.now.text))
        self.assertEqual(app.list_edit.units.value, "can 330")
        app.list_edit.abv.value = "lots"
        self.run_async(app.list_edit.save(None))
        self.assertIn("isn't a number", self.told[0])
        self.assertFalse(app.edits_path.exists())
        app.list_edit.abv.value = "5.4%"
        self.run_async(app.list_edit.save(None))
        self.assertIs(app.main_window.content, app.serve.root)  # on to logging it
        self.assertIn("Mystery Ale (5.4%)", flat(app.serve.title.text))
        saved = json.loads(app.edits_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["Mystery Ale"]["abv"], 5.4)
        self.run_async(app.serve.add(None))
        self.assertEqual(self.saved()["log"][0]["abv"], 5.4)
        app.picker.open()
        app.picker.search.value = "mystery"
        self.assertEqual(app.picker.drinks.data[0].subtitle, "5.4% · beer · edited here")

    def test_serves_edited_from_the_serve_form(self):
        app = self.start({"profile": PROFILE})
        app.serve.open(CATALOGUE[0], "")
        app.serve.edit_drink._impl.simulate_press()
        self.assertIs(app.main_window.content, app.list_edit.root)
        app.list_edit.units.value = "pint 568; can/bottle 330; jug 1140"
        self.run_async(app.list_edit.save(None))
        self.assertIs(app.main_window.content, app.serve.root)
        self.assertEqual(app.serve.unit.items[0].value, "pint (568 ml)")
        self.assertIn("jug (1140 ml)", [i.value for i in app.serve.unit.items])
        self.assertEqual(app.serve.title.text, "Test Lager (5%)")  # the ABV was left as it was
        app.serve.edit_drink._impl.simulate_press()
        app.list_edit.back(None)
        self.assertIs(app.main_window.content, app.serve.root)

    def test_an_unlisted_drink_is_added_to_the_list(self):
        app = self.start({"profile": PROFILE})
        app.picker.open()
        app.picker.search.value = "Backyard  lager"
        self.assertEqual(app.picker.add_to_list.text, "Add Backyard lager to the list")
        app.picker.add_to_list._impl.simulate_press()
        self.assertEqual((app.list_edit.name.value, app.list_edit.units.value),
                         ("Backyard lager", mobile.list_edits.DEFAULT_UNITS["beer"]))
        app.list_edit.kind.value = "Spirits"
        self.assertEqual(app.list_edit.units.value, mobile.list_edits.DEFAULT_UNITS["spirit"])
        app.list_edit.kind.value = "Beer"
        app.list_edit.abv.value = "4.6"
        self.run_async(app.list_edit.save(None))
        self.assertIs(app.main_window.content, app.serve.root)
        self.assertIn("Backyard lager (4.6%)", flat(app.serve.title.text))
        app.picker.open()
        app.picker.search.value = "test lager"
        self.assertEqual(app.picker.add_to_list.style.display, "none")  # listed: nothing to add
        app.picker.search.value = "backyard lager"
        self.assertEqual(app.picker.add_to_list.style.display, "none")

    def test_edits_a_new_build_has_are_dropped(self):
        app = self.start({"profile": PROFILE})
        mobile.list_edits.edit(app.edits, CATALOGUE[2], "5.4", "can 330", CATALOGUE)
        app.save_edits()
        newer = [CATALOGUE[0], CATALOGUE[1], {**CATALOGUE[2], "abv": 5.4}]
        app = mobile.Widmark(formal_name="Widmark", app_id="nz.bearnz.widmark_mobile",
                             state_path=self.state, catalogue=newer)
        self.assertEqual(app.edits, {})
        self.assertEqual(json.loads(app.edits_path.read_text(encoding="utf-8")), {})

    def test_qty_suggests_a_spread_until_over_is_typed(self):
        app = self.start({"profile": PROFILE})
        app.serve.open(CATALOGUE[0], "")
        self.assertEqual(app.serve.over.style.display, "none")
        app.serve.qty.value = 3
        self.assertEqual(app.serve.over.value, "1h")
        app.serve.over.value = "2h"
        app.serve.qty.value = 4
        self.assertEqual(app.serve.over.value, "2h")
        app.serve.when.value = "9pm"
        self.run_async(app.serve.add(None))
        self.assertEqual(self.saved()["log"][0]["spread_minutes"], 120)

    def test_bad_input_is_explained_and_nothing_is_logged(self):
        self.start({"profile": PROFILE})
        self.add("Test Lager", when="tomorrow")
        self.assertTrue(self.told)
        self.assertEqual(logbook.load_state(self.state)["log"], [])

    def test_meal_remove_and_clear_all(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Lager", when="1h ago")
        self.add("Test Lager", when="now")
        self.assertEqual([b.text for b in app.tonight.log_box.children[0].children[2].children],
                         ["−", "✎", "🍔", "+"])
        plain = self.button(0, "🍔").style.background_color
        self.button(0, "🍔").on_press()
        self.assertEqual([e["food"] for e in self.saved()["log"]], [False, True])
        self.assertEqual(self.button(0, "🍔").style.background_color, colour(mobile.MEAL_ON))
        self.assertEqual(self.button(1, "🍔").style.background_color, plain)
        self.button(0, "🍔").on_press()
        self.assertEqual(self.button(0, "🍔").style.background_color, plain)
        self.button(0, "−").on_press()
        self.button(0, "−").on_press()
        self.assertEqual(len(self.saved()["log"]), 1)

        async def yes(dialog):
            return True
        app.main_window.dialog = yes
        self.run_async(app.tonight.clear_all(None))
        self.assertEqual(self.saved()["log"], [])
        self.assertEqual(app.tonight.clear_button.style.display, "none")

    def test_removing_takes_a_second_tap_on_the_same_drink(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Lager", when="1h ago")
        self.add("Test Gin", when="now")
        gin, lager = self.button(0, "−"), self.button(1, "−")
        plain = gin.style.background_color

        def armed():
            return [b.style.background_color == colour(mobile.REMOVE_ARMED) for b in (gin, lager)]
        gin.on_press()
        self.assertEqual(armed(), [True, False])
        app.tonight.refresh()  # the tick doesn't forget the first tap
        self.assertEqual(armed(), [True, False])
        lager.on_press()  # another drink's - starts again on that one
        self.assertEqual(armed(), [False, True])
        self.assertEqual(gin.style.background_color, plain)
        self.assertEqual(len(self.saved()["log"]), 2)
        lager.on_press()
        self.assertEqual([e["name"] for e in self.saved()["log"]], ["Test Gin"])

        with mock.patch.object(mobile, "REMOVE_SECONDS", 0):
            self.button(0, "−").on_press()
            self.run_async(asyncio.sleep(0.05))  # too slow: it's back to needing two
        self.assertEqual(self.button(0, "−").style.background_color, plain)
        self.button(0, "−").on_press()
        self.assertEqual(len(self.saved()["log"]), 1)

    def test_another_one_logs_the_same_drink_now(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Lager", unit="pint (568 ml)", qty=2, over="30 min", when="2h ago", food=True)
        self.add("Test Gin", when="1h ago")
        self.button(1, "+").on_press()  # the pints
        log = self.saved()["log"]
        self.assertEqual([(e["name"], e["count"]) for e in log],
                         [("Test Lager", 2), ("Test Gin", 1), ("Test Lager", 1)])
        self.assertEqual((log[2]["unit"], log[2]["ml"], log[2]["food"]), ("pint", 568, True))
        self.assertEqual(logbook.entry_time(log[2]), NOW)
        self.assertEqual(len(app.tonight.log_box.children), 3)

    def edit(self, index, **form):
        """Press Edit on the log's entry at index (oldest first), change the form and save."""
        self.button(len(self.app.tonight.log_box.children) - 1 - index, "✎").on_press()
        for name, value in form.items():
            getattr(self.app.serve, name).value = value
        self.run_async(self.app.serve.add(None))

    def test_edit_fills_in_the_form_and_saves_over_the_drink(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Lager", unit="pint (568 ml)", qty=3, over="1h30m", when="9pm", food=True)
        self.add("Test Lager", when="now")
        self.button(1, "✎").on_press()  # the 9pm pints
        serve = app.serve
        self.assertIs(app.main_window.content, serve.root)
        self.assertEqual(serve.title.text.replace("\n", " "), "Edit: Test Lager (5%)")
        self.assertEqual(serve.add_button.text, "Save changes")
        self.assertEqual((serve.unit.value, int(serve.qty.value), serve.over.value, serve.when.value, serve.food.value),
                         ("pint (568 ml)", 3, "1h30m", "21:00", True))
        serve.unit.value = "can/bottle (330 ml)"
        serve.qty.value = 2
        serve.when.value = "9:30pm"
        self.run_async(serve.add(None))
        log = self.saved()["log"]
        self.assertEqual([(e["unit"], e["count"], e["spread_minutes"], e["food"]) for e in log[:1]],
                         [("can/bottle", 2, 90, True)])
        self.assertEqual(logbook.entry_time(log[0]), NOW.replace(hour=21, minute=30))
        self.assertEqual(len(log), 2)
        self.assertIs(app.main_window.content, app.tabs)
        app.serve.open(CATALOGUE[0], "")  # adding again starts afresh
        self.assertEqual((app.serve.add_button.text, app.serve.when.value), ("Add drink", "now"))

    def test_an_edited_drink_keeps_its_abv(self):
        self.start({"profile": PROFILE})
        self.add("Test Lager", when="1h ago")
        stronger = [dict(CATALOGUE[0], abv=6.0)] + CATALOGUE[1:]
        app = self.start(self.saved(), catalogue=stronger)
        self.edit(0, unit=logbook.OTHER, other_ml="400")
        self.assertEqual([(e["abv"], e["unit"], e["ml"]) for e in self.saved()["log"]], [(5.0, "other", 400)])
        app.tonight.edit(self.app.data["log"][0])
        self.assertEqual((app.serve.unit.value, app.serve.other_ml.value), (logbook.OTHER, "400"))

    def test_edit_a_spirit_pour_and_a_custom_drink(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Gin", spirit_ml="30", mixer_ml="150", when="2h ago")
        self.add("500ml 6%", when="1h ago")
        app.tonight.edit(app.data["log"][0])
        self.assertEqual((app.serve.spirit_ml.value, app.serve.mixer_ml.value), ("30", "150"))
        self.run_async(app.serve.add(None))
        self.edit(1, custom="440ml 7%")
        log = self.saved()["log"]
        self.assertEqual([(e["name"], e["ml"], e["abv"]) for e in log],
                         [("Test Gin", 30, 40.0), ("Custom 7%", 440, 7.0)])

    def test_a_drink_no_longer_listed_keeps_its_name_and_serve(self):
        self.start({"profile": PROFILE})
        self.add("Test Lager", unit="pint (568 ml)", when="2h ago")
        self.add("Test Gin", spirit_ml="30", mixer_ml="150", when="1h ago")
        app = self.start(self.saved(), catalogue=CATALOGUE[2:])
        app.tonight.edit(app.data["log"][0])
        self.assertEqual((app.serve.unit.value, app.serve.custom_box.style.display, app.serve.favourite.style.display),
                         ("pint (568 ml)", "none", "none"))
        self.run_async(app.serve.add(None))
        self.edit(1, mixer_ml="200")
        self.assertEqual([(e["name"], e["abv"], e["unit"], e["ml"], e.get("mixer")) for e in self.saved()["log"]],
                         [("Test Lager", 5.0, "pint", 568, None), ("Test Gin", 40.0, "poured", 30, 200)])

    def test_a_bad_edit_or_back_leaves_the_drink_as_it_was(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Lager", when="1h ago")
        before = self.saved()["log"]
        self.edit(0, when="tomorrow")
        self.assertTrue(self.told)
        self.assertEqual(self.saved()["log"], before)
        app.tonight.edit(app.data["log"][0])
        app.serve.qty.value = 4
        app.serve.back(None)
        self.assertIs(app.main_window.content, app.tabs)
        self.assertEqual(self.saved()["log"], before)

    def test_text_is_wrapped_again_when_the_window_width_changes(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Gin", spirit_ml="30", mixer_ml="150", qty=2, over="40 min", when="1h ago", food=True)
        row = app.tonight.log_box.children[0].children[0]
        self.assertNotIn("\n", row.text)
        app.main_window.size = (200, 800)
        app.rewrap()
        row = app.tonight.log_box.children[0].children[0]  # rebuilt for the new width
        self.assertIn("\n", row.text)
        self.assertIn("\n", app.tonight.details.text)

    def test_roadside_check_can_be_turned_off_and_stays_off(self):
        app = self.start({"profile": PROFILE})
        app.tonight.roadside_on.value = False
        self.assertFalse(self.saved()["roadside_check"])
        self.assertEqual(app.tonight.stop_headline.style.display, "none")
        self.assertFalse(self.start(self.saved()).tonight.roadside_on.value)

    def test_the_chart_slider_follows_now_until_a_time_is_picked(self):
        app = self.start({"profile": PROFILE})
        t = app.tonight
        self.assertEqual(t.chart_tile.style.display, "none")  # no drinks, no chart
        self.add("Test Lager", unit="pint (568 ml)", when="1h ago")
        self.assertEqual(t.chart_tile.style.display, "pack")
        s = logbook.summarise(PROFILE, self.saved()["log"], NOW)
        self.assertEqual(flat(t.probe_label.text), flat(logbook.at_time(s.series, NOW)[1]))
        self.assertEqual(t.marked, NOW)
        self.assertFalse(t.probe_reset.enabled)
        self.assertEqual(t.probe_stop_headline.style.display, "none")  # the roadside check above covers now

        t.slider.value = 0.25  # as if dragged
        t0, t1 = t.span
        picked = t0 + round(0.25 * ((t1 - t0) / bac.MINUTE)) * bac.MINUTE
        self.assertEqual((t.probe, t.marked), (picked, picked))
        b, text = logbook.at_time(s.series, picked)
        self.assertEqual(flat(t.probe_label.text), flat(text))
        self.assertTrue(t.probe_reset.enabled)
        stop = roadside.check(b, PROFILE["age"])
        self.assertEqual(flat(t.probe_stop_headline.text), flat(f"Stopped at {bac.fmt(picked)}: {stop.headline}"))
        app.refresh()  # the clock ticking keeps the picked time
        self.assertEqual(t.marked, picked)
        t.roadside_on.value = False
        self.assertEqual(t.probe_stop_headline.style.display, "none")
        t.reset_probe(None)
        self.assertEqual((t.probe, t.marked), (None, NOW))
        self.assertFalse(t.probe_reset.enabled)

    def test_the_chart_draws_your_level_bold_and_the_others_faint(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Lager", unit="pint (568 ml)", when="1h ago")
        t = app.tonight
        s = logbook.summarise(PROFILE, self.saved()["log"], NOW)
        self.assertEqual(t.span, logbook.chart_span(s.series, NOW))  # until the light drinker is back to zero
        with mock.patch.object(t.chart, "stroke", wraps=t.chart.stroke) as stroke:
            t.resized(t.chart, 360, 200)
        lines = [c for c in stroke.call_args_list if c.kwargs.get("line_width") in (1.5, 2.5)]
        faint = len(logbook.DRINKER_LEVELS) - 1  # every level but your own
        self.assertEqual(lines, [mock.call(color=mobile.FAINT, line_width=1.5)] * faint
                         + [mock.call(color=mobile.BLUE, line_width=2.5)])
        self.assertTrue(t.chart.root_state.drawing_actions)

    def test_a_picked_time_off_the_chart_goes_back_to_now(self):
        app = self.start({"profile": PROFILE})
        self.add("Test Lager", unit="pint (568 ml)", when="2h ago")
        self.add("Test Lager", unit="pint (568 ml)", when="now")
        t = app.tonight
        t.slider.value = 1  # the end of the chart, after the second pint wears off
        self.assertIsNotNone(t.probe)
        self.button(0, "−").on_press()  # the newer drink, on the second tap
        self.button(0, "−").on_press()
        self.assertEqual((t.probe, t.marked), (None, NOW))
        t.slider.value = 0.5
        self.button(0, "−").on_press()
        self.button(0, "−").on_press()
        self.assertIsNone(t.probe)
        self.assertEqual(t.chart_tile.style.display, "none")  # no drinks, no chart

    def test_favourites_list_first_and_long_lists_are_cut_short(self):
        many = CATALOGUE + [{"name": f"Lager {i}", "type": "beer", "abv": 4.0, "pour": False,
                             "units": [{"label": "can", "ml": 330}]} for i in range(100)]
        app = self.start({"profile": PROFILE}, catalogue=many)
        app.serve.open(many[1], "")
        app.serve.toggle_favourite(None)
        app.picker.open()
        self.assertEqual(app.picker.drinks.data[0].title, "★ Test Gin")
        self.assertEqual(len(app.picker.drinks.data), mobile.MAX_LISTED)
        self.assertIn("Type to narrow it down. Press and hold a drink to pin it", flat(app.picker.hint.text))

    def test_pinning_from_the_list_moves_a_drink_to_the_top_and_back(self):
        app = self.start({"profile": PROFILE})
        app.picker.open()
        self.assertEqual(app.picker.drinks.data[0].title, "Test Lager")
        app.picker.pin(CATALOGUE[1])
        self.assertEqual(self.saved()["favourites"], ["Test Gin"])
        self.assertEqual(app.picker.drinks.data[0].title, "★ Test Gin")
        app.serve.open(CATALOGUE[1], "")
        self.assertIn("Unpin", app.serve.favourite.text)  # the serve form agrees
        app.serve.back(None)
        app.picker.pin(CATALOGUE[1])
        self.assertEqual(self.saved()["favourites"], [])
        self.assertEqual(app.picker.drinks.data[0].title, "Test Lager")

    def test_back_goes_to_the_page_before_and_leaves_the_app_only_from_tonight(self):
        app = self.start({"profile": PROFILE})
        app.leave = mock.Mock()

        def showing():
            return app.main_window.content

        app.picker.open()
        app.serve.open(CATALOGUE[0], "")
        app.back()
        self.assertIs(showing(), app.picker.root)  # serve form -> drink list
        app.back()
        self.assertIs(showing(), app.tabs)  # drink list -> Tonight
        self.add("Test Lager", unit="pint (568 ml)", when="30 min ago")
        app.tonight.edit(app.data["log"][0])
        app.back()
        self.assertIs(showing(), app.tabs)  # editing a logged drink -> Tonight
        app.tabs.current_tab = "Profile"
        app.back()
        self.assertEqual(app.tabs.current_tab.text, "Tonight")  # Profile -> Tonight
        app.leave.assert_not_called()
        app.back()
        app.leave.assert_called_once()  # Tonight -> the home screen

    def test_unreadable_saved_data_is_moved_aside_and_reported(self):
        state = Path(tempfile.mkdtemp()) / "state.json"
        state.write_text("{not json", encoding="utf-8")
        with mock.patch.object(bac, "now_local", lambda: NOW):
            app = mobile.Widmark(formal_name="Widmark", app_id="nz.bearnz.widmark_mobile", state_path=state,
                                 catalogue=CATALOGUE)
        self.assertIn("couldn't be read", app.warning)
        self.assertEqual(len(list(state.parent.glob("state.unreadable-*.json"))), 1)

    def test_drinks_older_than_a_day_drop_off(self):
        old = {"name": "Test Lager", "abv": 5.0, "unit": "pint", "ml": 568, "count": 1, "food": False,
               "time": (NOW - timedelta(hours=25)).isoformat()}
        app = self.start({"profile": PROFILE, "log": [old]})
        self.assertEqual(app.data["log"], [])
        self.assertEqual(app.tonight.headline.text, "0.000%")
