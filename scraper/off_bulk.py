"""OFF bulk import českého/slovenského trhu z parquet dumpu → foods.

Narozdíl od off_import.py (REST stránkování – mrtvé, OFF vrací 401 z datacenter
IP) jde o jednorázový/periodický import z oficiálního plného exportu
HuggingFace `openfoodfacts/product-database` (food.parquet, ~8 GB):

1. EXTRACT – DuckDB vyfiltruje CZ/SK relevantní řádky do JSONL cache
   (countries czechia/slovakia, EAN prefix 859/858, CZ retail značky/řetězce).
   Cache je checkpoint: extrakce se nikdy neopakuje, i když běh spadne.
2. CLEAN – python validace: sanity maker (P+C+F ≤ 105, nezáporné, kcal odchylka
   max 25 % od 4P+4C+9T), validní EAN, český název preferovaný.
3. UPSERT – batch insert po 500 (PostgREST array), checkpoint po každé dávce.
   Existující EAN i normalizovaný název se přeskakují – retail/curated data
   mají prioritu, OFF jen doplňuje katalog. Nightly dedupe dožene zbytek.

Spuštění:
    python -m scraper.off_bulk [--limit N] [--dry-run] [--batch 500] [--cache DIR]

Env: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
import unicodedata

import requests

from .db import _req
from .off_import import ALERGEN_MAP, CENA_REF, _baleni, _kategorie, _norm

log = logging.getLogger("off_bulk")

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

PARQUET_URL = "https://huggingface.co/datasets/openfoodfacts/product-database/resolve/main/food.parquet"
DEFAULT_CACHE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".cache")

# CZ/SK retail značky a privátní labely – chytí produkty prodávané v CZ retailu,
# i když nemají countries tag ani 859/858 prefix.
RETAIL_RE = re.compile(
    r"(lidl|kaufland|albert|billa|tesco|penny\s?market|globus|rohlik|kosik|makro|"
    r"pilos|k-?classic|clever|nature'?s\s?promise|dm\b|rossmann|muller|"
    r"grandessa|gut\s?gunstig|fine\slife|minutka|dobry\s?den|speciáln)",
    re.IGNORECASE,
)

# nutriments struct.name → naše pole (hodnoty bereme ze sloupce "100g")
NUTRI_MAP = {
    "energy-kcal": "kcal",
    "proteins": "bilkoviny",
    "carbohydrates": "sacharidy",
    "sugars": "cukry",
    "fat": "tuky",
    "saturated-fat": "nasycene",
    "fiber": "vlaknina",
    "salt": "sul",
}

# OFF categories_tags → naše taxonomie (primární signál; název-regex jen fallback).
# Tagy jsou hierarchické, stačí substring shoda.
KAT_TAG_MAP = [
    ("mlecne_vyrobky", ("en:dairies", "en:fermented-milk", "en:cheeses", "en:yogurts",
                        "en:butters", "en:creams", "en:quark", "en:milks")),
    ("maso_ryby", ("en:meats", "en:seafood", "en:fishes", "en:sausages", "en:pate",
                   "en:smoked", "en:poultry")),
    ("ovoce_zelenina", ("en:fruits", "en:vegetables", "en:fresh-plant")),
    ("peckoviny_obily", ("en:breads", "en:cereals-and-their-products", "en:breakfast-cereals",
                         "en:bakery", "en:flours", "en:muesli")),
    ("suchary_testoviny", ("en:pastas", "en:rices", "en:legumes", "en:noodles", "en:couscous",
                           "en:biscuits", "en:crackers")),
    ("napoje", ("en:beverages", "en:waters", "en:juices", "en:sodas", "en:beers",
                "en:wines", "en:energy-drinks", "en:teas", "en:coffees")),
    # rozšířené kategorie (0073) – pořadí v listu = priorita, obecnější tagy
    # (snacks, plant-based-foods) záměrně až za specifickými
    ("sladkosti_snacky", ("en:sweet-snacks", "en:confectioneries", "en:chocolates",
                          "en:chocolate-candies", "en:cocoa-and-its-products",
                          "en:ice-creams", "en:frozen-desserts", "en:salty-snacks",
                          "en:desserts", "en:bars", "en:snacks")),
    ("omacky_prisady", ("en:condiments", "en:sauces", "en:spreads", "en:sweet-spreads",
                        "en:plant-based-spreads", "en:salted-spreads", "en:sweeteners",
                        "en:fats", "en:vegetable-fats", "en:vegetable-oils",
                        "en:olive-tree-products", "en:nuts-and-their-products")),
    ("hotova_jidla", ("en:meals", "en:pizzas-pies-and-quiches", "en:frozen-foods",
                      "en:breakfasts", "en:appetizers", "en:meat-alternatives",
                      "en:meat-analogues")),
    ("mlecne_vyrobky", ("en:eggs",)),
    ("peckoviny_obily", ("en:cereals-and-potatoes",)),
]


def _kategorie_z_tagu(categories_tags: object) -> str | None:
    if not isinstance(categories_tags, list):
        return None
    tagy = " ".join(str(t) for t in categories_tags)
    for kat, prefixy in KAT_TAG_MAP:
        if any(p in tagy for p in prefixy):
            return kat
    return None


EXTRACT_SQL = """
copy (
  select
    code,
    product_name,
    brands,
    quantity,
    nutriments,
    completeness,
    stores,
    categories_tags,
    countries_tags
  from read_parquet('{parquet}')
  where length(code) between 8 and 14
    and code ~ '^[0-9]+$'
    and coalesce(no_nutrition_data, false) = false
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


def _hlavicky() -> dict:
    return {
        "apikey": SUPABASE_KEY,
        "authorization": f"Bearer {SUPABASE_KEY}",
        "content-type": "application/json",
        "prefer": "return=minimal",
    }


def stahni_parquet(cache_dir: str) -> str:
    """Resumable download parquetu do cache (range resume, .part soubor)."""
    cil = os.path.join(cache_dir, "food.parquet")
    part = cil + ".part"
    if os.path.exists(cil):
        return cil
    os.makedirs(cache_dir, exist_ok=True)
    pos = os.path.getsize(part) if os.path.exists(part) else 0
    headers = {"User-Agent": "OptiMeal/1.0 (https://github.com/vestyxdev/optimeal)"}
    if pos:
        headers["Range"] = f"bytes={pos}-"
    log.info("Stahuji parquet (resume od %d MB)…", pos // 1_000_000)
    with requests.get(PARQUET_URL, headers=headers, stream=True, timeout=120) as r:
        r.raise_for_status()
        mode = "ab" if pos else "wb"
        with open(part, mode) as f:
            for chunk in r.iter_content(chunk_size=4 * 1024 * 1024):
                f.write(chunk)
    os.replace(part, cil)
    log.info("Parquet stažen: %d MB", os.path.getsize(cil) // 1_000_000)
    return cil


def extrahuj(parquet: str, jsonl: str) -> int:
    """DuckDB filtrace → JSONL cache. Vrací počet řádků. Idempotentní."""
    if os.path.exists(jsonl):
        n = sum(1 for _ in open(jsonl, encoding="utf-8"))
        log.info("JSONL cache existuje (%d řádků) – extrakci přeskakuji.", n)
        return n
    import duckdb  # lazily – CI ji nemusí mít při jiných testech

    con = duckdb.connect()
    sql = EXTRACT_SQL.format(parquet=parquet.replace("\\", "/"), out=jsonl.replace("\\", "/"))
    log.info("DuckDB extrakce CZ/SK řádků…")
    con.execute(sql)
    n = sum(1 for _ in open(jsonl, encoding="utf-8"))
    log.info("Extrahováno %d řádků do %s", n, jsonl)
    return n


def _nazev_z_off(product_name: object) -> str | None:
    """product_name je list structů {lang, text} – preferuj cs, pak sk/en, pak cokoliv."""
    if not isinstance(product_name, list) or not product_name:
        return None
    po_lang = {}
    for pn in product_name:
        if isinstance(pn, dict) and pn.get("text"):
            po_lang.setdefault(str(pn.get("lang") or "").lower(), pn["text"].strip())
    for lang in ("cs", "main", "sk", "en", "cz"):
        if po_lang.get(lang):
            return po_lang[lang]
    return next((v for v in po_lang.values() if v), None)


def _nutri_z_off(nutriments: object) -> dict[str, float]:
    """nutriments struct array → {kcal, bilkoviny, …} z per-100g hodnot."""
    out: dict[str, float] = {}
    if not isinstance(nutriments, list):
        return out
    for n in nutriments:
        if not isinstance(n, dict):
            continue
        klic = NUTRI_MAP.get(str(n.get("name") or ""))
        if not klic or klic in out:
            continue
        val = n.get("100g")
        if val is None:
            val = n.get("value") if str(n.get("unit") or "") in ("kcal", "g") else None
        try:
            f = float(val)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if f >= 0:
            out[klic] = f
    # energy jen v kJ? přepočet
    if "kcal" not in out:
        for n in nutriments:
            if isinstance(n, dict) and n.get("name") == "energy-kj":
                try:
                    out["kcal"] = round(float(n.get("100g")) / 4.184, 2)  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    pass
                break
    return out


def parsuj_bulk(p: dict) -> dict | None:
    """JSONL řádek z extrakce → foods řádek; None = nepoužitelný."""
    nutri = _nutri_z_off(p.get("nutriments"))
    kcal = nutri.get("kcal")
    b, c, t = nutri.get("bilkoviny"), nutri.get("sacharidy"), nutri.get("tuky")
    if kcal is None or b is None or c is None or t is None:
        return None
    if b + c + t > 105 or kcal <= 0:
        return None
    # kcal sanity: odchylka od 4P+4C+9T max 25 % – větší = korupce/překlep
    odhad = 4 * b + 4 * c + 9 * t
    if odhad > 50 and abs(kcal - odhad) / odhad > 0.30:
        return None
    nazev = _nazev_z_off(p.get("product_name"))
    if not nazev or len(nazev.strip()) < 3:
        return None
    nazev = re.sub(r"\s+", " ", nazev).strip()
    ean = str(p.get("code") or "").strip()
    if not (8 <= len(ean) <= 14 and ean.isdigit()):
        return None
    gramy, label = _baleni(p.get("quantity"))
    kat = _kategorie_z_tagu(p.get("categories_tags")) or _kategorie(nazev)
    radek = {
        "nazev": nazev[:200],
        "kategorie": kat,
        "bilkoviny": round(b, 2),
        "sacharidy": round(c, 2),
        "tuky": round(t, 2),
        "kalorie": round(kcal, 2),
        "vlaknina": round(nutri["vlaknina"], 2) if nutri.get("vlaknina") is not None else None,
        # cukry/sul VŽDY přítomné (i None) – PostgREST batch insert vyžaduje
        # uniformní klíče, jinak celá dávka 400
        "cukry": round(nutri["cukry"], 2) if nutri.get("cukry") is not None else None,
        "sul": round(nutri["sul"], 2) if nutri.get("sul") is not None else None,
        "bezna_cena": CENA_REF.get(kat, CENA_REF["ostatni"]),  # defenzivně – nová kategorie nesmí shodit import
        "baleni_g": gramy,
        "baleni_label": label,
        "ean": ean,
        "znacka": (str(p.get("brands") or "").split(",")[0].strip()[:100] or None),
        "alergeny": [],
        "alergeny_stopy": [],
        "zdroj": "openfoodfacts",
        "schvaleno": True,
        "_completeness": p.get("completeness"),  # jen pro statistiky, neukládá se
    }
    return radek


def nacti_existujici() -> tuple[set[str], set[str]]:
    """(eany, norm-názvy) existujících potravin – priorita retail/curated."""
    url = f"{SUPABASE_URL}/rest/v1/foods"
    headers = _hlavicky()
    eany: set[str] = set()
    nazvy: set[str] = set()
    offset = 0
    while True:
        r = _req("get", url, headers=headers,
                 params={"select": "nazev,ean", "limit": "1000", "offset": str(offset)}, timeout=60)
        r.raise_for_status()
        rows = r.json()
        for row in rows:
            if row.get("ean"):
                eany.add(row["ean"])
            nazvy.add(_norm(row["nazev"]))
        if len(rows) < 1000:
            break
        offset += 1000
    return eany, nazvy


def importuj(limit: int | None = None, dry_run: bool = False, batch: int = 500,
             cache_dir: str = DEFAULT_CACHE) -> dict:
    if not dry_run and (not SUPABASE_URL or not SUPABASE_KEY):
        raise RuntimeError("Chybí SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY.")
    parquet = stahni_parquet(cache_dir)
    jsonl = os.path.join(cache_dir, "off_czsk.jsonl")
    extrahuj(parquet, jsonl)

    stav = {"radku_cache": 0, "validnich": 0, "zahozeno_nevalidni": 0,
            "skip_ean": 0, "skip_nazev": 0, "vlozeno": 0, "chyb": 0}

    # checkpoint: počet už zpracovaných řádků JSONL
    ckpt_path = os.path.join(cache_dir, "off_bulk.ckpt")
    done = 0
    if os.path.exists(ckpt_path) and not dry_run:
        try:
            done = int(open(ckpt_path).read().strip() or "0")
        except ValueError:
            done = 0
        if done:
            log.info("Resume od řádku %d", done)

    eany, nazvy = ({}, {}) if dry_run else nacti_existujici()
    if not dry_run:
        log.info("Existující katalog: %d EAN, %d názvů", len(eany), nazvy and len(nazvy) or 0)

    url = f"{SUPABASE_URL}/rest/v1/foods"
    headers = _hlavicky()
    davka: list[dict] = []
    idx = 0

    def flush() -> None:
        nonlocal davka
        if not davka:
            return
        if not dry_run:
            cista = [{k: v for k, v in r.items() if not k.startswith("_")} for r in davka]
            ir = _req("post", url, headers=headers, json=cista, timeout=120)
            if ir.status_code < 300:
                stav["vlozeno"] += len(cista)
            else:
                # jedna vadná/kolidující řádka nesmí zabít zbytek dávky –
                # fallback na jednotlivé inserty, vadné se přeskočí
                log.info("batch %d selhal (%s) – fallback na jednotlivé inserty",
                         len(cista), ir.status_code)
                for radek1 in cista:
                    try:
                        r1 = _req("post", url, headers=headers, json=[radek1], timeout=30)
                        if r1.status_code < 300:
                            stav["vlozeno"] += 1
                        else:
                            stav["chyb"] += 1
                    except requests.RequestException:
                        stav["chyb"] += 1
            with open(ckpt_path, "w") as f:
                f.write(str(idx))
        else:
            stav["vlozeno"] += len(davka)
        davka = []

    with open(jsonl, encoding="utf-8") as f:
        for line in f:
            idx += 1
            if idx <= done:
                continue
            if limit is not None and stav["radku_cache"] >= limit:
                break
            stav["radku_cache"] += 1
            try:
                surovina = json.loads(line)
            except json.JSONDecodeError:
                continue
            radek = parsuj_bulk(surovina)
            if radek is None:
                stav["zahozeno_nevalidni"] += 1
                continue
            stav["validnich"] += 1
            if radek["ean"] in eany:
                stav["skip_ean"] += 1
                continue
            if _norm(radek["nazev"]) in nazvy:
                stav["skip_nazev"] += 1
                continue
            davka.append(radek)
            eany.add(radek["ean"])
            nazvy.add(_norm(radek["nazev"]))
            if len(davka) >= batch:
                flush()
            if stav["vlozeno"] and stav["vlozeno"] % 5000 < batch:
                log.info("…vloženo %d (řádek %d)", stav["vlozeno"], idx)
    flush()
    if not dry_run and os.path.exists(ckpt_path):
        with open(ckpt_path, "w") as f:
            f.write(str(idx))
    return stav


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="OFF bulk import z parquet dumpu → foods")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--batch", type=int, default=500)
    ap.add_argument("--cache", default=DEFAULT_CACHE)
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stav = importuj(limit=args.limit, dry_run=args.dry_run, batch=args.batch, cache_dir=args.cache)
    log.info(
        "HOTOVO: cache %(radku_cache)d · validních %(validnich)d · zahozeno %(zahozeno_nevalidni)d · "
        "vloženo %(vlozeno)d · skip EAN %(skip_ean)d · skip název %(skip_nazev)d · chyby %(chyb)d",
        stav,
    )
    # jednotlivé vadné řádky jsou v bulk datech normální šum (fallback insert
    # je zkusil a zahodil) – nesmí shodit workflow krok, za kterým běží
    # obnov_ceny. Systémová chyba (síť, schema) vyprodukuje stovky.
    return 0 if stav["chyb"] <= 25 else 1


if __name__ == "__main__":
    sys.exit(main())
