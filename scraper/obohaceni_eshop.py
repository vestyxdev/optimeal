"""Obohacení eshopových potravin o nutriční hodnoty přímo ze zdroje.

OFF name-search pro privátní značky nefunguje (nejsou v korpusu,
EAN eshopy neposkytují) – oba eshopy ale nutriční tabulku mají:

  Rohlík.cz: GET /api/v1/products/composition?products=id&products=id…
      – čisté JSON API (nutritionalValues za 100 g včetně vlákniny),
      dávkově až ~40 produktů na dotaz. POZOR: HTML stránky produktů
      (rohlik.cz/{id}) Cloudflare z datacenter IP tvrdě blokuje (403),
      API rodina /api/v1/* prochází – proto enrichment jedině přes ni.
  Košík.cz:  GET /api/front/product/{id} – product.nutritionalValues
      .values (řádky podle názvu) + parameterGroups["Alergeny"].

ProductId drží foods.externi_id (migrace 0044; scraper ho plní
z Nabidka.extra, backfill z URL obrázku u Rohlíku).

Spouští se po asortimentním scrapu (nové potraviny dostanou makra hned)
i samostatně:  python -m scraper.obohaceni_eshop --limit 3000 [--dry]

Exit kódy: 0 = OK, 1 = podezřele nízká úspěšnost (blokace/API změna) –
tiché selhání na zelený checkmark je nepřijatelné, viz prosinec 2026
(397/400 chyb několik dní bez povšimnutí).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import time

import requests

from .db import _req
from .proxy import aplikuj_proxy

log = logging.getLogger("scraper.obohaceni_eshop")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

ROHLIK_API = "https://www.rohlik.cz/api/v1"
KOSIK_API = "https://www.kosik.cz/api/front"
PAUZA = 0.45

UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
}

# Košík uvádí alergeny česky v parameterGroups – mapování na naše kódy
ALERGEN_MAPA = {
    "lepek": "lepek", "korýši": "korisi", "vejce": "vejce", "ryby": "ryby",
    "arašídy": "arasidy", "sója": "soja", "soja": "soja", "mléko": "mleko",
    "mleko": "mleko", "ořechy": "orisky", "skořápkové plody": "orisky",
    "celer": "skorocel", "hořčice": "horcice", "sezam": "sezam",
    "oxid siřičitý": "sulfit", "siřičitany": "sulfit", "lupina": "lupina",
    "měkkýši": "vodnany",
}

# Názvy řádků košíkové nutriční tabulky → foods sloupce
KOSIK_RADKY = {
    "tuky": "tuky", "sacharidy": "sacharidy", "bílkoviny": "bilkoviny",
    "bilkoviny": "bilkoviny",
}


def _get(session: requests.Session, url: str, pokusy: int = 3,
         params: list | None = None) -> requests.Response | None:
    for i in range(pokusy):
        try:
            r = session.get(url, params=params, timeout=30)
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 + 3 * i)
                continue
            return r
        except requests.RequestException as e:
            log.warning("GET %s selhal (%d. pokus): %s", url, i + 1, e)
            time.sleep(2 + 3 * i)
    return None


def _cislo(v) -> float | None:
    try:
        c = float(v)
        return c if c >= 0 else None
    except (TypeError, ValueError):
        return None


def makra_z_composition(polozka: dict) -> dict | None:
    """Jedna položka z /api/v1/products/composition → makra za 100 g.

    Oproti starému HTML parsování přibývá vláknina (fiber) – API ji
    nese přímo. None když nutriční data chybí nebo jsou nesmyslná."""
    pole = polozka.get("nutritionalValues") or []
    if not pole:
        return None
    values = pole[0].get("values") or {}
    kcal = _cislo((values.get("energyKCal") or {}).get("amount"))
    b = _cislo((values.get("protein") or {}).get("amount"))
    s = _cislo((values.get("carbohydrates") or {}).get("amount"))
    t = _cislo((values.get("fats") or {}).get("amount"))
    v = _cislo((values.get("fiber") or {}).get("amount"))
    if kcal is None and b is None and s is None and t is None:
        return None
    # sanity: za 100 g je kcal ≤ ~900, makra ≤ 100 – mimo to = parse chyba
    if (kcal or 0) > 900 or max(b or 0, s or 0, t or 0) > 100:
        return None
    makra = {
        "kalorie": round(kcal or 0),
        "bilkoviny": b or 0,
        "sacharidy": s or 0,
        "tuky": t or 0,
    }
    if v is not None:
        makra["vlaknina"] = v
    return makra


def makra_z_kosiku(produkt: dict) -> tuple[dict | None, list[str]]:
    """product.detail.nutritionalValues.values → makra; parameterGroups
    [Alergeny] → seznam kódů. Řádky se řídí českým title + unit."""
    detail = produkt.get("detail") or produkt
    nv = (detail.get("nutritionalValues") or {}).get("values") or []
    kcal = None
    makra: dict = {}
    for radek in nv:
        title = (radek.get("title") or "").strip().lower()
        unit = (radek.get("unit") or "").strip().lower()
        hodnota = _cislo(radek.get("value"))
        if hodnota is None:
            continue
        if title.startswith("energetická") and unit in ("kcal", "kcal."):
            kcal = hodnota
        elif title in KOSIK_RADKY:
            makra[KOSIK_RADKY[title]] = hodnota

    alergeny: list[str] = []
    for skupina in detail.get("parameterGroups") or []:
        if (skupina.get("title") or "").strip().lower() != "alergeny":
            continue
        for item in skupina.get("items") or []:
            if (item.get("value") or "").strip().lower() not in ("ano", "yes"):
                continue
            kod = ALERGEN_MAPA.get((item.get("title") or "").strip().lower())
            if kod and kod not in alergeny:
                alergeny.append(kod)

    if kcal is None and not makra:
        return None, alergeny
    if (kcal or 0) > 900 or max(makra.values(), default=0) > 100:
        return None, alergeny
    return {
        "kalorie": round(kcal or 0),
        "bilkoviny": makra.get("bilkoviny", 0),
        "sacharidy": makra.get("sacharidy", 0),
        "tuky": makra.get("tuky", 0),
    }, alergeny


def _kandidati(hlavicky: dict, url: str, limit: int) -> list[dict]:
    """Potraviny z eshopů bez makr, které mají externi_id.

    Vyřazuje řádky s bez_nutric_at mladším 90 dnů – produkty bez zveřejněné
    nutriční tabulky by jinak žraly dávkové sloty v každém běhu donekonečna."""
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    kandidati: list[dict] = []
    offset = 0
    while len(kandidati) < limit:
        r = _req(
            "get",
            f"{url}/rest/v1/foods",
            headers=hlavicky,
            params={
                "select": "id,nazev,externi_id,zdroj,ean",
                "kalorie": "eq.0",
                "externi_id": "not.is.null",
                "zdroj": "like.eshop:*",
                "or": f"(bez_nutric_at.is.null,bez_nutric_at.lt.{cutoff})",
                "order": "vytvoreno.desc",
                "offset": offset,
                "limit": min(1000, limit - len(kandidati)),
            },
            timeout=30,
        )
        r.raise_for_status()
        davka = r.json()
        kandidati.extend(davka)
        if len(davka) < 1000:
            break
        offset += 1000
    return kandidati


def _patch(hlavicky: dict, url: str, food_id: str, payload: dict) -> bool:
    r = _req(
        "patch",
        f"{url}/rest/v1/foods",
        headers={**hlavicky, "Prefer": "return=minimal"},
        params={"id": f"eq.{food_id}"},
        json=payload,
        timeout=30,
    )
    if not r.ok:
        log.warning("PATCH %s → %d %s", food_id, r.status_code, r.text[:200])
    return r.ok


def _oznac_bez_nutric(hlavicky: dict, url: str, food_id: str, dry: bool) -> None:
    """Produkt nutriční data nezveřejňuje – zapamatovat timestamp, aby
    nežral dávkové sloty v každém dalším běhu (retry až za 90 dní)."""
    if dry:
        return
    from datetime import datetime, timezone
    _patch(hlavicky, url, food_id,
           {"bez_nutric_at": datetime.now(timezone.utc).isoformat()})


def _zaloguj_http_chybu(co: str, r: requests.Response | None, ukazano: list[int]) -> None:
    """První 3 neúspěšné odpovědi vypiš celé (status+body) – bez toho se
    blokace/změny API poznají až po týdnech tichého hoření."""
    if ukazano[0] >= 3:
        return
    ukazano[0] += 1
    if r is None:
        log.warning("%s: žádná odpověď (všechny pokusy selhaly)", co)
    else:
        log.warning("%s: HTTP %d – %s", co, r.status_code, r.text[:200])


def _sluc(hlavicky: dict, url: str, keeper: str, loser: str) -> bool:
    """Sloučí cizí řádek (typicky OFF s nutrikami) do eshop řádku přes RPC.
    Keeper = eshop řádek kvůli externi_id kontinuitě scraperu."""
    r = _req("post", f"{url}/rest/v1/rpc/sluc_potraviny", headers=hlavicky,
             json={"keeper": keeper, "loser": loser}, timeout=30)
    if not r.ok:
        log.warning("sluc %s <= %s: %d %s", keeper, loser, r.status_code, r.text[:150])
    return r.ok


def _uloz(stat: dict, stat_key: str, hlavicky: dict, url: str,
          f: dict, makra: dict, alergeny: list[str], dry: bool) -> None:
    if dry:
        log.info("[dry] %s: %s", f["nazev"][:50], makra)
        stat[stat_key] += 1
        return
    payload = dict(makra)
    if alergeny:
        payload["alergeny"] = alergeny
    if _patch(hlavicky, url, f["id"], payload):
        stat[stat_key] += 1
        if alergeny:
            stat["alergeny"] += 1
    else:
        stat["chyby"] += 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=500)
    ap.add_argument("--dry", action="store_true",
                    help="jen vypsat naměřené hodnoty, nezapisovat")
    args = ap.parse_args()

    url = os.environ["SUPABASE_URL"].strip().rstrip("/")
    klic = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    hlavicky = {"apikey": klic, "Authorization": f"Bearer {klic}",
                "Content-Type": "application/json"}

    kandidati = _kandidati(hlavicky, url, args.limit)
    log.info("K obohacení: %d eshopových potravin bez makr", len(kandidati))

    session = requests.Session()
    session.headers.update(UA)
    aplikuj_proxy(session, "obohaceni_eshop")

    stat = {"rohlik": 0, "kosik": 0, "bez_dat": 0, "chyby": 0, "alergeny": 0, "slouceno": 0}
    pokuseno = {"rohlik": 0, "kosik": 0}
    ukazano = [0]

    rohlik_kand = []
    kosik_kand = []
    for f in kandidati:
        eid = str(f.get("externi_id") or "").strip()
        zdroj = (f.get("zdroj") or "").lower()
        if not eid:
            stat["chyby"] += 1
        elif "rohl" in zdroj:
            rohlik_kand.append((f, eid))
        elif "košík" in zdroj or "kosik" in zdroj:
            kosik_kand.append((f, eid))
        else:
            stat["chyby"] += 1

    # --- Rohlík: dávkové composition API (jeden dotaz = až 40 produktů) ---
    DAVKA = 40
    for i in range(0, len(rohlik_kand), DAVKA):
        davka = rohlik_kand[i : i + DAVKA]
        pokuseno["rohlik"] += len(davka)
        r = _get(session, f"{ROHLIK_API}/products/composition",
                 params=[("products", eid) for _, eid in davka])
        if r is None or not r.ok:
            _zaloguj_http_chybu("rohlík composition", r, ukazano)
            stat["chyby"] += len(davka)
            time.sleep(PAUZA)
            continue
        try:
            data = r.json()
        except json.JSONDecodeError:
            log.warning("rohlík composition: nevalidní JSON")
            stat["chyby"] += len(davka)
            time.sleep(PAUZA)
            continue
        podle_id = {str(p.get("productId")): p for p in data if isinstance(p, dict)}

        # Dávková kontrola EAN kolizí: ux_foods_ean je unique – když EAN už
        # drží jiný řádek (typicky OFF s nutrikami), patch by ztroskotal na
        # 23505 a zabavil by i zápis makr. Místo toho řádek sloučíme
        # (keeper = eshop řádek kvůli externi_id kontinuitě) – merge přenese
        # nutriky i ceny a EAN se uvolní pro čistý patch.
        eany_davky = [str((podle_id.get(eid) or {}).get("ean") or "").strip() for _, eid in davka]
        eany_davky = [e for e in eany_davky if e]
        kolize: dict[str, str] = {}
        if eany_davky and not args.dry:
            qr = _req("get", f"{url}/rest/v1/foods", headers=hlavicky,
                      params={"select": "id,ean",
                              "ean": "in.(" + ",".join(sorted(set(eany_davky))) + ")"},
                      timeout=30)
            if qr.ok:
                kolize = {r["ean"]: r["id"] for r in qr.json()}

        for f, eid in davka:
            polozka = podle_id.get(eid)
            makra = makra_z_composition(polozka) if polozka else None
            # composition API vrací i EAN – klíč pro join s OFF řádky (ceny↔nutriky)
            ean = str((polozka or {}).get("ean") or "").strip() or None
            ean_cisty = bool(ean) and not f.get("ean")
            if ean_cisty and kolize.get(ean) and kolize[ean] != f["id"]:
                if _sluc(hlavicky, url, f["id"], kolize[ean]):
                    stat["slouceno"] += 1
                else:
                    stat["chyby"] += 1
                    ean_cisty = False  # merge selhal – ean nechat stranou, jinak patch 23505
            payload: dict = dict(makra) if makra else {}
            if ean_cisty:
                payload["ean"] = ean
            if not makra:
                stat["bez_dat"] += 1
                if ean_cisty:
                    _patch(hlavicky, url, f["id"], {"ean": ean})
                else:
                    _oznac_bez_nutric(hlavicky, url, f["id"], args.dry)
            else:
                _uloz(stat, "rohlik", hlavicky, url, f, payload, [], args.dry)
        if (i + len(davka)) % 200 < DAVKA:
            log.info("…rohlík %d/%d (ok %d, bez dat %d, chyby %d)",
                     i + len(davka), len(rohlik_kand),
                     stat["rohlik"], stat["bez_dat"], stat["chyby"])
        time.sleep(PAUZA)

    # --- Košík: per-produkt JSON API ---
    for i, (f, eid) in enumerate(kosik_kand):
        pokuseno["kosik"] += 1
        r = _get(session, f"{KOSIK_API}/product/{eid}")
        if r is None or not r.ok:
            _zaloguj_http_chybu("košík product", r, ukazano)
            stat["chyby"] += 1
            time.sleep(PAUZA)
            continue
        try:
            produkt = r.json().get("product") or {}
        except json.JSONDecodeError:
            stat["chyby"] += 1
            time.sleep(PAUZA)
            continue
        makra, alergeny = makra_z_kosiku(produkt)
        if makra is None:
            stat["bez_dat"] += 1
            _oznac_bez_nutric(hlavicky, url, f["id"], args.dry)
        else:
            _uloz(stat, "kosik", hlavicky, url, f, makra, alergeny, args.dry)
        if (i + 1) % 50 == 0:
            log.info("…košík %d/%d (ok %d, chyby %d)",
                     i + 1, len(kosik_kand), stat["kosik"], stat["chyby"])
        time.sleep(PAUZA)

    log.info("Hotovo: rohlík %d/%d, košík %d/%d, alergeny %d, bez dat %d, chyby %d",
             stat["rohlik"], pokuseno["rohlik"], stat["kosik"], pokuseno["kosik"],
             stat["alergeny"], stat["bez_dat"], stat["chyby"])

    # pojistka proti tichému selhání: december 2026 – 397/400 chyb několik
    # dní se zeleným checkmarkem. Úspěšnost <10 % = blokace nebo změna API,
    # a to musí být vidět jako červený běh, ne poznámka v logu.
    celkem_pokuseno = pokuseno["rohlik"] + pokuseno["kosik"]
    celkem_ok = stat["rohlik"] + stat["kosik"]
    if celkem_pokuseno > 10 and stat["chyby"] / celkem_pokuseno > 0.5:
        log.error(
            "PODEZŘELE VYSOKÁ CHYBOVOST: %d/%d chyb (%.0f%%) – pravděpodobná "
            "blokace datacenter IP nebo změna API. Běh končí chybou, ať je to vidět.",
            stat["chyby"], celkem_pokuseno, 100 * stat["chyby"] / celkem_pokuseno)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
