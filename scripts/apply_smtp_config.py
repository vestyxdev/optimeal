"""Aktivace Resend SMTP v Supabase Auth + aplikace českých šablon – jediný příkaz.

Předpoklady (manuální kroky, viz docs/email-setup.md):
  1. Resend účet, ověřená doména (DNS: DKIM/SPF/DMARC zelené v Resend dashboardu)
  2. Resend API key s oprávněním Sending access
  3. SUPABASE_ACCESS_TOKEN (personal access token vlastníka projektu)

Běh:
  RESEND_API_KEY=re_... RESEND_SENDER=OptiMeal\\ <posta@vasedomena.cz> \\
    python scripts/apply_smtp_config.py [--dry-run]

Co skript udělá:
  - PATCH auth config: smtp_host/port/user/pass/sender podle Resend SMTP
  - ihned poté aplikuje české šablony (custom SMTP odemyká jejich editaci –
    free tier s vestavěným poskytovatelem je zamčené, ověřeno 402 entitlement)
  - readback verifikace obou kroků
  - NIKDY neloguje API klíč

Bezpečnost: klíče přijímajte přes env proměnné, ne parametry příkazové řádky
(history shellu). Skript nic nezapisuje na disk.
"""
import json
import os
import sys
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.chdir(os.path.join(os.path.dirname(__file__), ".."))

REF = "gduquvqofcohbjzzsicb"


def nacti_env() -> None:
    for envfile in (".env", ".env.local"):
        if not os.path.exists(envfile):
            continue
        for line in open(envfile, encoding="utf-8-sig"):
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def patch(token: str, payload: dict) -> tuple[int, str]:
    req = urllib.request.Request(
        f"https://api.supabase.com/v1/projects/{REF}/config/auth",
        data=json.dumps(payload).encode(), method="PATCH",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, ""
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:400].decode("utf-8", "replace")


def get_cfg(token: str) -> dict:
    req = urllib.request.Request(
        f"https://api.supabase.com/v1/projects/{REF}/config/auth",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def main() -> int:
    nacti_env()
    dry = "--dry-run" in sys.argv
    token = os.environ.get("SUPABASE_ACCESS_TOKEN", "")
    resend_key = os.environ.get("RESEND_API_KEY", "")
    # odesílatel: buď celý "Jméno <mail@domena>" nebo jen adresa – jméno doplníme
    sender = os.environ.get("RESEND_SENDER", "")
    sender_name = os.environ.get("RESEND_SENDER_NAME", "OptiMeal")

    if not token:
        print("chybí SUPABASE_ACCESS_TOKEN", file=sys.stderr)
        return 2
    if not resend_key:
        print("chybí RESEND_API_KEY (Resend dashboard → API Keys)", file=sys.stderr)
        return 2
    if not sender or "@" not in sender:
        print("chybí RESEND_SENDER – např. 'noreply@vasedomena.cz' – ověřená doména v Resend",
              file=sys.stderr)
        return 2

    # adresa může být "Jméno <mail@domena>" – vytáhneme holou adresu pro smtp_admin_email
    adresa = sender
    if "<" in sender and ">" in sender:
        sender_name = sender.split("<")[0].strip() or sender_name
        adresa = sender.split("<")[1].split(">")[0].strip()

    payload = {
        # Resend SMTP: host/port/user jsou fixní, pass = API key
        "smtp_host": "smtp.resend.com",
        "smtp_port": 465,
        "smtp_user": "resend",
        "smtp_pass": resend_key,
        "smtp_admin_email": adresa,
        "smtp_sender_name": sender_name,
    }
    print(f"aktivuji Resend SMTP: {adresa} jako {sender_name} ({'dry-run' if dry else 'PATCH'})")
    if dry:
        print("  smtp_host=smtp.resend.com port=465 user=resend pass=***")
        return 0

    st, chyba = patch(token, payload)
    if st != 200:
        print(f"SMTP PATCH selhal ({st}): {chyba}", file=sys.stderr)
        return 1
    print("  SMTP PATCH 200")

    # readback – pass je maskované, ověříme zbytek
    cfg = get_cfg(token)
    smtp_ok = (cfg.get("smtp_host") == "smtp.resend.com"
               and str(cfg.get("smtp_port")) in ("465", "654")
               and cfg.get("smtp_user") == "resend"
               and cfg.get("smtp_admin_email") == adresa)
    print(f"  readback: host={cfg.get('smtp_host')} user={cfg.get('smtp_user')} "
          f"sender={cfg.get('smtp_admin_email')} → {'OK' if smtp_ok else 'NESOULHAS!'}")

    # hned aplikovat české šablony – custom SMTP odemyká jejich editaci
    print("aplikuji české šablony (odemčeno custom SMTP)…")
    sys.argv = [a for a in sys.argv if a != "--dry-run"]
    import subprocess
    r = subprocess.run([sys.executable, os.path.join("scripts", "build_email_templates.py")],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("build šablon selhal:", r.stderr[:200], file=sys.stderr)
        return 1
    env = dict(os.environ)
    env["SUPABASE_ACCESS_TOKEN"] = token
    r2 = subprocess.run([sys.executable, os.path.join("scripts", "apply_email_templates.py")],
                        capture_output=True, text=True, env=env)
    print(r2.stdout.strip())
    if r2.returncode != 0:
        print("šablony selhaly:", r2.stderr[:200], file=sys.stderr)
        return 1

    # readback předmětů
    cfg2 = get_cfg(token)
    predmet = cfg2.get("mailer_subjects_confirmation", "")
    print(f"  readback předmět registrace: „{predmet}“")
    print()
    print("HOTOVO. Ověřovací krok: python scripts/e2e_auth.py – reálné doručení")
    print("by mělo projít bez SKIPů. Pak zvažte zvýšení rate_limit_email_sent")
    print("(vestavěné 2/hod pozbývá významu, Resend free tier zvládne 100/den).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
