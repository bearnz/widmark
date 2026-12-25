"""The shared logic in logbook.py: state, the estimate and its wording, and the add form's checks."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from widmark import bac, logbook


class DescribeTest(unittest.TestCase):
    def test_units_pours_and_old_entries(self):
        self.assertEqual(logbook.describe({"name": "Heineken", "unit": "pint", "ml": 568}), "Heineken, pint (568 ml)")
        self.assertEqual(logbook.describe({"name": "Gin", "unit": "poured", "ml": 45, "mixer": 150}),
                         "Gin, 45 ml + 150 ml mixer")
        self.assertEqual(logbook.describe({"name": "Gin", "unit": "poured", "ml": 30, "mixer": 0}), "Gin, 30 ml")
        self.assertEqual(logbook.describe({"name": "Lager", "ml": 330}), "Lager (330 ml)")

    def test_amount_rejects_out_of_range(self):
        self.assertEqual(logbook.amount("45", "Spirit", 500), 45)
        self.assertEqual(logbook.amount("0", "Mixer", 2000, least=0), 0)
        for text in ("", "abc", "0", "600"):
            with self.assertRaises(ValueError, msg=text):
                logbook.amount(text, "Spirit", 500)


class StateTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "nested" / "state.json"

    def test_missing_file_gives_empty_state(self):
        self.assertEqual(logbook.load_state(self.path), {"profile": {}, "log": [], "plan": [], "favourites": [],
                                                     "roadside_check": True, "default_serves": {},
                                                     "default_pour": None, "chart_hidden": []})

    def test_reads_the_roadside_check_setting_saved_before_the_rename(self):
        logbook.save_state({"cop_stop": False}, self.path)
        self.assertFalse(logbook.load_state(self.path)["roadside_check"])

    def test_moves_state_from_the_old_folder(self):
        old, new = self.path.with_name("old.json"), self.path.with_name("new") / "state.json"
        logbook.save_state({"favourites": ["Lion Red"]}, old)
        logbook.move_old_state(old, new)
        self.assertFalse(old.exists())
        self.assertEqual(logbook.load_state(new)["favourites"], ["Lion Red"])
        logbook.save_state({"favourites": []}, old)
        logbook.move_old_state(old, new)  # never over a state.json already in the new folder
        self.assertEqual(logbook.load_state(new)["favourites"], ["Lion Red"])

    def test_round_trip(self):
        data = {"profile": {"sex": "female", "weight": 60}, "log": [{"time": "2026-10-25T21:00:00", "food": True}],
                "plan": [], "favourites": ["Lion Red"], "roadside_check": False,
                "default_serves": {"beer": 440}, "default_pour": {"ml": 30, "mixer": 200},
                "chart_hidden": ["light"]}
        logbook.save_state(data, self.path)
        self.assertEqual(logbook.load_state(self.path), data)

    def test_unknown_hidden_chart_lines_are_dropped(self):
        logbook.save_state({"chart_hidden": ["heavy", "extreme", "light"]}, self.path)
        self.assertEqual(logbook.load_state(self.path)["chart_hidden"], ["heavy", "light"])

    def test_old_whole_log_meal_setting_moves_onto_each_drink(self):
        logbook.save_state({"log": [{"time": "2026-10-25T21:00:00"}, {"time": "2026-10-25T22:00:00", "food": False}],
                        "food": True}, self.path)
        self.assertEqual([e["food"] for e in logbook.load_state(self.path)["log"]], [True, False])

    def test_qty_spreads_evenly_and_meal_slows_absorption(self):
        entry = {"time": "2026-10-25T20:00:00", "count": 3, "ml": 330, "abv": 5, "spread_minutes": 60, "food": True}
        drinks = logbook.entry_drinks(entry)
        self.assertEqual([d.time.strftime("%H:%M") for d in drinks], ["20:00", "20:30", "21:00"])
        self.assertTrue(all(d.absorb_minutes == bac.ABSORB_MINUTES_FOOD for d in drinks))
        self.assertAlmostEqual(sum(d.grams for d in drinks), logbook.entry_grams(entry))
        old = {"time": "2026-10-25T20:00:00", "count": 3, "ml": 330, "abv": 5}  # logged before spreading existed
        self.assertEqual({d.time for d in logbook.entry_drinks(old)}, {drinks[0].time})

    def test_format_duration_reads_back(self):
        for minutes, text in ((150, "2h30m"), (60, "1h"), (45, "45 min"), (0, "0 min")):
            self.assertEqual(logbook.format_duration(minutes), text)
            self.assertEqual(bac.parse_duration(text), timedelta(minutes=minutes))

    def test_recent_drops_entries_older_than_a_day(self):
        now = datetime(2026, 10, 26, 8, 0)
        log = [{"time": (now - timedelta(hours=h)).isoformat()} for h in (25, 23, 1)]
        self.assertEqual(len(logbook.recent(log, now)), 2)

    def test_unreadable_file_is_moved_aside_not_overwritten(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text('{"profile": {"sex": "male", "weight": 80}, "log": [', encoding="utf-8")
        with self.assertRaises(logbook.StateError):
            logbook.load_state(self.path)
        self.assertFalse(self.path.exists())
        backups = list(self.path.parent.glob("state.unreadable-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertIn('"weight": 80', backups[0].read_text(encoding="utf-8"))
        self.assertEqual(logbook.load_state(self.path)["log"], [])

    def test_save_leaves_no_temp_file(self):
        logbook.save_state({"log": []}, self.path)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["state.json"])

    def test_old_naive_times_mix_with_new_aware_ones(self):
        now = datetime(2026, 10, 26, 8, 0).astimezone()
        log = [{"time": "2026-10-26T07:00:00"}, {"time": (now - timedelta(hours=2)).isoformat()}]
        self.assertEqual(len(logbook.recent(log, now)), 2)
        self.assertEqual(sorted(log, key=logbook.entry_time)[0], log[1])

    def test_implausible_watson_falls_back_to_the_default(self):
        r, how = logbook.body_water({"sex": "female", "age": 30, "height": 250, "weight": 30})
        self.assertEqual(r, 0.55)
        self.assertIn("implausible", how)

    def test_profile_r_uses_watson_only_with_age_and_height(self):
        self.assertEqual(logbook.profile_r({"sex": "male", "weight": 80}), 0.68)
        self.assertAlmostEqual(logbook.profile_r({"sex": "male", "weight": 80, "age": 35, "height": 180}), 0.709, places=3)


class LegalToDriveTest(unittest.TestCase):
    START = datetime(2026, 10, 31, 20, 0).astimezone()

    def estimate(self, grams, level="moderate"):
        """The Estimate for one drink of `grams` at START, for an 80 kg man of drinker level `level`."""
        return logbook.Estimate({k: bac.simulate([bac.Drink(self.START, grams)], 80, 0.68, bac.ELIM_RATES[v])
                                 for k, v in logbook.DRINKER_LEVELS.items()}, level)

    def at(self, est, level, limit=0.05):
        return bac.time_below(est.by_level[level], limit)

    def test_a_plan_over_the_limit_gives_when_and_the_lighter_time(self):
        est = self.estimate(60)
        t, text, colour = logbook.legal_to_drive(est, 35)
        self.assertEqual(t, self.at(est, "moderate"))
        fmt, t_light = bac.fmt, self.at(est, "light")
        wait, wait_light = (logbook.format_duration((x - self.START) / bac.MINUTE) for x in (t, t_light))
        self.assertEqual(text, f"Legal to drive again from about {fmt(t)} ({wait} after your first drink), "
                               f"or {fmt(t_light)} ({wait_light} after your first drink) for a light drinker")
        self.assertEqual(colour, logbook.RED)

    def test_only_lighter_drinkers_times_are_given(self):
        est = self.estimate(60, "heavy")
        t, text, _ = logbook.legal_to_drive(est, 35)
        self.assertEqual(t, self.at(est, "heavy"))
        moderate, light = self.at(est, "moderate"), self.at(est, "light")
        self.assertLess(t, moderate)
        self.assertRegex(text, rf"^Legal to drive again from about {bac.fmt(t)} .*, or {bac.fmt(moderate)} "
                               rf".* for a moderate drinker and {bac.fmt(light)} .* for a light drinker$")
        _, text, _ = logbook.legal_to_drive(self.estimate(60, "light"), 35)
        self.assertNotIn("drinker", text)  # nobody clears it more slowly than a light drinker

    def test_tonight_gives_the_wait_from_now_rounded_up(self):
        est = self.estimate(60)
        t, t_light = self.at(est, "moderate"), self.at(est, "light")
        now = t - timedelta(hours=2, minutes=14, seconds=30)
        _, text, _ = logbook.legal_to_drive(est, 35, now)
        self.assertIn(f"{bac.fmt(t)} (in 2h15m), or ", text)
        now = t + timedelta(minutes=1)
        _, text, _ = logbook.legal_to_drive(est, 35, now)
        self.assertIn(f"not until {bac.fmt(t_light)} (in {logbook.format_duration((t_light - now) / bac.MINUTE)})"
                      " for a light drinker", text)

    def test_a_heavy_drinker_past_their_time_hears_only_the_times_still_to_come(self):
        est = self.estimate(60, "heavy")
        now = self.at(est, "moderate") + timedelta(minutes=1)
        _, text, colour = logbook.legal_to_drive(est, 35, now)
        self.assertEqual(colour, logbook.ORANGE)
        self.assertNotIn("moderate drinker", text)
        self.assertTrue(text.endswith("for a light drinker"), text)

    def test_under_20_means_back_to_zero(self):
        est = self.estimate(10)
        t, text, _ = logbook.legal_to_drive(est, 19)
        self.assertEqual(t, est.own[-1][0])
        self.assertIn(bac.fmt(est.lightest[-1][0]), text)

    def test_never_over_the_limit(self):
        t, text, colour = logbook.legal_to_drive(self.estimate(10), None)
        self.assertIsNone(t)
        self.assertEqual(text, "Legal to drive the whole time: under the 0.05% adult limit "
                               "(assuming you're 20 or over)")
        self.assertEqual(colour, logbook.GREEN)

    def test_now_against_your_time_and_the_lighter_ones(self):
        est = self.estimate(60)
        t, t_light = self.at(est, "moderate"), self.at(est, "light")
        for now, start, colour in ((self.START + timedelta(hours=1), "Legal to drive again", logbook.RED),
                                   (t + (t_light - t) / 2, "Probably legal to drive now", logbook.ORANGE),
                                   (t_light, "Legal to drive now", logbook.GREEN)):
            _, text, got = logbook.legal_to_drive(est, 35, now)
            self.assertTrue(text.startswith(start), text)
            self.assertEqual(got, colour)


class DrinkerLevelTest(unittest.TestCase):
    def test_levels_map_to_elimination_rates_lightest_first(self):
        self.assertEqual(list(logbook.DRINKER_LEVELS), ["light", "moderate", "heavy", "very heavy"])
        rates = [bac.ELIM_RATES[v] for v in logbook.DRINKER_LEVELS.values()]
        self.assertEqual(rates, sorted(rates))  # heavier drinkers clear alcohol faster

    def test_a_profile_without_a_level_is_moderate(self):
        self.assertEqual(logbook.drinker_level({}), "moderate")
        self.assertEqual(logbook.drinker_level({"drinker": "nonsense"}), "moderate")
        self.assertEqual(logbook.drinker_level({"drinker": "heavy"}), "heavy")

    def test_the_guide_uses_the_nz_weekly_limit_for_your_sex(self):
        self.assertIn("light up to 4, moderate 5 to 15 (NZ's low-risk limit for men), heavy more than 15",
                      logbook.drinker_guide("male"))
        self.assertIn("moderate 5 to 10 (NZ's low-risk limit for women), heavy more than 10",
                      logbook.drinker_guide("female"))

    def test_lighter_levels_nearest_first(self):
        est = LegalToDriveTest().estimate(30, "heavy")
        self.assertEqual([k for k, _ in est.lighter()], ["moderate", "light"])
        est.level = "light"
        self.assertEqual(est.lighter(), [])

    def test_legend_says_which_line_is_yours(self):
        est = LegalToDriveTest().estimate(30)
        self.assertEqual(logbook.chart_legend(est),
                         "Bold line: you, a moderate drinker. Faint: light above, heavy and very heavy below.")
        est.level = "heavy"
        self.assertEqual(logbook.chart_legend(est),
                         "Bold line: you, a heavy drinker. Faint: light and moderate above, very heavy below.")
        self.assertEqual(logbook.chart_legend(est, ["light", "very heavy"]),
                         "Bold line: you, a heavy drinker. Faint: moderate above.")
        self.assertEqual(logbook.chart_legend(est, ["light", "moderate", "very heavy"]), "Bold line: you, a heavy drinker.")

    def test_hidden_lines_leave_the_chart_but_yours_never_does(self):
        est = LegalToDriveTest().estimate(60, "heavy")
        self.assertEqual(logbook.chart_levels(est), ["light", "moderate", "heavy", "very heavy"])
        self.assertEqual(logbook.chart_levels(est, ["light"]), ["moderate", "heavy", "very heavy"])
        # Yours is drawn even when every level is hidden.
        self.assertEqual(logbook.chart_levels(est, list(logbook.DRINKER_LEVELS)), ["heavy"])
        now = est.own[0][0]
        # The chart ends where the slowest line drawn is back to zero, and is as tall as the highest.
        self.assertEqual(logbook.chart_span(est, now)[1], est.by_level["light"][-1][0])
        self.assertEqual(logbook.chart_span(est, now, ["light"])[1], est.by_level["moderate"][-1][0])
        self.assertEqual(logbook.chart_span(est, now, ["light", "moderate"])[1], est.own[-1][0])
        peak = {k: max(b for _, b in s) for k, s in est.by_level.items()}
        self.assertAlmostEqual(logbook.chart_top(est), max(0.1, peak["light"] * 1.15))
        self.assertAlmostEqual(logbook.chart_top(est, ["light", "moderate"]), max(0.1, peak["heavy"] * 1.15))


LAGER = {"name": "Test Lager", "type": "beer", "abv": 5.0, "pour": False,
         "units": [{"label": "can/bottle", "ml": 330}, {"label": "pint", "ml": 568}]}
GIN = {"name": "Test Gin", "type": "spirit", "abv": 40.0, "pour": True,
       "units": [{"label": "shot", "ml": 15}, {"label": "double", "ml": 30}]}
MYSTERY = {"name": "Mystery Ale", "type": "beer", "abv": None, "pour": False, "units": [{"label": "can", "ml": 330}]}
NOW = datetime(2026, 10, 31, 23, 0).astimezone()


class CheckProfileTest(unittest.TestCase):
    def test_reads_numbers_and_blanks(self):
        self.assertEqual(logbook.check_profile("male", "35", "80", "180", "heavy")["drinker"], "heavy")
        with self.assertRaisesRegex(ValueError, "Drinker level"):
            logbook.check_profile("male", "35", "80", "180", "extreme")
        self.assertEqual(logbook.check_profile("male", "35", "80", "180"),
                         {"sex": "male", "age": 35.0, "weight": 80.0, "height": 180.0, "drinker": "moderate"})
        self.assertEqual(logbook.check_profile("female", " ", "60", ""),
                         {"sex": "female", "age": None, "weight": 60.0, "height": None, "drinker": "moderate"})

    def test_says_what_is_wrong(self):
        with self.assertRaisesRegex(ValueError, "must be numbers"):
            logbook.check_profile("male", "", "", "")
        with self.assertRaises(ValueError) as caught:
            logbook.check_profile("male", "17", "80", "300")
        self.assertEqual(str(caught.exception).splitlines(),
                         ["Age must be between 18 and 120.", "Height is in cm, between 100 and 250."])


class MatchingDrinksTest(unittest.TestCase):
    def test_every_word_type_filter_and_favourites_first(self):
        catalogue = [LAGER, GIN, MYSTERY]
        names = lambda *a: [d["name"] for d in logbook.matching_drinks(catalogue, *a)]  # noqa: E731
        self.assertEqual(names("", "", []), ["Test Lager", "Test Gin", "Mystery Ale"])
        self.assertEqual(names("", "", ["Mystery Ale"]), ["Mystery Ale", "Test Lager", "Test Gin"])
        self.assertEqual(names("test", "spirit", []), ["Test Gin"])
        self.assertEqual(names("lager BEER", "", []), ["Test Lager"])  # the type counts as a word
        self.assertEqual(names("lager gin", "", []), [])


class FirstServeTest(unittest.TestCase):
    def test_default_serve_when_the_drink_has_it(self):
        self.assertEqual(logbook.first_serve(LAGER, {"beer": 568})["label"], "pint")
        self.assertEqual(logbook.first_serve(LAGER, {"beer": 440})["label"], "can/bottle")
        self.assertEqual(logbook.first_serve(LAGER, {})["label"], "can/bottle")
        self.assertIsNone(logbook.first_serve(None, {"beer": 568}))

    def test_suggested_over_paces_one_every_half_hour(self):
        self.assertEqual(logbook.suggested_over(1), "")
        self.assertEqual(logbook.suggested_over(3), "1h")


class MakeEntryTest(unittest.TestCase):
    def make(self, drink=LAGER, serve=None, search="", qty="1", over="", when="now", food=False, **kw):
        return logbook.make_entry(drink, serve if serve is not None else {"unit": 1}, search, qty, over, when,
                                  food, NOW, **kw)

    def test_a_listed_unit_other_amount_and_spirit_pour(self):
        self.assertEqual(self.make(food=True), {"name": "Test Lager", "abv": 5.0, "unit": "pint", "ml": 568,
                                                "count": 1, "food": True, "time": NOW.isoformat()})
        e = self.make(serve={"unit": logbook.OTHER, "other_ml": "400"})
        self.assertEqual((e["unit"], e["ml"]), ("other", 400))
        e = self.make(GIN, {"spirit_ml": "30", "mixer_ml": ""})
        self.assertEqual((e["unit"], e["ml"], e["mixer"]), ("poured", 30, 0))

    def test_custom_drink_from_the_search(self):
        e = self.make(None, {}, search=" 500ml 6% ")
        self.assertEqual((e["name"], e["abv"], e["ml"]), ("Custom 6%", 6.0, 500))
        self.assertNotIn("unit", e)

    def test_nothing_to_log(self):
        with self.assertRaises(logbook.NothingPicked):
            self.make(None, {}, search="lager")
        with self.assertRaises(logbook.NoAbv) as caught:
            self.make(MYSTERY, {"unit": 0})
        self.assertIs(caught.exception.drink, MYSTERY)

    def test_an_edited_drink_keeps_its_logged_abv(self):
        old = {"name": "Test Lager", "abv": 4.0}
        self.assertEqual(self.make(editing=old)["abv"], 4.0)
        self.assertEqual(self.make(GIN, {"spirit_ml": "30"}, editing=old)["abv"], 40.0)

    def test_qty_is_spread_over_and_cant_run_past_now(self):
        e = self.make(qty="3", over="1h", when="9pm")
        self.assertEqual((e["count"], e["spread_minutes"]), (3, 60))
        self.assertEqual(logbook.entry_time(e), NOW.replace(hour=21))
        with self.assertRaisesRegex(ValueError, "after now"):
            self.make(qty="3", over="3h", when="9pm")
        with self.assertRaisesRegex(ValueError, "Over must be"):
            self.make(qty="3", over="soon", when="9pm")
        with self.assertRaisesRegex(ValueError, "Qty must be"):
            self.make(qty="0")

    def test_times_too_old_or_too_far_ahead(self):
        with self.assertRaisesRegex(ValueError, "more than 24 hours ago"):
            self.make(when="25h ago")
        self.assertEqual(logbook.entry_time(self.make(when="in 2h", planning=True)), NOW + timedelta(hours=2))
        with self.assertRaisesRegex(ValueError, "more than 7 days away"):
            self.make(when="in 200h", planning=True)


class AnotherTest(unittest.TestCase):
    def test_one_more_of_the_same_drink_now(self):
        now = datetime(2026, 12, 5, 23, 0).astimezone()
        pour = {"name": "Gin", "abv": 40.0, "unit": "poured", "ml": 30, "mixer": 150, "food": True,
                "count": 3, "spread_minutes": 60, "time": (now - timedelta(hours=2)).isoformat()}
        before = dict(pour)
        self.assertEqual(logbook.another(pour, now),
                         {"name": "Gin", "abv": 40.0, "unit": "poured", "ml": 30, "mixer": 150, "food": True,
                          "count": 1, "time": now.isoformat()})
        self.assertEqual(pour, before)


class SummariseTest(unittest.TestCase):
    PROFILE = {"sex": "male", "weight": 80}

    def pint(self, at):
        return {"name": "Test Lager", "abv": 5.0, "unit": "pint", "ml": 568, "count": 1, "food": False,
                "time": at.isoformat()}

    def test_before_there_is_anything_to_estimate(self):
        s = logbook.summarise({}, [], NOW)
        self.assertEqual((s.headline, s.roadside_bac, s.series), ("--", None, None))
        self.assertIn("profile", s.details)
        s = logbook.summarise(self.PROFILE, [], NOW)
        self.assertEqual((s.headline, s.roadside_bac), ("0.000%", 0.0))
        s = logbook.summarise(self.PROFILE, [], NOW, planning=True)
        self.assertEqual((s.headline, s.roadside_bac), ("--", None))

    def test_tonight_is_about_now(self):
        log = [self.pint(NOW - timedelta(minutes=40)), self.pint(NOW - timedelta(minutes=20))]
        s = logbook.summarise(self.PROFILE, log, NOW)
        typical = s.series.own
        self.assertEqual(s.series.level, "moderate")
        self.assertEqual(s.roadside_bac, bac.bac_at(typical, NOW))
        self.assertEqual(s.headline, f"{s.roadside_bac:.3f}% now")
        self.assertEqual(s.colour, logbook.bac_colour(s.roadside_bac))
        self.assertIn("standard drinks", s.details)
        self.assertTrue(s.legal_text.startswith("Legal to drive again from about"), s.legal_text)
        self.assertEqual(s.legal_time, bac.time_below(typical, 0.05))

    def test_a_plan_is_about_its_peak(self):
        s = logbook.summarise(self.PROFILE, [self.pint(NOW + timedelta(hours=2))], NOW, planning=True)
        peak_t, peak = max(s.series.own, key=lambda p: p[1])
        self.assertEqual((s.roadside_bac, s.peak_time), (peak, peak_t))
        self.assertTrue(s.headline.startswith("Peak "), s.headline)

    def test_at_time_reads_the_estimate_off_the_chart(self):
        s = logbook.summarise(self.PROFILE, [self.pint(NOW - timedelta(minutes=40))], NOW)
        light = s.series.by_level["light"]
        b, text = logbook.at_time(s.series, NOW)
        self.assertEqual(b, bac.bac_at(s.series.own, NOW))
        self.assertEqual(text, f"At {bac.fmt(NOW)}: {b:.3f}%  (light drinker {bac.bac_at(light, NOW):.3f}%)")

    def test_your_drinker_level_drives_the_numbers(self):
        log = [self.pint(NOW - timedelta(minutes=90)), self.pint(NOW - timedelta(minutes=60))]
        heavy = logbook.summarise({**self.PROFILE, "drinker": "heavy"}, log, NOW)
        moderate = logbook.summarise(self.PROFILE, log, NOW)
        self.assertLess(heavy.roadside_bac, moderate.roadside_bac)  # cleared faster
        self.assertEqual(heavy.roadside_bac, bac.bac_at(heavy.series.by_level["heavy"], NOW))
        self.assertIn("as a heavy drinker", heavy.details)
        self.assertIn(f"Now for a lighter drinker: moderate drinker {moderate.roadside_bac:.3f}%, light drinker ",
                      heavy.details)
        light = logbook.summarise({**self.PROFILE, "drinker": "light"}, log, NOW)
        self.assertNotIn("lighter drinker", light.details)
        self.assertNotIn("heavy", light.details + light.legal_text)  # a heavier drinker's numbers are no use to them
        self.assertEqual(light.lighter, [])

    def test_lighter_levels_come_as_rows_for_a_table(self):
        log = [self.pint(NOW - timedelta(minutes=90)), self.pint(NOW - timedelta(minutes=60))]
        heavy = logbook.summarise({**self.PROFILE, "drinker": "heavy"}, log, NOW)
        moderate = logbook.summarise(self.PROFILE, log, NOW)
        self.assertEqual([r.level for r in heavy.lighter], ["moderate", "light"])  # nearest first
        self.assertEqual(heavy.lighter[0].bac, moderate.roadside_bac)
        self.assertEqual(heavy.lighter[0].legal, moderate.legal_time)
        self.assertTrue(heavy.details.startswith(heavy.about + "\n"))
        self.assertIn("as a heavy drinker", heavy.about)
        plan = logbook.summarise({**self.PROFILE, "drinker": "heavy"}, log, NOW, planning=True)
        self.assertEqual(plan.lighter[0].bac, max(b for _, b in plan.series.by_level["moderate"]))  # a plan's peak

    def test_limit_words_and_waits(self):
        self.assertEqual(logbook.limit_words(19), "zero, the limit under 20")
        self.assertEqual(logbook.limit_words(30), "the 0.05% adult limit")
        self.assertIn("assuming you're 20 or over", logbook.limit_words(None))
        self.assertEqual(logbook.time_until(NOW + timedelta(minutes=170, seconds=1), NOW), "2h51m")  # rounded up

    def test_chart_covers_every_level(self):
        log = [self.pint(NOW - timedelta(minutes=40)), self.pint(NOW - timedelta(minutes=20))]
        est = logbook.summarise(self.PROFILE, log, NOW).series
        light, heavy = est.by_level["light"], est.by_level["heavy"]
        self.assertIs(est.lightest, light)
        t0, t1 = logbook.chart_span(est, NOW)
        self.assertEqual((t0, t1), (light[0][0], light[-1][0]))  # the light drinker is the last back to zero
        self.assertGreater(t1, est.own[-1][0])
        self.assertGreater(est.own[-1][0], heavy[-1][0])
        self.assertEqual(logbook.chart_span(est, t1 + timedelta(hours=1))[1], t1 + timedelta(hours=1))
        self.assertEqual(logbook.chart_line(est.own)[-1], est.own[-1])

    def test_colours_follow_the_limits(self):
        self.assertEqual([logbook.bac_colour(b) for b in (0.0, 0.05, 0.08)], ["", logbook.ORANGE, logbook.RED])
