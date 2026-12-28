"""Agregacni test izolovane – explicitni timestampty (zadne %s v literalech)."""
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
    vysledky.append(podminka)
    print(f"{'PASS' if podminka else 'FAIL'}  {jmeno}{' — ' + str(extra) if extra else ''}")

conn = psycopg.connect(DSN, connect_timeout=10)
try:
    cur = conn.cursor()
    fid = "11111111-1111-1111-1111-111111111111"
    rid = "22222222-2222-2222-2222-222222222222"
    den = "2026-12-20"

    def ins(cena, ts, sleva=False, podez=False, retail=rid):
        cur.execute(
            """insert into price_history
               (food_id, food_nazev, retailer_id, cena, je_sleva, pozorovano_at, potvrzeno_at, podezrele)
               values (%s, 'testovka', %s, %s, %s, %s::timestamptz, %s::timestamptz, %s)""",
            (fid, retail, cena, sleva, ts, ts, podez))

    ins(50.0, "2026-12-20T08:00:00Z")
    ins(40.0, "2026-12-20T12:00:00Z", sleva=True)
    ins(45.0, "2026-12-20T20:00:00Z")
    ins(999.0, "2026-12-20T09:00:00Z", podez=True)  # podezrela – mimo agregat
    ins(33.0, "2026-12-20T10:00:00Z", retail=None)  # null retailer

    cur.execute("select agreguj_price_history(%s::date)", (den,))
    n1 = cur.fetchone()[0]
    cur.execute("""select min_cena, max_cena, avg_cena, bodu, je_sleva_any from price_history_daily
                   where food_id=%s and retailer_id=%s and den=%s::date""", (fid, rid, den))
    row = cur.fetchone()
    check("agregace: 2 radky (retailer + null)", n1 == 2, n1)
    check("min", float(row[0]) == 40.0, row[0])
    check("max", float(row[1]) == 50.0, row[1])
    check("avg 45", abs(float(row[2]) - 45.0) < 0.01, row[2])
    check("bodu=3 bez podezrele", row[3] == 3, row[3])
    check("je_sleva_any", row[4] is True, row[4])
    cur.execute("select count(*) from price_history_daily where food_id=%s and retailer_id is null and den=%s::date", (fid, den))
    check("null-retailer agregat", cur.fetchone()[0] == 1)

    cur.execute("select agreguj_price_history(%s::date)", (den,))
    cur.execute("select count(*) from price_history_daily where food_id=%s and den=%s::date", (fid, den))
    check("idempotentni – zadne duplicity", cur.fetchone()[0] == 2)

    ins(30.0, "2026-12-20T22:00:00Z")
    cur.execute("select agreguj_price_history(%s::date)", (den,))
    cur.execute("select min_cena, bodu from price_history_daily where food_id=%s and retailer_id=%s and den=%s::date", (fid, rid, den))
    row2 = cur.fetchone()
    check("upsert pozdni epizody", float(row2[0]) == 30.0 and row2[1] == 4, row2)
    conn.rollback()
    print("  (rollback ok)")
except Exception as e:
    conn.rollback()
    check("test bez chyby", False, str(e)[:300])
finally:
    conn.close()

fails = sum(1 for x in vysledky if not x)
print(f"\nVYSLEDEK: {len(vysledky)-fails}/{len(vysledky)} PASS")
sys.exit(1 if fails else 0)
