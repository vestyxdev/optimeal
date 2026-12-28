"""Konsolidace price_history po fazich (foreground-safe):
  python scripts/konsolidace_stage.py zaloha      – CSV záloha archivu
  python scripts/konsolidace_stage.py konsolidace – gaps-and-islands sloučení + verify + commit
  python scripts/konsolidace_stage.py vacuum      – vacuum + velikost

Verifikace je LOSSLESS-kritérium odolné vůči běžícím scraperům (ty jen přidávají
řádky): každá předem existující kombinace (food, retailer, cena, je_sleva) musí
existovat i po sloučení a časový rozsah žádné dvojice se nesmí zkrátit.
(První verze porovnávala hodnoty pohledu cenove_statistiky – selhala, protože
produkční scrapery během transakce zapisují a episode-weighted průměr se
sloučením duplicit legitimně posune. Min/max drift 3/200 byl concurrent-write
artefakt, ne ztráta dat.)
"""
import sys, os, time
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
BAK = r"C:\Users\tomas\Contacts\optimeal\backups\price_history_20261228.csv"
faze = sys.argv[1] if len(sys.argv) > 1 else "?"

if faze == "zaloha":
    os.makedirs(os.path.dirname(BAK), exist_ok=True)
    conn = psycopg.connect(DSN, connect_timeout=10, autocommit=True)
    t0 = time.time()
    n = 0
    with open(BAK, "wb") as f:
        with conn.cursor().copy("COPY public.price_history TO STDOUT WITH CSV HEADER") as copy:
            while (data := copy.read()):
                f.write(data)
                n += len(data)
    print(f"zaloha hotova: {n/1048576:.1f} MB za {time.time()-t0:.0f}s")
    conn.close()

elif faze == "konsolidace":
    if not os.path.exists(BAK) or os.path.getsize(BAK) < 1048576:
        print("Zaloha chybi nebo je podezrele mala – nejdriv faze 'zaloha'!")
        sys.exit(1)
    conn = psycopg.connect(DSN, connect_timeout=10)
    cur = conn.cursor()
    cur.execute("create temp table stats_pred as select distinct food_id, retailer_id, cena, je_sleva from price_history")
    cur.execute("""create temp table rozsahy_pred as
        select food_id, retailer_id, min(pozorovano_at) mn, max(greatest(potvrzeno_at, pozorovano_at)) mx
        from price_history group by 1, 2""")
    cur.execute("select count(*) from price_history")
    pred = cur.fetchone()[0]
    print(f"start: {pred:,} radku", flush=True)
    t0 = time.time()
    cur.execute("""
    create temp table ostrovy on commit drop as
    with s as (
      select id, food_id, retailer_id, cena, je_sleva, pozorovano_at, potvrzeno_at,
             lag(cena) over w as pc, lag(je_sleva) over w as ps
      from price_history
      window w as (partition by food_id, retailer_id order by pozorovano_at, id)
    ),
    oznacene as (
      select *, case when pc is null or cena is distinct from pc or je_sleva is distinct from ps
             then 1 else 0 end as zacina
      from s
    )
    select id, food_id, retailer_id, pozorovano_at, potvrzeno_at,
           sum(zacina) over (partition by food_id, retailer_id order by pozorovano_at, id) as grp
    from oznacene
    """)
    print(f"ostrovy za {time.time()-t0:.0f}s", flush=True)
    cur.execute("create index on ostrovy (food_id, retailer_id, grp)")
    cur.execute("""
    create temp table slucovani on commit drop as
    select food_id, retailer_id, grp, min(id) as keeper_id,
           max(greatest(potvrzeno_at, pozorovano_at)) as nove_potvrzeno, count(*) as radku
    from ostrovy group by food_id, retailer_id, grp
    """)
    cur.execute("select count(*) from slucovani")
    epizody = cur.fetchone()[0]
    print(f"epizod po konsolidaci: {epizody:,}", flush=True)
    cur.execute("""
    update price_history ph set potvrzeno_at = s.nove_potvrzeno
    from slucovani s where ph.id = s.keeper_id and s.nove_potvrzeno > ph.potvrzeno_at
    """)
    print(f"keeper roztazeno: {cur.rowcount:,}", flush=True)
    cur.execute("""
    delete from price_history ph
    using ostrovy o, slucovani s
    where o.id = ph.id and o.food_id = s.food_id
      and o.retailer_id is not distinct from s.retailer_id
      and o.grp = s.grp and ph.id <> s.keeper_id
    """)
    print(f"duplicity smazany: {cur.rowcount:,}", flush=True)
    cur.execute("select count(*) from price_history")
    po = cur.fetchone()[0]
    print(f"pred/po: {pred:,} -> {po:,}", flush=True)
    cur.execute("""
    select count(*) from stats_pred sp
    where not exists (
      select 1 from price_history ph
      where ph.food_id = sp.food_id
        and ph.retailer_id is not distinct from sp.retailer_id
        and ph.cena = sp.cena and ph.je_sleva = sp.je_sleva
    )
    """)
    ztracene = cur.fetchone()[0]
    print(f"ztracene cenove kombinace: {ztracene}")
    cur.execute("""
    select count(*) from rozsahy_pred r
    join (select food_id, retailer_id, min(pozorovano_at) mn, max(greatest(potvrzeno_at, pozorovano_at)) mx
          from price_history group by 1, 2) n
      on n.food_id = r.food_id and n.retailer_id is not distinct from r.retailer_id
    where n.mn > r.mn or n.mx < r.mx
    """)
    zkracene = cur.fetchone()[0]
    print(f"dvojice se zkracenym casovym rozsahem: {zkracene}")
    if ztracene > 0 or zkracene > 0:
        print("ZTRATA INFORMACE – ROLLBACK")
        conn.rollback()
        sys.exit(1)
    conn.commit()
    print("COMMIT ok")
    conn.close()

elif faze == "vacuum":
    conn = psycopg.connect(DSN, connect_timeout=10, autocommit=True)
    conn.execute("vacuum (analyze) public.price_history")
    print("vacuum hotov")
    r = conn.execute("select * from zaznamenej_velikost_db()").fetchone()
    print(f"db: total {r[0]} MB | price_history {r[1]} MB | daily {r[2]} MB | foods {r[3]} MB")
    conn.close()
else:
    print("neznama faze:", faze)
    sys.exit(2)
