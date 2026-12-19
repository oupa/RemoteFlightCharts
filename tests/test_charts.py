"""python3 -m unittest discover -s tests   (from the repo root; no network, no API key)"""
import hashlib, io, json, math, os, sys, tempfile, unittest, urllib.error, zlib
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import charts  # noqa: E402


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read(path):
    with open(path, "rb") as fh:
        return fh.read()

AIRSPACE = {"_id": "a1", "name": "PRAHA CTR", "type": 4, "icaoClass": 3, "country": "CZ",
            "lowerLimit": {"value": 0, "unit": 1, "referenceDatum": 0},
            "upperLimit": {"value": 65, "unit": 6, "referenceDatum": 2},
            "geometry": {"type": "Polygon", "coordinates": [[[14.1, 50.0], [14.4, 50.0], [14.4, 50.0], [14.4, 50.2],
                                                             [14.1, 50.2], [14.1, 50.0]]]}}
CLASS_B = {"_id": "a2", "name": "LAS VEGAS CLASS B", "type": 0, "icaoClass": 1, "country": "US",
           "lowerLimit": {"value": 1500, "unit": 0, "referenceDatum": 1},
           "upperLimit": {"value": 10000, "unit": 1, "referenceDatum": 1},
           "geometry": {"type": "MultiPolygon", "coordinates": [[[[-115.2, 36.0], [-115.0, 36.0], [-115.0, 36.2], [-115.2, 36.0]]],
                                                                [[[-115.5, 36.3], [-115.4, 36.3], [-115.4, 36.4], [-115.5, 36.3]]]]}}
AIRPORT = {"_id": "p1", "name": "Praha Ruzyne", "icaoCode": "LKPR", "type": 3, "country": "CZ",
           "geometry": {"type": "Point", "coordinates": [14.26, 50.1]},
           "elevation": {"value": 380, "unit": 0, "referenceDatum": 1},
           "runways": [{"designator": "06", "trueHeading": 63, "operations": 0, "mainRunway": True, "turnDirection": 1,
                        "dimension": {"length": {"value": 3715, "unit": 0}, "width": {"value": 45, "unit": 0}},
                        "surface": {"mainComposite": 0},
                        "thresholdLocation": {"geometry": {"type": "Point", "coordinates": [14.237941, 50.093412]},
                                              "elevation": {"value": 371, "unit": 0, "referenceDatum": 1}},
                        "declaredDistance": {"tora": {"value": 3715, "unit": 0}, "lda": {"value": 3500, "unit": 0}},
                        "lightingSystem": [8, 2, 3], "visualApproachAids": [1],
                        "instrumentApproachAids": [{"identifier": "IRV", "type": 0, "frequency": {"value": "109.500", "unit": 2}}]},
                       {"designator": "24", "trueHeading": 243, "operations": 0, "turnDirection": 2, "landingOnly": True,
                        "dimension": {"length": {"value": 3715, "unit": 0}},
                        "surface": {"mainComposite": 0}},
                       {"designator": "04", "trueHeading": 42, "operations": 2, "dimension": {"length": {"value": 2000, "unit": 0}},
                        "surface": {"mainComposite": 1}},
                       {"designator": "12", "trueHeading": 124, "operations": 0, "dimension": {"length": {"value": 3250, "unit": 0}},
                        "surface": {"mainComposite": 1}}],
           "iataCode": "PRG", "magneticDeclination": 5.04, "trafficType": [0, 1], "ppr": False, "private": False,
           "services": {"fuelTypes": [1, 3, 9]}, "remarks": "  Slot   required.\n" + "x" * 400,
           "frequencies": [{"value": "118.100", "unit": 2, "type": 14, "name": "PRAHA TOWER", "primary": True},
                           {"value": "", "unit": 2, "type": 9}]}
NDB = {"_id": "n1", "name": "Lima", "identifier": "L", "type": 2, "country": "CZ",
       "geometry": {"type": "Point", "coordinates": [14.3, 50.05]}, "frequency": {"value": "339.000", "unit": 1}}
VOR = {"_id": "n2", "name": "Vlasim", "identifier": "VLM", "type": 4, "country": "CZ",
       "geometry": {"type": "Point", "coordinates": [14.9, 49.7]}, "frequency": {"value": "114.300", "unit": 2}}
POINT = {"_id": "r1", "name": "NEPTUN", "compulsory": True, "country": "CZ", "geometry": {"type": "Point", "coordinates": [14.0, 50.3]},
         "airports": ["p1"]}


