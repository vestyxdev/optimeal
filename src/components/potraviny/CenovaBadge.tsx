import { Badge } from "@/components/ui/Badge";
import { badgeText, badgeTooltip, type CenovyBadge } from "@/lib/cenoveInsighty";

/**
 * Badge ověření ceny proti historii – skutečná sleva / nejnižší cena
 * (zeleně) vs. běžná cena při deklarované slevě či zdražení (tlumeně).
 * Tooltip v title – funguje hoverem i dlouhým podržením na mobilu.
 */
export function CenovaBadge({ badge }: { badge: CenovyBadge }) {
  const overovaci = badge.typ === "nejnizsi_cena" || badge.typ === "skutecna_sleva";
  return (
    <Badge
      tono={overovaci ? "ok" : "neutral"}
      className={badge.typ === "bezna_cena" ? "opacity-80" : undefined}
      title={badgeTooltip(badge, (c) => `${c.toFixed(2).replace(".", ",")} Kč`)}
    >
      {badgeText(badge)}
    </Badge>
  );
}
