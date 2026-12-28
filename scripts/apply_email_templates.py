"""Aplikuje české e-mailové šablony + předměty do Supabase Auth přes Management API.

Zdroj pravdy jsou soubory v supabase/emails/dist/ (generuje build_email_templates.py)
– tento skript je jen nosič. Idempotentní: opakovaný běh aplikuje totéž.

Vyžaduje SUPABASE_ACCESS_TOKEN (personal access token vlastníka projektu)
v prostředí nebo .env.local. Token NIKDY nelogujeme ani neukládáme do repa.

Spuštění: python scripts/apply_email_templates.py [--dry-run]
"""
import json
import os
import sys
import urllib.request
import urllib.error

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.chdir(os.path.join(os.path.dirname(__file__), ".."))

REF = "gduquvqofcohbjzzsicb"
DIST = os.path.join("supabase", "emails", "dist")

# mapování šablona → (klíč předmětu v auth config, klíč obsahu, předmět)
SABLONY = {
    "confirmation": ("mailer_subjects_confirmation", "mailer_templates_confirmation_content", "Potvrďte svůj e-mail – OptiMeal"),
    "recovery": ("mailer_subjects_recovery", "mailer_templates_recovery_content", "Obnovení hesla – OptiMeal"),
    "email_change": ("mailer_subjects_email_change", "mailer_templates_email_change_content", "Potvrďte novou e-mailovou adresu – OptiMeal"),
    "magic_link": ("mailer_subjects_magic_link", "mailer_templates_magic_link_content", "Přihlašovací odkaz – OptiMeal"),
    "invite": ("mailer_subjects_invite", "mailer_templates_invite_content", "Pozvánka do OptiMeal"),
    "reauthentication": ("mailer_subjects_reauthentication", "mailer_templates_reauthentication_content", "Ověřovací kód – OptiMeal"),
    "password_changed_notification": ("mailer_subjects_password_changed_notification", "mailer_templates_password_changed_notification_content", "Vaše heslo bylo změněno – OptiMeal"),
    "email_changed_notification": ("mailer_subjects_email_changed_notification", "mailer_templates_email_changed_notification_content", "Vaše e-mailová adresa byla změněna – OptiMeal"),
}


def nacti_env() -> None:
    cesta = ".env.local"
    if not os.path.exists(cesta):
        return
    for line in open(cesta, encoding="utf-8-sig"):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))


def patch(token: str, payload: dict) -> tuple[int, str]:
    req = urllib.request.Request(
        f"https://api.supabase.com/v1/projects/{REF}/config/auth",
        data=json.dumps(payload).encode(),
        method="PATCH",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, ""
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300].decode("utf-8", "replace")


def main() -> int:
    nacti_env()
    dry = "--dry-run" in sys.argv
    token = os.environ.get("SUPABASE_ACCESS_TOKEN", "")
    if not token:
        print("chybí SUPABASE_ACCESS_TOKEN (env nebo .env.local)", file=sys.stderr)
        return 2

    payload: dict[str, str] = {}
    chybejici = []
    for nazev, (klic_predmet, klic_obsah, predmet) in SABLONY.items():
        cesta = os.path.join(DIST, f"{nazev}.html")
        if not os.path.exists(cesta):
            chybejici.append(nazev)
            continue
        with open(cesta, encoding="utf-8") as f:
            payload[klic_obsah] = f.read()
        payload[klic_predmet] = predmet
    if chybejici:
        print(f"chybí vygenerované šablony: {chybejici} – spusťte build_email_templates.py")
        return 2

    print(f"aplikuji {len(SABLONY)} šablon + předmětů ({'dry-run' if dry else 'PATCH'})")
    if dry:
        for k in sorted(payload):
            print(f"  {k}: {len(payload[k])} znaků")
        return 0
    st, chyba = patch(token, payload)
    if st == 200:
        print("PATCH 200 – šablony aplikovány")
        return 0
    print(f"PATCH selhal ({st}): {chyba}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
