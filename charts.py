#!/usr/bin/env python3
"""RemoteFlight charts: openAIP data -> one compact chart file per country, for RF GPS.

  OPENAIP_API_KEY=... python3 charts.py fetch raw/            download everything from openAIP
  python3 charts.py build raw/ out/ --base-url URL [--previous old-manifest.json]
  python3 charts.py all out/ --base-url URL [--previous ...]   fetch into out/raw, then build

fetch pages through the openAIP Core API (https://api.core.openaip.net/api) for airspaces,
airports, navaids and reporting points, the whole world at once, and saves raw/<kind>.json.
It waits and retries on HTTP 429 (rate limit) and on 5xx answers, as openAIP asks. It also
saves OurAirports' airports and runways (raw/ourairports-airports.csv, -runways.csv; public
domain, https://ourairports.com/data/): openAIP rarely has runway threshold positions outside
the US, so build takes the runway ends from OurAirports where openAIP has none (place_runways).

build groups the items by country and writes, per country:
  out/<cc>.json.deflate   the chart (format 2 below), raw DEFLATE, which iOS reads with
                          NSData.decompressed(using: .zlib)
  out/manifest.json       {"format": 2, "generated", "source", "license", "attribution",
                           "countries": [{"cc", "date", "bytes", "sha256", "url", "b", "counts"}]}
A country whose content did not change since --previous keeps its old date, so apps only
download what changed. build prints "changed: N" so a workflow can skip publishing.

Chart format 2 (short keys keep it small; RF GPS's ChartStore also reads format 1 files):
  {"format": 2, "cc", "source": "openAIP", "date",
   "airspaces": [{"id", "n" name, "c" category, "k" kind name or absent, "cl" ICAO class or absent,
                  "lo": [ft, ref], "hi": [ft, ref], "b": [minLat, minLon, maxLat, maxLon],
                  "p": [[lat, lon, lat, lon, ...], ...],
                  "f" [[MHz, name], ...] the primary first, only when openAIP lists any}],
   "airports":  [{"id", "i" ICAO or "", "n", "t" type, "la", "lo", "el" ft,
                  "r": [[name, true course, length m, surface, width m, [end, ...]]],
                  "f": [[MHz, type, name]],
                  and only when set: "ia" IATA, "md" magnetic declination (east +), "tt" ["VFR", "IFR"],
                  "pp" 1 PPR, "pv" 1 private, "sk" 1 skydiving, "wi" 1 winch only,
                  "fu" ["AVGAS", "JET A1", ...], "rm" remarks (at most REMARKS_MAX characters)}],
     a runway end (one per direction; the first four "r" fields are all format 2's first release had,
     so older apps read the new files): {"d" designator, "h" true heading, and when known:
     "la", "lo" threshold, "el" threshold ft (from openAIP; where it has none, OurAirports' runway end,
     marked "pe" 1), "ds" [TORA, TODA, ASDA, LDA] m (0 unknown),
     "ap" [[ILS/LOC/LDA/L/DME/GP, ident, frequency]], "li" lighting ["ALS", "EDGE", ...],
     "va" ["PAPI", ...], "tc" "L"/"R" (traffic circuit: the direction of the turns), "m" 1 main runway,
     "x" "LDG" landing only / "TO" take-off only}
   "navaids":   [{"id", "i" ident, "n", "t" type, "la", "lo", "f" frequency, "u" unit}],
   "points":    [{"id", "n", "la", "lo", "c" compulsory 0/1, "a" airport ICAO or name, if openAIP links one}]}
Altitudes are feet with a reference "MSL", "GND" or "STD" (a flight level, ft = FL * 100).
Airspace outlines are simplified to within SIMPLIFY_M metres (openAIP's US class E areas have a
point every ~35 m, 67 MB for the US alone) and rounded to 4 decimals (~11 m); points to 5.
"c" is the drawing category: the ICAO class letter for CTR/TMA/CTA-type areas with class A-E, else
the type's category (RESTRICTED, DANGER, ...); "k" keeps the type's name ("CTR", "TMA", ...).
"id" is openAIP's _id. openAIP data is CC BY-NC 4.0: the app credits openAIP and the data stays free.
"""
import argparse, csv, datetime, hashlib, json, math, os, re, sys, time, urllib.error, urllib.request, zlib

