"""Build investigate.db: a read-only SQLite copy of the public procurement records the console shows.

  ~/.venvs/openprocure/bin/python export.py OUT_DIR

Reads ws_trideep (op.*, built by OpenProcure etl/bidders.py), the mcp database (bidder -> company links, NCLT cases)
and scrape_hub mcp.* (contractor lists, PMGSY roads, MPLADS works, CAG reports).
Every server query is a plain streamed read: no sort or hash on the server (its temp disk is small; see README).
It also reads ban lists (ws_trideep contractor_registration.*, medproc.*), and from scrape_hub projects.*: the World Bank
debarment list and India contracts, RBI penalties, SEBI orders, electoral bonds, party donations (Form 24A) and the
candidate affidavit summaries (MyNeta).
Left out on purpose: PAN numbers, PIN codes, addresses, MPLADS person_vendors, person_pan, bond and donation rows of
individuals, World Bank debarments of individuals, contract descriptions (they name land owners), candidates' relatives,
voter rolls: personal data of private persons."""
import heapq
import os
import re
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


SIDES = re.compile(r"\s+(?:versus|vs\.?|v/s\.?|v\.)\s+", re.I)
OTHERS = re.compile(r"\s*(?:,|&|\band\b)\s*(?:others|another|ors|anr)\.?\s*$", re.I)


ORG = re.compile(r"\b(?:ltd|limited|pvt|private|company|co|corporation|corp|enterprises?|constructions?|builders|industries|infra\w*|"
                 r"engineers?|engineering|associates|traders|agencies|llp|contractors?|services|solutions|projects|developers|"
                 r"technologies|pharma\w*|cements?|steels?|power|energy|motors|electricals?|works|udyog|nigam|bank)\b", re.I)


def bond_key(name):
    """name_key, also when SBI splits the company form ('INFRASTRUCTURES LI MITED')."""
    return re.sub(r"(?:private|pvt)?(?:limited|ltd)$", "", name_key(name) or "") or None


def parties(title):
    """The two sides of a case title, without 'and others'."""
    return [OTHERS.sub("", s).strip() for s in SIDES.split(title or "")[:2] if s.strip()]


PAN = re.compile(r"\b[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]\b")
TEXT = {"regulator": "title", "courts": "title", "nclt": "case_text", "arbitration": "title", "state_awards": "title",
        "pq": "subject", "bans": "reason", "awards": "title", "mplads": "work", "wbank": "project"}


def scrub(db):
    """Remove PAN numbers that source titles print (a SEBI notice can name a person by PAN)."""
    assert PAN.sub("", "Notice to X (PAN: AGCPA0406A) in the matter") == "Notice to X (PAN: ) in the matter"
    db.create_function("nopan", 1, lambda t: PAN.sub("[PAN removed]", t) if t else t, deterministic=True)
    for t, c in TEXT.items():
        db.execute(f"UPDATE {t} SET {c} = nopan({c}) WHERE {c} GLOB '*[A-Z][A-Z][A-Z][A-Z][A-Z][0-9][0-9][0-9][0-9][A-Z]*'")
    db.commit()


def iso(day, fmts=("%d/%b/%Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%Y", "%Y-%m-%d")):
    """A date in one of the source formats -> YYYY-MM-DD; the text as it was when no format fits."""
    for f in fmts:
        try:
            return time.strftime("%Y-%m-%d", time.strptime((day or "").strip(), f))
        except ValueError:
            pass
    return day or None


