"""Denní údržba cenové historie + monitoring velikosti databáze.

Jediný vstupní bod pro noční workflow:

1. RPC ``udrzba_cenove_historie`` – agreguje dokončené dny do
   price_history_daily (upsert, idempotentní) a smaže syrové řádky starší
   než retenční okno, ale jen ty bezpečně zastoupené v agregátech.
2. RPC ``zaznamenej_velikost_db`` – zapíše denní snapshot velikostí.
3. Hlasitý alarm: pokud celková velikost překročí práh, skript skončí
   nonzero → workflow zčervená → e-mail. Monitoring bez další infrastruktury.

Běh: ``python -m scraper.retence_cen`` (dry-run režim: ``--dry-run``)
Secrets: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY
"""

from __future__ import annotations

import argparse
import os
import sys

import requests

RETENCE_DNI = 60
ZPETNE_AGREGACE = 14  # pozdní archivace epizod se zachytí upsertem
PRAH_ALARM_MB = 430   # free tier 500 MB – s rezervou na týden růstu


def rpc(url: str, key: str, fn: str, payload: dict):
    r = requests.post(
        f"{url}/rest/v1/rpc/{fn}",
        headers={
            "apikey": key,
            "authorization": f"Bearer {key}",
            "content-type": "application/json",
        },
        json=payload,
        timeout=300,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"RPC {fn} selhalo ({r.status_code}): {r.text[:300]}")
    return r.json()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="jen report, nic nemaže")
    args = parser.parse_args()

    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not key:
        print("chybí SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY", file=sys.stderr)
        return 2

    print(f"údržba cenové historie: retence {RETENCE_DNI} dní, "
          f"agregace {ZPETNE_AGREGACE} dní zpětně, dry_run={args.dry_run}")
    vysledek = rpc(url, key, "udrzba_cenove_historie", {
        "p_retence_dni": RETENCE_DNI,
        "p_zpetne": ZPETNE_AGREGACE,
        "p_dry_run": args.dry_run,
    })
    row = vysledek[0] if isinstance(vysledek, list) else vysledek
    print(f"  agregováno epizod: {row['agregovano_celkem']}")
    print(f"  smazáno syrových řádků: {row['smazano']}")
    print(f"  nezastoupené zachováno: {row['nezastoupene_zachovano']}")
    if int(row["nezastoupene_zachovano"]) > 0:
        # není chyba – bezpečnostní prvek funguje – ale je to signál, že
        # agregační okno nezachytilo vše; při opakovaném výskytu zvětšit
        print("  VAROVÁNÍ: nezastoupené řádky – agregace je nepokryla, "
              "retence je konzervativně zachovává")

    velikost = rpc(url, key, "zaznamenej_velikost_db", {})
    v = velikost[0] if isinstance(velikost, list) else velikost
    print(f"velikost db: total {v['total_mb']} MB | price_history {v['price_history_mb']} MB "
          f"| daily {v['daily_mb']} MB | foods {v['foods_mb']} MB")

    total = float(v["total_mb"])
    if total > PRAH_ALARM_MB:
        print(f"ALARM: databáze {total} MB překročila práh {PRAH_ALARM_MB} MB "
              f"(free tier 500 MB) – je potřeba zasáhnout", file=sys.stderr)
        return 1
    print(f"velikost v pořádku (práh {PRAH_ALARM_MB} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