API = os.environ.get("OPENAIP_API_URL", "https://api.core.openaip.net/api")
KINDS = {"airspaces": "airspaces", "airports": "airports", "navaids": "navaids", "points": "reporting-points"}
M_TO_FT = 3.28084

# openAIP Core API enums (from its OpenAPI schemas, read 2026-12-16).
ASP_TYPES = {0: None, 1: "Restricted", 2: "Danger area", 3: "Prohibited", 4: "CTR", 5: "TMZ", 6: "RMZ",
             7: "TMA", 8: "TRA", 9: "TSA", 10: "FIR", 11: "UIR", 12: "ADIZ", 13: "ATZ", 14: "MATZ",
             15: "Airway", 16: "Military training route", 17: "Alert area", 18: "Warning area",
             19: "Protected area", 20: "HTZ", 21: "Gliding sector", 22: "Transponder setting area",
             23: "TIZ", 24: "TIA", 25: "Military training area", 26: "CTA", 27: "ACC sector",
             28: "Sport or recreation area", 29: "Low overflight restriction", 30: "Military route",
             31: "TSA/TRA feeding route", 32: "VFR sector", 33: "FIS sector", 34: "LTA", 35: "UTA",
             36: "Military CTR"}
# The app's drawing category for a type; None: by ICAO class.
ASP_CATEGORY = {1: "RESTRICTED", 2: "DANGER", 3: "PROHIBITED", 4: "CTR", 36: "CTR", 5: "TMZ", 6: "RMZ",
                7: "TMA", 10: "FIR", 11: "FIR", 13: "ATZ", 14: "ATZ", 20: "ATZ", 21: "GLIDING",
                8: "TRA", 9: "TRA", 25: "TRA", 17: "DANGER", 18: "DANGER", 12: "ADIZ"}
ICAO_CLASS = {0: "A", 1: "B", 2: "C", 3: "D", 4: "E", 5: "F", 6: "G"}
APT_TYPES = {0: "APT", 1: "GLIDING", 2: "AF_CIVIL", 3: "INTL_APT", 4: "HELI_MIL", 5: "AF_MIL",
             6: "UL_FLYING_SITE", 7: "HELI_CIVIL", 8: "AD_CLOSED", 9: "APT_IFR", 10: "AF_WATER",
             11: "LDG_STRIP", 12: "AG_STRIP", 13: "ALTIPORT"}
FREQ_TYPES = {0: "APPROACH", 1: "APRON", 2: "ARRIVAL", 3: "CENTER", 4: "CTAF", 5: "DELIVERY",
              6: "DEPARTURE", 7: "FIS", 8: "GLIDING", 9: "GROUND", 10: "INFO", 11: "MULTICOM",
              12: "UNICOM", 13: "RADAR", 14: "TOWER", 15: "ATIS", 16: "RADIO", 17: "OTHER", 18: "AIRMET",
              19: "AWOS", 20: "LIGHTS", 21: "VOLMET", 22: "AFIS", 23: "ASOS", 24: "AWIS", 25: "EMERGENCY",
              26: "CLEARANCE", 27: "RCO", 28: "GCO", 29: "FSS", 30: "CLASS C", 31: "CLASS B",
              32: "VFR ADVISORY", 33: "TRSA"}
SURFACES = {0: "ASPH", 1: "CONC", 2: "GRAS", 3: "SAND", 4: "WATE", 5: "BITU", 6: "BRIC", 7: "MACA",
            8: "STON", 9: "CORA", 10: "CLAY", 11: "LATE", 12: "GRVL", 13: "EART", 14: "ICE", 15: "SNOW",
            16: "LAMI", 17: "META", 18: "MATS", 19: "PSP", 20: "WOOD", 21: "NBIT", 22: "UNKN"}
