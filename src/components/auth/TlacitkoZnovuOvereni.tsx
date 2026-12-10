import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/Button";
import { useAuth } from "@/lib/auth";

/**
 * „Znovu odeslat ověřovací e-mail" – 60s cooldown po každém odeslání,
 * toast zpětná vazba. Supabase posílá max pár e-mailů za hodinu
 * (built-in SMTP), cooldown brání zbytečným 429 a frustrovanému
 * klikání; explicitní chybová hláška se ukáže v toastu.
 */
export function TlacitkoZnovuOvereni({ email }: { email: string }) {
  const { znovuOdeslatOvereni } = useAuth();
  const [odesilam, setOdesilam] = useState(false);
  const [cooldown, setCooldown] = useState(0);

  useEffect(() => {
    if (cooldown <= 0) return;
    const t = setTimeout(() => setCooldown((c) => c - 1), 1000);
    return () => clearTimeout(t);
  }, [cooldown]);

  async function odeslat() {
    setOdesilam(true);
    const vysledek = await znovuOdeslatOvereni(email);
    setOdesilam(false);
    if (vysledek.chyba) {
      toast.error(vysledek.chyba);
      return;
    }
    toast.success("Ověřovací e-mail odeslán – zkontrolujte i spam.");
    setCooldown(60);
  }

  return (
    <Button
      type="button"
      varianta="outline"
      onClick={odeslat}
      disabled={odesilam || cooldown > 0 || !email}
      className="w-full"
    >
      {odesilam
        ? "Odesílám…"
        : cooldown > 0
          ? `Znovu odeslat ověřovací e-mail (${cooldown} s)`
          : "Znovu odeslat ověřovací e-mail"}
    </Button>
  );
}
