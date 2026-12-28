"""Generátor transakčních e-mailových šablon OptiMeal pro Supabase Auth.

Šablony jsou verzované v repu (supabase/emails/dist/*.html) a aplikují se
přes Management API skriptem apply_email_templates.py — žádné ruční kopírování
do dashboardu, žádný drift mezi prostředími.

E-mailové HTML je zásadně tabulkové s inline styly (Outlook, Gmail, Seznam.cz).
Šablony používají Go template proměnné Supabase Auth:
  {{ .ConfirmationURL }} {{ .Token }} {{ .Email }} {{ .NewEmail }} {{ .SiteURL }}

Spuštění: python scripts/build_email_templates.py
"""
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

CIL = os.path.join(os.path.dirname(__file__), "..", "supabase", "emails")

# značka: hluboká lesní zeleň (src/index.css tokeny)
ZELENA = "#1d5c36"
ZELENA_TMAVA = "#144227"
POZADI = "#f2f6f2"
TEXT = "#253326"
TLUMENE = "#5c6f60"
LINKA = "#dce7dc"


def layout(titulek: str, obsah: str) -> str:
    """Společný responzivní rámec: hlavička se slovní značkou, bílá karta,
    patička. Textová značka místo obrázku – loga v e-mailech často blokují
    klienti a obrázky zhoršují doručitelnost."""
    return f"""<!DOCTYPE html>
<html lang="cs" xmlns="http://www.w3.org/1999/xhtml">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="X-UA-Compatible" content="IE=edge">
<title>{titulek}</title>
<!--[if mso]><style>table{{border-collapse:collapse}}</style><![endif]-->
</head>
<body style="margin:0;padding:0;background-color:{POZADI};font-family:-apple-system,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">
<div style="display:none;max-height:0;overflow:hidden;">{titulek}&#160;&#8204;&#8204;&#8204;&#8204;&#8204;&#8204;&#8204;&#8204;</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:{POZADI};">
<tr><td align="center" style="padding:24px 12px;">
  <table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:600px;max-width:100%;">
    <tr>
      <td style="padding:8px 8px 20px 8px;">
        <span style="font-size:22px;font-weight:800;color:{ZELENA_TMAVA};letter-spacing:-0.5px;">Opti&#8202;Meal</span>
      </td>
    </tr>
    <tr>
      <td style="background-color:#ffffff;border-radius:12px;border:1px solid {LINKA};padding:32px 28px;">
{obsah}
      </td>
    </tr>
    <tr>
      <td style="padding:20px 8px;text-align:center;">
        <p style="margin:0 0 4px 0;font-size:12px;color:{TLUMENE};line-height:1.5;">
          OptiMeal – chytrá strava, mealprep a nákupní seznamy se slevami
        </p>
        <p style="margin:0;font-size:11px;color:#8aa08e;line-height:1.5;">
          Tento e-mail byl odeslán automaticky, prosím neodpovídejte na něj.
        </p>
      </td>
    </tr>
  </table>
</td></tr>
</table>
</body>
</html>
"""


def h1(text: str) -> str:
    return f'        <h1 style="margin:0 0 16px 0;font-size:22px;font-weight:800;color:{TEXT};line-height:1.3;">{text}</h1>'


def p(text: str) -> str:
    return f'        <p style="margin:0 0 14px 0;font-size:15px;color:{TEXT};line-height:1.6;">{text}</p>'


def tlacitko(text: str) -> str:
    # bulletproof tlačítko: tabulková buňka s bgcolor (funguje i v Outlooku)
    return f"""        <table role="presentation" cellpadding="0" cellspacing="0" style="margin:22px 0;">
<tr><td align="center" bgcolor="{ZELENA}" style="border-radius:8px;">
          <a href="{{{{ .ConfirmationURL }}}}" style="display:inline-block;padding:13px 30px;font-size:15px;font-weight:700;color:#ffffff;text-decoration:none;border-radius:8px;">{text}</a>
        </td></tr>
</table>"""


def fallback() -> str:
    return f"""        <p style="margin:18px 0 0 0;font-size:13px;color:{TLUMENE};line-height:1.6;">
          Pokud tlačítko nefunguje, zkopírujte tento odkaz do prohlížeče:<br>
          <a href="{{{{ .ConfirmationURL }}}}" style="color:{ZELENA};word-break:break-all;">{{{{ .ConfirmationURL }}}}</a>
        </p>"""


def hr() -> str:
    return f'        <hr style="border:none;border-top:1px solid {LINKA};margin:22px 0;">'


# --- jednotlivé šablony -------------------------------------------------

SABLONY: dict[str, tuple[str, str]] = {}

SABLONY["confirmation"] = (
    "Potvrďte svůj e-mail – OptiMeal",
    layout("Potvrďte svůj e-mail", f"""
{h1("Vítejte v OptiMeal!")}
{p("Děkujeme za registraci. Ještě poslední krok – potvrďte prosím svou e&#8209;mailovou adresu kliknutím na tlačítko níže. Účet se tím aktivuje a můžete začít plánovat.")}
{tlacitko("Potvrdit e-mail a aktivovat účet")}
{p("<small style='color:{TLUMENE}'>Odkaz platí 24&#160;hodin. Pokud jste se neregistrovali, tento e-mail prosím ignorujte – účet se bez potvrzení neaktivuje.</small>".format(TLUMENE=TLUMENE))}
{hr()}
{fallback()}
"""),
)

