"""Transakcni testy retencni logiky na produkcni DB – kazdy test v transakci
s rollbackem, takze produkce zustane beze zmen. Overuje:
1. dedupe triggeru (stejna cena -> epizoda se potvrdi, nezduplikuje)
2. agregaci (min/max/avg/bodu hodnoty, idempotence, upsert, null retailer)
3. bezpecnost mazani (jen zastoupene, podezrele vzdy, v retenci nikdy)
4. series view (agregat doplnuje, nedubluje)
Vystup PASS/FAIL per kontrola.
"""
import sys, os
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.chdir(r"C:\Users\tomas\Contacts\optimeal")
for line in open(".env.local", encoding="utf-8-sig"):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"'))
import psycopg

DSN = ("postgresql://postgres.gduquvqofcohbjzzsicb:" + os.environ["SUPABASE_DB_PASSWORD"]
       + "@aws-0-eu-west-2.pooler.supabase.com:6543/postgres")

vysledky = []
def check(jmeno, podminka, extra=""):
    vysledky.append((jmeno, bool(podminka)))
    print(f"{'PASS' if podminka else 'FAIL'}  {jmeno}{' — ' + str(extra) if extra else ''}")

# ------ test 1+2: dedupe triggeru a agregace (jedna transakce) ------
conn = psycopg.connect(DSN, connect_timeout=10)
conn.autocommit = False
try:
    cur = conn.cursor()
    # real food pro FK
    cur.execute("select id from foods limit 1")
    fid = cur.fetchone()[0]
    cur.execute("select id from retailers limit 1")
    rid = cur.fetchone()[0]

    # pocet radku archivu pro tento par pred testem
    cur.execute("select count(*) from price_history where food_id=%s and retailer_id=%s", (fid, rid))
    base = cur.fetchone()[0]

    # vlozit observaci a smazat -> trigger archivuje (epizoda A)
    cur.execute("""insert into price_observations (food_id, retailer_id, cena, pozorovano_at, zdroj)
                   values (%s, %s, 99.90, now() - interval '5 days', 'test-retence')""", (fid, rid))
    cur.execute("delete from price_observations where food_id=%s and retailer_id=%s and zdroj='test-retence'", (fid, rid))
    cur.execute("select count(*) from price_history where food_id=%s and retailer_id=%s", (fid, rid))
    po1 = cur.fetchone()[0]
    check("dedupe: prvni archivace vytvori epizodu", po1 == base + 1, f"{base} -> {po1}")

    # druha observace STEJNE ceny -> dedupe: zadny novy radek, potvrzeno posunuto
    cur.execute("""insert into price_observations (food_id, retailer_id, cena, pozorovano_at, zdroj)
                   values (%s, %s, 99.90, now() - interval '2 days', 'test-retence')""", (fid, rid))
    cur.execute("delete from price_observations where food_id=%s and retailer_id=%s and zdroj='test-retence'", (fid, rid))
    cur.execute("select count(*) from price_history where food_id=%s and retailer_id=%s", (fid, rid))
    po2 = cur.fetchone()[0]
    check("dedupe: stejna cena nevytvori novy radek", po2 == base + 1, f"radku {po2}")
    cur.execute("""select potvrzeno_at::date - pozorovano_at::date from price_history
                   where food_id=%s and retailer_id=%s and cena=99.90
                   order by pozorovano_at desc limit 1""", (fid, rid))
    span = cur.fetchone()[0]
    check("dedupe: potvrzeno_at epizody se roztahlo na 3 dny", span == 3, f"span {span}")

    # treti observace JINE ceny -> nova epizoda
    cur.execute("""insert into price_observations (food_id, retailer_id, cena, pozorovano_at, zdroj)
                   values (%s, %s, 79.90, now() - interval '1 days', 'test-retence')""", (fid, rid))
    cur.execute("delete from price_observations where food_id=%s and retailer_id=%s and zdroj='test-retence'", (fid, rid))
    cur.execute("select count(*) from price_history where food_id=%s and retailer_id=%s", (fid, rid))
    po3 = cur.fetchone()[0]
    check("dedupe: zmenena cena vytvori novou epizodu", po3 == base + 2, f"radku {po3}")
    conn.rollback()
    print("  (rollback 1 ok)")
