# E-mailová infrastruktura OptiMeal (Resend + Supabase Auth)

Stav a návod k dokončení produkčního e-mailu. Většina je automatizovaná;
tento dokument popisuje přesně ty kroky, které automatizovat nejdou
(vlastnictví domény, DNS u registrátora, Resend účet).

## Proč je tohle potřeba

Vestavěný Supabase e-mailový poskytovatel má **tvrdý limit 2 e-maily/hodinu
pro celý projekt** (`rate_limit_email_sent = 2`, ověřeno v produkci: při
překročení signup odpoví `429 over_email_send_rate_limit` a uživatel se ani
nevytvoří). Navíc free tier **neumožňuje upravit šablony e-mailů**, dokud
není nakonfigurován vlastní SMTP poskytovatel (ověřeno: `402 entitlement_required`).
České šablony jsou připravené v `supabase/emails/` a čekají na odemčení.

## Co je už hotové (automatizované)

- `supabase/emails/*.html` – 8 českých responzivních šablon (registrace,
  obnovení hesla, změna e-mailu, magic link, pozvánka, ověřovací kód,
  notifikace změny hesla/e-mailu) + české předměty. Generuje je
  `scripts/build_email_templates.py` ze sdíleného layoutu ve značkových barvách.
- `scripts/apply_email_templates.py` – aplikuje šablony přes Management API.
- `scripts/apply_smtp_config.py` – jediný příkaz pro aktivaci SMTP + šablon.
- `scripts/e2e_auth.py` – E2E test celé autentizační cesty (20/20 PASS
  u funkčního řetězu; doručení ověří po aktivaci Resend).

## Manuální kroky (jednorázové, ~30 minut)

### 1. Doména (nutnost)

Pro produkční odesílání je potřeba **vlastní doména** – subdoménu
`optimeal.vercel.app` nelze použít (DNS zónu vercel.app neovládáme).
Doporučení: `.cz` doména u českého registrátora (~200 Kč/rok), ideálně
stejné jméno jako produkt. Doména poslouží zároveň jako budoucí produkční
URL aplikace.

> Rozdělení rolí: odesílání transakční pošty doporučeně ze subdomény
> (např. `posta@mg.vasedomena.cz` nebo rovnou `noreply@vasedomena.cz`),
> hlavní doména zůstane pro web. Resend podporuje ověření celé domény
> i subdomény.

### 2. Resend účet a ověření domény

1. https://resend.com/signup – účet zdarma (free tier 3 000 e-mailů/měsíc,
   100/den – pro start zcela dostačující).
2. Dashboard → **Domains** → **Add Domain** → zadat doménu.
3. Resend ukáže DNS záznamy. Přidat u registrátora domény:
   - **DKIM**: TXT/CNAME záznamy dle návodu Resendu (obvykle `resend._domainkey`)
   - **SPF**: Resend vyžaduje/doporučuje TXT pro `send` nebo `amazonses` inclusion –
     přesné hodnoty generuje dashboard pro konkrétní doménu
   - **DMARC** (doporučeno, i když Resend nevyžaduje): TXT `_dmarc.domena.cz`
     `v=DMARC1; p=quarantine; rua=mailto:postmaster@vasedomena.cz`
     – po stabilizaci zpřísnit na `p=reject`.
4. Počkat na zelené **Verified** (propagace DNS minuty až hodiny).

### 3. Resend API klíč

Dashboard → **API Keys** → **Create API Key** → oprávnění *Sending access*,
pojmenovat `optimeal-supabase-smtp`. Klíč se ukáže jednou.

### 4. Aktivace (automatizovaná, jediný příkaz)

Do `.env.local` (nebo dočasně do shellu) doplnit:
```
SUPABASE_ACCESS_TOKEN=<personal access token z https://supabase.com/dashboard/account/tokens>
```
a spustit:
```
set RESEND_API_KEY=re_xxxxxxxx
set RESEND_SENDER=noreply@vasedomena.cz
python scripts/apply_smtp_config.py
```
Skript nakonfiguruje SMTP (smtp.resend.com:465, user `resend`, pass = API key),
aplikuje české šablony a ovří readback. Klíč se nikam nezapisuje.

### 5. Verifikace

```
python scripts/e2e_auth.py
```
Všechny SKIPy by měly zmizet: veřejná registrace projde bez 429 a ověřovací
e-mail dorazí do disposable schránky v češtině. Zkontrolovat doručitelnost
i do reálné schránky (Seznam/Gmail – spam skóre závisí na reputaci domény,
nové domény startují neutrálně; první týdny posílat konzervativně).

### 6. Rotace vystavených tokenů (bezpečnostní povinnost)

Oba Supabase personal access tokeny z minulých konverzací (`sbp_fc6b…`,
`sbp_fc734…`) byly vloženy do chatu a **musí být zneplatněny**:
https://supabase.com/dashboard/account/tokens → delete u obou.
Pro krok 4 vygenerujte token čerstvý a po hotovém ověření smažte i ten –
jde o one-off operaci, trvale token není potřeba.

## Provozní poznámky

- **Rate limit**: po aktivaci vlastního SMTP pozbývá `rate_limit_email_sent=2`
  smyslu; lze zvýšit přes Management API (doporučeno ~30/hod jako anti-abuse
  strop). Součástí aktivace zatím není – hodnotit podle reálného provozu.
- **Monitoring**: Resend dashboard ukazuje delivery/bounce rates. Bounce >5 %
  nebo complaint >0.1 % = reputační problém, řešit okamžitě.
- **Záloha šablon**: zdrojem pravdy je repo (`supabase/emails/`), ne dashboard.
  Po každé změně `build` + `apply`.
- **CAPTCHA**: signup endpoint zůstává zranitelný vůči bot-registracím
  (hCaptcha integrace v Supabase je připravená, ale vyžaduje hCaptcha účet
  + frontend doplněk; samostatný krok mimo tento dokument).
