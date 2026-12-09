# S1D Investigate (beta)

An investigation console for public procurement and political money records of India, in the look of The ECI Project and OpenProcure (s1d labs). It is a static site:
one HTML page and one SQLite file. The browser reads only the parts of the file that a query needs.

- Live (private beta): https://insightlegion.github.io/s1d-investigate-beta/
- The site is public, but the data is encrypted. An access code opens it (see "Access codes").
- The old repository `insightLegion/s1d-investigate-data` served the data without encryption. It was deleted on 2026-12-09.
- This repository (private) holds the code that builds and publishes the site.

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
- **Company finances** (GeM seller profiles): paid-up capital, revenue and net worth bands, employees, charges, last filing.
- **Arbitration** (PWD Delhi): claims of a firm against a buyer, with amount, award date and status.
- **Bihar state tenders**: purchase orders on the Bihar e-procurement portal that name the vendor (PAN left out).
- **Court cases**: High Court and Supreme Court cases where one side of the title is the firm's name and has an
  organisation word. A name match. The full court data needs the `graph` database.
- **Government documents**: archived pages and PDFs of government sites that print the company's CIN (an ID match).
- **Company register**: firms with Ltd or Pvt in the name and no other link get the MCA register entries of the same name
  (at most 3), with paid-up capital and registration date.
- **Parliament**: Lok Sabha and Rajya Sabha questions since 2019, by subject, ministry or member; a winner's page lists
  the questions of members with the same name.
- The firm page also shows its bans, electoral bonds, party donations, RBI and SEBI orders and World Bank contracts.
- **Warning signs:**
  - the OpenProcure rules: single-bid awards, repeat winner, low and high awards against the estimate, frequent co-bidders;
  - register signs: a ban list entry (with awards during the ban), a struck-off, insolvent or dormant company,
    NCLT cases, a blacklisted contractor, RBI or SEBI orders;
  - money signs: electoral bonds bought, party donations made;
  - company signs: a small company (paid-up capital ₹1,000 or less) with ₹1 crore or more of awards, a company less than
    one year old at its first award, and an arbitration with a buyer.
- Each profile has a deep link (`?f=<key>`, `?b=<id>`) and a JSON download.

A warning sign is an indicator to check. It is not a finding of wrongdoing.
Firms are matched across sources by name. Each link is a candidate, and a common name can mix several firms.

## What it does not do

- It does not look up private individuals.
- It contains no PAN (`scrub()` also removes PAN numbers that source titles print), no PIN code, no address, no MPLADS person-vendors and no personal identifiers. `export.py` leaves them out.
- It keeps only companies and organisations from the bond, donation and World Bank lists. Rows of individuals are left out, not hashed:
  a hash of a name gives no protection, because anyone can hash a list of names and compare.
- It does not contain voter rolls (the ECI project data) or candidates' relatives. These are records of private persons.
- It uses only data that the lab sources already hold. It does no new collection.

## Build and publish

1. Build the file (about 3 minutes; it only reads Postgres; output about 845 MB):
   `~/.venvs/openprocure/bin/python export.py ~/s1d-investigate-build`
2. Publish:
   `./publish.sh ~/s1d-investigate-build/investigate.db` (default repository `insightLegion/s1d-investigate-beta`)
3. Test the encryption: `node tests/test_crypto.mjs <plain db> <out dir> <code>`.

`export.py` reads these sources:

- `ws_trideep` op.* (built by OpenProcure `etl/bidders.py`);
- the `mcp` database (bidder to company links, NCLT);
- `scrape_hub` mcp.* (contractors, road works, MPLADS, CAG);
- ban lists: `ws_trideep` contractor_registration.* and medproc.*, and the World Bank list;
- `scrape_hub` projects.*: World Bank contracts, RBI penalties, SEBI orders, electoral bonds, Form 24A donations, MyNeta candidates,
  GeM seller profiles (company finances) and PWD Delhi arbitration.

Every server query is a plain streamed read, with no sort on the server, because the database server has little temp disk.

`publish.sh` does these steps:

1. `encrypt.py` encrypts the file with ChaCha20 (a new random key for each build) and writes 32 MB parts.
   GitHub Pages accepts 100 MB a file and 1 GB a site.
2. It writes `db/config.json` and `db/keys.json`. `keys.json` holds the data key once for each access code,
   encrypted with AES-256-GCM under a key from PBKDF2-SHA256 (250,000 rounds) of the code.
3. It stops if the first part starts with the SQLite header (a plain file).
4. It force-pushes one orphan commit to `gh-pages`, so the repository keeps no old copies.

## Access codes

- The codes are in `~/.config/s1d/investigate-codes` (mode 600), one `label code` line each. They are never in git.
  Do not send them in chat or in public channels.
- Add a code for a member: `python3 encrypt.py --new-code <label>`, then run `publish.sh` again.
  The command prints the new code once.
- Remove a code: delete its line, then run `publish.sh` again. The new build has a new key, so the old code stops working.
  A copy of the data that someone saved before stays readable with the old code.
- A code is a bearer secret: anyone who has it can read the data. A code has 100 bits (4 groups of 5 characters).
- In the page, the code stays in the tab (sessionStorage), or in localStorage when "Remember" is on. "Lock" removes it.

## Speed and caching

- The browser decrypts only the 4 KB pages that a query reads (`site/worker.js`, `site/chacha.js`).
- A service worker (`site/sw.js`) keeps the encrypted parts that the page already read. A new build has a new
  `cacheBust`, and the service worker then deletes the old cache. The page and its scripts are network-first.
- Measured on the live site: the first search on a cold cache takes about 7 seconds. After that, a search takes
  0.05 to 0.3 seconds.
- GitHub's CDN keeps a database part near the user only after someone reads it. The first read of a cold 32 MB part
  takes about 3 seconds; after that, a read takes about 25 ms. So the page sends a 1-byte read to all 28 parts when it
  opens (`?warm`, which the service worker does not keep). Measured on 2026-12-09: cold firm pages fell from 2.4 to
  6.7 seconds to 0.3 to 1.1 seconds.

## Motion

- The opening sheet (a specimen tender notice) drops in and its stamp sets. On scroll, its letters scatter and the paper
  fades (parallax). The sheet tilts toward the pointer. Counts roll up. This copies the motion of labs.s1d.me
  (recordings in `~/Downloads/gifs`). The GIFs are not in the site, because they are 3 to 12 MB each.
- While the data unlocks, the s1d mark of labs.s1d.me covers the page: the chakra spins, the saffron and green parts
  attach, and the cover lifts. The SVG comes from the labs page; its navy part follows the colour mode.
- When a page takes more than 250 ms, the view shows the labs seal: rings of "S1D LABS * PUBLIC RECORDS, READ
  CLOSELY", digit tiles, the spinning chakra, and clusters of letters drawn in along dotted lines (parallax to the
  pointer). Faster pages show no loader. With reduced motion, both are still.
- `prefers-reduced-motion` turns all motion off.

The page uses sql.js-httpvfs 0.8.12 (Apache-2.0, in `site/sql-httpvfs/`).

## Limits

- The site is about 922 MB of the 1 GB Pages limit. `BENCHMARK.md` compares the site with the s1d MCP server. A bigger build needs fewer awards per firm (`AWARDS` in `export.py`).
- Firm search uses the longest word of the query and that word's 300 biggest firms. A small firm with a common word can
  be missed: search for a distinct word of its name.
- Values come from the portals as published. Some portal records have unit errors, which make totals too high.
- Company directors are not in the file: the `graph` database has them, and this role has no access to it.
