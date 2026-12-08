# S1D Investigate (beta)

A members-only investigation console for public procurement records. It is one HTML page. It reads the OpenProcure
API. It stores no data of its own.

## What it shows

- A firm: its tender wins, awarded value, GeM lowest-offer count, the buyers it wins from, the firms it bids
  alongside, and its recent awards.
- A buyer (a government organisation): its awards, value, single-bid awards, offices, and top winners.
- Warning signs for each: single-bid awards, repeat firm pairs, and large gaps from the estimate.

All names shown are public record: the firms that bid for government contracts, and the government bodies that buy.
A warning sign is an indicator to check. It is not a finding of wrongdoing.

## What it does not do

- It does not look up private individuals.
- It does not show personal contact details, home addresses, or any personal identifiers.
- It uses only data that the procurement sources already hold. It does no new collection.

These limits are the lab writing standard: indicators, not findings; no private individuals.

## How it works

The page calls the OpenProcure backend:

- `GET /api/bidders?q=<name>` — find firms by name.
- `GET /api/bidder?name=<name>` — one firm, with signs.
- `GET /api/buyer?org=<name>` — one buyer, with signs.

Set the API address in the box at the top of the page. The default is `http://127.0.0.1:8000`, the backend on the
box. Members reach it on the box or over the team VPN.

## Access

- This repository is private.
- To test it, open `index.html` in a browser, or serve the folder:
  `python3 -m http.server 8080`, then open `http://127.0.0.1:8080`.
- For a members page on pub.s1d.me, publish behind a password. Give members the address and the password.

## Status

Beta. The backend (OpenProcure) is not yet on a public host, so the page needs a reachable backend to return data.
The bidder tables in OpenProcure fill when the sync build step runs.
