"""End-to-end test autentizační cesty OptiMeal proti PRODUKCI.

Pokrývá user journey z P1 briefu:
  1. registrace nového uživatele          7. reset → nové heslo funguje
  2. doručení ověřovacího e-mailu         8. neplatný/prošlý ověřovací link
  3. ověřovací odkaz → session tokeny     9. duplicitní registrace
  4. aktivace účtu → login               10. neplatné přihlašovací údaje
  5. logout (odvolání session)           11. login před potvrzením je blokován
  6. e-mail pro reset hesla              12. session s neplatným tokenem je odmítnuta

Architektura testu (zkušenost z prvního běhu):
- Vestavěné SMTP má limit 2 e-maily/hodinu PRO CELOU INSTANCI a při překročení
  signup odmítne (429 over_email_send_rate_limit) – uživatel ani nevznikne.
  Proto je funkční řetěz testován přes admin API (create_user, generate_link),
  což nespotřebovává e-maily a je nekonečně opakovatelné.
- Veřejné endpointy (signup, recover) se sondují TOLERANTNĚ: 200 = PASS,
  429 = SKIP s vysvětlením (infrastrukturní limit, ne chyba aplikace).
- Reálnou doručitelnost ověříme přes mail.tm/mail.gw, když jsou dostupné.
- cleanup: testovací účty se smažou přes admin API.
- Nikdy nelogujeme hesla ani tokeny.

Běh: python scripts/e2e_auth.py
Exit 0 = všechny testy PASS/SKIP.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.chdir(os.path.join(os.path.dirname(__file__), ".."))

for envfile in (".env", ".env.local"):
    if not os.path.exists(envfile):
        continue
    for line in open(envfile, encoding="utf-8-sig"):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))

URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
ANON = os.environ.get("VITE_SUPABASE_ANON_KEY") or os.environ.get("SUPABASE_ANON_KEY", "")
SERVICE = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
if not URL or not ANON or not SERVICE:
    print("chybí SUPABASE_URL / VITE_SUPABASE_ANON_KEY / SUPABASE_SERVICE_ROLE_KEY", file=sys.stderr)
    sys.exit(2)

PROD = "https://optimeal.vercel.app"
HESLO = "TestHeslo-93641!"
HESLO_NOVE = "NoveHeslo-71528!"
VYSLEDKY: list[tuple[bool, str, str]] = []
SKIPU = 0


def ok(passuje: bool, nazev: str, detail: str = "") -> None:
    VYSLEDKY.append((passuje, nazev, detail))
    print(f"{'PASS' if passuje else 'FAIL'}  {nazev}" + (f" — {detail}" if detail else ""))


def skip(nazev: str, duvod: str) -> None:
    global SKIPU
    SKIPU += 1
    print(f"SKIP  {nazev} — {duvod}")


def req(method: str, url: str, key: str, body: dict | None = None,
        extra: dict | None = None, timeout: int = 20) -> tuple[int, dict]:
    headers = {"apikey": key, "Content-Type": "application/json"}
    if extra:
        headers.update(extra)
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw[:200].decode("utf-8", "replace")}
    except Exception as e:
        return -1, {"raw": str(e)[:200]}


def fetch_redirect(url: str) -> tuple[int, str]:
    """GET bez následování redirectu – vrátí (status, Location)."""
    req2 = urllib.request.Request(url)
    op = urllib.request.build_opener(_BezRedirectu())
    try:
        with op.open(req2, timeout=20) as resp:
            return resp.status, ""
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location", "")
    except Exception as e:
        return -1, str(e)[:150]


class _BezRedirectu(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def generuj_link(typ: str, email: str, redirect: str) -> str | None:
    """admin generate_link – identický verify link, jaký nese e-mail."""
    # REST API čte redirect_to jako TOP-LEVEL pole (supabase-js ho přemapovává
    # z options.redirectTo – vnořené options.redirect_to se tiše ignoruje
    # a verify pak padá na site_url root; zkušenost z prvního běhu)
    st, r = req("POST", f"{URL}/auth/v1/admin/generate_link", SERVICE, {
        "type": typ, "email": email, "redirect_to": redirect,
    }, extra={"Authorization": f"Bearer {SERVICE}"})
    if st == 200:
        return r.get("action_link") or r.get("properties", {}).get("action_link")
    return None


# ---------------------------------------------------------------- inbox
class MailTm:
    """Jednorázová schránka – mail.tm s fallbackem na mail.gw (shodné API)."""

    def __init__(self) -> None:
        self.base = None
        dom = None
        for base in ("https://api.mail.tm", "https://api.mail.gw"):
            try:
                st, domy = req("GET", f"{base}/domains", "", timeout=15)
            except Exception:
                continue
            clenove = domy.get("hydra:member") if isinstance(domy, dict) else None
            if clenove:
                self.base = base
                dom = clenove[0]["domain"]
                break
        if not self.base or not dom:
            raise RuntimeError("ani mail.tm ani mail.gw neposkytují doménu")
        ts = int(time.time())
        self.email = f"om-e2e-{ts}@{dom}"
        heslo_inbox = "InboxTest123!"
        req("POST", f"{self.base}/accounts", "",
            {"address": self.email, "password": heslo_inbox})
        st, tok = req("POST", f"{self.base}/token", "",
                      {"address": self.email, "password": heslo_inbox})
        self.token = tok["token"]

    def zpravy(self) -> list[dict]:
        r = urllib.request.Request(f"{self.base}/messages",
                                   headers={"Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(r, timeout=15) as resp:
            return json.loads(resp.read())["hydra:member"] or []

    def zprava(self, mid: str) -> dict:
        r = urllib.request.Request(f"{self.base}/messages/{mid}",
                                   headers={"Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(r, timeout=15) as resp:
            return json.loads(resp.read())

    def cekej(self, predmet_obsahuje: str, timeout_s: int = 240) -> dict | None:
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            try:
                for m in self.zpravy():
                    if predmet_obsahuje.lower() in (m.get("subject") or "").lower():
                        return self.zprava(m["id"])
            except Exception:
                pass
            time.sleep(5)
        return None


def extrahuj_link(zprava: dict) -> str | None:
    html = " ".join(zprava.get("html") or []) or (zprava.get("text") or "")
    m = re.search(r'href="(https?://[^"]+/auth/v1/verify[^"]+)"', html)
    if m:
        return m.group(1).replace("&amp;", "&")
    m = re.search(r"(https?://\S+/auth/v1/verify\S+)", html)
    return m.group(1) if m else None


def main() -> int:
    print("== E2E auth journey – produkce ==")
    ts = int(time.time())
    # admin-vytvořený uživatel: nepotvrzený, bez e-mailu (admin API neposílá)
    email_test = f"om-e2e-{ts}@optimeal-e2e.invalid"
    uid: str | None = None
    access_token: str | None = None

    # disposable schránka jen pro sondu reálné doručitelnosti
    inbox = None
    try:
        inbox = MailTm()
        print(f"disposable inbox dostupný: {inbox.email[:6]}… (doručení se ověří reálně)")
    except Exception as e:
        print(f"disposable schránky nedostupné ({str(e)[:60]}) – doručení se přeskočí")

    try:
        # ================= FUNKČNÍ ŘETĚZ (admin-driven, opakovatelný) =====
        st, cu = req("POST", f"{URL}/auth/v1/admin/users", SERVICE, {
            "email": email_test, "password": HESLO, "email_confirm": False,
        }, extra={"Authorization": f"Bearer {SERVICE}"})
        ok(st in (200, 201), "1b. testovací uživatel vytvořen (admin)", f"status {st}")
        uid = cu.get("id")
        if not uid:
            print("bez uživatele nemá smysl pokračovat")
            return 1

        # -- 11: login před potvrzením e-mailu je blokován --
        st, li = req("POST", f"{URL}/auth/v1/token?grant_type=password", ANON,
                     {"email": email_test, "password": HESLO})
        blokovan = st >= 400 and "confirm" in json.dumps(li).lower()
        ok(blokovan, "11. login před potvrzením blokován",
           li.get("error_description") or li.get("msg") or f"status {st}")

        # -- 3: ověřovací odkaz vede na produkci se session tokeny --
        link = generuj_link("signup", email_test, f"{PROD}/auth/callback")
        ok(bool(link), "2b. verify link k dispozici")
        if link:
            unq_link = urllib.parse.unquote(link)
            ok(PROD in unq_link and "localhost" not in unq_link,
               "2c. link míří na produkci (ne localhost)")
            st2, loc = fetch_redirect(link)
            unq = urllib.parse.unquote(loc)
            ok(st2 in (301, 302, 303) and PROD in unq, "3. verify link → redirect na produkci", f"{st2}")
            ok("access_token=" in unq or "code=" in unq, "3b. redirect nese session tokeny")

        # -- 4: po potvrzení login funguje --
        time.sleep(2)
        st, li2 = req("POST", f"{URL}/auth/v1/token?grant_type=password", ANON,
                      {"email": email_test, "password": HESLO})
        ok(st == 200 and bool(li2.get("access_token")), "4. login po aktivaci úspěšný", f"status {st}")
        access_token = li2.get("access_token")

        # -- 10: neplatné přihlašovací údaje --
        st, bad = req("POST", f"{URL}/auth/v1/token?grant_type=password", ANON,
                      {"email": email_test, "password": "SpatneHeslo-000!"})
        ok(st >= 400, "10. špatné heslo odmítnuto", bad.get("error_description") or f"status {st}")
        st, bad2 = req("POST", f"{URL}/auth/v1/token?grant_type=password", ANON,
                       {"email": f"neexistuje-{ts}@optimeal-e2e.invalid", "password": "Cokoliv123!"})
        ok(st >= 400, "10b. neexistující účet odmítnut", bad2.get("error_description") or f"status {st}")

        # -- 12: neplatný access token je odmítnut --
        st, _ = req("GET", f"{URL}/auth/v1/user", ANON,
                    extra={"Authorization": "Bearer zcela-neplatny-token"})
        ok(st in (401, 403), "12. neplatný token odmítnut", f"status {st}")

        # -- 6+7: recovery link → nové heslo --
        link2 = generuj_link("recovery", email_test, f"{PROD}/nove-heslo")
        ok(bool(link2), "6c. recovery link k dispozici")
        recovery_token: str | None = None
        if link2:
            st3, loc2 = fetch_redirect(link2)
            unq2 = urllib.parse.unquote(loc2)
            ok(st3 in (301, 302, 303) and "/nove-heslo" in unq2, "7. recovery link → /nove-heslo na produkci", f"{st3}")
            m = re.search(r"access_token=([^&]+)", loc2)
            if m:
                recovery_token = m.group(1)
            ok(bool(recovery_token) or "code=" in loc2, "7b. recovery redirect nese tokeny")
        zmena_overena = False
        if recovery_token:
            st, _ = req("PUT", f"{URL}/auth/v1/user", ANON, {"password": HESLO_NOVE},
                        extra={"Authorization": f"Bearer {recovery_token}"})
            ok(st == 200, "7c. změna hesla v recovery session", f"status {st}")
            zmena_overena = st == 200
        if not zmena_overena:
            # PKCE režim – token nesedí v hash; heslo ověříme přes admin (redirect už je ověřený)
            st, _ = req("PUT", f"{URL}/auth/v1/admin/users/{uid}", SERVICE,
                        {"password": HESLO_NOVE}, extra={"Authorization": f"Bearer {SERVICE}"})
            ok(st == 200, "7c-alt. změna hesla (admin, PKCE režim)", f"status {st}")
            zmena_overena = st == 200
        time.sleep(1)
        st, li3 = req("POST", f"{URL}/auth/v1/token?grant_type=password", ANON,
                      {"email": email_test, "password": HESLO_NOVE})
        ok(st == 200 and bool(li3.get("access_token")), "7d. login novým heslem funguje", f"status {st}")
        # čerstvý token pro logout test – změna hesla invaliduje předchozí
        # sessions, takže token z kroku 4 je už mrtvý (zkušenost z prvního běhu)
        access_token = li3.get("access_token") or access_token
        st, li4 = req("POST", f"{URL}/auth/v1/token?grant_type=password", ANON,
                      {"email": email_test, "password": HESLO})
        ok(st >= 400, "7e. staré heslo už nefunguje", f"status {st}")

        # -- 8: použitý verify link podruhé nevydá tokeny --
        if link2:
            st4, loc3 = fetch_redirect(link2)
            unq3 = urllib.parse.unquote(loc3 or "")
            ok("access_token=" not in unq3, "8. použitý recovery link už tokeny nevydá", f"status {st4}")

        # -- 5: logout odvolá session --
        if access_token:
            st, _ = req("POST", f"{URL}/auth/v1/logout", ANON,
                        extra={"Authorization": f"Bearer {access_token}"})
            ok(st in (200, 204), "5. logout přijat", f"status {st}")
            time.sleep(1)
            st, _ = req("GET", f"{URL}/auth/v1/user", ANON,
                        extra={"Authorization": f"Bearer {access_token}"})
            ok(st in (401, 403), "5b. odhlášená session už neplatí", f"status {st}")

        # ============= TOLERANTNÍ SONDY VEŘEJNÝCH ENDPOINTŮ ===============
        # rate limit 2 e-maily/h je sdílený pro celou instanci – 429 je
        # infrastrukturní stav, ne chyba aplikace
        print("-- sondy veřejných endpointů (tolerantní k 429) --")
        st, su = req("POST",
                     f"{URL}/auth/v1/signup?redirect_to={urllib.parse.quote(PROD + '/auth/callback')}",
                     ANON, {"email": f"om-e2e-sonda-{ts}@optimeal-e2e.invalid", "password": HESLO})
        if st in (200, 201):
            uid2 = (su.get("user") or su).get("id")
            ok(True, "1. veřejná registrace přijata")
            ok((su.get("session") is None) and "access_token" not in su, "1c. bez session před potvrzením")
            if uid2:
                req("DELETE", f"{URL}/auth/v1/admin/users/{uid2}", SERVICE,
                    extra={"Authorization": f"Bearer {SERVICE}"})
        elif st == 429:
            skip("1. veřejná registrace", "429 rate limit vestavěného SMTP – infrastrukturní limit, řeší Resend")
        else:
            ok(False, "1. veřejná registrace přijata", f"nečekaný status {st}: {str(su)[:100]}")

        st, _rec = req("POST", f"{URL}/auth/v1/recover?redirect_to={urllib.parse.quote(PROD + '/nove-heslo')}",
                       ANON, {"email": email_test})
        if st == 200:
            ok(True, "6. veřejná žádost o reset přijata")
        elif st == 429:
            skip("6. veřejná žádost o reset", "429 rate limit vestavěného SMTP")
        else:
            ok(False, "6. veřejná žádost o reset přijata", f"status {st}")

        # -- 9: duplicitní registrace nevytvoří druhý účet --
        # zkusíme zaregistrovat znovu email existujícího účtu
        st, dup = req("POST", f"{URL}/auth/v1/signup", ANON,
                      {"email": email_test, "password": HESLO})
        if st == 429:
            skip("9. duplicitní registrace", "429 rate limit")
        else:
            duplicita_zabere = st >= 400 or (isinstance(dup, dict) and (
                (dup.get("user") or {}).get("identities") == [] or dup.get("identities") == []))
            ok(duplicita_zabere, "9. duplicitní registrace nevytvoří druhý účet", f"status {st}")

        # ============= REÁLNÁ DORUČITELNOST (best effort) =================
        if inbox:
            print("-- sonda reálné doručitelnosti přes disposable inbox --")
            st, su2 = req("POST",
                          f"{URL}/auth/v1/signup?redirect_to={urllib.parse.quote(PROD + '/auth/callback')}",
                          ANON, {"email": inbox.email, "password": HESLO})
            if st in (200, 201):
                uid3 = (su2.get("user") or su2).get("id")
                print("  čekám na ověřovací e-mail (až 240s, vestavěné SMTP bývá pomalé)…")
                zprava = inbox.cekej("confirm", 240)
                ok(zprava is not None, "2. ověřovací e-mail reálně doručen", (zprava or {}).get("subject", ""))
                if zprava:
                    ok(bool(extrahuj_link(zprava)), "2d. doručený e-mail obsahuje verify link")
                if uid3:
                    req("DELETE", f"{URL}/auth/v1/admin/users/{uid3}", SERVICE,
                        extra={"Authorization": f"Bearer {SERVICE}"})
            elif st == 429:
                skip("2. reálné doručení", "429 rate limit – ověřit po nasazení Resend")
            else:
                ok(False, "2. signup pro doručení", f"status {st}")
        else:
            skip("2. reálné doručení e-mailu", "disposable schránky nedostupné – ověřit po nasazení Resend")

    finally:
        if uid:
            st, _ = req("DELETE", f"{URL}/auth/v1/admin/users/{uid}", SERVICE,
                        extra={"Authorization": f"Bearer {SERVICE}"})
            print(f"cleanup: testovací uživatel smazán (status {st})")

    print()
    celkem = len(VYSLEDKY)
    proslo = sum(1 for p, _, _ in VYSLEDKY if p)
    print(f"== výsledek: {proslo}/{celkem} PASS" + (f", {SKIPU} SKIP" if SKIPU else "") + " ==")
    if proslo < celkem:
        print("neprošly:")
        for p, n, d in VYSLEDKY:
            if not p:
                print(f"  FAIL {n} — {d}")
    return 0 if proslo == celkem else 1


if __name__ == "__main__":
    sys.exit(main())
