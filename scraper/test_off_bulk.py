"""Testy off_bulk parserů – struct tvary z reálného OFF parquet exportu."""

from scraper.off_bulk import _nazev_z_off, _nutri_z_off, parsuj_bulk


def _produkt(**kw):
    base = {
        "code": "8594003843914",
        "product_name": [{"lang": "cs", "text": "Kofola Original"}],
        "brands": "Kofola",
        "quantity": "2 l",
        "completeness": 0.8,
        "nutriments": [
            {"name": "energy-kcal", "100g": 16.0, "unit": "kcal"},
            {"name": "proteins", "100g": 0.0, "unit": "g"},
            {"name": "carbohydrates", "100g": 4.0, "unit": "g"},
            {"name": "sugars", "100g": 4.0, "unit": "g"},
            {"name": "fat", "100g": 0.0, "unit": "g"},
            {"name": "salt", "100g": 0.01, "unit": "g"},
        ],
    }
    base.update(kw)
    return base


def test_nazev_prefereuje_cestinu():
    pn = [{"lang": "main", "text": "Choco spread"}, {"lang": "cs", "text": "Čokopomazánka"}]
    assert _nazev_z_off(pn) == "Čokopomazánka"


def test_nazev_main_pred_anglictinou():
    pn = [{"lang": "en", "text": "Spread"}, {"lang": "main", "text": "Pâte à tartiner"}]
    assert _nazev_z_off(pn) == "Pâte à tartiner"


def test_nazev_fallback_cokoliv():
    assert _nazev_z_off([{"lang": "fr", "text": "Beurre"}]) == "Beurre"
    assert _nazev_z_off([]) is None
    assert _nazev_z_off(None) is None


def test_nutri_z_off_zakladni():
    n = _nutri_z_off(_produkt()["nutriments"])
    assert n["kcal"] == 16.0
    assert n["bilkoviny"] == 0.0
    assert n["cukry"] == 4.0
    assert n["sul"] == 0.01


def test_nutri_kj_fallback():
    nut = [{"name": "energy-kj", "100g": 418.4, "unit": "kJ"}]
    assert _nutri_z_off(nut)["kcal"] == 100.0


def test_parsuj_bulk_kompletni():
    r = parsuj_bulk(_produkt())
    assert r is not None
    assert r["nazev"] == "Kofola Original"
    assert r["ean"] == "8594003843914"
    assert r["cukry"] == 4.0
    assert r["sul"] == 0.01
    assert r["baleni_g"] == 2000.0  # 2 l
    assert r["zdroj"] == "openfoodfacts"
    assert "_completeness" in r  # interní, neukládá se


def test_parsuj_bulk_nulove_makro_projde():
    """Nulové tuky/bílkoviny jsou validní (napoje) – nesmí se zahodit."""
    assert parsuj_bulk(_produkt()) is not None


def test_parsuj_bulk_odmitne_sumu_nad_105():
    r = _produkt(nutriments=[
        {"name": "energy-kcal", "100g": 900.0},
        {"name": "proteins", "100g": 40.0},
        {"name": "carbohydrates", "100g": 40.0},
        {"name": "fat", "100g": 40.0},
    ])
    assert parsuj_bulk(r) is None


def test_parsuj_bulk_odmitne_korupci_kcal():
    """kcal extrémně mimo 4P+4C+9T = překlep/korupce."""
    r = _produkt(nutriments=[
        {"name": "energy-kcal", "100g": 9000.0},  # realita ~200
        {"name": "proteins", "100g": 10.0},
        {"name": "carbohydrates", "100g": 20.0},
        {"name": "fat", "100g": 10.0},
    ])
    assert parsuj_bulk(r) is None


def test_parsuj_bulk_energie_bez_kcal_neprojde():
    r = _produkt(nutriments=[{"name": "proteins", "100g": 5.0}])
    assert parsuj_bulk(r) is None


def test_parsuj_bulk_neplatny_ean():
    assert parsuj_bulk(_produkt(code="abc")) is None
    assert parsuj_bulk(_produkt(code="123")) is None


def test_parsuj_bulk_kratky_nazev():
    assert parsuj_bulk(_produkt(product_name=[{"lang": "cs", "text": "ab"}])) is None


def test_nazev_normalizuje_whitespace():
    r = parsuj_bulk(_produkt(product_name=[{"lang": "cs", "text": "Rohlík   proteinový\n150g"}]))
    assert r is not None
    assert "  " not in r["nazev"] and "\n" not in r["nazev"]
