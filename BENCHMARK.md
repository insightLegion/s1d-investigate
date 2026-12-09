# Benchmark: s1d MCP server and the downloaded database (2026-12-09)

This page compares the s1d MCP server (mcp.s1d.me) with `investigate.db` in the browser
(build of 2026-12-09, 922 MB, encrypted, on GitHub Pages).
The sample is 7 firms: 3 large, 2 mid-size, 2 small, with bans, bonds and regulator orders.

## Speed (live site, Chromium, desktop)

| Step | First visit (empty cache) | Second visit (cache) |
|---|---|---|
| Unlock with the code | 3.5 s, about 24 KB of data | – |
| Firm page | 0.3 to 6.7 s (median 2.7 s), 0.1 to 2.4 MB | 11 to 34 ms, 0 MB |
| Firm search | 0.9 to 4.2 s, 0.2 to 8.8 MB | 6 to 101 ms, 0 MB |

- The time on the first visit comes from GitHub Pages: each read is one HTTP range request.
- On the second visit the service worker gives the data. No request goes to the network.
- The MCP server answers each tool call over the network. A call from this box takes at least 0.6 s
  (the time of one unauthenticated request). The time of full MCP calls was not measured, because the
  calls go through the model.

## Agreement

| Firm | Awards (DB) | Wins (MCP) | CIN (DB = MCP) | Bonds ₹ crore (DB / MCP) | Court cases (DB / MCP) |
|---|---|---|---|---|---|
| Dilip Buildcon | 18 | 20 | yes | – / – | 3 / 82 |
| J.B.S. Electrical Co. | 117 | 122 | no CIN (a partnership name) | – / – | 0 / – |
| TIL Limited | 471 | 502 | yes (2 CINs) | 0 / 0 | 0 / 15 |
| Rosenbluth Construction | 59 | 59 | yes | – / – | 0 / 0 |
| SK Enterprise | 1,986 | 2,133 | no CIN | – / – | 1 / – |
| Neeraj Insulation | 2 | 5 | yes | – / – | 0 / – |
| Megha Engineering | 60 | 71 | yes | 966 / 966 | 5 / – |

- Awards: the DB has 0 to 60 % fewer awards than the MCP wins. The DB counts the awards with an award
  value (OpenProcure `op.bidders`); the MCP server counts each "Accepted-AOC" bid.
- CIN: same CIN for all 5 companies. TIL got its CIN from the new MCA register match.
- Bonds: the same total after the fix of this build (SBI writes some names as "LI MITED").
- Court cases: the MCP server has more. It reads the full court party table of the `graph` database. This
  role cannot read it, so the DB matches case titles to firm names (15,334 cases).

## What each one is for

- Use the DB site for speed, for work without a network after the first visit, and for links between sources
  on one page (bans, bonds, NCLT, signs).
- Use the MCP server for court cases, directors, full bid lists and records newer than the build.

## Faults found and fixed in this build

1. Bonds: 821 Megha bonds (₹821 crore) did not join to the firm (the "LI MITED" spelling).
2. Court cases: firms with a person's name (for example "Anil Kumar") got the cases of other people.
   Now only a case side with an organisation word (Ltd, Pvt, Company and others) can match.
3. PAN: 3 SEBI titles printed the PAN of a person. `export.py` now removes PAN numbers from all titles.
4. Value: some firms show an award value that is too high (J.B.S. Electrical: ₹7.1 lakh crore). The portal
   records have unit errors. This is not fixed.
