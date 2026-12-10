import { useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { nactiCenovouHistorii, type BodHistorie } from "@/lib/data/cenove-insighty";
import { cn } from "@/lib/cn";

/** Absolutní cena v Kč – price_history nese pozorovanou cenu za balení,
 *  ne normalizovanou Kč/100 g jako katalog. Proto lokální formátovač,
 *  ne formatujCenu z lib/cena. */
const formatujKc = (n: number) => `${n.toFixed(2).replace(".", ",")} Kč`;

/**
 * Cenová historie potraviny – lehký custom SVG sparkline s crosshair
 * tooltipen (žádná těžká grafová závislost). Barva per obchod, body
 * v slevě zvýrazněné. Pod 2 body záznamů se ukazuje tlumená hláška
 * místo prázdného grafu.
 */

/** Stabilní paleta pro obchody – index z hash, ne z pořadí dat (uživatel
 *  tak vidí stejný obchod vždy stejnou barvou napříč produkty). */
const PALETA = ["#10b981", "#f59e0b", "#3b82f6", "#ec4899", "#8b5cf6", "#14b8a6"];

function barvaObchodu(obchod: string): string {
  let h = 0;
  for (let i = 0; i < obchod.length; i++) h = (h * 31 + obchod.charCodeAt(i)) >>> 0;
  return PALETA[h % PALETA.length] ?? "#10b981";
}

const W = 560;
const H = 180;
const PAD = { l: 8, r: 8, t: 12, b: 22 };

interface HoverBod {
  x: number;
  y: number;
  bod: BodHistorie;
}

export function CenovaHistorie({
  foodId,
  aktualniCena,
  baleniG = null,
}: {
  foodId: string;
  /** normalizovaná Kč/100 g – stejné jednotky jako price_history */
  aktualniCena: number | null;
  baleniG?: number | null;
}) {
  const ref = useRef<SVGSVGElement>(null);
  const [hover, setHover] = useState<HoverBod | null>(null);

  const dotaz = useQuery({
    queryKey: ["cenova-historie", foodId],
    queryFn: () => nactiCenovouHistorii(foodId),
    staleTime: 10 * 60_000,
  });
  // ceny v historii jsou normalizované Kč/100 g – pro zobrazení přepočteme
  // na balení (u váženého zboží na kg), jak uživatelé o cenách přemýšlejí
  const faktor = baleniG != null && baleniG > 0 ? baleniG / 100 : 10;
  const jednotkaLabel = baleniG != null && baleniG > 0 ? "za balení" : "za kg";
  const body = useMemo(
    () => (dotaz.data ?? []).map((b) => ({ ...b, cena: b.cena * faktor })),
    [dotaz.data, faktor],
  );

  const geometrie = useMemo(() => {
    if (body.length < 2) return null;
    const casy = body.map((b) => new Date(b.at).getTime());
    const ceny = body.map((b) => b.cena);
    const t0 = Math.min(...casy);
    const t1 = Math.max(...casy);
    const cMin = Math.min(...ceny);
    const cMax = Math.max(...ceny);
    // prostor nad/pod – jinak čára leze přesně po okraji
    const span = Math.max(cMax - cMin, cMax * 0.05, 1);
    const y0 = cMin - span * 0.1;
    const y1 = cMax + span * 0.1;
    const x = (t: number) => PAD.l + ((t - t0) / Math.max(t1 - t0, 1)) * (W - PAD.l - PAD.r);
    const y = (c: number) => PAD.t + (1 - (c - y0) / (y1 - y0)) * (H - PAD.t - PAD.b);
    // série per obchod, seřazené časově
    const serie = new Map<string, { x: number; y: number; bod: BodHistorie }[]>();
    for (const b of body) {
      const t = new Date(b.at).getTime();
      const arr = serie.get(b.obchod) ?? [];
      arr.push({ x: x(t), y: y(b.cena), bod: b });
      serie.set(b.obchod, arr);
    }
    return { x, y, serie, t0, t1, cMin, cMax };
  }, [body]);

  if (dotaz.isPending) {
    return <p className="py-4 text-center text-xs text-muted">Načítám cenovou historii…</p>;
  }
  if (!geometrie) {
    const n = body.length;
    return (
      <p className="py-3 text-center text-xs text-muted">
        {n === 0
          ? "Cenová historie se sbírá – zatím žádný záznam."
          : `Cenová historie se sbírá (zatím ${n} záznam).`}
      </p>
    );
  }

  const { serie, cMin, cMax } = geometrie;
  const vsechnyCeny = body.map((b) => b.cena);
  const prumer = vsechnyCeny.reduce((a, b) => a + b, 0) / vsechnyCeny.length;

  const najdiNejblizsi = (clientX: number) => {
    const svg = ref.current;
    if (!svg) return;
    const r = svg.getBoundingClientRect();
    const mx = ((clientX - r.left) / r.width) * W;
    let best: HoverBod | null = null;
    for (const arr of serie.values()) {
      for (const pt of arr) {
        if (!best || Math.abs(pt.x - mx) < Math.abs(best.x - mx)) best = pt;
      }
    }
    setHover(best);
  };

  const obchody = [...serie.keys()];

  return (
    <div className="select-none">
      {/* souhrnné pilulky */}
      <div className="mb-2 flex flex-wrap gap-1.5 text-xs">
        {aktualniCena != null && aktualniCena > 0 && (
          <span className="rounded-full bg-surface-2 px-2 py-0.5 tabular-nums">
            Aktuální <strong>{formatujKc(aktualniCena * faktor)}</strong>
          </span>
        )}
        <span className="rounded-full bg-surface-2 px-2 py-0.5 tabular-nums">
          Průměr <strong>{formatujKc(prumer)}</strong>
        </span>
        <span className="rounded-full bg-surface-2 px-2 py-0.5 tabular-nums">
          Min <strong className="text-accent">{formatujKc(cMin)}</strong>
        </span>
        <span className="rounded-full bg-surface-2 px-2 py-0.5 tabular-nums">
          Max <strong>{formatujKc(cMax)}</strong>
        </span>
        <span className="self-center text-muted">ceny {jednotkaLabel}</span>
      </div>

      <div className="relative">
        <svg
          ref={ref}
          viewBox={`0 0 ${W} ${H}`}
          className="block w-full"
          role="img"
          aria-label="Graf cenové historie"
          onMouseMove={(e) => najdiNejblizsi(e.clientX)}
          onMouseLeave={() => setHover(null)}
          onTouchStart={(e) => {
            const t = e.touches[0];
            if (t) najdiNejblizsi(t.clientX);
          }}
          onTouchMove={(e) => {
            const t = e.touches[0];
            if (t) najdiNejblizsi(t.clientX);
          }}
        >
          {/* osa min/max cen */}
          <text x={PAD.l} y={PAD.t + 4} className="fill-muted" fontSize="9">{formatujKc(cMax)}</text>
          <text x={PAD.l} y={H - PAD.b + 10} className="fill-muted" fontSize="9">{formatujKc(cMin)}</text>
          {/* časové okraje */}
          <text x={PAD.l} y={H - 4} className="fill-muted" fontSize="9">
            {new Date(geometrie.t0).toLocaleDateString("cs-CZ")}
          </text>
          <text x={W - PAD.r} y={H - 4} textAnchor="end" className="fill-muted" fontSize="9">
            {new Date(geometrie.t1).toLocaleDateString("cs-CZ")}
          </text>

          {[...serie.entries()].map(([obchod, arr]) => {
            const barva = barvaObchodu(obchod);
            const path = arr.map((pt, i) => `${i === 0 ? "M" : "L"}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(" ");
            return (
              <g key={obchod}>
                <path d={path} fill="none" stroke={barva} strokeWidth="1.8" strokeLinejoin="round" />
                {arr.map((pt, i) => (
                  <circle
                    key={i}
                    cx={pt.x}
                    cy={pt.y}
                    r={hover?.bod === pt.bod ? 4 : pt.bod.jeSleva ? 2.8 : 1.8}
                    fill={pt.bod.jeSleva ? barva : "none"}
                    stroke={barva}
                    strokeWidth="1.4"
                  />
                ))}
              </g>
            );
          })}

          {/* crosshair */}
          {hover && (
            <g pointerEvents="none">
              <line x1={hover.x} y1={PAD.t} x2={hover.x} y2={H - PAD.b} stroke="currentColor" strokeOpacity="0.25" strokeDasharray="3 3" />
              <circle cx={hover.x} cy={hover.y} r="4.5" fill="none" stroke={barvaObchodu(hover.bod.obchod)} strokeWidth="2" />
            </g>
          )}
        </svg>

        {/* tooltip */}
        {hover && (
          <div
            className={cn(
              "pointer-events-none absolute z-10 rounded-lg border border-border bg-surface px-2 py-1 text-xs shadow-lg",
            )}
            style={{
              left: `${Math.min(Math.max((hover.x / W) * 100, 12), 82)}%`,
              top: 0,
              transform: "translateX(-50%)",
            }}
          >
            <div className="font-semibold tabular-nums">{formatujKc(hover.bod.cena)}</div>
            <div className="text-muted">
              {new Date(hover.bod.at).toLocaleDateString("cs-CZ")} · {hover.bod.obchod}
              {hover.bod.jeSleva ? " · sleva" : ""}
            </div>
          </div>
        )}
      </div>

      {/* legenda obchodů – jen když jich je víc */}
      {obchody.length > 1 && (
        <div className="mt-1 flex flex-wrap gap-2 text-[11px] text-muted">
          {obchody.map((o) => (
            <span key={o} className="inline-flex items-center gap-1">
              <span className="inline-block size-2 rounded-full" style={{ background: barvaObchodu(o) }} />
              {o}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
