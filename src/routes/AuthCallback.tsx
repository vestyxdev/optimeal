import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { supabase } from "@/lib/supabase";
import { useTitulek } from "@/lib/titulky";
import { AuthShell } from "@/components/layout/AuthShell";
import { Skeleton } from "@/components/ui/Nacitani";

/**
 * Cílová stránka odkazů z ověřovacích e-mailů (signup confirm, magic link).
 *
 * Supabase podporuje dvě podoby redirectu a tahle stránka obsluhuje obě:
 * - implicit flow: tokeny dorazí v #hash – supabase-js je zpracuje sám
 *   při inicializaci a sepne onAuthStateChange(SIGNED_IN),
 * - PKCE flow: dorazí ?code=… – ten vyměníme přes exchangeCodeForSession.
 *
 * Po úspěchu naviguje do aplikace; bez dead-end obrazovky. Když se do
 * 8 vteřin nic nestane (prokliknutý/prošlý odkaz), ukáže cestu na login
 * místo věčného spinneru.
 */
export function AuthCallback() {
  useTitulek("Ověření účtu");
  const naviguj = useNavigate();
  const [selhalo, setSelhalo] = useState(false);

  useEffect(() => {
    if (!supabase) {
      setSelhalo(true);
      return;
    }
    let hotovo = false;

    const { data: odber } = supabase.auth.onAuthStateChange((udalost, session) => {
      if (hotovo || !session) return;
      if (udalost === "SIGNED_IN" || udalost === "USER_UPDATED" || udalost === "INITIAL_SESSION") {
        hotovo = true;
        naviguj("/", { replace: true });
      }
    });

    const code = new URLSearchParams(window.location.search).get("code");
    if (code) {
      void supabase.auth.exchangeCodeForSession(code).then(({ error }) => {
        // chyba výměny (prošlý/použitý kód) – nechat timeout doběhnout
        // a nabídnout login; session už stejně nevznikla
        if (error) setSelhalo(true);
      });
    }

    // bezpečnostní ventil – žádná událost do 8 s ⇒ odkaz je k ničemu
    const timeout = setTimeout(() => {
      if (!hotovo) setSelhalo(true);
    }, 8000);

    return () => {
      clearTimeout(timeout);
      odber.subscription.unsubscribe();
    };
  }, [naviguj]);

  return (
    <AuthShell>
      {selhalo ? (
        <>
          <h1 className="text-2xl font-extrabold tracking-tight">Odkaz už neplatí</h1>
          <p className="mt-4 text-sm text-muted">
            Ověřovací odkaz je prošlý nebo už byl použitý. Pokud jste e-mail
            potvrdili dřív, stačí se přihlásit. Jinak si nechte ověřovací
            e-mail poslat znovu.
          </p>
          <p className="mt-4 text-sm">
            <Link to="/prihlaseni" className="font-semibold text-primary hover:underline">
              Přejít na přihlášení
            </Link>
          </p>
        </>
      ) : (
        <>
          <h1 className="text-2xl font-extrabold tracking-tight">Ověřuji účet…</h1>
          <div className="mt-6 space-y-2">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-4 w-1/2" />
          </div>
        </>
      )}
    </AuthShell>
  );
}
