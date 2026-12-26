#!/usr/bin/env python3
"""Airspace activations: the Czech Airspace Use Plan (AUP) -> activations.json, for RF GPS.

  python3 aup.py out/activations.json --manifest URL-or-file [--previous old.json] [--now ISO]

ŘLP ČR (the Czech air navigation services) publishes a plan a day, around 11:20 UTC the day before,
for 06:00 to 06:00 UTC: which reserved areas (TSA, TRA) are planned active, when and at what levels
(https://aup.ans.cz). This reads the plan valid now and the next one, once out, finds the areas in
our Czech chart and writes one small file. It prints "changed: 1" when anything but the time of
writing differs from --previous, so that the workflow publishes only then.

  {"format": 1, "generated",
   "countries": {"CZ": {"source", "url",
     "plans":   [{"from", "until", "sent"}],            the plans read, UTC, ISO 8601
     "managed": [airspace id, ...],                     the areas the plan decides about: one of these
                                                        without an entry is not planned active
     "active":  [{"ids": [airspace id, ...], "n" name in the plan, "lo": [ft, ref], "hi": [ft, ref],
                  "from", "until", "u" unit, "a" activity (OAT, FRNG, PJE...)}]}}}
Ids are openAIP's, as in the chart files; "lo" and "hi" are as there.

Managed are all TSAs and TRAs: AIP ČR ENR 5.2 says of each "AMC manageable" and "planned activation
specified in AUP" (read 2026-12-26). Prohibited, restricted and danger areas are not in the plan (its
section D: they are active as published), so the file says nothing about them.
A plan is a plan: areas are released early, and changes made during the day were not seen on these pages.
"""
import argparse, datetime, html, json, os, re, sys, time, urllib.error, urllib.request, zlib

AUP_URL = os.environ.get("AUP_URL", "https://aup.ans.cz/data/ANG_{:%d%m%Y}.htm")
UTC = datetime.timezone.utc
DAY = datetime.timedelta(days=1)


class PlanError(Exception):
    """The page is not the plan we know how to read: publish nothing."""


def get(url, tries=3):
    """The bytes at a URL or path; None for a 404."""
    if not re.match(r"https?://", url):
        with open(url, "rb") as fh:
            return fh.read()
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "RemoteFlightCharts/1"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code < 500 or attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == tries - 1:
                raise
        time.sleep(5 * (attempt + 1))


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def limit(s):
    """'GND', 'F125', '1000FT/AGL', '3000FT/AMSL' -> [ft, ref] as in the chart files."""
    s = s.strip().upper().replace(" ", "")
    if s in ("GND", "SFC"):
        return [0, "GND"]
    m = re.fullmatch(r"FL?(\d{2,3})", s)
    if m:
        return [int(m[1]) * 100, "STD"]
    m = re.fullmatch(r"(\d+)FT/?(AGL|GND|AMSL|MSL|ALT)", s)
    if m:
        return [int(m[1]), "GND" if m[2] in ("AGL", "GND") else "MSL"]
    raise PlanError(f"unknown limit {s!r}")


def _moment(s):
    n = [int(x) for x in re.findall(r"\d+", s)]
    return datetime.datetime(n[2], n[1], n[0], *n[3:], tzinfo=UTC)


def period(start, frm, until):
    """'09:45', '11:45' within the plan that starts at `start` -> two moments. Times before the plan's
    start are on the next day; an end not after the beginning is on the day after it."""
    def at(s):
        h, m = map(int, s.split(":"))
        return start.replace(hour=0, minute=0) + datetime.timedelta(hours=h, minutes=m)
    a, b = at(frm), at(until)
    if a < start:
        a, b = a + DAY, b + DAY
    if b <= a:
        b += DAY
    return a, b


