"""Build investigate.db: a read-only SQLite copy of the public procurement records the console shows.

  ~/.venvs/openprocure/bin/python export.py OUT_DIR

Reads ws_trideep (op.*, built by OpenProcure etl/bidders.py), the mcp database (bidder -> company links, NCLT cases)
and scrape_hub mcp.* (contractor lists, PMGSY roads, MPLADS works, CAG reports).
Every server query is a plain streamed read: no sort or hash on the server (its temp disk is small; see README).
Left out on purpose: PAN numbers, PIN codes, MPLADS person_vendors, person_pan: personal identifiers."""
import heapq
import os
import sqlite3
import sys
import time
from collections import defaultdict
from decimal import Decimal

import psycopg

sys.path.insert(0, os.environ.get("OPENPROCURE", os.path.expanduser("~/OpenProcure")))
from etl.bidders import _FORM, _MS, _PUNCT, name_key   # noqa: E402  the same matching rule as the server
from app.bidders import COUNT_MIN, REPEAT_MIN, REPEAT_SHARE, SINGLE_MIN, SINGLE_SHARE   # noqa: E402

sqlite3.register_adapter(Decimal, float)   # Postgres numeric -> REAL

AWARDS, LINKS, TOP = 5, 20, 20          # per firm: newest awards, rows per linked register; per buyer: top winners
STOP = {"and", "the", "of", "for", "co"}
BAD_STATUS = ("strike", "struck", "liquidat", "cirp", "dissolved", "dormant", "inactive")


def words(name):
    """The search words of a name: name_key's words (no M/s, no trailing company forms), 3+ letters."""
    s = _MS.sub("", (name or "").lower()).replace("&", " and ")
    w = _PUNCT.sub(" ", s).split()
    while len(w) > 1 and w[-1] in _FORM:
        w.pop()
    return {x for x in w if len(x) >= 3 and x not in STOP and not x.isdigit()}


def stream(conn, q, args=None, n=20000):
    with conn.cursor(name="s") as cur:   # server-side cursor: rows come in batches, nothing is held on the server
        cur.execute(q, args)
        while rows := cur.fetchmany(n):
            yield from rows


def connect(db):
    c = psycopg.connect(f"host=127.0.0.1 dbname={db}", application_name="s1d-investigate-export")
    c.execute("SET statement_timeout = '20min'")
    return c


