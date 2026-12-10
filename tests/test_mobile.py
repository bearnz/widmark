"""The phone app (mobile/widmark_mobile), driven on Toga's dummy backend: no phone or window.

Skipped unless toga and toga-dummy are installed. Run them with `android test`, or:

    uv run --no-project --python 3.12 --with toga-core==0.6.0 --with toga-dummy==0.6.0 python -m unittest tests.test_mobile
"""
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
sys.path.insert(0, str(ROOT / "mobile"))
try:
    import toga  # noqa: F401
    import toga_dummy  # noqa: F401
except ImportError:
    toga = None
else:
    from widmark_mobile import app as mobile

import bac
import logbook

NOW = datetime(2026, 12, 5, 23, 0).astimezone()
CATALOGUE = [
    {"name": "Test Lager", "type": "beer", "abv": 5.0, "pour": False,
     "units": [{"label": "can/bottle", "ml": 330}, {"label": "pint", "ml": 568}]},
    {"name": "Test Gin", "type": "spirit", "abv": 40.0, "pour": True,
     "units": [{"label": "shot", "ml": 15}, {"label": "double", "ml": 30}]},
    {"name": "Mystery Ale", "type": "beer", "abv": None, "pour": False, "units": [{"label": "can", "ml": 330}]},
]
PROFILE = {"sex": "male", "age": 35.0, "weight": 80.0, "height": 180.0}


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
        self.assertEqual(self.saved()["profile"], {"sex": "male", "age": 35.0, "weight": 80.0, "height": None})
        self.assertEqual(app.tabs.current_tab.text, "Tonight")
        self.assertEqual(app.tonight.headline.text, "0.000%")
        self.assertIn("default for sex", app.profile.r_label.text)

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
        self.assertEqual(app.tonight.legal.text.replace("\n", " "), s.legal_text)
        self.assertIn("Roadside", app.tonight.roadside_on.text)
        self.assertNotEqual(app.tonight.stop_headline.style.display, "none")
        self.assertEqual(app.tonight.chart.style.display, "pack")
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

    def test_a_drink_with_no_abv_says_how_to_log_it(self):
        app = self.start({"profile": PROFILE})
        row = mock.Mock(drink=CATALOGUE[2])
        self.run_async(app.picker.picked(mock.Mock(selection=row)))
        self.assertIn("Mystery Ale has no ABV yet", self.told[0])
        self.assertIs(app.main_window.content, app.tabs)  # still on the list, never the form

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
        newest = app.tonight.log_box.children[0]
        meal, remove = newest.children[2].children
        meal.on_press()
        self.assertEqual([e["food"] for e in self.saved()["log"]], [False, True])
        app.tonight.log_box.children[0].children[2].children[1].on_press()
        self.assertEqual(len(self.saved()["log"]), 1)

        async def yes(dialog):
            return True
        app.main_window.dialog = yes
        self.run_async(app.tonight.clear_all(None))
        self.assertEqual(self.saved()["log"], [])
        self.assertEqual(app.tonight.clear_button.style.display, "none")

    def test_roadside_check_can_be_turned_off_and_stays_off(self):
        app = self.start({"profile": PROFILE})
        app.tonight.roadside_on.value = False
        self.assertFalse(self.saved()["roadside_check"])
        self.assertEqual(app.tonight.stop_headline.style.display, "none")
        self.assertFalse(self.start(self.saved()).tonight.roadside_on.value)

    def test_favourites_list_first_and_long_lists_are_cut_short(self):
        many = CATALOGUE + [{"name": f"Lager {i}", "type": "beer", "abv": 4.0, "pour": False,
                             "units": [{"label": "can", "ml": 330}]} for i in range(100)]
        app = self.start({"profile": PROFILE}, catalogue=many)
        app.serve.open(many[1], "")
        app.serve.toggle_favourite(None)
        app.picker.open()
        self.assertEqual(app.picker.drinks.data[0].title, "★ Test Gin")
        self.assertEqual(len(app.picker.drinks.data), mobile.MAX_LISTED)
        self.assertIn("Type to narrow it down", app.picker.hint.text)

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