assert iso("09/May/2019") == "2019-05-09" and iso("May 15, 2026") == "2026-05-15" and iso("07-Jul-2023") == "2023-07-07"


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
      CREATE TABLE bans (key TEXT, list TEXT, org TEXT, firm TEXT, ban_from TEXT, ban_upto TEXT, reason TEXT,
        wins_during INT, value_during REAL);
      CREATE TABLE bonds (key TEXT, name TEXT, party TEXT, n INT, amount REAL, first_on TEXT, last_on TEXT);
      CREATE TABLE donations (key TEXT, name TEXT, party TEXT, fy TEXT, n INT, amount REAL);
      CREATE TABLE wbank (key TEXT, supplier TEXT, project TEXT, method TEXT, amount_usd REAL, signed TEXT);
      CREATE TABLE regulator (key TEXT, regulator TEXT, day TEXT, title TEXT, amount REAL, url TEXT);
      CREATE TABLE candidates (id INTEGER PRIMARY KEY, election TEXT, name TEXT, party TEXT, seat TEXT, won INT,
        assets REAL, liabilities REAL, cases INT, education TEXT);
      CREATE TABLE cand_words (word TEXT, id INT, PRIMARY KEY (word, id)) WITHOUT ROWID;
      CREATE TABLE finance (cin TEXT PRIMARY KEY, paidup REAL, revenue TEXT, networth TEXT, employees TEXT, charges INT,
        last_filing TEXT, incorporated TEXT) WITHOUT ROWID;
      CREATE TABLE arbitration (key TEXT, claimant TEXT, title TEXT, amount REAL, award_date TEXT, status TEXT, division TEXT);
      CREATE TABLE state_awards (key TEXT, vendor TEXT, pan_type TEXT, title TEXT, dept TEXT, value REAL, po_date TEXT, tender_id TEXT);
      CREATE TABLE courts (key TEXT, cnr TEXT, court TEXT, day TEXT, title TEXT);
      CREATE TABLE docs (cin TEXT, url TEXT, host TEXT, captured TEXT, PRIMARY KEY (cin, url)) WITHOUT ROWID;
      CREATE TABLE pq (id INTEGER PRIMARY KEY, house TEXT, day TEXT, ministry TEXT, subject TEXT, members TEXT, pdf TEXT);
      CREATE TABLE pq_words (word TEXT, id INT, PRIMARY KEY (word, id)) WITHOUT ROWID;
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
    # firms with a company form in the name and no link yet: the MCA register entries of the same name key (at most 3)
    form = re.compile(r"\b(?:limited|ltd|pvt|private|llp)\b", re.I)
    want = {k for k, n in db.execute("SELECT key, name FROM firms") if form.search(n or "")} - {k for k, _ in comp}
    have, mca, per = {c for _, c in comp}, {}, defaultdict(int)
    for cin, cname, status, paid, reg in stream(connect("ws_ronik"), """SELECT cin, name, status, paidup_capital,
                                                                         registration_date_iso::text FROM mca.f01_companies"""):
        if cin in have:
            mca[cin] = (paid, reg)
        elif (k := name_key(cname)) in want and per[k] < 3:
            per[k] += 1
            comp[(k, cin)] = (k, cin, cname, status, "name (MCA register)")
            mca[cin] = (paid, reg)
    print(f"MCA register: {len(per):,} more firms linked", flush=True)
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

    # ban and debarment lists (all rows: they are short); wins during a ban from the matching tables built in ws_trideep
    during = {(r[0], r[1], r[2], str(r[3])): (r[4], r[5]) for r in stream(ws, """
        SELECT source, org, firm, ban_from, wins_during_ban, value_during_ban FROM contractor_registration.banned_bidder_matches""")}
    bans = [(name_key(f), src.removeprefix("list:"), org, f, str(fr or ""), str(up or ""), reason, *during.get((src, org, f, str(fr)), (None, None)))
            for src, org, f, fr, up, reason in stream(ws, "SELECT source, org, firm, ban_from, ban_upto, reason FROM contractor_registration.banned_firms")]
    med = {(r[0], r[1], str(r[2])[:10]): r[3] for r in stream(ws, """
        SELECT list, firm, d_from, count(*) FROM medproc.awards_during_debarment GROUP BY 1, 2, 3""")}   # 1k rows: no sort to speak of
    bans += [(name_key(f), lst, lst.split("-")[0].upper(), f, str(fr or "")[:10], str(up or "")[:10], reason, med.get((lst, f, str(fr or "")[:10])), None)
             for lst, f, fr, up, reason in stream(ws, "SELECT list, firm, d_from, d_upto, reason FROM medproc.blacklist_periods")]
    bans += [(name_key(n), "world-bank", "World Bank", n, fr, up, grounds, None, None) for n, fr, up, grounds in stream(hub, """
        SELECT name, from_date, to_date, grounds FROM projects.world_bank_debarred WHERE country ILIKE 'india%' AND type = 'firm'""")]
    # one ban can come from two of our tables (RMSC is in both): keep one per firm and end date, the one with more detail
    best = {}
    for r in bans:
        k = (r[0], r[5])
        if k not in best or (bool(r[4]), r[7] or 0) > (bool(best[k][4]), best[k][7] or 0):
            best[k] = r
    bans = list(best.values())
    db.executemany("INSERT INTO bans VALUES (?,?,?,?,?,?,?,?,?)", bans)

    # electoral bonds bought by companies (SBI disclosure), joined to the party that cashed each bond by its number
    party = {code: p for code, p in stream(hub, "SELECT bond, data->>'party' FROM projects.myneta_bonds WHERE side = 'redeem'")}
    agg = {}
    for code, buyer, amount, day in stream(hub, """SELECT bond, purchaser, amount, date FROM projects.myneta_bonds
                                                  WHERE side = 'purchase' AND purchaser_type = 'company'"""):
        k = bond_key(buyer)
        d = iso(day)
        a = agg.setdefault((k, party.get(code)), [k, buyer, party.get(code), 0, 0.0, d, d])
        a[3] += 1; a[4] += float(amount or 0)
        if d:
            a[5], a[6] = min(a[5] or d, d), max(a[6] or d, d)
    db.executemany("INSERT INTO bonds VALUES (?,?,?,?,?,?,?)", agg.values())

    # party donations over Rs 20,000 (Form 24A) by organisations
    agg = {}
    for donor, p, fy, amount in stream(hub, """SELECT donor, party, fy, amount FROM projects.myneta_party
                                              WHERE donor IS NOT NULL AND list IS NULL AND data->>'donor_type' = 'organisation'"""):
        k = name_key(donor)
        a = agg.setdefault((k, p, fy), [k, donor, p, fy, 0, 0.0])
        a[4] += 1; a[5] += float(amount or 0)
    db.executemany("INSERT INTO donations VALUES (?,?,?,?,?,?)", agg.values())

    # World Bank financed contracts in India (supplier, project, method, value; no description), RBI penalties, SEBI orders
    db.executemany("INSERT INTO wbank VALUES (?,?,?,?,?,?)", ((*r[:5], iso(r[5])) for r in per_firm(stream(hub, """
        SELECT supplier, supplier, project_name, procurement_method, amount_usd, signing_date FROM projects.world_bank_contracts_india
        WHERE supplier IS NOT NULL"""), lambda r: [name_key(r[0])])))
    dated = lambda rows: ((k, reg, iso(d), *rest) for k, reg, d, *rest in rows)   # noqa: E731
    db.executemany("INSERT INTO regulator VALUES (?,?,?,?,?,?)", dated(per_firm(stream(hub, """
        SELECT entity, 'RBI', order_date, title, amount_inr, url FROM projects.rbi_enforcement"""), lambda r: [name_key(r[0])])))
    matter = re.compile(r"in the matter of (?:m/s\.?\s*)?(.+?)(?:\s+(?:and|&)\s+|\s*[-–(,]|$)", re.I)
    for proj in ("sebi_orders_wtm", "sebi_orders_ao", "sebi_orders_settlement_board", "sebi_orders_sat"):
        db.executemany("INSERT INTO regulator VALUES (?,?,?,?,?,?)", dated(per_firm(stream(hub, f"""
            SELECT title, 'SEBI', date, title, NULL, coalesce(pdf_url, url) FROM projects.{proj}"""),
            lambda r: [name_key(m[1])] if (m := matter.search(r[0] or "")) else [])))

    # company finances of the linked companies (Infyner pages of GeM sellers: MCA filings in bands), and PWD Delhi arbitrations
    def rupees(t):   # '24.40 cr' / '1.00 Lakh' -> rupees
        m = re.match(r"([\d.,]+)\s*(cr|lakh)", (t or "").strip(), re.I)
        return float(m[1].replace(",", "")) * (1e7 if m[2].lower() == "cr" else 1e5) if m else None
    assert rupees("24.40 cr") == 2.44e8 and rupees("1.00 Lakh") == 1e5 and rupees("-") is None
    inc = re.compile(r"\bon (\d{1,2} [A-Z][a-z]+ \d{4})")
    fin = []
    for cin, paid, rev, net, emp, ch, filing, about in stream(hub, """
            SELECT cin, paidup, revenue, networth, employees, open_charges, last_filing, about FROM projects.infyner_gem_sellers"""):
        if cin in cins:
            m = inc.search(about or "")
            fin.append((cin, rupees(paid), None if rev == "-" else rev, None if net == "-" else net, None if emp == "-" else emp,
                        int(ch) if (ch or "").isdigit() else None, filing, iso(m[1], ("%d %B %Y",)) if m else None))
    db.executemany("INSERT OR IGNORE INTO finance VALUES (?,?,?,?,?,?,?,?)", fin)
    db.executemany("INSERT OR IGNORE INTO finance (cin, paidup, incorporated) VALUES (?,?,?)",   # MCA register where Infyner has none
                   ((c, p, r) for c, (p, r) in mca.items()))
    del mca
    arb = list(per_firm(stream(hub, """SELECT claimants, claimants, case_title, award_amount, award_date, current_status, division
                                      FROM projects.pwd_delhi_arbitration WHERE claimants <> ''"""), lambda r: [name_key(r[0])]))
    db.executemany("INSERT INTO arbitration VALUES (?,?,?,?,?,?,?)", arb)
    print(f"company finances {len(fin):,}, arbitrations {len(arb):,}", flush=True)

    # Bihar state tender awards (the only state portal that names the vendor); the vendor PAN is left out
    sta = list(per_firm(stream(hub, """SELECT vendor, vendor, vendor_pan_type, left(title, 150), dept, coalesce(po_value_rs, value_rs),
                                             po_date::text, tender_id FROM mcp.state_tender WHERE vendor <> ''"""), lambda r: [name_key(r[0])]))
    db.executemany("INSERT INTO state_awards VALUES (?,?,?,?,?,?,?,?)", sta)

    # court cases: a firm is a party when one side of the title is its name (a name match: 'candidate')
    assert parties("M/S ABC BUILDERS PVT LTD AND OTHERS versus STATE OF BIHAR & ORS.") == ["M/S ABC BUILDERS PVT LTD", "STATE OF BIHAR"]
    assert bond_key("MEGHA ENGINEERING AND INFRASTRUCTURES LI MITED") == bond_key("MEGHA ENGINEERING & INFRASTRUCTURES LIMITED")
    assert ORG.search("TIL LIMITED") and not ORG.search("ANIL KUMAR")
    seen_cnr = set()
    def court_rows():
        for cnr, court, day, title in stream(mcp, "SELECT cnr, court, day::text, title FROM court_party"):
            if cnr not in seen_cnr:
                seen_cnr.add(cnr)
                yield ([x for x in parties(title) if ORG.search(x)], cnr, court, day, title)   # firms only, not people
    courts = list(per_firm(court_rows(), lambda r: {name_key(x) for x in r[0]} - {None}))
    db.executemany("INSERT INTO courts VALUES (?,?,?,?,?)", courts)
    del seen_cnr

    # archived government pages and PDFs that print a company's CIN (an ID match: certain)
    db.executemany("INSERT OR IGNORE INTO docs VALUES (?,?,?,?)", (r for r in stream(mcp,
        "SELECT value, url, host, captured::text FROM doc_id WHERE kind = 'cin' AND url IS NOT NULL") if r[0] in cins))

    # parliament questions since 2019, searchable by subject, ministry and member words
    pqs, pw = [], set()
    for house, day, ministry, subject, members, pdf in stream(hub, """SELECT house, date::text, ministry, subject, members, pdf
                                                                   FROM mcp.pq WHERE date >= '2019-01-01'"""):
        i = len(pqs) + 1
        pqs.append((i, house, day, ministry, subject, ", ".join(members or []), (pdf or "").removeprefix("https://sansad.in/")))
        pw.update((w, i) for w in words(f"{subject} {ministry} {' '.join(members or [])}"))
    db.executemany("INSERT INTO pq VALUES (?,?,?,?,?,?,?)", pqs)
    db.executemany("INSERT INTO pq_words VALUES (?,?)", pw)
    print(f"Bihar awards {len(sta):,}, court cases {len(courts):,}, documents {db.execute('SELECT count(*) FROM docs').fetchone()[0]:,}, "
          f"questions {len(pqs):,}", flush=True)
    del pqs, pw

    # candidates (MyNeta affidavit summaries: public disclosures of people who stood for election)
    won = {(e, i) for e, i in stream(hub, "SELECT election, candidate_id FROM projects.myneta_candidates WHERE kind = 'winner'")}
    seen, cands, cw = set(), [], []
    for e, i, n, p, seat, assets, liab, cases, edu in stream(hub, """
            SELECT election, candidate_id, name, party, constituency, assets, liabilities, criminal_cases, education
            FROM projects.myneta_candidates WHERE kind IN ('candidate', 'winner')"""):
        if (e, i) in seen or not n:
            continue
        seen.add((e, i))
        cid = len(cands) + 1
        cands.append((cid, e, n, p, seat, int((e, i) in won), assets, liab, cases, edu))
        cw.extend((w, cid) for w in words(n))
    db.executemany("INSERT INTO candidates VALUES (?,?,?,?,?,?,?,?,?,?)", cands)
    db.executemany("INSERT OR IGNORE INTO cand_words VALUES (?,?)", cw)
    print(f"bans {len(bans):,}, candidates {len(cands):,}", flush=True)

    db.executescript("""
      CREATE INDEX bans_key ON bans (key);
      CREATE INDEX bonds_key ON bonds (key);
      CREATE INDEX bonds_party ON bonds (party COLLATE NOCASE);
      CREATE INDEX donations_key ON donations (key);
      CREATE INDEX donations_party ON donations (party COLLATE NOCASE);
      CREATE INDEX wbank_key ON wbank (key);
      CREATE INDEX regulator_key ON regulator (key);
      CREATE INDEX arbitration_key ON arbitration (key);
      CREATE INDEX state_awards_key ON state_awards (key);
      CREATE INDEX courts_key ON courts (key);
      CREATE INDEX candidates_seat ON candidates (election, seat);
      CREATE INDEX buyers_org ON buyers (org);
      CREATE INDEX nclt_cin ON nclt (cin);
      CREATE INDEX contractors_key ON contractors (key);
      CREATE INDEX roads_key ON roads (key);
      CREATE INDEX mplads_key ON mplads (key);
    """)
    db.executemany("INSERT INTO meta VALUES (?,?)", [
        ("built", time.strftime("%Y-%m-%d")), ("single_base", str(base)), ("single_share", str(SINGLE_SHARE)),
        ("single_min", str(SINGLE_MIN)), ("repeat_share", str(REPEAT_SHARE)), ("repeat_min", str(REPEAT_MIN)),
        ("count_min", str(COUNT_MIN)), ("bad_status", ",".join(BAD_STATUS))]
        + [("n_" + t, str(db.execute(f"SELECT count(*) FROM {t}").fetchone()[0])) for t in ("firms", "buyers", "bans", "candidates", "pq")])
    db.commit()
    scrub(db)
    db.execute("VACUUM")
    db.close()
    print(f"done: {path} {os.path.getsize(path) / 1e6:.0f} MB in {time.monotonic() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "site")
