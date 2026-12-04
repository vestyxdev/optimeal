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

    stav = {"rohlik": 0, "kosik": 0, "bez_ean": 0, "chyb": 0, "slouceno": 0}

    def patch(fid: str, ean: str) -> bool:
        """ux_foods_ean je unique – když EAN už drží jiný řádek (typicky OFF
        s nutrikami), eshop řádek se s ním musí SLOUČIT, ne patchnout.
        Keeper = eshop řádek (externi_id kontinuita scraperu; 0074 přenese
        nutriky). Jinak prostý patch."""
        if args.dry_run:
            return True
        q = _req("get", f"{url}/rest/v1/foods", headers=hlavicky,
                 params={"select": "id", "ean": f"eq.{ean}", "id": f"neq.{fid}",
                         "limit": 1}, timeout=30)
        if q.ok and q.json():
            r = _req("post", f"{url}/rest/v1/rpc/sluc_potraviny", headers=hlavicky,
                     json={"keeper": fid, "loser": q.json()[0]["id"]}, timeout=30)
            if r.ok:
                with zamek:
                    stav["slouceno"] += 1
                return True
            with zamek:
                stav["chyb"] += 1
            return False
        r = _req("patch", f"{url}/rest/v1/foods", headers=hlavicky,
                 params={"id": f"eq.{fid}"}, json={"ean": ean}, timeout=30)
        return r.ok

    # rohlik davkove, paralelne – composition API odpovida ~14 s/davku,
    # sekvenčne by 8k řádků trvalo hodinu; 5 vláken s vlastní session
    from concurrent.futures import ThreadPoolExecutor
    import threading

    DAVKA = 40
    zamek = threading.Lock()
    hotovo = [0]

    def zpracuj_davku(d: list) -> None:
        s = requests.Session()
        s.headers.update(UA)
        aplikuj_proxy(s, "eshop_ean_backfill")
        r = _get(s, f"{ROHLIK_API}/products/composition",
                 params=[("products", eid) for _, eid in d])
        if r is None or not r.ok:
            with zamek:
                stav["chyb"] += len(d)
            return
        try:
            data = r.json()
        except json.JSONDecodeError:
            with zamek:
                stav["chyb"] += len(d)
            return
        podle = {str(p.get("productId")): p for p in data if isinstance(p, dict)}
        for f, eid in d:
            pol = podle.get(eid) or {}
            ean = str(pol.get("ean") or "").strip()
            ok = bool(ean) and patch(f["id"], ean)
            with zamek:
                if ok:
                    stav["rohlik"] += 1
                else:
                    stav["bez_ean"] += 1
        with zamek:
            hotovo[0] += len(d)
            if hotovo[0] % 400 < DAVKA:
                log.info("…rohlik %d/%d (ean %d)", hotovo[0], len(rohlik), stav["rohlik"])

    davky = [rohlik[i:i + DAVKA] for i in range(0, len(rohlik), DAVKA)]
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(zpracuj_davku, davky))

    # kosik jednotlive, paralelne – product API je per-produkt
    import re

    def zpracuj_kosik(feid) -> None:
        f, eid = feid
        s = requests.Session()
        s.headers.update(UA)
        aplikuj_proxy(s, "eshop_ean_backfill")
        r = _get(s, f"https://www.kosik.cz/api/front/product/{eid}")
        ok = False
        if r is not None and r.ok:
            try:
                m = re.search(r'"ean"\s*:\s*"(\d{8,14})"', json.dumps(r.json()))
                if m:
                    ok = patch(f["id"], m.group(1))
                    if not ok:
                        with zamek:
                            stav["chyb"] += 1
                        return
                else:
                    with zamek:
                        stav["bez_ean"] += 1
                    return
            except json.JSONDecodeError:
                with zamek:
                    stav["chyb"] += 1
                return
        else:
            with zamek:
                stav["chyb"] += 1
            return
        with zamek:
            if ok:
                stav["kosik"] += 1

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(zpracuj_kosik, kosik))
    log.info("…kosik hotovo")

    log.info("HOTOVO: rohlik %(rohlik)d · kosik %(kosik)d · slouceno %(slouceno)d · slouceno %(slouceno)d · bez ean %(bez_ean)d · chyby %(chyb)d", stav)
    return 0


if __name__ == "__main__":
    sys.exit(main())
