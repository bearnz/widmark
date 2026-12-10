import tempfile
import unittest
from pathlib import Path

from widmark import list_edits

LAGER = {"name": "Test Lager", "type": "beer", "abv": 5.0, "pour": False, "source": "Liquorland",
         "units": [{"label": "can/bottle", "ml": 330.0}, {"label": "pint", "ml": 568.0}]}
MYSTERY = {"name": "Mystery Ale", "type": "beer", "abv": None, "pour": False, "source": "missing",
           "units": [{"label": "can", "ml": 330.0}]}
BASE = [LAGER, MYSTERY]


class EditTest(unittest.TestCase):
    def test_an_abv_and_serves_are_laid_over_the_list(self):
        edits = {}
        list_edits.edit(edits, MYSTERY, "5.4%", "can 440; pint 568", BASE)
        list_edits.edit(edits, LAGER, "", "can/bottle 330;  pint 568 ; handle 425", BASE)
        self.assertEqual(edits["Mystery Ale"]["abv"], 5.4)
        self.assertEqual(edits["Mystery Ale"]["was"], {"abv": None, "units": MYSTERY["units"]})
        self.assertNotIn("abv", edits["Test Lager"])  # blank keeps the ABV
        drinks = {d["name"]: d for d in list_edits.apply(BASE, edits)}
        self.assertEqual((drinks["Mystery Ale"]["abv"], drinks["Mystery Ale"]["source"]), (5.4, "phone"))
        self.assertEqual([u["ml"] for u in drinks["Test Lager"]["units"]], [330, 568, 425])
        self.assertTrue(drinks["Test Lager"]["edited"])
        self.assertEqual(drinks["Test Lager"]["source"], "Liquorland")  # its ABV wasn't changed
        self.assertEqual(BASE[0]["units"], LAGER["units"])  # the list itself is left alone

    def test_editing_back_to_the_list_drops_the_edit(self):
        edits = {}
        list_edits.edit(edits, LAGER, "5.2", "can/bottle 330; pint 568", BASE)
        list_edits.edit(edits, list_edits.apply(BASE, edits)[0], "5", "pint 568; can/bottle 330", BASE)
        self.assertIn("Test Lager", edits)  # pint first is a change: it's the serve picked first
        list_edits.edit(edits, list_edits.apply(BASE, edits)[0], "5", "can/bottle 330; pint 568", BASE)
        self.assertEqual(edits, {})

    def test_bad_input_changes_nothing(self):
        edits = {}
        for abv, units in (("lots", "pint 568"), ("150", "pint 568"), ("5", ""), ("5", "a pint"),
                           ("5", "keg 50000"), ("5", "pint 0")):
            with self.assertRaises(ValueError, msg=(abv, units)):
                list_edits.edit(edits, LAGER, abv, units, BASE)
        self.assertEqual(edits, {})

    def test_add_a_drink(self):
        edits = {}
        name = list_edits.add(edits, "  Backyard   Lager ", "beer", "4.6", "can 440; pint 568", BASE)
        self.assertEqual(name, "Backyard Lager")
        added = list_edits.apply(BASE, edits)[-1]
        self.assertEqual((added["name"], added["abv"], added["pour"], added["edited"]), ("Backyard Lager", 4.6, False, True))
        list_edits.add(edits, "House Gin", "spirit", "", list_edits.DEFAULT_UNITS["spirit"], BASE)
        self.assertEqual((edits["House Gin"]["abv"], list_edits.apply(BASE, edits)[-1]["pour"]), (None, True))
        # An added drink's own edits stay an added drink.
        list_edits.edit(edits, list_edits.apply(BASE, edits)[-1], "40", "shot 15", BASE)
        self.assertEqual((edits["House Gin"]["added"], edits["House Gin"]["abv"]), (True, 40))

    def test_add_refuses_listed_names_and_bad_drinks(self):
        edits = {}
        for name, kind in (("test lager", "beer"), ("", "beer"), ("=SUM(A1)", "beer"), ("New", "mead")):
            with self.assertRaises(ValueError, msg=name):
                list_edits.add(edits, name, kind, "5", "pint 568", BASE)
        self.assertEqual(edits, {})

    def test_default_units_are_valid(self):
        for kind in list_edits.TYPES:
            self.assertTrue(list_edits.check_units(list_edits.DEFAULT_UNITS[kind]))


class PruneTest(unittest.TestCase):
    def test_edits_a_new_build_has_or_has_changed_are_dropped(self):
        edits = {}
        list_edits.edit(edits, MYSTERY, "5.4", "can 330", BASE)
        list_edits.edit(edits, LAGER, "5.2", "can/bottle 330; pint 568", BASE)
        list_edits.add(edits, "Backyard Lager", "beer", "4.6", "pint 568", BASE)
        self.assertEqual(list_edits.prune(edits, BASE), edits)  # same build: all still needed
        newer = [{**LAGER, "abv": 5.2},  # has the edit, if sorted differently
                 {**MYSTERY, "abv": 6.0},  # changed since: the list wins
                 {**LAGER, "name": "Backyard Lager"}]  # the added drink is listed now
        self.assertEqual(list_edits.prune(edits, newer), {})
        self.assertEqual(list_edits.prune(edits, [LAGER]), {"Test Lager": edits["Test Lager"],
                                                            "Backyard Lager": edits["Backyard Lager"]})

    def test_saved_and_loaded(self):
        path = Path(tempfile.mkdtemp()) / list_edits.FILE
        self.assertEqual(list_edits.load(path), {})
        edits = {}
        list_edits.edit(edits, MYSTERY, "5.4", "can 330", BASE)
        list_edits.save(edits, path)
        self.assertEqual(list_edits.load(path), edits)
        path.write_text("not json", encoding="utf-8")
        self.assertEqual(list_edits.load(path), {})
