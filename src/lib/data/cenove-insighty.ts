import { supabase } from "@/lib/supabase";
import type { CenovaStatistika } from "@/lib/cenoveInsighty";

/**
 * Dotažení cenových statistik a historie z archivu price_history.
 *
 * Batch endpoint: jedna query pro celou viditelnou stránku katalogu –
 * žádné N+1. View cenove_statistiky je malá (per food×obchod agregát),
 * filtrace přes indexed food_id.
 */

/** Klíč mapy: `${foodId}:${obchod}` – obchod se matchuje jménem, stejně
 *  jako ho nese aktualni_ceny v katalogu. */
export type StatistikyMapa = Map<string, CenovaStatistika>;

export function klicStatistiky(foodId: string, obchod: string | null): string {
  return `${foodId}:${obchod ?? ""}`;
}

/** Statistiky pro dávku potravin – jedna PostgREST query na stránku. */
export async function nactiCenoveStatistiky(foodIds: string[]): Promise<StatistikyMapa> {
  const mapa: StatistikyMapa = new Map();
  if (!supabase || foodIds.length === 0) return mapa;

  // PostgREST .in() má praktický limit URL – dávky po 100 (jedna stránka
  // katalogu); většinou tedy skutečně jediná query.
  for (let i = 0; i < foodIds.length; i += 100) {
    const ids = foodIds.slice(i, i + 100);
    const { data, error } = await supabase
      .from("cenove_statistiky")
      .select("food_id, obchod, avg_cena, min_cena, max_cena, bodu, dnu")
      .in("food_id", ids);
    if (error) {
      // view chybí v DB (migrace nenasazená) – badge prostě nejsou,
      // katalog musí fungovat i bez nich
      if (/cenove_statistiky|PGRST205|42P01/i.test(`${error.code} ${error.message}`)) return mapa;
      throw new Error(`Cenové statistiky se nepodařilo načíst: ${error.message}`);
    }
    for (const r of data ?? []) {
      mapa.set(klicStatistiky(r.food_id as string, r.obchod as string), {
        avgCena: Number(r.avg_cena),
        minCena: Number(r.min_cena),
        maxCena: Number(r.max_cena),
        bodu: Number(r.bodu),
        dnu: Number(r.dnu),
      });
    }
  }
  return mapa;
}

export interface BodHistorie {
  at: string; // ISO
  cena: number;
  obchod: string;
  jeSleva: boolean;
}

/** Časová řada cen jedné potraviny – pro sparkline v detailu.
 *  Čte price_history_series: syrové epizody + denní agregáty starých dní,
 *  takže graf funguje i po retenčním komprimování archivu. */
export async function nactiCenovouHistorii(foodId: string): Promise<BodHistorie[]> {
  if (!supabase) return [];
  const { data, error } = await supabase
    .from("price_history_series")
    .select("pozorovano_at, cena, je_sleva, retailers(nazev)")
    .eq("food_id", foodId)
    .gt("cena", 0)
    .order("pozorovano_at", { ascending: true })
    .limit(500);
  if (error) {
    if (/price_history|PGRST205|42P01/i.test(`${error.code} ${error.message}`)) return [];
    throw new Error(`Cenovou historii se nepodařilo načíst: ${error.message}`);
  }
  return (data ?? []).map((r) => ({
    at: r.pozorovano_at as string,
    cena: Number(r.cena),
    jeSleva: Boolean(r.je_sleva),
    obchod: ((r.retailers as unknown as { nazev?: string } | null)?.nazev) ?? "neznámý",
  }));
}