def parse(page):
    """One plan page -> {"from", "until", "sent", "rows": [...]}, times as datetimes."""
    if isinstance(page, bytes):
        page = page.decode("cp1250", "replace")
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", page)))
    stamp = r"(\d+\. ?\d+\. ?\d{4} \d+:\d+(?::\d+)?)"
    valid = re.search(f"from {stamp} until {stamp}", text)
    sent = re.search(f"Transmission: *{stamp}", text)
    if not valid or not sent:
        raise PlanError("no validity or transmission time")
    start, end = _moment(valid[1]), _moment(valid[2])
    section = re.search(r"C/ *AMC Manageable Areas(.*?)D/ *NONAMC", page, re.S | re.I)
    if not section:
        raise PlanError("no section C")
    rows = []
    for tr in re.findall(r"<TR[^>]*>(.*?)</TR>", section[1], re.S | re.I):
        c = [html.unescape(re.sub(r"<[^>]*>", "", td)).strip() for td in re.findall(r"<TD[^>]*>(.*?)</TD>", tr, re.S | re.I)]
        if len(c) < 8 or not re.fullmatch(r"\d+\.", c[0]):
            continue
        a, b = period(start, c[4], c[5])
        rows.append({"n": c[1], "lo": limit(c[2]), "hi": limit(c[3]), "from": a, "until": b, "u": c[6], "a": c[7]})
    nil = re.search(r"\bN ?I ?L\b", re.sub(r"<[^>]*>", " ", section[1]))
    if not rows and not nil:
        raise PlanError("section C has neither areas nor NIL")
    return {"from": start, "until": end, "sent": _moment(sent[1]), "rows": rows}


def reserved(chart):
    """The chart's TSAs and TRAs: {"LKTSA1": id, ...}."""
    return {a["n"].split()[0].upper(): a["id"] for a in chart["airspaces"]
            if a.get("k") in ("TSA", "TRA") and a.get("n")}


def match(name, areas):
    """The chart areas a plan's name means: itself, or its lettered parts where the chart has only
    those (TSA3 -> LKTSA3A, LKTSA3B; the parts make up the whole). TRA7 is not TRA71."""
    full = "LK" + name.upper()
    if full in areas:
        return [areas[full]]
    return [i for n, i in sorted(areas.items()) if re.fullmatch(re.escape(full) + "[A-Z]", n)]


def country(plans, chart):
    areas = reserved(chart)
    if not areas:
        raise PlanError("no TSA or TRA in the chart")
    active, unknown = [], set()
    for p in plans:
        for r in p["rows"]:
            ids = match(r["n"], areas)
            if ids:
                active.append({"ids": ids, **r, "from": iso(r["from"]), "until": iso(r["until"])})
            else:
                unknown.add(r["n"])
    return {"source": "ŘLP ČR, Airspace Use Plan", "url": "https://aup.ans.cz/",
            "plans": [{k: iso(p[k]) for k in ("from", "until", "sent")} for p in plans],
            "managed": sorted(areas.values()), "active": active}, sorted(unknown)


def read_plans(now):
    """The plan valid at `now` (needed) and the next one (if it is out)."""
    day = (now - datetime.timedelta(hours=6)).date()
    plans = []
    for d in (day, day + DAY):
        url = AUP_URL.format(d)
        page = get(url)
        if page is None:
            if d == day:
                raise PlanError(f"no plan at {url}")
            continue
        p = parse(page)
        if p["from"].date() != d:
            raise PlanError(f"{url} is the plan of {p['from']:%Y-%m-%d}")
        plans.append(p)
    return plans


def read_chart(manifest, cc="CZ"):
    m = json.loads(get(manifest))
    url = next(c["url"] for c in m["countries"] if c["cc"].upper() == cc)
    return json.loads(zlib.decompress(get(url), -15))


def main():
    ap = argparse.ArgumentParser(description="Czech AUP -> activations.json")
    ap.add_argument("out")
    ap.add_argument("--manifest", required=True, help="the charts' manifest.json, a URL or a file")
    ap.add_argument("--previous", help="the activations.json published before")
    ap.add_argument("--now", help="UTC time to read the plans for (tests)")
    args = ap.parse_args()
    now = datetime.datetime.fromisoformat(args.now).replace(tzinfo=UTC) if args.now else datetime.datetime.now(UTC)
    try:
        cz, unknown = country(read_plans(now), read_chart(args.manifest))
    except PlanError as e:
        raise SystemExit(f"error: {e}")
    data = {"format": 1, "generated": iso(now), "countries": {"CZ": cz}}
    old = None
    if args.previous and os.path.exists(args.previous):
        with open(args.previous, encoding="utf-8") as fh:
            old = json.load(fh).get("countries")
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"CZ: {len(cz['plans'])} plans, {len(cz['active'])} activations, {len(cz['managed'])} managed areas")
    if unknown:
        print("not in the chart:", ", ".join(unknown))
    print(f"changed: {int(old != data['countries'])}")


if __name__ == "__main__":
    main()
