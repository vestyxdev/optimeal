"""Jednorázový backfill EAN na eshop řádky z composition/product API.

Eshop řádky mají živé ceny ale chybí jim EAN – bez něj se nedají spárovat
s OFF řádky (které mají nutriky). Rohlík composition API vrací ean zdarma
(dávkové, 40/dotaz), Košík product API taky. Po doplnění EAN provede
join nutriky↔ceny přímý SQL update (eshop_dopln_nutriky.sql nebo dedupe).

Spuštění:
    python -m scraper.eshop_ean_backfill [--dry-run] [--limit N]
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time

import requests

from .db import _req
from .obohaceni_eshop import ROHLIK_API, UA, PAUZA, aplikuj_proxy, _get

log = logging.getLogger("eshop_ean_backfill")


def _env() -> tuple[str, str]:
    for f in (".env.local", ".env"):
        try:
            with open(f, encoding="utf-8-sig") as fh:
                for radek in fh:
                    radek = radek.strip()
                    if "=" in radek and not radek.startswith("#"):
                        k, v = radek.split("=", 1)
                        vv = v.strip().strip('"')
            # positional – vsechny radky
        except FileNotFoundError:
            pass
    return "", ""


def _nacti_env() -> None:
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
    if os.environ.get("VITE_SUPABASE_URL") and not os.environ.get("SUPABASE_URL"):
        os.environ["SUPABASE_URL"] = os.environ["VITE_SUPABASE_URL"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=10000)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    _nacti_env()

    url = os.environ["SUPABASE_URL"].strip().rstrip("/")
    klic = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    hlavicky = {"apikey": klic, "Authorization": f"Bearer {klic}",
                "Content-Type": "application/json", "Prefer": "return=minimal"}

    # eshop radky bez ean s externi_id
    kandidati: list[dict] = []
    offset = 0
    while len(kandidati) < args.limit:
        r = _req("get", f"{url}/rest/v1/foods", headers=hlavicky, params={
            "select": "id,externi_id,zdroj",
            "ean": "is.null",
            "externi_id": "not.is.null",
            "zdroj": "like.eshop:*",
            "offset": offset,
            "limit": min(1000, args.limit - len(kandidati)),
        }, timeout=30)
        r.raise_for_status()
        rows = r.json()
        kandidati.extend(rows)
        if len(rows) < 1000:
            break
        offset += 1000
    log.info("kandidatu bez ean: %d", len(kandidati))

    rohlik = [(f, str(f["externi_id"])) for f in kandidati if "rohl" in (f.get("zdroj") or "").lower()]
    kosik = [(f, str(f["externi_id"])) for f in kandidati if "kosi" in (f.get("zdroj") or "").lower() or "košík" in (f.get("zdroj") or "").lower()]
    log.info("rohlik %d, kosik %d", len(rohlik), len(kosik))

    session = requests.Session()
    session.headers.update(UA)
    aplikuj_proxy(session, "eshop_ean_backfill")

    stav = {"rohlik": 0, "kosik": 0, "bez_ean": 0, "chyb": 0}

    def patch(fid: str, ean: str) -> bool:
        if args.dry_run:
            return True
        r = _req("patch", f"{url}/rest/v1/foods", headers=hlavicky,
                 params={"id": f"eq.{fid}"}, json={"ean": ean}, timeout=30)
        return r.ok

    # rohlik davkove
    DAVKA = 40
    for i in range(0, len(rohlik), DAVKA):
        d = rohlik[i:i + DAVKA]
        r = _get(session, f"{ROHLIK_API}/products/composition",
                 params=[("products", eid) for _, eid in d])
        if r is None or not r.ok:
            stav["chyb"] += len(d)
            time.sleep(PAUZA)
            continue
        try:
            data = r.json()
        except json.JSONDecodeError:
            stav["chyb"] += len(d)
            continue
        podle = {str(p.get("productId")): p for p in data if isinstance(p, dict)}
        for f, eid in d:
            pol = podle.get(eid) or {}
            ean = str(pol.get("ean") or "").strip()
            if ean and patch(f["id"], ean):
                stav["rohlik"] += 1
            else:
                stav["bez_ean"] += 1
        if (i + DAVKA) % 400 < DAVKA:
            log.info("…rohlik %d/%d (ean %d)", i + DAVKA, len(rohlik), stav["rohlik"])
        time.sleep(PAUZA)

    # kosik jednotlive
    for idx, (f, eid) in enumerate(kosik):
        r = _get(session, f"https://www.kosik.cz/api/front/product/{eid}")
        if r is not None and r.ok:
            try:
                s = json.dumps(r.json())
                import re
                m = re.search(r'"ean"\s*:\s*"(\d{8,14})"', s)
                if m and patch(f["id"], m.group(1)):
                    stav["kosik"] += 1
                else:
                    stav["bez_ean"] += 1
            except json.JSONDecodeError:
                stav["chyb"] += 1
        else:
            stav["chyb"] += 1
        if (idx + 1) % 100 == 0:
            log.info("…kosik %d/%d", idx + 1, len(kosik))
        time.sleep(PAUZA)

    log.info("HOTOVO: rohlik %(rohlik)d · kosik %(kosik)d · bez ean %(bez_ean)d · chyby %(chyb)d", stav)
    return 0


if __name__ == "__main__":
    sys.exit(main())
