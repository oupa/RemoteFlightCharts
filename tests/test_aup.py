"""The AUP reader, against three pages saved from aup.ans.cz (tests/aup). No network."""
import datetime, json, os, sys, tempfile, unittest, zlib
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import aup  # noqa: E402

PAGES = os.path.join(os.path.dirname(__file__), "aup")
CHART = {"airspaces": [{"id": i, "n": n, "k": k} for i, n, k in [
    ("t1", "LKTSA1 BOLETICE", "TSA"), ("t2", "LKTSA2 BREZINA", "TSA"), ("t2a", "LKTSA2A BREZINA", "TSA"),
    ("t3a", "LKTSA3A LIBAVA", "TSA"), ("t3b", "LKTSA3B LIBAVA", "TSA"), ("t20", "LKTSA20 ZDIREC (INACTIVE)", "TSA"),
    ("r36", "LKTRA36 HOLICE", "TRA"), ("r37", "LKTRA37 NOVA PAKA", "TRA"), ("r63", "LKTRA63 PARDUBICE", "TRA"),
    ("r71", "LKTRA71 SMIDARY", "TRA"), ("d9", "LKD9 BRDA", "Danger area"), ("p1", "LKP1 PRAZSKY HRAD", "Prohibited")]]}


def page(day):
    with open(os.path.join(PAGES, f"ANG_{day}.htm"), "rb") as fh:
        return fh.read()


def utc(*a):
    return datetime.datetime(*a, tzinfo=aup.UTC)


class Aup(unittest.TestCase):
    def test_a_quiet_day(self):
        p = aup.parse(page("26122026"))
        self.assertEqual((p["from"], p["until"]), (utc(2026, 12, 26, 6), utc(2026, 12, 27, 6)))
        self.assertEqual(p["sent"], utc(2026, 12, 25, 11, 18, 45))
        self.assertEqual(p["rows"], [])

    def test_rows(self):
        p = aup.parse(page("27122026"))
        self.assertEqual([r["n"] for r in p["rows"]], ["TRA36", "TRA37", "TRA63"])
        r = p["rows"][1]
        self.assertEqual((r["lo"], r["hi"], r["u"], r["a"]), ([9500, "STD"], [39500, "STD"], "LKPD", "OAT"))
        self.assertEqual((r["from"], r["until"]), (utc(2026, 12, 27, 9, 45), utc(2026, 12, 27, 11, 45)))
        self.assertEqual(len(aup.parse(page("16092026"))["rows"]), 60)

    def test_times_round_midnight(self):
        start = utc(2026, 9, 16, 6)
        self.assertEqual(aup.period(start, "05:00", "05:59"), (utc(2026, 9, 17, 5), utc(2026, 9, 17, 5, 59)))
        self.assertEqual(aup.period(start, "06:00", "00:15"), (start, utc(2026, 9, 17, 0, 15)))
        self.assertEqual(aup.period(start, "06:00", "05:59"), (start, utc(2026, 9, 17, 5, 59)))
        self.assertEqual(aup.period(start, "06:00", "06:00"), (start, utc(2026, 9, 17, 6)))
        self.assertEqual(aup.period(start, "05:00", "06:00"), (utc(2026, 9, 17, 5), utc(2026, 9, 17, 6)))

    def test_limits(self):
        self.assertEqual([aup.limit(s) for s in ("GND", "F065", "1000FT/AGL", "3000FT/AMSL")],
                         [[0, "GND"], [6500, "STD"], [1000, "GND"], [3000, "MSL"]])
        with self.assertRaises(aup.PlanError):
            aup.limit("UNL?")

    def test_matching(self):
        areas = aup.reserved(CHART)
        self.assertNotIn("LKD9", areas)
        self.assertEqual(aup.match("TSA2", areas), ["t2"])            # the whole, not its parts
        self.assertEqual(aup.match("TSA3", areas), ["t3a", "t3b"])    # only its parts are charted
        self.assertEqual(aup.match("TSA20", areas), ["t20"])
        self.assertEqual(aup.match("TRA7", areas), [])                # not TRA71

    def test_country(self):
        cz, unknown = aup.country([aup.parse(page("16092026"))], CHART)
        self.assertIn("TRA201", unknown)
        self.assertNotIn("d9", cz["managed"])
        self.assertEqual({i for a in cz["active"] for i in a["ids"]}, {"t1", "t2", "t2a", "t3a", "t3b", "t20", "r36", "r37", "r63"})
        self.assertEqual(sum("t1" in a["ids"] for a in cz["active"]), 3)
        self.assertEqual(cz["active"][0]["from"], "2026-09-16T17:00:00Z")

    def test_a_changed_page_is_an_error(self):
        for bad in (b"<html>Not found</html>", page("26122026").replace(b"N I L", b""), page("27122026").replace(b"C/ AMC", b"X/ AMC")):
            with self.assertRaises(aup.PlanError):
                aup.parse(bad)

    def run_main(self, now, days, previous=None):
        """main() with the saved pages as the site and CHART as the chart; the file it wrote and what it printed."""
        def get(url, tries=3):
            if "ANG_" in url:
                day = url.split("ANG_")[1][:8]
                return page(day) if day in days else None
            if url == "manifest":
                return json.dumps({"countries": [{"cc": "CZ", "url": "cz"}]}).encode()
            c = zlib.compressobj(9, zlib.DEFLATED, -15)
            return c.compress(json.dumps(CHART).encode()) + c.flush()
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "a.json")
            argv = ["aup.py", out, "--manifest", "manifest", "--now", now]
            if previous:
                with open(os.path.join(d, "old.json"), "w") as fh:
                    json.dump(previous, fh)
                argv += ["--previous", os.path.join(d, "old.json")]
            with mock.patch.object(aup, "get", get), mock.patch.object(sys, "argv", argv), mock.patch("builtins.print") as pr:
                aup.main()
            with open(out, encoding="utf-8") as fh:
                return json.load(fh), pr.call_args_list[-1].args[0]

    def test_today_and_tomorrow(self):
        data, changed = self.run_main("2026-12-26T12:00:00", {"26122026", "27122026"})
        self.assertEqual(len(data["countries"]["CZ"]["plans"]), 2)
        self.assertEqual(changed, "changed: 1")
        # Before 06:00 UTC the plan of the day before is still valid; an hour later nothing changed.
        again, changed = self.run_main("2026-12-27T05:30:00", {"26122026", "27122026"}, previous=data)
        self.assertEqual(changed, "changed: 0")
        self.assertNotEqual(again["generated"], data["generated"])

    def test_no_plan_is_an_error(self):
        with self.assertRaises(SystemExit):
            self.run_main("2026-12-28T12:00:00", {"27122026"})


if __name__ == "__main__":
    unittest.main()