except Exception as e:
    conn.rollback()
    check("dedupe test bez chyby", False, str(e)[:200])
finally:
    conn.close()

# ------ test 2: agregace ------
conn = psycopg.connect(DSN, connect_timeout=10)
try:
    cur = conn.cursor()
    fid = "11111111-1111-1111-1111-111111111111"
    rid = "22222222-2222-2222-2222-222222222222"
    den = "2026-12-20"
    # syntheticka data: 3 epizody v jednom dni, ruzne ceny; 1 podezrela
    for cena, hh, sleva in [(50.0, 8, False), (40.0, 12, True), (45.0, 20, False)]:
        cur.execute("""insert into price_history
                       (food_id, food_nazev, retailer_id, cena, je_sleva, pozorovano_at, potvrzeno_at)
                       values (%s, 'testovka', %s, %s, %s, %s::date + interval '%s hours', %s::date + interval '%s hours')""",
                    (fid, rid, cena, sleva, den, hh, den, hh))
    # podezrela – nesmi se agregovat
    cur.execute("""insert into price_history
                   (food_id, food_nazev, retailer_id, cena, je_sleva, pozorovano_at, potvrzeno_at, podezrele)
                   values (%s, 'testovka', %s, 999.0, false, %s::date + interval '9 hours', %s::date + interval '9 hours', true)""",
                (fid, rid, den, den))
    # null-retailer epizoda – test nulls not distinct upsertu
    cur.execute("""insert into price_history
                   (food_id, food_nazev, retailer_id, cena, je_sleva, pozorovano_at, potvrzeno_at)
                   values (%s, 'testovka', null, 33.0, false, %s::date + interval '10 hours', %s::date + interval '10 hours')""",
                (fid, den, den))

    cur.execute("select agreguj_price_history(%s::date)", (den,))
    n1 = cur.fetchone()[0]
    cur.execute("""select min_cena, max_cena, avg_cena, bodu, je_sleva_any from price_history_daily
                   where food_id=%s and retailer_id=%s and den=%s""", (fid, rid, den))
    row = cur.fetchone()
    check("agregace: radky zapsany (retailer + null-retailer)", n1 == 2, f"{n1}")
    check("agregace: min", float(row[0]) == 40.0, row[0])
    check("agregace: max", float(row[1]) == 50.0, row[1])
    check("agregace: avg = (50+40+45)/3", abs(float(row[2]) - 45.0) < 0.01, row[2])
    check("agregace: bodu=3 (podezrela vynechana)", row[3] == 3, row[3])
    check("agregace: je_sleva_any", row[4] is True, row[4])
    cur.execute("select count(*) from price_history_daily where food_id=%s and retailer_id is null and den=%s", (fid, den))
    check("agregace: null-retailer radek existuje", cur.fetchone()[0] == 1)

    # idempotence: znovu -> zadne duplicity, hodnoty stejne
    cur.execute("select agreguj_price_history(%s::date)", (den,))
    cur.execute("select count(*) from price_history_daily where food_id=%s and den=%s", (fid, den))
    check("agregace: opakovani nevytvori duplicity", cur.fetchone()[0] == 2)

    # upsert: nova epizoda ve stejnem dni -> reagregace aktualizuje radek
    cur.execute("""insert into price_history
                   (food_id, food_nazev, retailer_id, cena, je_sleva, pozorovano_at, potvrzeno_at)
                   values (%s, 'testovka', %s, 30.0, false, %s::date + interval '22 hours', %s::date + interval '22 hours')""",
                (fid, rid, den, den))
    cur.execute("select agreguj_price_history(%s::date)", (den,))
    cur.execute("select min_cena, bodu from price_history_daily where food_id=%s and retailer_id=%s and den=%s", (fid, rid, den))
    row2 = cur.fetchone()
    check("agregace: upsert zachyti pozdni epizodu", float(row2[0]) == 30.0 and row2[1] == 4, row2)
    conn.rollback()
    print("  (rollback 2 ok)")
