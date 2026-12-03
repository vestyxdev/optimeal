-- 0071: Retry-pool fix pro eshop obohacení.
--
-- Produkty, které nutriční tabulku nezveřejňují (čerstvé ryby, lahůdky…),
-- se nikdy neobohatí – ale bez záznamu pokusu je obohacení zkouší znovu
-- a znovu v každém běhu a žerou dávkové sloty donekonečna (prosinec 2026:
-- drain jen ~200/den místo ~600). Timestamp posledního neúspěšného pokusu
-- je vyřadí z kandidátů na 90 dní – pak znovu, eshopy data občas doplňují.

alter table public.foods
  add column if not exists bez_nutric_at timestamptz;

comment on column public.foods.bez_nutric_at is
  'Kdy obohacení naposledy zjistilo, že eshop nutriční data nemá. Kandidáti na obohacení = null nebo starší 90 dní.';

-- PostgREST schema cache refresh (jinak nový sloupec nevidí do restartu)
select pg_notify('pgrst', 'reload schema');