SABLONY["recovery"] = (
    "Obnovení hesla – OptiMeal",
    layout("Obnovení hesla", f"""
{h1("Obnovení hesla")}
{p("Na váš účet v OptiMeal přišla žádost o nastavení nového hesla. Pokračujte kliknutím na tlačítko níže.")}
{tlacitko("Nastavit nové heslo")}
{p("<small style='color:{TLUMENE}'>Odkaz platí 1&#160;hodinu a lze použít jen jednou. Pokud jste o obnovení hesla nežádali, tento e-mail ignorujte – vaše heslo zůstane beze změny.</small>".format(TLUMENE=TLUMENE))}
{hr()}
{fallback()}
"""),
)

SABLONY["email_change"] = (
    "Potvrďte novou e-mailovou adresu – OptiMeal",
    layout("Potvrďte novou adresu", f"""
{h1("Změna e-mailové adresy")}
{p("Na svém účtu v OptiMeal jste požádali o změnu e&#8209;mailové adresy na <strong>{{{{ .NewEmail }}}}</strong>. Potvrďte ji prosím kliknutím na tlačítko níže.")}
{tlacitko("Potvrdit novou adresu")}
{p("<small style='color:{TLUMENE}'>Pokud jste o tuto změnu nežádali, e&#8209;mail ignorujte a raději si změňte heslo – váš účet by mohl být ohrožen.</small>".format(TLUMENE=TLUMENE))}
{hr()}
{fallback()}
"""),
)

SABLONY["magic_link"] = (
    "Přihlašovací odkaz – OptiMeal",
    layout("Přihlašovací odkaz", f"""
{h1("Váš přihlašovací odkaz")}
{p("Kliknutím na tlačítko níže se přihlásíte do OptiMeal – bez hesla.")}
{tlacitko("Přihlásit se")}
{p("<small style='color:{TLUMENE}'>Odkaz platí krátce a lze použít jen jednou. Pokud jste o přihlášení nežádali, tento e-mail ignorujte.</small>".format(TLUMENE=TLUMENE))}
{hr()}
{fallback()}
"""),
)

SABLONY["invite"] = (
    "Pozvánka do OptiMeal",
    layout("Pozvánka do OptiMeal", f"""
{h1("Byli jste pozváni do OptiMeal")}
{p("OptiMeal je chytrá strava, mealprep a nákupní seznamy se skutečnými slevami z českých e&#8209;shopů. Přijměte pozvánku kliknutím na tlačítko níže a založte si účet.")}
{tlacitko("Přijmout pozvánku")}
{hr()}
{fallback()}
"""),
)

# reautentizace je kódová, ne odkazová – má vlastní tělo bez tlačítka
SABLONY["reauthentication"] = (
    "Ověřovací kód – OptiMeal",
    layout("Ověřovací kód", f"""
{h1("Váš ověřovací kód")}
{p("Zadejte v aplikaci tento kód pro potvrzení citlivé operace (např. změny hesla):")}
        <p style="margin:20px 0;font-size:32px;font-weight:800;letter-spacing:6px;color:{ZELENA_TMAVA};text-align:center;">{{{{ .Token }}}}</p>
{p("<small style='color:{TLUMENE}'>Kód platí krátce. Pokud jste o něj nežádali, tento e-mail ignorujte.</small>".format(TLUMENE=TLUMENE))}
"""),
)

# bezpečnostní notifikace (bez CTA – informativní)
SABLONY["password_changed_notification"] = (
    "Vaše heslo bylo změněno – OptiMeal",
    layout("Heslo bylo změněno", f"""
{h1("Heslo bylo změněno")}
{p("Na vašem účtu v OptiMeal ({{{{ .Email }}}}) bylo právě změněno heslo.")}
{p("Pokud jste změnu provedli vy, není třeba nic dělat. <strong>Pokud ne, okamžitě obnovte přístup</strong> – na přihlašovací stránce zvolte „Zapomenuté heslo“ a nastavte si nové.")}
"""),
)

SABLONY["email_changed_notification"] = (
    "Vaše e-mailová adresa byla změněna – OptiMeal",
    layout("E-mail byl změněn", f"""
{h1("E-mailová adresa byla změněna")}
{p("Na vašem účtu v OptiMeal byla změněna e&#8209;mailová adresa.")}
{p("Pokud jste změnu provedli vy, není třeba nic dělat. <strong>Pokud ne, kontaktujte nás co nejdříve</strong> – váš účet může být ohrožen.")}
"""),
)


def main() -> None:
    os.makedirs(CIL, exist_ok=True)
    for nazev, (predmet, html) in SABLONY.items():
        cesta = os.path.join(CIL, f"{nazev}.html")
        with open(cesta, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"  {nazev}.html ({len(html)} B) – předmět: {predmet}")
    print(f"vygenerováno {len(SABLONY)} šablon do supabase/emails/")


if __name__ == "__main__":
    main()