def main(out_dir):
    t0 = time.monotonic()
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "investigate.db")
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.executescript("""
      PRAGMA page_size = 4096; PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;
      CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
      CREATE TABLE firms (key TEXT PRIMARY KEY, name TEXT, wins INT, value REAL, single_bid INT, low_bid INT,
        high_bid INT, first_on TEXT, last_on TEXT, buyers INT, gem_l1 INT) WITHOUT ROWID;
      CREATE TABLE firm_words (word TEXT, score INT, key TEXT, PRIMARY KEY (word, score, key)) WITHOUT ROWID;
      CREATE TABLE firm_names (key TEXT, name TEXT, PRIMARY KEY (key, name)) WITHOUT ROWID;
      CREATE TABLE buyers (id INTEGER PRIMARY KEY, source TEXT, org TEXT, unit TEXT, awards INT, value REAL,
        single_bid INT, low_bid INT, high_bid INT, winners INT);
      CREATE TABLE firm_buyers (key TEXT, buyer INT, awards INT, value REAL, single_bid INT, PRIMARY KEY (key, buyer)) WITHOUT ROWID;
      CREATE TABLE buyer_top (buyer INT, rank INT, key TEXT, name TEXT, awards INT, value REAL, single_bid INT,
        PRIMARY KEY (buyer, rank)) WITHOUT ROWID;
      CREATE TABLE cobids (key TEXT, rank INT, other TEXT, other_name TEXT, n INT, won INT, other_won INT,
        PRIMARY KEY (key, rank)) WITHOUT ROWID;
      CREATE TABLE awards (key TEXT, day TEXT, source TEXT, tender_id TEXT, title TEXT, org TEXT, value REAL,
        estimate REAL, bids INT, PRIMARY KEY (key, day, source, tender_id)) WITHOUT ROWID;
      CREATE TABLE companies (key TEXT, cin TEXT, name TEXT, status TEXT, strength TEXT, PRIMARY KEY (key, cin)) WITHOUT ROWID;
      CREATE TABLE nclt (cin TEXT, name TEXT, role TEXT, confidence TEXT, tribunal TEXT, bench TEXT, first_day TEXT,
        last_day TEXT, orders INT, case_text TEXT);
      CREATE TABLE contractors (key TEXT, name TEXT, is_org INT, state TEXT, district TEXT, list TEXT, class TEXT,
        status TEXT, registration_no TEXT, valid_upto TEXT, nature TEXT);
      CREATE TABLE roads (key TEXT, state TEXT, district TEXT, block TEXT, road TEXT, scheme TEXT, year TEXT,
        cost REAL, spent REAL, length_km REAL, status TEXT);
      CREATE TABLE mplads (key TEXT, mp TEXT, house TEXT, state TEXT, constituency TEXT, work TEXT, agency TEXT,
        sanctioned REAL, actual REAL, sanctioned_on TEXT, completed INT);
      CREATE TABLE cag (id INTEGER PRIMARY KEY, title TEXT, type TEXT, sector TEXT, tabled TEXT, url TEXT);
    """)
    ws, mcp, hub = connect("ws_trideep"), connect("mcp"), connect("scrape_hub")

    # firms and their search words
    firms, fw = set(), []
    rows = []
    for r in stream(ws, """SELECT key, name, wins, value, single_bid, low_bid, high_bid, first_on::text, last_on::text,
                                  buyers, gem_l1 FROM op.bidders"""):
        rows.append(r)
        firms.add(r[0])
        score = (r[2] or 0) + (r[10] or 0)
        fw.extend((w, score, r[0]) for w in words(r[1]))
    db.executemany("INSERT INTO firms VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    db.executemany("INSERT OR IGNORE INTO firm_words VALUES (?,?,?)", fw)
    print(f"firms {len(rows):,}, words {len(fw):,}", flush=True)
    del rows, fw

    # other spellings of a firm (only firms with more than one), at most 8
    names = defaultdict(list)
    for name, key in stream(ws, "SELECT name, key FROM op.winner_keys"):
        if len(names[key]) < 8:
            names[key].append(name)
    db.executemany("INSERT OR IGNORE INTO firm_names VALUES (?,?)",
                   ((k, n) for k, ns in names.items() if len(ns) > 1 for n in ns))
    del names

    # buyers (all portals, GeM included) and the firm <-> buyer table
    bid, buyers, fb, top = {}, {}, [], defaultdict(list)
    for src, org, unit, key, aw, val, sb, lo, hi, nm in stream(ws, """
            SELECT source, org, unit, key, awards, value, single_bid, low_bid, high_bid, name FROM op.buyer_winner"""):
        i = bid.setdefault((src, org, unit), len(bid) + 1)
        b = buyers.setdefault(i, [i, src, org, unit, 0, 0.0, 0, 0, 0, 0])
        b[4] += aw or 0; b[5] += float(val or 0); b[6] += sb or 0; b[7] += lo or 0; b[8] += hi or 0; b[9] += 1
        fb.append((key, i, aw, float(val or 0), sb))
        t = top[i]
        item = (aw or 0, float(val or 0), key, nm, sb)
        heapq.heappush(t, item) if len(t) < TOP else heapq.heappushpop(t, item)
    db.executemany("INSERT INTO buyers VALUES (?,?,?,?,?,?,?,?,?,?)", buyers.values())
    db.executemany("INSERT OR IGNORE INTO firm_buyers VALUES (?,?,?,?,?)", fb)
    db.executemany("INSERT INTO buyer_top VALUES (?,?,?,?,?,?,?)",
                   ((i, n, k, nm, aw, v, sb) for i, t in top.items()
                    for n, (aw, v, k, nm, sb) in enumerate(sorted(t, reverse=True))))
    print(f"buyers {len(buyers):,}, firm-buyer rows {len(fb):,}", flush=True)
    base = sum(b[6] for b in buyers.values() if b[1] != "gem") / max(1, sum(b[4] for b in buyers.values() if b[1] != "gem"))
    del bid, buyers, fb, top

    # bid_index ids -> firm key (for co-bidders and company links)
    ids = {i: (k, n) for i, n, k in stream(ws, "SELECT bidder_id, name, key FROM op.bid_names") if k}

    # co-bidders: pairs of ids -> pairs of firm keys, top 10 per firm
    pair = defaultdict(lambda: [0, 0, 0])
    for a, b, n, aw, bw in stream(ws, "SELECT a, b, n, a_won, b_won FROM op.cobids"):
        (ka, na), (kb, nb) = ids.get(a, (None, None)), ids.get(b, (None, None))
        if ka and kb and ka != kb:
            for k, o, w, ow in ((ka, kb, aw, bw), (kb, ka, bw, aw)):
                p = pair[(k, o)]
                p[0] += n; p[1] += w; p[2] += ow
    best = defaultdict(list)
    for (k, o), (n, w, ow) in pair.items():
        h = best[k]
        heapq.heappush(h, (n, o, w, ow)) if len(h) < 10 else heapq.heappushpop(h, (n, o, w, ow))
    oname = {k: n for k, n in ids.values()}
    db.executemany("INSERT INTO cobids VALUES (?,?,?,?,?,?,?)",
                   ((k, r, o, oname.get(o), n, w, ow) for k, h in best.items()
                    for r, (n, o, w, ow) in enumerate(sorted(h, reverse=True))))
    print(f"co-bidder pairs {len(pair):,}", flush=True)
    del pair, best, oname

    # newest awards of each firm (not GeM): kept in Python, so the server does no sort
    wkey = {n: k for n, k in stream(ws, "SELECT name, key FROM op.winner_keys")}
    newest = defaultdict(list)
    for w, day, src, tid, title, org, val, est, bids in stream(ws, """
            SELECT winner, coalesce(awarded_on, published::date)::text, source, tender_id, left(title, 140), left(org, 120),
                   award_value, estimate, bids FROM op.tenders WHERE winner IS NOT NULL AND source <> 'gem'"""):
        if k := wkey.get(w):
            h = newest[k]
            item = (day or "", src, tid, title, org, val, est, bids)
            heapq.heappush(h, item) if len(h) < AWARDS else heapq.heappushpop(h, item)
    db.executemany("INSERT OR IGNORE INTO awards VALUES (?,?,?,?,?,?,?,?,?)", ((k, *it) for k, h in newest.items() for it in h))
    print(f"awards kept for {len(newest):,} firms", flush=True)
    del wkey, newest

    # company links (a name match: 'candidate') and NCLT cases of those companies
    comp = {}
    for i, cin, cname, status, strength in stream(mcp, "SELECT bidder_id, cin, company_name, company_status, strength FROM bidder_company"):
        if (k := ids.get(i, (None,))[0]) in firms:
            comp[(k, cin)] = (k, cin, cname, status, strength)
    db.executemany("INSERT INTO companies VALUES (?,?,?,?,?)", comp.values())
    cins = {c for _, c in comp}
    nclt = [r for r in stream(mcp, """SELECT cin, company_name, role, confidence, tribunal, bench, first_day::text,
                                             last_day::text, orders, left(case_text, 200) FROM nclt_company""") if r[0] in cins]
    db.executemany("INSERT INTO nclt VALUES (?,?,?,?,?,?,?,?,?,?)", nclt)
    print(f"company links {len(comp):,}, NCLT cases {len(nclt):,}", flush=True)
    del ids, comp

    # registers matched to firms by name key (a name match: 'candidate'); capped per firm
    def per_firm(rows, keyof, cap=LINKS):
        n = defaultdict(int)
        for r in rows:
            for k in keyof(r):
                if k in firms and n[k] < cap:
                    n[k] += 1
                    yield (k, *r[1:])
    cont = list(per_firm(stream(hub, """SELECT name, name, org::int, state, district, list, class, status, registration_no,
                                               valid_upto, nature_of_firm FROM mcp.contractor"""), lambda r: [name_key(r[0])]))
    db.executemany("INSERT INTO contractors VALUES (?,?,?,?,?,?,?,?,?,?,?)", cont)
    roads = list(per_firm(stream(hub, """SELECT contractor, state, district, block, left(road, 150), scheme, year, cost, spent,
                                                length_km, status FROM mcp.road_work WHERE contractor IS NOT NULL"""),
                          lambda r: [name_key(r[0])]))
    db.executemany("INSERT INTO roads VALUES (?,?,?,?,?,?,?,?,?,?,?)", roads)
    mp = list(per_firm(stream(hub, """SELECT vendors, mp_label, house, state, constituency, left(description, 150), agency,
                                             sanctioned, actual, sanction_date::text, completed::int FROM mcp.mplads_work
                                      WHERE vendors IS NOT NULL"""),
                       lambda r: {name_key(v) for v in r[0] or []} - {None}))
    db.executemany("INSERT INTO mplads VALUES (?,?,?,?,?,?,?,?,?,?,?)", mp)
    print(f"contractor rows {len(cont):,}, road works {len(roads):,}, MPLADS works {len(mp):,}", flush=True)

    db.executemany("INSERT INTO cag (title, type, sector, tabled, url) VALUES (?,?,?,?,?)",
                   stream(hub, "SELECT title, type, sector, tabled, url FROM mcp.cag_report"))

    db.executescript("""
      CREATE INDEX buyers_org ON buyers (org);
      CREATE INDEX nclt_cin ON nclt (cin);
      CREATE INDEX contractors_key ON contractors (key);
      CREATE INDEX roads_key ON roads (key);
      CREATE INDEX mplads_key ON mplads (key);
    """)
    db.executemany("INSERT INTO meta VALUES (?,?)", [
        ("built", time.strftime("%Y-%m-%d")), ("single_base", str(base)), ("single_share", str(SINGLE_SHARE)),
        ("single_min", str(SINGLE_MIN)), ("repeat_share", str(REPEAT_SHARE)), ("repeat_min", str(REPEAT_MIN)),
        ("count_min", str(COUNT_MIN)), ("bad_status", ",".join(BAD_STATUS))])
    db.commit()
    db.execute("VACUUM")
    db.close()
    print(f"done: {path} {os.path.getsize(path) / 1e6:.0f} MB in {time.monotonic() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "site")