NAV_TYPES = {0: "DME", 1: "TACAN", 2: "NDB", 3: "VOR", 4: "VOR-DME", 5: "VORTAC", 6: "DVOR",
             7: "DVOR-DME", 8: "DVORTAC"}
LIMIT_REF = {0: "GND", 1: "MSL", 2: "STD"}
APPROACH_AIDS = {0: "ILS", 1: "LOC", 2: "LDA", 3: "L", 4: "DME", 5: "GP"}
LIGHTS = {0: "REIL", 1: "END", 2: "EDGE", 3: "CL", 4: "TDZ", 5: "TWY-OFF", 6: "TWY-ON", 7: "LAHSO", 8: "ALS", 9: "THR"}
VISUAL_AIDS = {0: "VASI", 1: "PAPI", 2: "TRI-VASI", 3: "PVASI", 4: "AOES"}
FUELS = {0: "SUPER PLUS", 1: "AVGAS", 2: "JET A", 3: "JET A1", 4: "JET B", 5: "DIESEL", 6: "AVGAS UL91"}
REMARKS_MAX = 300
# Types drawn by their ICAO class when they have one (A-E): Other, CTR, TMA, CTA, military CTR.
CLASS_TYPES = {0, 4, 7, 26, 36}
SIMPLIFY_M = 50.0


# ---------------------------------------------------------------------------------------- fetch

def get_json(url, key, tries=8):
    """GET with the API key; waits and retries on 429 and 5xx (Retry-After if given)."""
    delay = 5.0
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={"x-openaip-api-key": key, "Accept": "application/json",
                                                   "User-Agent": "RemoteFlightCharts/1"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise
            wait = e.headers.get("Retry-After")
            wait = float(wait) if wait and wait.replace(".", "", 1).isdigit() else delay
            print(f"  HTTP {e.code}, waiting {wait:.0f} s", file=sys.stderr)
        except (urllib.error.URLError, TimeoutError) as e:
            wait = delay
            print(f"  {e}, waiting {wait:.0f} s", file=sys.stderr)
        time.sleep(wait)
        delay = min(delay * 2, 300)
    raise SystemExit(f"giving up on {url}")


def fetch(raw_dir, key, limit=1000, pause=0.5):
    os.makedirs(raw_dir, exist_ok=True)
    for kind, path in KINDS.items():
        items, page = [], 1
        while True:
            data = get_json(f"{API}/{path}?page={page}&limit={limit}", key)
            items += data.get("items", [])
            total = data.get("totalPages", page)
            print(f"{kind}: page {page}/{total}, {len(items)} items")
            if not data.get("nextPage") or page >= total:
                break
            page = data["nextPage"]
            time.sleep(pause)
        with open(os.path.join(raw_dir, kind + ".json"), "w", encoding="utf-8") as fh:
            json.dump(items, fh, ensure_ascii=False)


OURAIRPORTS = os.environ.get("OURAIRPORTS_URL", "https://davidmegginson.github.io/ourairports-data")


def fetch_ourairports(raw_dir):
    """OurAirports' airports and runways, for the runway ends openAIP lacks. Optional: a failed
    download leaves the charts as openAIP has them."""
    os.makedirs(raw_dir, exist_ok=True)
    for name in ("airports", "runways"):
        url, path = f"{OURAIRPORTS}/{name}.csv", os.path.join(raw_dir, f"ourairports-{name}.csv")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "RemoteFlightCharts/1"})
            with urllib.request.urlopen(req, timeout=120) as r, open(path, "wb") as fh:
                fh.write(r.read())
            print(f"ourairports {name}: {os.path.getsize(path)} bytes")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            print(f"ourairports {name}: not downloaded ({e}); runways keep openAIP's positions", file=sys.stderr)
            if os.path.exists(path):
                os.remove(path)


# ---------------------------------------------------------------------------------------- runway ends

