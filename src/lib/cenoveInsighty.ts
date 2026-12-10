/**
 * Ověření slev proti cenové historii – čistá klasifikační logika.
 *
 * Vstupy: aktuální zobrazená cena (+ případná deklarovaná sleva) a
 * historická statistika obchodu z view cenove_statistiky. Badge se
 * počítá jen od bodu >= 2 – jediný záznam není signál, ale šum.
 */

export interface CenovaStatistika {
  avgCena: number;
  minCena: number;
  maxCena: number;
  bodu: number;
}

export type TypCenovehoBadge =
  | "nejnizsi_cena"
  | "skutecna_sleva"
  | "bezna_cena"
  | "zdrazeni";

export interface CenovyBadge {
  typ: TypCenovehoBadge;
  /** procentuální úspora vs. historický průměr (jen skutecna_sleva / zdrazeni záporné) */
  deltaPct: number;
  /** historický průměr pro tooltip */
  avgCena: number;
  minCena: number;
  maxCena: number;
  bodu: number;
}

/** Práhly klasifikace – vychází ze zadání, ne z nálady. */
export const PRAH_SKUTECNE_SLEVY = 0.9; // ≤ −10 % pod průměrem
export const PRAH_FAKE_SLEVY = 0.97; // „sleva" ale cena ≥ 97 % průměru
export const PRAH_ZDRAZENI = 1.1; // ≥ +10 % nad průměrem

/**
 * Klasifikuje zobrazenou cenu proti historii obchodu.
 * precedence: nejnižší cena > skutečná sleva > běžná cena (fake) > zdražení.
 * Null = žádný badge (málo dat nebo cena v normálu).
 */
export function klasifikujCenu(
  aktualniCena: number,
  deklarovanaSleva: boolean,
  stat: CenovaStatistika | null | undefined,
): CenovyBadge | null {
  if (!stat || stat.bodu < 2 || !(aktualniCena > 0) || !(stat.avgCena > 0)) {
    return null;
  }
  const { avgCena, minCena, maxCena, bodu } = stat;
  const zaklad = { avgCena, minCena, maxCena, bodu };
  const deltaPct = Math.round((1 - aktualniCena / avgCena) * 100);

  // historické minimum (a není to triviální min=max – to nic neříká)
  if (aktualniCena <= minCena && minCena < maxCena) {
    return { typ: "nejnizsi_cena", deltaPct, ...zaklad };
  }
  if (aktualniCena <= avgCena * PRAH_SKUTECNE_SLEVY) {
    return { typ: "skutecna_sleva", deltaPct, ...zaklad };
  }
  // obchod tvrdí slevu (přeškrtnutá cena), ale cena je na průměru či výš
  if (deklarovanaSleva && aktualniCena >= avgCena * PRAH_FAKE_SLEVY) {
    return { typ: "bezna_cena", deltaPct, ...zaklad };
  }
  if (aktualniCena > avgCena * PRAH_ZDRAZENI) {
    return { typ: "zdrazeni", deltaPct, ...zaklad };
  }
  return null;
}

/** Text badge pro UI – česky, kompaktně. */
export function badgeText(b: CenovyBadge): string {
  switch (b.typ) {
    case "nejnizsi_cena":
      return "Nejnižší cena";
    case "skutecna_sleva":
      return `Skutečná sleva −${Math.max(1, b.deltaPct)} %`;
    case "bezna_cena":
      return "Běžná cena";
    case "zdrazeni":
      return `Zdražení +${Math.max(1, -b.deltaPct)} %`;
  }
}

/** Tooltip badge – vysvětlení vůči čemu verdikt stojí. */
export function badgeTooltip(b: CenovyBadge, fmt: (c: number) => string): string {
  const zaklad = `Průměrná cena za poslední období: ${fmt(b.avgCena)} (z ${b.bodu} záznamů)`;
  switch (b.typ) {
    case "nejnizsi_cena":
      return `Aktuálně nejlevněji v historii. ${zaklad}`;
    case "skutecna_sleva":
      return `Cena je skutečně pod historickým průměrem. ${zaklad}`;
    case "bezna_cena":
      return `Obchod ukazuje přeškrtnutou cenu, ale ve skutečnosti je to cena obvyklá. ${zaklad}`;
    case "zdrazeni":
      return `Cena je nad historickým průměrem. ${zaklad}`;
  }
}
