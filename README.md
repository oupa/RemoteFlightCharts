# RemoteFlight charts

Chart data for **RF GPS**, the RemoteFlight aviation chart app for flight simulators: airspaces,
airports, navaids and reporting points from [openAIP](https://www.openaip.net), one file per
country, rebuilt every month.

**For flight simulation only. Not for real-world navigation.**

## Data and licence

The data comes from openAIP and is licensed
[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). It is free for everyone: RF GPS
downloads it at no charge, and never sells it or its updates. openAIP confirmed in writing
(December 2026) that this use is within the licence. Please report data errors to openAIP, not here.

Runway end positions that openAIP lacks (almost all outside the US) come from
[OurAirports](https://ourairports.com/data/), whose data is in the public domain.

## How it works

`.github/workflows/charts.yml` runs on the 2nd of each month (and by hand from the Actions tab):

1. `charts.py fetch` pages through the openAIP Core API (`https://api.core.openaip.net/api`) for
   airspaces, airports, navaids and reporting points worldwide. It waits and retries on HTTP 429.
   It also downloads OurAirports' `airports.csv` and `runways.csv` (optional: without them the
   runways keep openAIP's positions).
2. `charts.py build` groups them by country, simplifies airspace outlines to within 50 m, keeps each
   runway direction's threshold, declared distances, ILS, lights, PAPI and circuit side (since
   2026-12-18; the first four runway fields are unchanged, so older apps read the files) and the
   airspaces' frequencies (since 2026-12-19, a new optional key), and writes `<cc>.json.deflate`
   (raw DEFLATE JSON) and `manifest.json`. A country whose content did not change keeps its date
   and identical bytes. It prints how many airspaces have frequencies. Runway ends with no openAIP
   threshold get OurAirports' runway end (since 2026-12-19, marked `"pe": 1`) when the airport is
   within 5 km, the designators match and the ends agree with openAIP's heading (15°) and length
   (20 %); it prints how many runways were placed.
3. If anything changed, the files become a new release, marked latest. The last 6 chart releases are kept.

The app reads `releases/latest/download/manifest.json` and downloads only the countries the user
picked, checking each file's SHA-256. The file format is described at the top of `charts.py`.

## Airspace activations

`.github/workflows/activations.yml` runs `aup.py` every hour. It reads the Czech Airspace Use Plan
([aup.ans.cz](https://aup.ans.cz), ŘLP ČR; today's and, once out, tomorrow's), finds its TSAs and TRAs in
our Czech chart and, when something changed, replaces `activations.json` in the release `activations`.
That release is never "latest". The format and the rules are at the top of `aup.py`. A page it can't read
fails the run and leaves the published file alone. These are plans, not the live state.

```bash
python3 aup.py out/activations.json --manifest https://github.com/oupa/RemoteFlightCharts/releases/latest/download/manifest.json
```

GitHub switches scheduled workflows off after 60 days without repository activity and mails the owner
first; the Actions tab turns them on again.

## Setup

- Repository secret `OPENAIP_API_KEY`: an openAIP API key (openaip.net, profile, *API Clients*).
- Actions need write access to contents (the workflow asks for it).

## Running it locally

```bash
OPENAIP_API_KEY=... python3 charts.py all out --base-url http://127.0.0.1:8765
python3 -m unittest discover -s tests
```

`python3 -m http.server 8765 -d out` then serves the files; start RF GPS with
`-RFGPSChartsURL http://127.0.0.1:8765/manifest.json` to use them.
