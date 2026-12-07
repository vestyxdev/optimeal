"""Mapování eshopových leaf kategorií na naši taxonomii.

Rohlík/Košík top kategorie jsou příliš hrubé („Trvanlivé" a „Mražené"
pokrývají půlku taxonomie) – proto se klasifikuje podle NÁZVU leaf
kategorie („Těstoviny", „Pivo", „Jogurty"). Keyword classifier
precision-first: nejisté leaf → None → fallback na top mapování.

Taxonomie: peckoviny_obily, ovoce_zelenina, maso_ryby, mlecne_vyrobky,
napoje, sladkosti_snacky, omacky_prisady, hotova_jidla, ostatni.
"""

from __future__ import annotations

import re
import unicodedata


def _norm(s: str) -> str:
    bez = "".join(
        c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", bez.lower()).strip()


# (kategorie, [klíčová slova]) – pořadí = priorita, první hit vyhrává.
# Klíče jsou substringy normalizovaného leaf názvu; dvojité tvary
# (sýr/sýry → „syr") kryje prefixové párování přes substring.
_PRAVIDLA: list[tuple[str, tuple[str, ...]]] = [
    # nápoje dřív než mléčné – „mléčné nápoje" jsou nápoje
    ("napoje", (
        "pivo", "vino", "vina", "sekty", "prosecco", "sampanske", "destilaty",
        "rumy", "vodka", "whisky", "liker", "giny", "tequila", "brandy",
        "cognac", "nealkoholicke", "nealko", "dzusy", "dzus", "juice",
        "napoje", "vody", "voda", "limonady", "cola", "energeticke",
        "iontove", "kava", "kavove", "caj", "sirupy", "kakao", "capuccino",
        "cappuccino", "espresso", "smoothie", "kombucha", "tonik",
    )),
    ("hotova_jidla", (
        "hotova jidla", "hotove", "instantni", "polotovary", "nudlove",
        "ramen", "pizza", "pizze", "smazene", "konzervovane jidlo",
        "polevky", "jidla", "hranolky", "krokety", "bramboraky", "vlnky",
    )),
    ("maso_ryby", (
        "maso", "ryby", "ryba", "drubez", "kureci", "kruti", "veprove",
        "hovezi", "telecich", "krocan", "kachni", "uzeniny", "salamy",
        "sunka", "klobasy", "pastiky", "parizky", "parek", "parky",
        "slanina", "steaky", "mlete", "filety", "krevety", "morske",
        "plody more", "rybi", "utopenci", "sekana", "kralici", "jehneci", "zverina",  # haloumi je syr – vylouceno poradim nize
    )),
    ("mlecne_vyrobky", (
        "mleko", "mlecne", "jogurt", "syr", "syry", "maslo", "smetana",
        "tvaroh", "kefir", "acidofilni", "pribinacek", "pribinacik",
        "zaki", "zakys", "dezerty mlecne", "mlecne dezerty", "mrazene mlecne",
        "haloumi", "mozzarella", "eidam", "hermelin", "taveny",
    )),
    ("sladkosti_snacky", (
        "cokolad", "bonbon", "zele", "cukrovinky", "susenky",
        "chipsy", "bramburky", "snacky", "tycinky",
        "vanocni cukrovi", "cukrovi", "marcipan", "halva", "zvykacky",
        "zizalky", "lentilky", "orisky", "pistacie", "mandle", "kesu",
        "popcorn", "extrudovane", "slane tycky", "pretzel", "sladke pecivo",
        "koblihy", "donuty", "muffiny", "croissanty", "dorty", "zakusky", "zaviny", "dezerty",
    )),
    ("omacky_prisady", (
        "omacky", "kecup", "ketch", "horcic", "majonez", "tatarsk", "ocet",
        "oleje", "olej", "koreni", "pepr", "sul", "sojova", "bujon",
        "dressing", "marmelady", "dzemy", "med", "pomazanky",
        "zahustovadla", "drodi", "prasek do peciva", "jedla soda",
    )),
    ("peckoviny_obily", (
        "chleb", "pecivo", "rohliky", "housky", "kaiserky", "baget",
        "veky", "tortilly", "tacos", "pita", "placky", "knedliky",
        "testoviny", "ryze", "lusteniny", "mouka", "vlocky", "musli",
        "cerealie", "testo", "bulgur", "kuskus", "quinoa", "pohanka",
        "amarant", "spaldove", "zito", "ovesne", "granola", "krekry", "suchary", "knackebrot", "strouhanka", "toustovy", "panettone",
    )),
    ("ovoce_zelenina", (
        "ovoce", "zelenina", "brambory", "cibule", "cesnek", "banan",
        "jablka", "hrusky", "citrus", "salat", "rajcata", "paprik",
        "okurky", "houby", "bylinky", "avokad", "mang", "ananas",
        "jahod", "malin", "boruvky", "hrozny", "meloun", "broskv",
        "svestky", "tresne", "visne", "kiwi", "kokos", "mrkev",
        "rajcata", "zampiony", "kvetaky", "brokolic", "spenat", "kapusta",
        "zeli", "celer", "petrzel", "por", "salatova", "rukola",
    )),
]

# fráze, které vypadají jako hit, ale kategorii kazí – „neni" klíče výše
# nechávám jen pro čitelnost; skutečné vyloučení řeší blacklist níže
_VYLOUCENI: list[tuple[str, tuple[str, ...]]] = [
    # (kategorie blacklist, [spouštěcí fráze]) – např. „mléčné nápoje"
    # nesmí do mlecne_vyrobky (už je to v napoje díky prioritě)
]


def kategorie_z_leafu(nazev_leafu: str) -> str | None:
    """Leaf název → naše kategorie; None = nejisté, použij fallback."""
    if not nazev_leafu:
        return None
    n = _norm(nazev_leafu)
    for kat, klice in _PRAVIDLA:
        for klic in klice:
            if len(klic) <= 4:
                # krátké klíče jen jako celé slovo – „zele“ nesmí chytit
                # „zeleninu“, „sul“ nesmí chytit „kapsuly“
                if re.search(rf"\b{re.escape(klic)}\b", n):
                    return kat
            elif klic in n:
                return kat
    return None


def slug_na_leaf_nazev(slug: str) -> str:
    """Košík slug 'c1107-napoje-a-vino' → 'napoje a vino'."""
    m = re.match(r"^c\d+-(.+)$", slug)
    return m.group(1).replace("-", " ") if m else slug
