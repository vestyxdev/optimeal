"""Generické suroviny z USDA SR Legacy → foods.

Cz aplikace potřebuje české názvy syrových ingrediencí (maso, ryby, mléko,
vejce, obiloviny, luštěniny, ovoce, zelenina, ořechy, oleje) s autoritativním
nutričním profilem. Mapping je kurátorský: český název → regex nad USDA
description; nutriční hodnoty se berou přímo z USDA dat (per 100 g).

Zdroj zdroje: 'usda' – priorita dedupe je retail > generic/usda > OFF.

Spuštění:
    python -m scraper.suroviny_usda [--dry-run]

Env: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import zipfile

from .db import _req
from .off_import import _norm, CENA_REF

log = logging.getLogger("suroviny_usda")

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
CACHE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".cache")
SR_ZIP = os.path.join(CACHE, "sr_legacy.zip")

# USDA nutrient.number → naše pole (vše per 100 g v SR Legacy)
NUTRI = {
    "208": "kcal",       # Energy kcal
    "203": "bilkoviny",  # Protein g
    "205": "sacharidy",  # Carbohydrate g
    "204": "tuky",       # Total lipid g
    "291": "vlaknina",   # Fiber g
    "269": "cukry",      # Sugars total g
    "307": "sodium",     # Sodium mg → sůl = mg × 2.54 / 1000
}

# Kurátorský mapping: (český název, regex nad USDA description, kategorie).
# Regex cílí na syrové/neupravené formy; první shoda v kategorii vyhrává.
MAPA: list[tuple[str, str, str]] = [
    # --- DRŮBEŽ ---
    ("Kuřecí prsa syrová", r"^Chicken, broiler[s]? or fryers, breast, (skinless, boneless, )?meat only, raw$", "maso_ryby"),
    ("Kuřecí stehna syrová (bez kůže)", r"^Chicken, broiler[s]? or fryers, thigh, meat only, raw$|^Chicken, dark meat, thigh, meat only, raw$", "maso_ryby"),
    ("Kuřecí stehna s kůží syrová", r"^Chicken, broilers or fryers, thigh, meat and skin, raw$", "maso_ryby"),
    ("Krůtí prsa syrová", r"^Turkey, whole, breast, meat only, raw$|^Turkey, all classes, breast, meat and skin, raw$", "maso_ryby"),
    ("Krůtí mleté maso syrové", r"^Turkey, ground, raw$", "maso_ryby"),
    ("Kuřecí mleté maso syrové", r"^Chicken, ground, raw$", "maso_ryby"),
    ("Kachní prsa syrová", r"^Duck, domesticated, meat only, raw$", "maso_ryby"),
    # --- HOVĚZÍ ---
    ("Hovězí svíčková syrová", r"^Beef, tenderloin, separable lean only, trimmed to 0. fat, all grades, raw$|^Beef, tenderloin, steak, separable lean only,.*raw$", "maso_ryby"),
    ("Hovězí mleté maso 10% syrové", r"^Beef, ground, 90% lean meat / 10% fat, raw$|^Beef, ground, 90% lean meat /10% fat, raw$", "maso_ryby"),
    ("Hovězí mleté maso 20% syrové", r"^Beef, ground, 80% lean meat / 20% fat, raw$|^Beef, ground, 80% lean meat /20% fat, raw$", "maso_ryby"),
    ("Hovězí kližka syrová", r"^Beef, chuck eye steak, boneless, separable lean only, trimmed to 0. fat, all grades, raw$", "maso_ryby"),
    ("Hovězí zadní syrové", r"^Beef, round, bottom round, roast, separable lean only, trimmed to 0. fat, all grades, raw$", "maso_ryby"),
    # --- VEŘOVÉ ---
    ("Vepřová panenka syrová", r"^Pork, fresh, loin, tenderloin, separable lean only, raw$", "maso_ryby"),
    ("Vepřová krkovice syrová", r"^Pork, fresh, loin, blade \(chops or roasts\), boneless, separable lean only, raw$|^Pork, fresh, shoulder, blade, boston \(roasts\), separable lean only, raw$", "maso_ryby"),
    ("Vepřová pečeně syrová", r"^Pork, fresh, shoulder, \(Boston butt\), blade \(steaks\), separable lean only, raw$|^Pork, fresh, shoulder, whole, separable lean only, raw$", "maso_ryby"),
    ("Vepřové mleté maso syrové", r"^Pork, ground, 84% lean / 16% fat, raw$|^Pork, ground, raw$", "maso_ryby"),
    ("Vepřová játra syrová", r"^Pork, fresh, variety meats and by-products, liver, raw$", "maso_ryby"),
    ("Slanina syrová", r"^Pork, cured, bacon, unprepared$", "maso_ryby"),
    # --- RYBY ---
    ("Losos atlantický syrový", r"^Fish, salmon, Atlantic, farmed, raw$", "maso_ryby"),
    ("Losos divoký syrový", r"^Fish, salmon, coho, wild, raw$|^Fish, salmon, sockeye, raw$", "maso_ryby"),
    ("Tuňák žlutoploutvý syrový", r"^Fish, tuna, fresh, yellowfin, raw$", "maso_ryby"),
    ("Tuňák bílý syrový", r"^Fish, tuna, fresh, skipjack, raw$|^Fish, tuna, fresh, bluefin, raw$", "maso_ryby"),
    ("Treska syrová", r"^Fish, cod, Atlantic, raw$", "maso_ryby"),
    ("Aljašská treska syrová", r"^Fish, pollock, Alaska, raw$", "maso_ryby"),
    ("Kapelan/lučina – mořský vlk syrový", r"^Fish, sea bass, mixed species, raw$", "maso_ryby"),
    ("Makrela syrová", r"^Fish, mackerel, Atlantic, raw$", "maso_ryby"),
    ("Kapr syrový", r"^Fish, carp, raw$", "maso_ryby"),
    ("Pstruh syrový", r"^Fish, trout, rainbow, farmed, raw$", "maso_ryby"),
    ("Krevety syrové", r"^Crustaceans, shrimp, raw$|^Crustaceans, shrimp, mixed species, raw", "maso_ryby"),
    # --- MLÉKO/VEJCE ---
    ("Mléko plnotučné 3,5%", r"^Milk, whole, 3.25% milkfat, with added vitamin D$|^Milk, whole, 3.25% milkfat$", "mlecne_vyrobky"),
    ("Mléko polotučné 1,5%", r"^Milk, lowfat, fluid, 1% milkfat|^Milk, reduced fat, fluid, 2% milkfat", "mlecne_vyrobky"),
    ("Mléko odtučněné", r"^Milk, nonfat, fluid|^Milk, fat free, fluid", "mlecne_vyrobky"),
    ("Smetana 31%", r"^Cream, fluid, heavy whipping$", "mlecne_vyrobky"),
    ("Smetana 12%", r"^Cream, fluid, half and half$", "mlecne_vyrobky"),
    ("Máslo", r"^Butter, without salt$", "mlecne_vyrobky"),
    ("Tvaroh polotučný", r"^Cheese, cottage, lowfat, 2% milkfat$", "mlecne_vyrobky"),
    ("Tvaroh tučný", r"^Cheese, cottage, creamed, large or small curd$", "mlecne_vyrobky"),
    ("Tvaroh odtučněný", r"^Cheese, cottage, nonfat", "mlecne_vyrobky"),
    ("Jogurt bílý plnotučný", r"^Yogurt, plain, whole milk$", "mlecne_vyrobky"),
    ("Jogurt bílý nízkotučný", r"^Yogurt, plain, low fat$", "mlecne_vyrobky"),
    ("Řecký jogurt", r"^Yogurt, Greek, plain, whole milk$", "mlecne_vyrobky"),
    ("Řecký jogurt odtučněný", r"^Yogurt, Greek, plain, nonfat", "mlecne_vyrobky"),
    ("Kefir", r"^Kefir, lowfat, plain", "mlecne_vyrobky"),
    ("Sýr Eidam", r"^Cheese, edam$", "mlecne_vyrobky"),
    ("Sýr Gouda", r"^Cheese, gouda$", "mlecne_vyrobky"),
    ("Sýr Cheddar", r"^Cheese, cheddar", "mlecne_vyrobky"),
    ("Mozzarella", r"^Cheese, mozzarella, whole milk$", "mlecne_vyrobky"),
    ("Mozzarella light", r"^Cheese, mozzarella, part skim milk|^Cheese, mozzarella, low moisture, part skim", "mlecne_vyrobky"),
    ("Parmazán", r"^Cheese, parmesan, hard$", "mlecne_vyrobky"),
    ("Niva (blue cheese)", r"^Cheese, blue$", "mlecne_vyrobky"),
    ("Hermelín (camembert)", r"^Cheese, camembert$", "mlecne_vyrobky"),
    ("Lučina (cream cheese)", r"^Cheese, cream$", "mlecne_vyrobky"),
    ("Feta", r"^Cheese, feta$", "mlecne_vyrobky"),
    ("Ricotta", r"^Cheese, ricotta, whole milk$", "mlecne_vyrobky"),
    ("Vejce slepičí celá syrová", r"^Egg, whole, raw, fresh$", "mlecne_vyrobky"),
    ("Vaječný bílek syrový", r"^Egg, white, raw, fresh$", "mlecne_vyrobky"),
    ("Vaječný žloutek syrový", r"^Egg, yolk, raw, fresh$", "mlecne_vyrobky"),
    # --- OBILOVINY/PEČIVO ---
    ("Rýže dlouhozrnná syrová", r"^Rice, white, long-grain, regular, raw", "suchary_testoviny"),
    ("Rýže basmati syrová", r"^Rice, white, basmati, raw|^Rice, basmati, raw|^Rice, white, medium-grain, raw", "suchary_testoviny"),
    ("Rýže hnědá syrová", r"^Rice, brown, long-grain, raw", "suchary_testoviny"),
    ("Ovesné vločky syrové", r"^Oats$|^Oats, rolled, raw", "peckoviny_obily"),
    ("Quinoa syrová", r"^Quinoa, uncooked$", "suchary_testoviny"),
    ("Pohanka syrová", r"^Buckwheat groats, roasted, dry$", "suchary_testoviny"),
    ("Kuskus syrový", r"^Couscous, dry$", "suchary_testoviny"),
    ("Bulgur syrový", r"^Bulgur, dry$", "suchary_testoviny"),
    ("Těstoviny z tvrdé pšenice syrové", r"^Pasta, dry, unenriched$", "suchary_testoviny"),
    ("Těstoviny celozrnné syrové", r"^(Spaghetti|Pasta), whole-wheat, dry", "suchary_testoviny"),
    ("Pšeničná mouka hladká", r"^Wheat flour, white, all-purpose, unenriched$|^Wheat flour, white, all-purpose, enriched, unbleached$", "peckoviny_obily"),
    ("Mouka celozrnná pšeničná", r"^Wheat flour, whole-grain", "peckoviny_obily"),
    ("Žitná mouka", r"^Rye flour, medium$|^Rye flour, dark$", "peckoviny_obily"),
    ("Chléb celozrnný", r"^Bread, whole-wheat, commercially prepared$", "peckoviny_obily"),
    ("Chléb bílý (rohlíkový)", r"^Bread, white, commercially prepared$|^Bread, white wheat$", "peckoviny_obily"),
    ("Kukuřice syrová", r"^Corn, sweet, yellow, raw$", "ovoce_zelenina"),
    # --- LUŠTĚNINY ---
    ("Čočka červená syrová", r"^Lentils, pink or red, raw$|^Lentils, raw$", "suchary_testoviny"),
    ("Čočka zelená/hnědá syrová", r"^Lentils, raw$", "suchary_testoviny"),
    ("Cizrna syrová", r"^Chickpeas \(garbanzo beans, bengal gram\), mature seeds, raw$", "suchary_testoviny"),
    ("Fazole černé syrové", r"^Beans, black, mature seeds, raw$", "suchary_testoviny"),
    ("Fazole červené syrové", r"^Beans, kidney, red, mature seeds, raw$", "suchary_testoviny"),
    ("Hrách syrový", r"^Peas, split, mature seeds, raw$", "suchary_testoviny"),
    ("Sójové boby syrové", r"^Soybeans, mature seeds, raw$", "suchary_testoviny"),
    # --- OVOCE ---
    ("Banán", r"^Bananas, raw$", "ovoce_zelenina"),
    ("Jablko", r"^Apples, raw, (fuji|gala|red delicious|golden delicious), with skin|^Apples, raw, with skin", "ovoce_zelenina"),
    ("Hruška", r"^Pears, raw$", "ovoce_zelenina"),
    ("Pomeranč", r"^Oranges, raw, all commercial varieties$", "ovoce_zelenina"),
    ("Mandarinka", r"^Tangerines, \(mandarin oranges\), raw$", "ovoce_zelenina"),
    ("Citron", r"^Lemons, raw, without peel$", "ovoce_zelenina"),
    ("Grep", r"^Grapefruit, raw, pink and red and white, all areas$|^Grapefruit, raw, white, all areas$", "ovoce_zelenina"),
    ("Hroznové víno (hrozny)", r"^Grapes, red or green \(European type, such as Thompson seedless\), raw$", "ovoce_zelenina"),
    ("Jahody", r"^Strawberries, raw$", "ovoce_zelenina"),
    ("Maliny", r"^Raspberries, raw$", "ovoce_zelenina"),
    ("Borůvky", r"^Blueberries, raw$", "ovoce_zelenina"),
    ("Ostružiny", r"^Blackberries, raw$", "ovoce_zelenina"),
    ("Rybíz červený", r"^Currants, red and white, raw$", "ovoce_zelenina"),
    ("Meruňky", r"^Apricots, raw$", "ovoce_zelenina"),
    ("Broskve", r"^Peaches, yellow, raw$", "ovoce_zelenina"),
    ("Švestky", r"^Plums, raw$", "ovoce_zelenina"),
    ("Třešně", r"^Cherries, sweet, raw$", "ovoce_zelenina"),
    ("Kiwi", r"^Kiwifruit, green, raw$", "ovoce_zelenina"),
    ("Mango", r"^Mangos, raw$", "ovoce_zelenina"),
    ("Ananas", r"^Pineapple, raw, all varieties$", "ovoce_zelenina"),
    ("Meloun vodní", r"^Watermelon, raw$", "ovoce_zelenina"),
    ("Meloun žlutý", r"^Melons, cantaloupe, raw$", "ovoce_zelenina"),
    ("Avokádo", r"^Avocados, raw, all commercial varieties$", "ovoce_zelenina"),
    ("Fíky sušené", r"^Figs, dried, uncooked$", "ovoce_zelenina"),
    ("Hrozinky", r"^Raisins, (dark|golden), seedless|^Raisins, seedless", "ovoce_zelenina"),
    ("Datle sušené", r"^Dates, medjool$|^Dates, deglet noor$", "ovoce_zelenina"),
    ("Brusinky sušené", r"^Cranberries, dried, sweetened", "ovoce_zelenina"),
    # --- ZELENINA ---
    ("Brambory syrové", r"^Potatoes, russet, flesh and skin, raw$|^Potatoes, white, flesh and skin, raw$", "ovoce_zelenina"),
    ("Batáty syrové", r"^Sweet potato, raw, unprepared", "ovoce_zelenina"),
    ("Mrkev syrová", r"^Carrots, raw$", "ovoce_zelenina"),
    ("Petržel (kořen) syrová", r"^Parsnips, raw$", "ovoce_zelenina"),
    ("Celer (bulva) syrový", r"^Celeriac, raw$", "ovoce_zelenina"),
    ("Řapíkatý celer syrový", r"^Celery, raw$", "ovoce_zelenina"),
    ("Cibule syrová", r"^Onions, raw$", "ovoce_zelenina"),
    ("Červená cibule syrová", r"^Onions, red, raw$", "ovoce_zelenina"),
    ("Česnek syrový", r"^Garlic, raw$", "ovoce_zelenina"),
    ("Rajčata syrová", r"^Tomatoes, red, ripe, raw, year round average$", "ovoce_zelenina"),
    ("Okurka syrová", r"^Cucumber, with peel, raw$", "ovoce_zelenina"),
    ("Paprika červená syrová", r"^Peppers, sweet, red, raw$", "ovoce_zelenina"),
    ("Paprika zelená syrová", r"^Peppers, sweet, green, raw$", "ovoce_zelenina"),
    ("Brokolice syrová", r"^Broccoli, raw$", "ovoce_zelenina"),
    ("Květák syrový", r"^Cauliflower, raw$", "ovoce_zelenina"),
    ("Zelí bílé syrové", r"^Cabbage, raw$", "ovoce_zelenina"),
    ("Čínské zelí syrové", r"^Cabbage, chinese \(pe-tsai\), raw$", "ovoce_zelenina"),
    ("Kapusta červená syrová", r"^Cabbage, red, raw$", "ovoce_zelenina"),
    ("Špenát syrový", r"^Spinach, raw$", "ovoce_zelenina"),
    ("Ledový salát", r"^Lettuce, iceberg \(includes crisphead types\), raw$", "ovoce_zelenina"),
    ("Římský salát", r"^Lettuce, cos or romaine, raw$", "ovoce_zelenina"),
    ("Rukola", r"^Arugula, raw$", "ovoce_zelenina"),
    ("Cuketa syrová", r"^Squash, summer, zucchini, includes skin, raw$", "ovoce_zelenina"),
    ("Lilek syrový", r"^Eggplant, raw$", "ovoce_zelenina"),
    ("Dýně syrová", r"^Pumpkin, raw$", "ovoce_zelenina"),
    ("Žampiony syrové", r"^Mushrooms, white, raw$", "ovoce_zelenina"),
    ("Hlíva ústřičná syrová", r"^Mushrooms, oyster, raw$", "ovoce_zelenina"),
    ("Pórek syrový", r"^Leeks, \(bulb and lower", "ovoce_zelenina"),
    ("Fenikel syrový", r"^Fennel, bulb, raw$", "ovoce_zelenina"),
    ("Chřest syrový", r"^Asparagus, raw$", "ovoce_zelenina"),
    ("Zelené fazolky syrové", r"^Beans, snap, green, raw$", "ovoce_zelenina"),
    ("Hrášek zelený syrový", r"^Peas, green, raw$", "ovoce_zelenina"),
    ("Červená řepa syrová", r"^Beets, raw$", "ovoce_zelenina"),
    ("Kedlubna syrová", r"^Kohlrabi, raw$", "ovoce_zelenina"),
    ("Zázvor syrový", r"^Ginger root, raw$", "ovoce_zelenina"),
    ("Chilli papričky syrové", r"^Peppers, hot chili, red, raw$", "ovoce_zelenina"),
    # --- OŘECHY/SEMENA ---
    ("Mandle", r"^Nuts, almonds$", "ostatni"),
    ("Vlašské ořechy", r"^Nuts, walnuts, english$", "ostatni"),
    ("Lískové ořechy", r"^Nuts, hazelnuts or filberts$", "ostatni"),
    ("Kešu ořechy", r"^Nuts, cashew nuts, raw$", "ostatni"),
    ("Pistácie", r"^Nuts, pistachio nuts, raw$", "ostatni"),
    ("Para ořechy", r"^Nuts, brazilnuts, dried, unblanched$", "ostatni"),
    ("Pekanové ořechy", r"^Nuts, pecans$", "ostatni"),
    ("Makadamové ořechy", r"^Nuts, macadamia nuts, raw$", "ostatni"),
    ("Arašídy (buráky)", r"^Peanuts, all types, raw$", "ostatni"),
    ("Arašídové máslo", r"^Peanut butter, smooth style, without salt$|^Peanut butter, smooth style, with salt$", "ostatni"),
    ("Mandlové máslo", r"^Almond butter, plain, without salt added$|^Nuts, almond butter, plain, without salt added$", "ostatni"),
    ("Slunečnicová semínka", r"^Seeds, sunflower seed kernels, dried$", "ostatni"),
    ("Dýňová semínka", r"^Seeds, pumpkin and squash seed kernels, dried$", "ostatni"),
    ("Chia semínka", r"^Seeds, chia seeds, dried$", "ostatni"),
    ("Lněná semínka", r"^Seeds, flaxseed$", "ostatni"),
    ("Sezamová semínka", r"^Seeds, sesame seeds, whole, dried$", "ostatni"),
    ("Konopná semínka", r"^Seeds, hemp seed, hulled$", "ostatni"),
    ("Kokos strouhaný", r"^Nuts, coconut meat, dried \(desiccated\), not sweetened$", "ostatni"),
    # --- TUKY ---
    ("Olivový olej", r"^Oil, olive, salad or cooking$", "ostatni"),
    ("Slunečnicový olej", r"^Oil, sunflower, linoleic \(less than 60%\)$|^Oil, sunflower$", "ostatni"),
    ("Řepkový olej", r"^Oil, canola$", "ostatni"),
    ("Kokosový olej", r"^Oil, coconut$", "ostatni"),
    ("Sádlo", r"^Lard$|^Fat, lard$", "ostatni"),
    # --- OSTATNÍ STAPLES ---
    ("Med", r"^Honey$", "ostatni"),
    ("Cukr bílý", r"^Sugars, granulated$", "ostatni"),
    ("Cukr hnědý", r"^Sugars, brown$", "ostatni"),
    ("Tofu přírodní", r"^Tofu, raw, firm, prepared with calcium sulfate$|^Tofu, firm, prepared with calcium sulfate and magnesium chloride \(nigari\)$", "ostatni"),
    ("Tempeh", r"^Tempeh$", "ostatni"),
    ("Kakaový prášek", r"^Cocoa, dry powder, unsweetened$", "ostatni"),
    ("Hořká čokoláda 70%", r"^Chocolate, dark, 70-85% cacao solids$", "ostatni"),
    ("Rostlinné mléko ovesné", r"^Oat milk$|milk substitute.*oat", "napoje"),
]


def _nutri(f: dict) -> dict[str, float]:
    out: dict[str, float] = {}
    for fn in f.get("foodNutrients") or []:
        nut = fn.get("nutrient") or {}
        num = str(nut.get("number") or "")
        klic = NUTRI.get(num)
        if klic:
            amt = fn.get("amount")
            if amt is not None:
                out[klic] = float(amt)
    return out


def nacti_sr() -> list[dict]:
    z = zipfile.ZipFile(SR_ZIP)
    data = json.loads(z.read(z.namelist()[0]).decode("utf-8"))
    return data.get("SRLegacyFoods") or []


def importuj(dry_run: bool = False) -> dict:
    if not dry_run and (not SUPABASE_URL or not SUPABASE_KEY):
        raise RuntimeError("Chybí SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY.")
    foods = nacti_sr()
    log.info("SR Legacy: %d potravin", len(foods))

    stav = {"vlozeno": 0, "neshoda": 0, "existuje": 0, "chyb": 0}
    url = f"{SUPABASE_URL}/rest/v1/foods"
    headers = {
        "apikey": SUPABASE_KEY,
        "authorization": f"Bearer {SUPABASE_KEY}",
        "content-type": "application/json",
        "prefer": "return=minimal",
    }
    # existující názvy – dedupe proti DB i v rámci běhu
    existujici: set[str] = set()
    if not dry_run:
        off = 0
        while True:
            r = _req("get", url, headers=headers,
                     params={"select": "nazev", "limit": "1000", "offset": str(off)}, timeout=60)
            r.raise_for_status()
            rows = r.json()
            for row in rows:
                existujici.add(_norm(row["nazev"]))
            if len(rows) < 1000:
                break
            off += 1000

    for cz, rx, kat in MAPA:
        if _norm(cz) in existujici:
            stav["existuje"] += 1
            continue
        pat = re.compile(rx, re.IGNORECASE)
        hit = None
        for f in foods:
            desc = re.sub(r"\s*\(Includes foods for USDA'?s? Food Distribution Program\)\s*$", "",
                          f.get("description") or "")
            if pat.match(desc):
                hit = f
                break
        if hit is None:
            log.info("NESHODA: %s", cz)
            stav["neshoda"] += 1
            continue
        n = _nutri(hit)
        kcal, b, c, t = n.get("kcal"), n.get("bilkoviny"), n.get("sacharidy"), n.get("tuky")
        if kcal is None or b is None or c is None or t is None:
            log.info("NESHODA nutriky: %s (%s)", cz, hit.get("description"))
            stav["neshoda"] += 1
            continue
        radek = {
            "nazev": cz,
            "kategorie": kat,
            "bilkoviny": round(b, 2),
            "sacharidy": round(c, 2),
            "tuky": round(t, 2),
            "kalorie": round(kcal, 2),
            "vlaknina": round(n["vlaknina"], 2) if n.get("vlaknina") is not None else None,
            "cukry": round(n["cukry"], 2) if n.get("cukry") is not None else None,
            "sul": round(n["sodium"] * 2.54 / 1000, 3) if n.get("sodium") is not None else None,
            "bezna_cena": CENA_REF.get(kat, 8.0),
            "baleni_g": 100.0,
            "baleni_label": "Balení",
            "ean": None,
            "znacka": None,
            "alergeny": [],
            "alergeny_stopy": [],
            "zdroj": "usda",
            "schvaleno": True,
        }
        if dry_run:
            stav["vlozeno"] += 1
            continue
        try:
            ir = _req("post", url, headers=headers, json=[radek], timeout=30)
            if ir.status_code < 300:
                stav["vlozeno"] += 1
                existujici.add(_norm(cz))
            else:
                log.warning("INSERT %s → %s", cz, ir.status_code)
                stav["chyb"] += 1
        except Exception as e:
            log.warning("chyba %s: %s", cz, str(e)[:100])
            stav["chyb"] += 1
    return stav


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="USDA SR Legacy generické suroviny → foods")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stav = importuj(dry_run=args.dry_run)
    log.info("HOTOVO: vloženo %(vlozeno)d · existuje %(existuje)d · neshody %(neshoda)d · chyby %(chyb)d", stav)
    return 0 if stav["chyb"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
