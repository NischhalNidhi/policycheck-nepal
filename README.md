# PolicyCheck Nepal (MVP)

Reads what a website **says** in its privacy policy, watches what it **does** in a sealed-off browser,
and shows where the two disagree, with proof attached. The Privacy Act, 2075 (2018) is shown only as
reference for a human reviewer. The tool never decides whether a law was broken.

This is the working prototype (MVP) from the build plan. It covers rules R1, R2, R3 and R5 and runs fully
on one laptop with no internet, using twelve planted test sites (seven small, five realistic). A hosted copy can also check real public sites (see `deploy/`).

## Start it

Double-click `run.bat`, or:

```
.venv\Scripts\python run.py
```

It starts three programs and opens http://127.0.0.1:8000:

| Program | Port | Job |
|---|---|---|
| Guard proxy (`guard_proxy/proxy.py`) | 8899 | The browser's only way out. Looks each name up once, refuses private and local addresses, connects to the address it checked. |
| Planted sites (`tests/planted_sites/server.py`) | 8100 | Twelve made-up sites with known faults, plus stand-ins for trackers, so nothing real is contacted. |
| Web app (`app/main.py`) | 8000 | Form, live status, report, evidence check. Starts a fresh scanner program for every scan. |

Stop with Ctrl+C.

## First-time setup (already done on this PC)

```
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
set PLAYWRIGHT_BROWSERS_PATH=%CD%\.browsers
.venv\Scripts\playwright install chromium --only-shell
copy .env.example .env
```

## Settings (`.env`)

- `ALLOW_REAL_SITES=false`: only `.test` sites can be scanned. Set to `true` only after ethics approval.
  The guard proxy then stops routing test names locally and real sites go out to the internet through it.
- `GEMINI_API_KEY=`: empty means the built-in keyword reader is used. Gemini is a later step.
- `PC_SCAN_TEMP=`: where the scanner's browser keeps its temporary profile (a fresh subfolder per scan, deleted after).
  Empty means the Windows temp folder. Do not point it inside a synced or watched folder: on this PC, folders under
  `E:\Herald` make Chromium hang when it closes, so `.env` points it at `E:\ai-local\tmp\policycheck`.

## Tests

```
.venv\Scripts\python -m pytest tests\unit          (44 checks, a few seconds)
.venv\Scripts\python -m pytest tests\end_to_end    (14 checks, about 4 minutes; scans every planted site)
```

The 24 definitive tests from the build plan, and where each one lives:

| Test | What | File |
|---|---|---|
| T01-T04 | Guard: private address, localhost and cloud address, redirect into this computer, name that changes address | `tests/unit/test_guard.py`, `tests/unit/test_web.py` |
| T05-T10 | Do-not-scan file, fresh profiles, before-choice marking, no cookie values, broken banner, Nepali buttons | `tests/end_to_end/test_planted_sites.py` |
| T11-T14 | Policy finding, language labels incl. Preeti, exact-quote check, prompt injection | `tests/unit/test_reader.py` |
| T15 | Every rule, every status | `tests/unit/test_rules.py` |
| T16 | All 20 answer-sheet cells, nothing leaves the laptop | `tests/end_to_end/test_planted_sites.py` |
| T17 | Evidence seal breaks when one byte changes | `tests/end_to_end/test_planted_sites.py` |
| T18-T19 | Secret link codes, script text shown safely | `tests/unit/test_web.py`, `tests/unit/test_reader.py` |
| T20 | Report under 5 minutes; endless page stopped (limit shortened to 12 s in the test) | `tests/end_to_end/test_planted_sites.py` |
| T21 | Every screen at phone and tablet width, clean console | `tests/end_to_end/test_screens.py` |
| T22-T24 | Not-observable promise listed, plain report wording, corrected site changes the finding | `tests/end_to_end/test_planted_sites.py` |

## Answer sheet for the planted sites

