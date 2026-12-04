"""Jednorázový retag kategorií po rozšíření taxonomie (0073).

Bulk import běžel se starou 7-bucket mapou → 47k řádků v 'ostatni'.
Znovu projedeme extraction cache (categories_tags jsou v ní), přepočítáme
kategorii rozšířenou mapou a batch-updatneme jen řádky, kde se změnila.
Nedotýká se eshop/seed/usda řádků – jen zdroj='openfoodfacts'.

Spuštění:
    python -m scraper.off_retag [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

from .off_bulk import _kategorie_z_tagu
from .off_obrazky import _pg_connstr

log = logging.getLogger("off_retag")

CACHE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".cache")
JSONL = os.path.join(CACHE, "off_czsk.jsonl")


def aplikuj(dry_run: bool = False, batch: int = 2000) -> dict:
    import psycopg2  # type: ignore

    stav = {"radku": 0, "zmeneno_mapovani": 0, "aktualizovano": 0, "chyb": 0}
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
                        "update public.foods f set kategorie = u.kat "
                        "from (values " + vals + ") as u(ean, kat) "
                        "where f.ean = u.ean and f.zdroj = 'openfoodfacts' and f.kategorie = 'ostatni'")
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
            kat = _kategorie_z_tagu(row.get("categories_tags"))
            if kat in ("sladkosti_snacky", "omacky_prisady", "hotova_jidla") or (
                kat in ("mlecne_vyrobky", "peckoviny_obily")
            ):
                # jen nove mapovaci cile – puvodni 7-bucket shody se nemeni
                ean = str(row.get("code") or "")
                if ean:
                    davka.append((ean, kat))
                    stav["zmeneno_mapovani"] += 1
            if len(davka) >= batch:
                flush()
    flush()
    if conn:
        conn.close()
    return stav


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stav = aplikuj(dry_run=args.dry_run)
    log.info("HOTOVO: radku %(radku)d · kandidatu %(zmeneno_mapovani)d · pretagovano %(aktualizovano)d · chyby %(chyb)d", stav)
    return 0 if stav["chyb"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
