# S1D Investigate (beta)

An investigation console for public procurement and political money records of India, in the look of The ECI Project and OpenProcure (s1d labs). It is a static site:
one HTML page and one SQLite file. The browser reads only the parts of the file that a query needs.

- Live: https://insightlegion.github.io/s1d-investigate-data/
- The site and the data are public (repository `insightLegion/s1d-investigate-data`, branch `gh-pages`).
- This repository (private) holds the code that builds and publishes them.

## What it shows

- **A firm:**
  - its awards, awarded value and GeM L1 count;
  - its buyers and its share of their awards;
  - the firms that bid on the same tenders;
  - its five newest awards;
  - its company register (MCA) status and its insolvency tribunal (NCLT) cases;
  - contractor register entries (including the Blacklisted status), PMGSY road works and MPLADS works.
- **A buyer:** its awards, single-bid awards, top 20 winners, other offices and CAG audit reports with the same words.
- **Candidates (ECI elections):** the assets, liabilities, criminal cases and education that each candidate declared
  (MyNeta affidavit summaries), and all candidates of one seat in one election.
- **Parties:** the companies that bought the electoral bonds a party cashed, the organisations that donated (Form 24A),
  and which of them also won tenders.
- **Ban lists:** PSU, state medical corporation and World Bank debarments, with the awards made during a ban.
- **CAG reports:** search by title words.
- The firm page also shows its bans, electoral bonds, party donations, RBI and SEBI orders and World Bank contracts.
- **Warning signs:**
  - the OpenProcure rules: single-bid awards, repeat winner, low and high awards against the estimate, frequent co-bidders;
  - register signs: a ban list entry (with awards during the ban), a struck-off, insolvent or dormant company,
    NCLT cases, a blacklisted contractor, RBI or SEBI orders;
  - money signs: electoral bonds bought, party donations made.
- Each profile has a deep link (`?f=<key>`, `?b=<id>`) and a JSON download.

A warning sign is an indicator to check. It is not a finding of wrongdoing.
Firms are matched across sources by name. Each link is a candidate, and a common name can mix several firms.

## What it does not do

- It does not look up private individuals.
- It contains no PAN, no PIN code, no address, no MPLADS person-vendors and no personal identifiers. `export.py` leaves them out.
- It keeps only companies and organisations from the bond, donation and World Bank lists. Rows of individuals are left out, not hashed:
  a hash of a name gives no protection, because anyone can hash a list of names and compare.
- It does not contain voter rolls (the ECI project data) or candidates' relatives. These are records of private persons.
- It uses only data that the lab sources already hold. It does no new collection.

## Build and publish

1. Build the file (about 3 minutes; it only reads Postgres; output about 845 MB):
   `~/.venvs/openprocure/bin/python export.py ~/s1d-investigate-build`
2. Publish:
   `./publish.sh ~/s1d-investigate-build/investigate.db`

`export.py` reads these sources:

- `ws_trideep` op.* (built by OpenProcure `etl/bidders.py`);
- the `mcp` database (bidder to company links, NCLT);
- `scrape_hub` mcp.* (contractors, road works, MPLADS, CAG);
- ban lists: `ws_trideep` contractor_registration.* and medproc.*, and the World Bank list;
- `scrape_hub` projects.*: World Bank contracts, RBI penalties, SEBI orders, electoral bonds, Form 24A donations, MyNeta candidates.

Every server query is a plain streamed read, with no sort on the server, because the database server has little temp disk.

`publish.sh` does these steps:

1. It splits the file into 32 MB parts. GitHub Pages accepts 100 MB a file and 1 GB a site.
2. It writes `db/config.json`.
3. It force-pushes one orphan commit to `gh-pages`, so the repository keeps no old copies.

The page uses sql.js-httpvfs 0.8.12 (Apache-2.0, in `site/sql-httpvfs/`).

## Limits

- The site is about 845 MB of the 1 GB Pages limit. A bigger build needs fewer awards per firm (`AWARDS` in `export.py`).
- Firm search uses the longest word of the query and that word's 300 biggest firms. A small firm with a common word can
  be missed: search for a distinct word of its name.
- Values come from the portals as published. Some portal records have unit errors, which make totals too high.
- The first load on a cold CDN takes about 10 seconds.
- Company directors are not in the file: the `graph` database has them, and this role has no access to it.
