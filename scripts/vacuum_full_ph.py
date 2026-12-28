"""VACUUM FULL price_history – plain vacuum jen označí místo jako znovupoužitelné,
ale soubor na disku (a tím i kvóta free tieru) se nezmenší. Po konsolidaci má
tabulka ~29k řádků, rewrite je otázka sekund. Lock je exkluzivní, ale krátký."""
import sys, os, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.chdir(r"C:\Users\tomas\Contacts\optimeal")
for line in open(".env.local", encoding="utf-8-sig"):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"'))
import psycopg

conn = psycopg.connect(
    "postgresql://postgres.gduquvqofcohbjzzsicb:" + os.environ["SUPABASE_DB_PASSWORD"]
    + "@aws-0-eu-west-2.pooler.supabase.com:6543/postgres",
    connect_timeout=10, autocommit=True)
t0 = time.time()
conn.execute("vacuum full analyze public.price_history")
print(f"vacuum full za {time.time()-t0:.1f}s")
r = conn.execute("select * from zaznamenej_velikost_db()").fetchone()
print(f"db: total {r[0]} MB | price_history {r[1]} MB | daily {r[2]} MB | foods {r[3]} MB")
# rychlá zdravotní kontrola: badges a stats po konsolidaci
print("cenove_statistiky radku:", conn.execute("select count(*) from cenove_statistiky").fetchone()[0])
print("price_history radku:", conn.execute("select count(*) from price_history").fetchone()[0])
print("price_history_series radku:", conn.execute("select count(*) from price_history_series").fetchone()[0])
conn.close()