class Convert(unittest.TestCase):
    def test_airspace(self):
        a = charts.airspace(AIRSPACE)
        self.assertEqual((a["c"], a["k"], a["cl"]), ("D", "CTR", "D"))      # drawn by its class
        self.assertEqual(a["lo"], [0, "GND"])
        self.assertEqual(a["hi"], [6500, "STD"])
        self.assertEqual(a["p"][0][:4], [50.0, 14.1, 50.0, 14.4])          # lat, lon; repeated point dropped
        self.assertEqual(len(a["p"][0]), 10)
        self.assertEqual(a["b"], [50.0, 14.1, 50.2, 14.4])

    def test_airspace_frequencies(self):
        self.assertNotIn("f", charts.airspace(AIRSPACE))                    # none listed: no key
        a = charts.airspace(dict(AIRSPACE, frequencies=[
            {"value": "119.700", "unit": 2, "name": "PRAHA DIRECTOR"},
            {"value": "120.100", "unit": 2, "name": "PRAHA RADAR", "primary": True},
            {"value": "119.700", "unit": 2, "name": "PRAHA DIRECTOR"},       # duplicate
            {"value": "", "unit": 2, "name": "NO VALUE"}]))
        self.assertEqual(a["f"], [["120.100", "PRAHA RADAR"], ["119.700", "PRAHA DIRECTOR"]])
        # Bare strings: a frequency is kept without a name, anything else (an ID) skipped.
        a = charts.airspace(dict(AIRSPACE, frequencies=["126.100", "60085dd4268e90000eb327ce", 7]))
        self.assertEqual(a["f"], [["126.100", ""]])
        self.assertNotIn("f", charts.airspace(dict(AIRSPACE, frequencies="126.100")))
        # An object written out as a JSON string, as openAIP sends some.
        a = charts.airspace(dict(AIRSPACE, frequencies=[
            '{ "value": "129.900", "unit": 2 }',
            '{ "value": "123.625", "primary": true, "unit": 2, "name": "WIEN RADAR", "_id": { "$oid": "6841d89b41b06db84bc7fe98" } }']))
        self.assertEqual(a["f"], [["123.625", "WIEN RADAR"], ["129.900", ""]])

    def test_class_by_icao_class_and_metres_and_multipolygon(self):
        a = charts.airspace(CLASS_B)
        self.assertEqual(a["c"], "B")
        self.assertNotIn("k", a)
        self.assertEqual(a["lo"], [4921, "MSL"])
        self.assertEqual(len(a["p"]), 2)

    def test_category_by_type_without_class(self):
        a = charts.airspace(dict(AIRSPACE, type=1, icaoClass=8))
        self.assertEqual((a["c"], a["k"]), ("RESTRICTED", "Restricted"))
        self.assertNotIn("cl", a)
        self.assertEqual(charts.airspace(dict(AIRSPACE, type=13, icaoClass=6))["c"], "ATZ")

    def test_simplify_dense_arc(self):
        # A circle of 2,000 points (radius ~5 km) keeps its shape within 50 m with far fewer points.
        ring = []
        for i in range(2001):
            ang = 2 * math.pi * i / 2000
            ring += [50.0 + 0.045 * math.sin(ang), 14.0 + 0.07 * math.cos(ang)]
        out = charts.simplify(ring)
        self.assertLess(len(out) // 2, 120)
        self.assertGreater(len(out) // 2, 10)
        self.assertEqual(out[:2], out[-2:])                                 # still closed
        self.assertTrue(all(round(v, 4) == v for v in out))

    def test_airspace_without_geometry(self):
        self.assertIsNone(charts.airspace(dict(AIRSPACE, geometry={"type": "Polygon", "coordinates": [[[1, 2], [1, 2]]]})))

    def test_airport(self):
        p = charts.airport(AIRPORT)
        self.assertEqual((p["i"], p["t"], p["la"], p["lo"], p["el"]), ("LKPR", "INTL_APT", 50.1, 14.26, 1247))
        # Closed 04 left out; the first four fields are those of the first format 2 release.
        self.assertEqual([r[:4] for r in p["r"]], [["06/24", 63, 3715, "ASPH"], ["12", 124, 3250, "CONC"]])
        self.assertEqual(p["f"], [["118.100", "TOWER", "PRAHA TOWER"]])
        self.assertEqual((p["ia"], p["md"], p["tt"], p["fu"]), ("PRG", 5.0, ["VFR", "IFR"], ["AVGAS", "JET A1"]))
        self.assertNotIn("pp", p)
        self.assertTrue(p["rm"].startswith("Slot required. xxx") and len(p["rm"]) == charts.REMARKS_MAX)

    def test_runway_ends(self):
        r06_24, r12 = charts.airport(AIRPORT)["r"]
        self.assertEqual(r06_24[4], 45)
        e06, e24 = r06_24[5]
        self.assertEqual(e06, {"d": "06", "h": 63, "la": 50.09341, "lo": 14.23794, "el": 1217, "ds": [3715, 0, 0, 3500],
                               "ap": [["ILS", "IRV", "109.500"]], "li": ["ALS", "EDGE", "CL"], "va": ["PAPI"],
                               "tc": "L", "m": 1})
        self.assertEqual(e24, {"d": "24", "h": 243, "x": "LDG"})          # "both ways" circuit: no "tc"
        self.assertEqual((r12[4], [e["d"] for e in r12[5]]), (0, ["12"]))   # one-way, no width given

    def test_navaids(self):
        self.assertEqual((charts.navaid(NDB)["f"], charts.navaid(NDB)["u"], charts.navaid(NDB)["t"]), ("339", "kHz", "NDB"))
        self.assertEqual((charts.navaid(VOR)["f"], charts.navaid(VOR)["u"], charts.navaid(VOR)["t"]), ("114.300", "MHz", "VOR-DME"))

    def test_point(self):
        self.assertEqual(charts.reporting_point(POINT), {"id": "r1", "n": "NEPTUN", "la": 50.3, "lo": 14.0, "c": 1})
        self.assertEqual(charts.reporting_point(POINT, {"p1": "LKPR"})["a"], "LKPR")


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.raw = os.path.join(self.tmp.name, "raw")
        os.makedirs(self.raw)
        self.write(airspaces=[AIRSPACE, CLASS_B], airports=[AIRPORT, dict(AIRPORT, _id="x", country=None)],
                   navaids=[NDB, VOR], points=[POINT])

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, **kinds):
        for k, v in kinds.items():
            with open(os.path.join(self.raw, k + ".json"), "w") as fh:
                json.dump(v, fh)

    def run_build(self, out, previous=None, today="2026-12-01"):
        with mock.patch("sys.stdout", io.StringIO()):
            return charts.build(self.raw, out, "https://example.test/dl/", previous, today)

    def test_files_and_manifest(self):
        out = os.path.join(self.tmp.name, "out")
        self.assertEqual(self.run_build(out), 2)
        m = load(os.path.join(out, "manifest.json"))
        self.assertEqual(m["format"], 2)
        self.assertEqual([c["cc"] for c in m["countries"]], ["CZ", "US"])
        cz = m["countries"][0]
        blob = read(os.path.join(out, "cz.json.deflate"))
        self.assertEqual(cz["sha256"], hashlib.sha256(blob).hexdigest())
        self.assertEqual(cz["bytes"], len(blob))
        self.assertEqual(cz["url"], "https://example.test/dl/cz.json.deflate")
        self.assertEqual(cz["counts"], {"airspaces": 1, "airports": 1, "navaids": 2, "points": 1})
        chart = json.loads(zlib.decompress(blob, -15))                      # raw DEFLATE, as iOS reads it
        self.assertEqual(cz["size"], len(json.dumps(chart, ensure_ascii=False, separators=(",", ":")).encode()))
        self.assertEqual((chart["format"], chart["cc"], chart["date"]), (2, "cz", "2026-12-01"))
        self.assertEqual(cz["b"], [49.7, 14.0, 50.3, 14.9])
        self.assertEqual(chart["points"][0]["a"], "LKPR")                    # linked to its airport

    def test_unchanged_country_keeps_date_and_bytes(self):
        first, second = os.path.join(self.tmp.name, "1"), os.path.join(self.tmp.name, "2")
        self.run_build(first)
        self.write(navaids=[NDB, dict(VOR, name="Vlasim VOR")])              # CZ changes, US does not
        changed = self.run_build(second, os.path.join(first, "manifest.json"), today="2027-01-01")
        self.assertEqual(changed, 1)
        m = {c["cc"]: c for c in load(os.path.join(second, "manifest.json"))["countries"]}
        self.assertEqual(m["CZ"]["date"], "2027-01-01")
        self.assertEqual(m["US"]["date"], "2026-12-01")
        self.assertEqual(read(os.path.join(first, "us.json.deflate")),
                         read(os.path.join(second, "us.json.deflate")))


class Fetch(unittest.TestCase):
    def test_pages_and_retries_on_429(self):
        pages = {1: {"items": [{"_id": "1"}], "page": 1, "totalPages": 2, "nextPage": 2},
                 2: {"items": [{"_id": "2"}], "page": 2, "totalPages": 2}}
        calls = []

        def fake_get(url, key, tries=8):
            calls.append(url)
            return pages[int(url.split("page=")[1].split("&")[0])]

        with tempfile.TemporaryDirectory() as raw, mock.patch.object(charts, "get_json", fake_get), \
                mock.patch("sys.stdout", io.StringIO()), mock.patch("time.sleep"):
            charts.fetch(raw, "key")
            self.assertEqual(load(os.path.join(raw, "navaids.json")), [{"_id": "1"}, {"_id": "2"}])
        self.assertEqual(len(calls), 8)
        self.assertTrue(calls[-1].startswith(charts.API + "/reporting-points?page=2"))

    def test_get_json_waits_on_429(self):
        err = urllib.error.HTTPError("u", 429, "Too Many Requests", {"Retry-After": "3"}, None)
        ok = mock.MagicMock()
        ok.__enter__.return_value = io.BytesIO(b'{"items": []}')
        with mock.patch("urllib.request.urlopen", side_effect=[err, ok]), mock.patch("time.sleep") as sleep, \
                mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(charts.get_json("https://example.test/x", "k"), {"items": []})
        sleep.assert_called_once_with(3.0)

    def test_get_json_gives_up_on_403(self):
        err = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(urllib.error.HTTPError):
                charts.get_json("https://example.test/x", "k")


if __name__ == "__main__":
    unittest.main()