def _designator(d):
    """'06L' and '6L' alike; '' for something that is not a runway number."""
    m = re.fullmatch(r"0*(\d{1,2})([LCR]?)", (d or "").strip().upper())
    return f"{int(m.group(1))}{m.group(2)}" if m else ""


def _metres_apart(lat1, lon1, lat2, lon2):
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot((lat2 - lat1) * 110_540, (lon2 - lon1) * 111_320 * k)


def _bearing(lat1, lon1, lat2, lon2):
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return math.degrees(math.atan2((lon2 - lon1) * k, lat2 - lat1)) % 360


def _angle(a, b):
    return abs((a - b + 180) % 360 - 180)


class RunwayEnds:
    """OurAirports' runways that have both ends, found by airport code or by position."""
    CELL = 0.1                                          # degrees, for the position lookup

    def __init__(self, raw_dir):
        self.by_code, self.cells, self.placed, self.missing = {}, {}, 0, 0
        apath = os.path.join(raw_dir, "ourairports-airports.csv")
        rpath = os.path.join(raw_dir, "ourairports-runways.csv")
        if not (os.path.exists(apath) and os.path.exists(rpath)):
            return
        rwys = {}
        with open(rpath, encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                try:
                    if r.get("closed") == "1":
                        continue
                    le = (float(r["le_latitude_deg"]), float(r["le_longitude_deg"]))
                    he = (float(r["he_latitude_deg"]), float(r["he_longitude_deg"]))
                except (KeyError, ValueError):
                    continue
                elev = {}
                for side in ("le", "he"):
                    try:
                        elev[side] = int(round(float(r[f"{side}_elevation_ft"])))
                    except (KeyError, ValueError):
                        pass
                rwys.setdefault(r.get("airport_ident", ""), []).append(
                    {"le": _designator(r.get("le_ident")), "he": _designator(r.get("he_ident")),
                     "le_at": le, "he_at": he, "elev": elev})
        with open(apath, encoding="utf-8", newline="") as fh:
            for a in csv.DictReader(fh):
                ends = rwys.get(a.get("ident", ""))
                if not ends:
                    continue
                try:
                    lat, lon = float(a["latitude_deg"]), float(a["longitude_deg"])
                except (KeyError, ValueError):
                    continue
                entry = {"at": (lat, lon), "runways": ends}
                for key in ("ident", "gps_code", "icao_code"):
                    code = (a.get(key) or "").strip().upper()
                    if len(code) == 4 and code.isalnum():
                        self.by_code.setdefault(code, entry)
                cell = (int(lat // self.CELL), int(lon // self.CELL))
                self.cells.setdefault(cell, []).append(entry)

    def _near(self, lat, lon, within_m):
        best, best_d = None, within_m
        cy, cx = int(lat // self.CELL), int(lon // self.CELL)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for e in self.cells.get((cy + dy, cx + dx), ()):
                    d = _metres_apart(lat, lon, *e["at"])
                    if d < best_d:
                        best, best_d = e, d
        return best

    def place(self, apt):
        """Gives the runway ends of a converted airport ("r") OurAirports' positions where openAIP has
        none. Only when the airport is within 5 km, the designators match, the ends lie along the
        runway's heading (15°) and are as far apart as its length (20 %, at least 150 m)."""
        todo = [r for r in apt.get("r", []) if any("la" not in e for e in r[5])]
        if not todo or not self.cells:
            return
        self.missing += len(todo)
        cand = self.by_code.get((apt.get("i") or "").upper())
        if cand is None or _metres_apart(apt["la"], apt["lo"], *cand["at"]) > 5000:
            cand = self._near(apt["la"], apt["lo"], 3000)
        if cand is None:
            return
        for r in todo:
            names = [_designator(e["d"]) for e in r[5]]
            for o in cand["runways"]:
                if not all(names) or len(set(names)) != len(names) or not set(names) <= {o["le"], o["he"]}:
                    continue
                at = {o["le"]: o["le_at"], o["he"]: o["he_at"]}
                length = _metres_apart(*o["le_at"], *o["he_at"])
                if r[2] and abs(length - r[2]) > max(150, 0.2 * r[2]):
                    break
                ok = True
                for e, n in zip(r[5], names):
                    other = next((at[m] for m in at if m != n), None)
                    if other is None or _angle(_bearing(*at[n], *other), e["h"]) > 15:
                        ok = False
                if not ok:
                    break
                for e, n in zip(r[5], names):
                    if "la" not in e:
                        e["la"], e["lo"] = r5(at[n][0]), r5(at[n][1])
                        e["pe"] = 1
                        side = "le" if n == o["le"] else "he"
                        if "el" not in e and side in o["elev"]:
                            e["el"] = o["elev"][side]
                self.placed += 1
                break


# ---------------------------------------------------------------------------------------- build

def r5(x):
    return round(float(x), 5)


def simplify(flat, tol_m=SIMPLIFY_M):
    """Douglas-Peucker on a closed ring of [lat, lon, lat, lon, ...], in metres on a local plane."""
    n = len(flat) // 2
    if n > 4:
        lat0 = math.radians(sum(flat[0::2]) / n)
        xs = [flat[2 * i + 1] * 111320.0 * math.cos(lat0) for i in range(n)]
        ys = [flat[2 * i] * 111320.0 for i in range(n)]
        keep = [False] * n
        keep[0] = keep[-1] = True
        stack, t2 = [(0, n - 1)], tol_m * tol_m
        while stack:
            a, b = stack.pop()
            if b <= a + 1:
                continue
            ax, ay = xs[a], ys[a]
            dx, dy = xs[b] - ax, ys[b] - ay
            l2 = dx * dx + dy * dy
            best, bi = -1.0, -1
            for i in range(a + 1, b):
                px, py = xs[i] - ax, ys[i] - ay
                t = 0.0 if l2 == 0 else max(0.0, min(1.0, (px * dx + py * dy) / l2))
                ex, ey = px - t * dx, py - t * dy
                d2 = ex * ex + ey * ey
                if d2 > best:
                    best, bi = d2, i
            if best > t2:
                keep[bi] = True
                stack += [(a, bi), (bi, b)]
        kept = [i for i in range(n) if keep[i]]
        if len(kept) >= 4:
            flat = [v for i in kept for v in (flat[2 * i], flat[2 * i + 1])]
    out, last = [], None
    for i in range(0, len(flat) - 1, 2):
        p = (round(flat[i], 4), round(flat[i + 1], 4))
        if p != last:
            out += p
            last = p
    return out


def limit(v):
    if not v:
        return [0, "GND"]
    value, unit, ref = v.get("value", 0), v.get("unit", 1), LIMIT_REF.get(v.get("referenceDatum", 1), "MSL")
    if unit == 6:                       # flight level
        return [int(round(value * 100)), "STD"]
    if unit == 0:                       # metres
        value *= M_TO_FT
    return [int(round(value)), ref]


def point(item):
    lon, lat = item["geometry"]["coordinates"][:2]
    return r5(lat), r5(lon)


def airspace(a):
    g = a.get("geometry") or {}
    rings = g.get("coordinates") or []
    if g.get("type") == "MultiPolygon":
        rings = [r for poly in rings for r in poly]
    polys = []
    for ring in rings:
        flat, last = [], None
        for lon, lat, *_ in ring:
            p = (r5(lat), r5(lon))
            if p != last:
                flat += p
                last = p
        flat = simplify(flat) if len(flat) >= 6 else flat
        if len(flat) >= 6:
            polys.append(flat)
    if not polys:
        return None
    lats = [v for p in polys for v in p[0::2]]
    lons = [v for p in polys for v in p[1::2]]
    t, cls = a.get("type", 0), ICAO_CLASS.get(a.get("icaoClass"))
    if t in CLASS_TYPES and cls in ("A", "B", "C", "D", "E"):
        category = cls
    else:
        category = ASP_CATEGORY.get(t) or cls or "OTHER"
    out = {"id": a["_id"], "n": a.get("name", ""), "c": category, "lo": limit(a.get("lowerLimit")),
           "hi": limit(a.get("upperLimit")), "b": [min(lats), min(lons), max(lats), max(lons)], "p": polys}
    if ASP_TYPES.get(t):
        out["k"] = ASP_TYPES[t]
    if cls:
        out["cl"] = cls
    freqs = airspace_frequencies(a.get("frequencies"))
    if freqs:
        out["f"] = freqs
    return out


FREQ_RE = re.compile(r"^\d{3}\.\d{1,3}$")
ODD_FREQUENCIES = []          # a few entries of an unexpected shape, printed by build for a look
SKIPPED_FREQUENCIES = [0]     # how many entries were skipped


def airspace_frequencies(fs):
    """[[MHz, name], ...] with the primary first, then openAIP's order; duplicates dropped.
    openAIP's schema has objects {"value", "unit", "name", "primary", "remarks"}; a bare
    frequency string is taken as one without a name. Some come as such an object written out as
    a JSON string (seen 2026-12-19, with a MongoDB-style "_id"); those are read. Anything else is
    skipped."""
    entries = []
    for f in fs if isinstance(fs, list) else []:
        if isinstance(f, str) and f.lstrip().startswith("{"):
            try:
                f = json.loads(f)
            except ValueError:
                pass
        if isinstance(f, dict):
            entries.append(f)
        elif isinstance(f, str) and FREQ_RE.match(f.strip()):
            entries.append({"value": f.strip()})
        else:
            SKIPPED_FREQUENCIES[0] += 1
            if len(ODD_FREQUENCIES) < 5:
                ODD_FREQUENCIES.append(f)
    out, seen = [], set()
    for f in sorted(entries, key=lambda f: not f.get("primary")):
        v = str(f.get("value") or "").strip()
        name = str(f.get("name") or "").strip()
        if v and (v, name) not in seen:
            seen.add((v, name))
            out.append([v, name])
    return out


def metres(v):
    return int((v or {}).get("value") or 0)


def runway_end(r):
    """One runway direction: what a pilot looks up for it (threshold, distances, ILS, lights)."""
    end = {"d": r["designator"], "h": int(r.get("trueHeading", 0))}
    thr = r.get("thresholdLocation") or {}
    coords = (thr.get("geometry") or {}).get("coordinates")
    if coords and len(coords) >= 2:
        end["la"], end["lo"] = r5(coords[1]), r5(coords[0])
        if (thr.get("elevation") or {}).get("value") is not None:
            end["el"] = int(round(thr["elevation"]["value"] * M_TO_FT))
    dd = r.get("declaredDistance") or {}
    ds = [metres(dd.get(k)) for k in ("tora", "toda", "asda", "lda")]
    if any(ds):
        end["ds"] = ds
    aids = [[APPROACH_AIDS[a["type"]], a.get("identifier", ""), (a.get("frequency") or {}).get("value", "")]
            for a in r.get("instrumentApproachAids") or [] if a.get("type") in APPROACH_AIDS]
    if aids:
        end["ap"] = aids
    lights = [LIGHTS[x] for x in r.get("lightingSystem") or [] if x in LIGHTS]
    if lights:
        end["li"] = lights
    visual = [VISUAL_AIDS[x] for x in r.get("visualApproachAids") or [] if x in VISUAL_AIDS]
    if visual:
        end["va"] = visual
    turn = {0: "R", 1: "L"}.get(r.get("turnDirection"))
    if turn:
        end["tc"] = turn
    if r.get("mainRunway"):
        end["m"] = 1
    if r.get("landingOnly"):
        end["x"] = "LDG"
    elif r.get("takeOffOnly"):
        end["x"] = "TO"
    return end


def runways(rwys):
    """openAIP lists each runway direction; pair reciprocals into one "03/21" entry, with both ends."""
    out, used = [], set()
    live = [r for r in rwys or [] if r.get("operations", 0) == 0 and r.get("designator")]
    for i, r in enumerate(live):
        if i in used:
            continue
        name, heading, ends = r["designator"], r.get("trueHeading", 0), [r]
        for j in range(i + 1, len(live)):
            o = live[j]
            if j not in used and abs((o.get("trueHeading", 0) - heading) % 360 - 180) <= 10:
                used.add(j)
                name = f"{name}/{o['designator']}"
                ends.append(o)
                break
        dim = r.get("dimension") or {}
        surface = SURFACES.get(((r.get("surface") or {}).get("mainComposite")), "")
        out.append([name, int(heading), metres(dim.get("length")), surface, metres(dim.get("width")),
                    [runway_end(e) for e in ends]])
    return out


def airport(a):
    lat, lon = point(a)
    elev = (a.get("elevation") or {}).get("value", 0) * M_TO_FT
    freqs = [[f.get("value", ""), FREQ_TYPES.get(f.get("type"), "OTHER"), f.get("name", "")]
             for f in a.get("frequencies") or [] if f.get("value")]
    out = {"id": a["_id"], "i": a.get("icaoCode", ""), "n": a.get("name", ""),
           "t": APT_TYPES.get(a.get("type"), "APT"), "la": lat, "lo": lon, "el": int(round(elev)),
           "r": runways(a.get("runways")), "f": freqs}
    if a.get("iataCode"):
        out["ia"] = a["iataCode"]
    if isinstance(a.get("magneticDeclination"), (int, float)):
        out["md"] = round(float(a["magneticDeclination"]), 1)
    traffic = [{0: "VFR", 1: "IFR"}[t] for t in a.get("trafficType") or [] if t in (0, 1)]
    if traffic:
        out["tt"] = traffic
    for key, field in (("pp", "ppr"), ("pv", "private"), ("sk", "skydiveActivity"), ("wi", "winchOnly")):
        if a.get(field):
            out[key] = 1
    fuels = [FUELS[f] for f in (a.get("services") or {}).get("fuelTypes") or [] if f in FUELS]
    if fuels:
        out["fu"] = fuels
    remarks = " ".join((a.get("remarks") or "").split())
    if remarks:
        out["rm"] = remarks if len(remarks) <= REMARKS_MAX else remarks[:REMARKS_MAX - 1].rstrip() + "…"
    return out


def navaid(n):
    lat, lon = point(n)
    f = n.get("frequency") or {}
    value = f.get("value", "")
    unit = "kHz" if f.get("unit") == 1 else "MHz"
    if unit == "kHz" and value.endswith(".000"):
        value = value[:-4]
    return {"id": n["_id"], "i": n.get("identifier", ""), "n": n.get("name", ""),
            "t": NAV_TYPES.get(n.get("type"), "VOR"), "la": lat, "lo": lon, "f": value, "u": unit}


def reporting_point(p, airport_labels=None):
    """airport_labels: openAIP airport _id -> ICAO code or name. Points are named per airport
    ("SIERRA", "N1"), so the app shows which airport a point belongs to."""
    lat, lon = point(p)
    out = {"id": p["_id"], "n": p.get("name", ""), "la": lat, "lo": lon, "c": 1 if p.get("compulsory") else 0}
    for ref in p.get("airports") or []:
        label = (airport_labels or {}).get(ref)
        if label:
            out["a"] = label
            break
    return out


CONVERT = {"airspaces": airspace, "airports": airport, "navaids": navaid, "points": reporting_point}


def build(raw_dir, out_dir, base_url, previous=None, today=None):
    today = today or datetime.date.today().isoformat()
    os.makedirs(out_dir, exist_ok=True)
    charts = {}
    labels = {}                                         # airport _id -> ICAO or name, for points
    ends = RunwayEnds(raw_dir)
    for kind, convert in CONVERT.items():
        path = os.path.join(raw_dir, kind + ".json")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as fh:
            for item in json.load(fh):
                cc = (item.get("country") or "").upper()
                if len(cc) != 2 or not item.get("geometry"):
                    continue
                try:
                    v = convert(item, labels) if kind == "points" else convert(item)
                except (KeyError, TypeError, ValueError, AttributeError) as e:
                    print(f"skipped {kind} {item.get('_id')}: {e}", file=sys.stderr)
                    continue
                if v:
                    charts.setdefault(cc, {k: [] for k in CONVERT})[kind].append(v)
                    if kind == "airports":
                        labels[v["id"]] = v["i"] or v["n"]
                        ends.place(v)

    old = {}
    if previous and os.path.exists(previous):
        with open(previous, encoding="utf-8") as fh:
            old = {c["cc"]: c for c in json.load(fh).get("countries", [])}

    countries, changed = [], 0
    for cc in sorted(charts):
        c = charts[cc]
        for v in c.values():
            v.sort(key=lambda x: x["id"])            # stable order: same data, same bytes
        content = json.dumps(c, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        digest = hashlib.sha256(content.encode()).hexdigest()
        prev = old.get(cc)
        date = prev["date"] if prev and prev.get("content") == digest else today
        changed += date == today
        chart = dict(format=2, cc=cc.lower(), source="openAIP", date=date, **c)
        data = json.dumps(chart, ensure_ascii=False, separators=(",", ":")).encode()
        comp = zlib.compressobj(9, zlib.DEFLATED, -15)          # raw DEFLATE, no header
        blob = comp.compress(data) + comp.flush()
        name = cc.lower() + ".json.deflate"
        with open(os.path.join(out_dir, name), "wb") as fh:
            fh.write(blob)
        lats = [p["la"] for k in ("airports", "navaids", "points") for p in c[k]] + \
               [v for a in c["airspaces"] for v in (a["b"][0], a["b"][2])]
        lons = [p["lo"] for k in ("airports", "navaids", "points") for p in c[k]] + \
               [v for a in c["airspaces"] for v in (a["b"][1], a["b"][3])]
        countries.append({"cc": cc, "date": date, "bytes": len(blob), "size": len(data),
                          "sha256": hashlib.sha256(blob).hexdigest(), "content": digest,
                          "url": base_url.rstrip("/") + "/" + name,
                          "b": [min(lats), min(lons), max(lats), max(lons)],
                          "counts": {k: len(v) for k, v in c.items()}})
    manifest = {"format": 2, "generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                "source": "openAIP", "license": "CC BY-NC 4.0",
                "attribution": "Chart data © openAIP (www.openaip.net), CC BY-NC 4.0", "countries": countries}
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
    total = sum(c["bytes"] for c in countries)
    spaces = [a for c in charts.values() for a in c["airspaces"]]
    with_f = sum(1 for a in spaces if a.get("f"))
    print(f"airspaces with frequencies: {with_f} of {len(spaces)}")
    print(f"runways placed from OurAirports: {ends.placed} of {ends.missing} without openAIP thresholds")
    if ODD_FREQUENCIES:
        print(f"airspace frequency entries skipped: {SKIPPED_FREQUENCIES[0]}, e.g. {ODD_FREQUENCIES!r}"[:600])
    print(f"{len(countries)} countries, {total / 1e6:.1f} MB compressed, changed: {changed}")
    return changed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["fetch", "build", "all"])
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--base-url", default="")
    ap.add_argument("--previous")
    ap.add_argument("--date", help="override today's date (tests)")
    a = ap.parse_args()
    key = os.environ.get("OPENAIP_API_KEY", "")
    if a.command in ("fetch", "all") and not key:
        raise SystemExit("set OPENAIP_API_KEY (openaip.net, profile, API Clients)")
    if a.command == "fetch":
        fetch(a.dirs[0], key)
        fetch_ourairports(a.dirs[0])
    elif a.command == "build":
        build(a.dirs[0], a.dirs[1], a.base_url, a.previous, a.date)
    else:
        raw = os.path.join(a.dirs[0], "raw")
        fetch(raw, key)
        fetch_ourairports(raw)
        build(raw, a.dirs[0], a.base_url, a.previous, a.date)


if __name__ == "__main__":
    main()