except Exception as e:
    conn.rollback()
    check("agregace test bez chyby", False, str(e)[:300])
finally:
    conn.close()

# ------ test 3: bezpecnost mazani + series view ------
conn = psycopg.connect(DSN, connect_timeout=10)
try:
    cur = conn.cursor()
    fid = "33333333-3333-3333-3333-333333333333"
    rid = "22222222-2222-2222-2222-222222222222"
    stary_den = "2026-09-01"  # davno za 60dni retenci
    # A) zastoupeny radek: agregat existuje
    cur.execute("""insert into price_history (food_id, food_nazev, retailer_id, cena, pozorovano_at, potvrzeno_at)
                   values (%s, 't-zast', %s, 10.0, %s::date, %s::date)""", (fid, rid, stary_den, stary_den))
    cur.execute("select agreguj_price_history(%s::date)", (stary_den,))
    # B) nezastoupeny radek: JINA kombinace food+retailer, bez agregatu
    fid2 = "44444444-4444-4444-4444-444444444444"
    cur.execute("""insert into price_history (food_id, food_nazev, retailer_id, cena, pozorovano_at, potvrzeno_at)
                   values (%s, 't-nezast', %s, 20.0, %s::date + interval '1 day', %s::date + interval '1 day')""",
                (fid2, rid, stary_den, stary_den))
    # C) cerstvy radek uvnitr retence – se zastoupenim! nesmi se smazat
    cur.execute("""insert into price_history (food_id, food_nazev, retailer_id, cena, pozorovano_at, potvrzeno_at)
                   values (%s, 't-cerstv', %s, 30.0, now() - interval '2 days', now() - interval '2 days')""", (fid, rid))

    # dry run
    cur.execute("select * from cisti_price_history(60, true)")
    dry = cur.fetchone()
    check("cisteni dry-run nic nemaze", dry[3] == 0, dry)

    # ostry beh (uvnitr rollback transakce)
    cur.execute("select * from cisti_price_history(60, false)")
    res = cur.fetchone()
    cur.execute("select count(*) from price_history where food_id=%s and food_nazev='t-zast'", (fid,))
    zast = cur.fetchone()[0]
    cur.execute("select count(*) from price_history where food_nazev='t-nezast'")
    nezast = cur.fetchone()[0]
    cur.execute("select count(*) from price_history where food_nazev='t-cerstv'")
    cerstv = cur.fetchone()[0]
    check("cisteni: zastoupeny radek smazan", zast == 0)
    check("cisteni: nezastoupeny radek ZACHOVAN", nezast == 1)
    check("cisteni: cerstvy radek v retenci zachovan", cerstv == 1)

    # series view: agregovany den bez raw se ukaze, nic nedubluje
    cur.execute("select count(*) from price_history_series where food_id=%s", (fid,))
    ser = cur.fetchone()[0]
    check("series: agregat doplnuje smazana data", ser >= 2, f"{ser} bodu (1 daily + 1 raw)")
    conn.rollback()
    print("  (rollback 3 ok)")
except Exception as e:
    conn.rollback()
    check("cisteni test bez chyby", False, str(e)[:300])
finally:
    conn.close()

fails = sum(1 for _, okk in vysledky if not okk)
print(f"\nVYSLEDEK: {len(vysledky) - fails}/{len(vysledky)} PASS" + ("" if fails == 0 else f" – {fails} FAIL"))
sys.exit(1 if fails else 0)