| Site | R1 Policy can be found | R2 Data matches policy | R3 Consent comes first | R5 Sharing is disclosed |
|---|---|---|---|---|
| honest-shop.test | Consistent | Consistent | Consistent | Consistent |
| early-tracker.test | Consistent | Consistent | Potential mismatch | Consistent |
| quiet-phone.test | Consistent | Undisclosed | Not found | Potential mismatch |
| no-policy.test | Not found | Undisclosed | Unclear | Undisclosed |
| nepali-pasal.test | Consistent | Consistent | Consistent | Undisclosed |

### Realistic sites

Five more sites that look and read like real Nepali businesses: several pages each, policies of 1,300 to 1,700
words with numbered sections, and faults that are common on real sites. Brands, people and addresses are invented.
Pages and policies were drafted by Gemini (via agy) from a brief that fixed the required and forbidden sentences, then
checked by scanning.

| Site | What it is | Fault planted | R1 | R2 | R3 | R5 |
|---|---|---|---|---|---|---|
| thamel-threads.test | Clothing store | Google Analytics and Facebook pixel load before consent although the policy promises to wait; Facebook never named; sign-up asks date of birth the policy omits | Consistent | Undisclosed | Potential mismatch | Undisclosed |
| momo-ghar.test | Food delivery | Banner has "Accept all" and "Manage preferences" but no Reject; checkout form has no policy link | Potential mismatch | Consistent | Unclear | Consistent |
| sagarmatha-khabar.test | Nepali news portal | Ads and analytics with no banner at all; policy says nothing is shared with any third party | Consistent | Consistent | Not found | Potential mismatch |
| himal-health.test | Clinic booking | Policy only as a PDF download | Unclear | Unclear | Consistent | Unclear |
| pokhara-treks.test | Trekking agency | None: the control site, long careful policy | Consistent | Consistent | Consistent | Consistent |

Building these found three reader weak spots that the tiny sites never hit, now fixed with tests: "internet
protocol address" and Nepali "इमेल ठेगाना" (email address) were read as postal addresses; Nepali retention promises
with the time first ("६ महिनापछि मेटाइन्छ") were missed; and PDF policies were dropped because the headless browser
aborts them instead of downloading.

## Five-minute demo

1. Click **Check** next to `early-tracker.test`. Watch the steps tick through.
2. Read the headline aloud, then open the R3 card: the policy quote, the request at about 0.1 s marked "before any choice", the screenshot.
3. Go home and type `http://192.168.1.1`. The guard refuses it.
4. Open **Check the evidence seal**. Then change one byte of a screenshot in `var\scans\<code>\` and reload: the seal breaks and names the file.
5. Check `nepali-pasal.test`: Nepali policy, Nepali buttons, Khalti flagged as not named.

## Folder layout

```
app/          web app, queue, worker, policy reader, rules, evidence seal, report
scanner/      the browser program (3 visits, banner clicking, form fields, policy links)
guard_proxy/  the guard
data/         tracker starter list, Nepal list, legal notes, demo host list
tests/        unit/, end_to_end/, planted_sites/
var/          database, screenshots, signing key, logs (not in Git)
```

## Independent review

The code was reviewed adversarially (Gemini via agy) before hand-over. Fixed: a robots.txt redirect to ftp:// that
could bypass the guard, IPv6 forms of private addresses, browser name lookups outside the guard, blocked https
addresses ending as a normal report, the evidence seal not covering the scan's address and time, unreadable or Preeti
policies being reported as "undisclosed", "no forms" counted as a problem, negated sentences ("we never collect"),
policy pages on other sites leaking requests into Visit A, PDF policies, and crashes on bad ports. Each fix has a test.
Not fixed on purpose: trackers loading after Reject is rule R4, planned for after the MVP.

## Known limits of this MVP (by design, see the build plan)

- The three zones are three programs, not Docker containers. The scanner is started with no database location,
  no keys and a browser that may only use the guard, but a program is a weaker wall than a container.
- The legal notes have **no section numbers**. Fill them in `data/legal_kb.yaml` only after reading the
  Nepali gazette text yourself.
- The tracker and Nepal lists are small starter lists. Tracker Radar and Disconnect come later, downloaded at run time.
- Preeti text is detected and flagged, not converted.
- No automatic deletion yet (scans store an expiry date; the cleanup job is a later step).
