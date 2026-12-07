"""Testy leaf→taxonomie classifieru – precision-first pravidla."""

from scraper.retailers.kategorie_mapa import kategorie_z_leafu, slug_na_leaf_nazev


def test_zakladni_trefy():
    assert kategorie_z_leafu("Těstoviny") == "peckoviny_obily"
    assert kategorie_z_leafu("Jogurty") == "mlecne_vyrobky"
    assert kategorie_z_leafu("Kuřecí maso") == "maso_ryby"
    assert kategorie_z_leafu("Pivo") == "napoje"
    assert kategorie_z_leafu("Čokolády") == "sladkosti_snacky"
    assert kategorie_z_leafu("Ketchup a majonézy") == "omacky_prisady"
    assert kategorie_z_leafu("Instantní polévky") == "hotova_jidla"


def test_diakritika_i_velikost_pismen():
    assert kategorie_z_leafu("SÝRY TVRDÉ") == "mlecne_vyrobky"
    assert kategorie_z_leafu("zelenina čerstvá") == "ovoce_zelenina"


def test_nejiste_vraci_none():
    # marketingové/žánrové leaf bez jasného obsahu → fallback, ne hádaní
    assert kategorie_z_leafu("Bez přidaného cukru") is None
    assert kategorie_z_leafu("Bio a farmářské") is None
    assert kategorie_z_leafu("Speciality ze světa") is None
    assert kategorie_z_leafu("") is None


def test_priority_poradi():
    # „mléčné nápoje" jsou nápoje, ne mléčné výrobky
    assert kategorie_z_leafu("Mléčné nápoje") == "napoje"


def test_mrazene_refinement():
    assert kategorie_z_leafu("Sladká jídla") == "hotova_jidla"
    assert kategorie_z_leafu("Hranolky") == "hotova_jidla"
    assert kategorie_z_leafu("Rybí prsty a obalované rybí výrobky") == "maso_ryby"


def test_kosik_slug_parse():
    assert slug_na_leaf_nazev("c1107-napoje-a-vino") == "napoje a vino"
    assert kategorie_z_leafu(slug_na_leaf_nazev("c1107-napoje-a-vino")) == "napoje"
    assert slug_na_leaf_nazev("bez-prefixu") == "bez-prefixu"
