"""Backfill obrazku z OFF parquet dumpu → foods.obrazek.

Bulk import (prosinec 2026) images neextrahoval – 75k radku bez obrazku.
Parquet je lokalne v cache: DuckDB vytahne code+images, pro kazdy produkt
vybereme prvni ciselny klic (nahrazeno uzivatelem, bez revize – vzdy 200)
a prime PG batch update doplni obrazek jen kde chybi (retail obrazky
z eshop scrapingu maji prednost – podminka `obrazek is null`).

URL pattern: https://images.openfoodfacts.org/images/products/{3}/{3}/{3}/{zbytek}/{klic}.400.jpg

Spusteni:
    python -m scraper.off_obrazky [--dry-run] [--batch 2000]

Env: SUPABASE_DB_PASSWORD (prime pg) nebo SUPABASE_URL+SERVICE key pro REST fallback.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

import duckdb

log = logging.getLogger("off_obrazky")

CACHE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".cache")
PARQUET = os.path.join(CACHE, "food.parquet")
JSONL = os.path.join(CACHE, "off_obrazky.jsonl")

EXTRACT_SQL = """
copy (
  select code, images
  from read_parquet('{parquet}')
  where length(code) between 8 and 14
    and code ~ '^[0-9]+$'
    and images is not null
    and len(images) > 0
    and (
      array_to_string(countries_tags, ' ') ilike '%czech%'
      or array_to_string(countries_tags, ' ') ilike '%slovak%'
      or code like '859%'
      or code like '858%'
      or lower(coalesce(stores, '')) ~ '(lidl|kaufland|albert|billa|tesco|penny|globus|rohlik|kosik|makro|dm|rossmann)'
      or lower(coalesce(brands, '')) ~ '(pilos|k-?classic|clever|nature|grandessa|lidl|kaufland|tesco|albert|billa|penny|globus|makro)'
    )
) to '{out}' (format json)
"""


def _cesta(code: str) -> str:
    """OFF image path: kod rozdeleny po 3, zbytek jako celek."""
    if len(code) <= 8:
        return code
    return "/".join([code[:3], code[3:6], code[6:9], code[9:]])


def _vyber_klic(images: object) -> str | None:
    """Prvni cislene image key ('1','2',…) – numericke klice nepotrebuji revizi."""
    if not isinstance(images, list):
        return None
    front_imgid = None
    for img in images:
        if isinstance(img, dict) and str(img.get("key") or "").startswith("front"):
            if img.get("imgid"):
                front_imgid = str(img["imgid"])
            break
    if front_imgid:
        return front_imgid
    for img in images:
        k = str(img.get("key") or "") if isinstance(img, dict) else ""
        if k.isdigit():
            return k
    return None


def extrahuj() -> int:
    if os.path.exists(JSONL):
        n = sum(1 for _ in open(JSONL, encoding="utf-8"))
        log.info("cache existuje (%d) – skip extrakce", n)
        return n
    con = duckdb.connect()
    sql = EXTRACT_SQL.format(parquet=PARQUET.replace("\\", "/"), out=JSONL.replace("\\", "/"))
    log.info("extrakce obrazku…")
    con.execute(sql)
    n = sum(1 for _ in open(JSONL, encoding="utf-8"))
    log.info("extrahovano %d produktu s obrazky", n)
    return n


def _nacti_env() -> None:
    """Lokalni .env.local / .env (v CI jdou promenne z prostredi)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for f in (os.path.join(root, ".env.local"), os.path.join(root, ".env")):
        try:
            with open(f, encoding="utf-8-sig") as fh:
                for radek in fh:
                    radek = radek.strip()
                    if "=" in radek and not radek.startswith("#"):
                        k, v = radek.split("=", 1)
                        os.environ.setdefault(k.strip(), v.strip().strip('"'))
        except FileNotFoundError:
            pass


def _pg_connstr() -> str:
    _nacti_env()
    pw = os.environ.get("SUPABASE_DB_PASSWORD", "").strip().strip('"')
    if not pw:
        raise RuntimeError("Chybi SUPABASE_DB_PASSWORD")
    return (f"host=aws-0-eu-west-2.pooler.supabase.com port=6543 "
            f"user=postgres.gduquvqofcohbjzzsicb password={pw} dbname=postgres "
            f"sslmode=require connect_timeout=10")


def aplikuj(dry_run: bool = False, batch: int = 2000) -> dict:
    import psycopg2  # type: ignore
    import psycopg2.extras  # type: ignore

    extrahuj()
    stav = {"radku": 0, "s_klicem": 0, "aktualizovano": 0, "chyb": 0}
    conn = None if dry_run else psycopg2.connect(_pg_connstr())
    davka: list[tuple[str, str]] = []

    def flush() -> None:
        nonlocal davka
        if not davka:
            return
        if not dry_run:
            try:
                with conn.cursor() as cur:
                    vals = ",".join(cur.mogrify("(%s,%s)", row).decode() for row in davka)
                    cur.execute(
                        "update public.foods f set obrazek = u.url "
                        "from (values " + vals + ") as u(ean, url) "
                        "where f.ean = u.ean and f.obrazek is null")
                    stav["aktualizovano"] += cur.rowcount
                conn.commit()
            except Exception as e:
                conn.rollback()
                log.warning("batch chyba: %s", str(e)[:150])
                stav["chyb"] += len(davka)
        else:
            stav["aktualizovano"] += len(davka)
        davka = []

    with open(JSONL, encoding="utf-8") as f:
        for line in f:
            stav["radku"] += 1
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            klic = _vyber_klic(row.get("images"))
            if not klic:
                continue
            stav["s_klicem"] += 1
            ean = str(row.get("code") or "")
            url = f"https://images.openfoodfacts.org/images/products/{_cesta(ean)}/{klic}.400.jpg"
            davka.append((ean, url))
            if len(davka) >= batch:
                flush()
    flush()
    if conn:
        conn.close()
    return stav


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--batch", type=int, default=2000)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stav = aplikuj(dry_run=args.dry_run, batch=args.batch)
    log.info("HOTOVO: radku %(radku)d · s klicem %(s_klicem)d · aktualizovano %(aktualizovano)d · chyby %(chyb)d", stav)
    return 0 if stav["chyb"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
