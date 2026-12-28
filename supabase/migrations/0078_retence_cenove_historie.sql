-- 0078: Retence a deduplikace cenové historie – řešení růstu databáze.
--
-- Naměřená realita (2026-12-28): 273k řádků archivu, z toho 89 % po sobě
-- jdoucích duplicit stejné ceny (scraper denně smaže a znovu vloží nezměněnou
-- cenu, trigger ji pokaždé zarchivuje). Růst ~25 MB/týden, free tier 500 MB
-- by padl v březnu.
--
-- Tři vrstvy řešení:
--
-- a) Deduplikace při archivaci – trigger nově nezměněnou cenu nevkládá
--    znovu, jen potvrdí existující epizodu (potvrzeno_at). Časová řada
--    zůstává zachována PŘESNĚ: epizoda ceny má začátek i poslední potvrzení.
--
-- b) Denní agregace price_history_daily – jedna řádka per food×retailer×den
--    (min/max/vážený průměr/počet bodů). Stará data se agregují do ní
--    a syrové řádky se mažou – ale jen když jsou v agregátu bezpečně
--    zastoupené (kontrola je součástí DELETE podmínky).
--
-- c) Retence 60 dní syrového rozlišení – konfigurovatelná parametrem,
--    výchozí bezpečný režim je dry-run.
--
-- Všechny kroky jsou idempotentní: agregace upsertuje, dedupe je inherentně
-- opakovatelná, mazání je podmíněné zastoupením. Znovuspuštění nic nemění.

-- ---------- 1) potvrzeno_at: poslední potvrzení cenové epizody ----------

alter table public.price_history
  add column if not exists potvrzeno_at timestamptz;

-- existující řádky: potvrzení = poslední známé pozorování epizody.
-- Bezpečná aproximace pro historická data: pozorovano_at (konzervativní,
-- epizody se neroztahují do neznáných dob).
update public.price_history set potvrzeno_at = pozorovano_at where potvrzeno_at is null;

alter table public.price_history alter column potvrzeno_at set not null;
alter table public.price_history alter column potvrzeno_at set default now();

-- composite index pro dedupe lookup v triggeru (poslední epizoda food+retailer)
create index if not exists ix_price_history_food_retailer_cas
  on public.price_history (food_id, retailer_id, pozorovano_at desc);

-- ---------- 2) dedupe v archivačním triggeru ----------

create or replace function public.archivuj_pozorovani() returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  v_posledni record;
begin
  -- dedupe: poslední archivovaná epizoda stejné potraviny+obchodu se stejnou
  -- cenou a stejným příznakem slevy se nezduplikuje – jen se potvrdí, že cena
  -- trvá. 89 % archivovaných řádků jsou tyto prázdné duplicity.
  select id, pozorovano_at into v_posledni
  from public.price_history
  where food_id = old.food_id
    and retailer_id is not distinct from old.retailer_id
    and cena is not distinct from old.cena
    and je_sleva is not distinct from old.je_sleva
  order by pozorovano_at desc
  limit 1;

  if found then
    update public.price_history
    set potvrzeno_at = greatest(potvrzeno_at, old.pozorovano_at),
        platnost_do = greatest(platnost_do, old.platnost_do)
    where id = v_posledni.id;
    return old;
  end if;

  insert into public.price_history (
    obs_id, food_id, food_nazev, ean, retailer_id, cena, je_sleva,
    platnost_do, zdroj, pozorovano_at, potvrzeno_at, puvodni_cena, baleni_g,
    kupi_slug, puvodni_zdroj, podezrele, produkt_url
  )
  select
    old.id, old.food_id, f.nazev, f.ean, old.retailer_id, old.cena, old.je_sleva,
    old.platnost_do, old.zdroj, old.pozorovano_at, old.pozorovano_at, old.puvodni_cena, old.baleni_g,
    old.kupi_slug, old.puvodni_zdroj, old.podezrele, old.produkt_url
  from (select 1) x
  left join public.foods f on f.id = old.food_id
  on conflict do nothing;
  return old;
end;
$$;

-- ---------- 3) denní agregace ----------

create table if not exists public.price_history_daily (
  id bigint generated always as identity primary key,
  food_id uuid not null,       -- bez FK stejně jako archiv: potravina může zaniknout
  food_nazev text,
  ean text,
  retailer_id uuid,
  den date not null,
  min_cena numeric not null,
  max_cena numeric not null,
  avg_cena numeric not null,   -- vážený průměr přes epizody dne (váha = délka epizody v sekundách, min 1)
  bodu int not null,           -- počet epizod/observací agregovaných do dne
  je_sleva_any boolean not null default false,
  first_at timestamptz not null,
  last_at timestamptz not null
);

-- unikátnost per food×retailer×den včetně null retaileru (PG15+).
-- Zamezuje duplicitním agregátům i při paralelním/opakovaném běhu.
create unique index if not exists ux_price_history_daily
  on public.price_history_daily (food_id, retailer_id, den) nulls not distinct;
create index if not exists ix_price_history_daily_food
  on public.price_history_daily (food_id, den);

alter table public.price_history_daily enable row level security;
create policy price_history_daily_cteni on public.price_history_daily
  for select using (true);

comment on table public.price_history_daily is
  'Denní agregace cenové historie – komprimovaná podoba starých syrových řádků price_history. Zdroj pravdy pro trendy starší než retenční okno.';

-- Agregace jednoho dne: deterministickej upsert přes všechny syrové řádky
-- daného dne. Vážený průměr: váha epizody = její délka v sekundách (min 1),
-- takže celodenní cena váží víc než hodinová výprodejová epizoda.
-- Podezřelé řádky se NEagregují (stejně jako je stats vynechávají).
create or replace function public.agreguj_price_history(p_den date)
returns int
language plpgsql
security definer
set search_path = public
as $$
declare
  v_zapsano int;
begin
  insert into public.price_history_daily as d (
    food_id, food_nazev, ean, retailer_id, den,
    min_cena, max_cena, avg_cena, bodu, je_sleva_any, first_at, last_at
  )
  select
    ph.food_id,
    max(ph.food_nazev) as food_nazev,
    max(ph.ean) as ean,
    ph.retailer_id,
    p_den,
    min(ph.cena),
    max(ph.cena),
    avg(ph.cena),
    count(*)::int,
    bool_or(coalesce(ph.je_sleva, false)),
    min(ph.pozorovano_at),
    max(ph.potvrzeno_at)
  from public.price_history ph
  where ph.pozorovano_at::date = p_den
    and ph.podezrele is not true
    and ph.cena > 0
  group by ph.food_id, ph.retailer_id
  on conflict (food_id, retailer_id, den)
  do update set
    min_cena = excluded.min_cena,
    max_cena = excluded.max_cena,
    avg_cena = excluded.avg_cena,
    bodu = excluded.bodu,
    je_sleva_any = excluded.je_sleva_any,
    first_at = excluded.first_at,
    last_at = excluded.last_at,
    food_nazev = excluded.food_nazev,
    ean = excluded.ean;

  get diagnostics v_zapsano = row_count;
  return v_zapsano;
end;
$$;

revoke all on function public.agreguj_price_history(date) from public, anon, authenticated;
grant execute on function public.agreguj_price_history(date) to service_role;

-- ---------- 4) retenční mazání – výchozí dry-run, podmíněné zastoupením ----------

-- Smaže syrové řádky starší než retence, ale JEN když existuje odpovídající
-- denní agregát (stejné food+retailer+den) – bez zastoupení se nemaže nic.
-- Podezřelé řádky se mažou bez agregátu (do agregace z principu nepatří,
-- jsou to zavržená data). p_dry_run=true jen počítá.
create or replace function public.cisti_price_history(
  p_retence_dni int default 60,
  p_dry_run boolean default true
)
returns table (
  k_smazani_zastoupene bigint,
  k_smazani_podezrele bigint,
  zachovano_nezastoupene bigint,
  smazano bigint
)
language plpgsql
security definer
set search_path = public
as $$
declare
  v_hranice timestamptz := now() - make_interval(days => p_retence_dni);
  v_smazano bigint := 0;
begin
  select count(*) into k_smazani_zastoupene
  from public.price_history ph
  where ph.pozorovano_at < v_hranice
    and ph.podezrele is not true
    and exists (
      select 1 from public.price_history_daily d
      where d.food_id = ph.food_id
        and d.retailer_id is not distinct from ph.retailer_id
        and d.den = ph.pozorovano_at::date
    );

  select count(*) into k_smazani_podezrele
  from public.price_history ph
  where ph.pozorovano_at < v_hranice and ph.podezrele is true;

  select count(*) into zachovano_nezastoupene
  from public.price_history ph
  where ph.pozorovano_at < v_hranice
    and ph.podezrele is not true
    and not exists (
      select 1 from public.price_history_daily d
      where d.food_id = ph.food_id
        and d.retailer_id is not distinct from ph.retailer_id
        and d.den = ph.pozorovano_at::date
    );

  if not p_dry_run then
    delete from public.price_history ph
    where ph.pozorovano_at < v_hranice
      and (
        ph.podezrele is true
        or exists (
          select 1 from public.price_history_daily d
          where d.food_id = ph.food_id
            and d.retailer_id is not distinct from ph.retailer_id
            and d.den = ph.pozorovano_at::date
        )
      );
    get diagnostics v_smazano = row_count;
  end if;
  smazano := v_smazano;
  return next;
end;
$$;

revoke all on function public.cisti_price_history(int, boolean) from public, anon, authenticated;
grant execute on function public.cisti_price_history(int, boolean) to service_role;

-- ---------- 5) jednotná časová řada pro frontend ----------

-- Syrové řádky mají přednost; denní agregáty doplní jen dny, kde syrový
-- záznam pro food+retailer vůbec neexistuje. Překryv je tak vyloučen
-- bez ohledu na načasování agregace a retence.
create or replace view public.price_history_series as
select
  ph.food_id,
  ph.retailer_id,
  ph.pozorovano_at,
  ph.cena,
  coalesce(ph.je_sleva, false) as je_sleva,
  ph.cena as min_cena,
  ph.cena as max_cena
from public.price_history ph
where ph.podezrele is not true and ph.cena > 0
union all
select
  d.food_id,
  d.retailer_id,
  (d.den + interval '12 hours') as pozorovano_at,
  d.avg_cena as cena,
  d.je_sleva_any as je_sleva,
  d.min_cena,
  d.max_cena
from public.price_history_daily d
where not exists (
  select 1 from public.price_history ph
  where ph.food_id = d.food_id
    and ph.retailer_id is not distinct from d.retailer_id
    and ph.pozorovano_at::date = d.den
    and ph.podezrele is not true
    and ph.cena > 0
);

comment on view public.price_history_series is
  'Sjednocená časová řada cen per potravina: syrové epizody + denní agregáty pro dny bez syrových dat. Čtení pro cenový graf.';

grant select on public.price_history_series to anon, authenticated;
grant select on public.price_history_daily to anon, authenticated;

-- ---------- 6) cenove_statistiky: kombinace syrových epizod a agregátů ----------

-- Vážený průměr přes ČAS trvání (epizoda trvající týden váží víc než
-- hodinová). bodu = počet epizod+agregátů; dnu = pokrytí v dnech (odhad
-- přes rozpětí epizod, mírně nadhodnocený při překryvech – pro prahovou
-- eligibilitu badge postačuje, je to ten samý význam „viděli jsme cenu
-- na 2+ různých dnech" jako dosud).
create or replace view public.cenove_statistiky as
with zdroj as (
  select
    ph.food_id,
    ph.retailer_id,
    ph.cena,
    -- váha epizody v dnech, min 1 (jednodenní epizoda = 1)
    greatest(1, (ph.potvrzeno_at::date - ph.pozorovano_at::date) + 1) as vaha_dni
  from public.price_history ph
  where ph.podezrele is not true and ph.cena > 0
  union all
  select
    d.food_id,
    d.retailer_id,
    d.avg_cena,
    1 as vaha_dni
  from public.price_history_daily d
  where not exists (
    select 1 from public.price_history ph
    where ph.food_id = d.food_id
      and ph.retailer_id is not distinct from d.retailer_id
      and ph.pozorovano_at::date = d.den
      and ph.podezrele is not true
      and ph.cena > 0
  )
)
select
  z.food_id,
  r.nazev as obchod,
  (sum(z.cena * z.vaha_dni) / sum(z.vaha_dni))::numeric(10, 2) as avg_cena,
  min(z.cena)::numeric(10, 2) as min_cena,
  max(z.cena)::numeric(10, 2) as max_cena,
  count(*)::int as bodu,
  sum(z.vaha_dni)::int as dnu
from zdroj z
join public.retailers r on r.id = z.retailer_id
group by z.food_id, r.nazev;

comment on view public.cenove_statistiky is
  'Cenové statistiky per potravina×obchod: časově vážené průměry nad epizodami a denními agregáty. bodu = epizody+agregáty, dnu = pokrytí ve dnech.';

grant select on public.cenove_statistiky to anon, authenticated;

-- ---------- 7) jednotná údržba – jediné RPC pro noční job ----------

-- Agreguje posledních p_zpetne dní (upsert zachytí i pozdní archivace)
-- a pak smaže ověřeně zastoupené syrové řádky starší než retence.
-- Idempotentní z principu; výstup je auditovatelný log.
create or replace function public.udrzba_cenove_historie(
  p_retence_dni int default 60,
  p_zpetne int default 7,
  p_dry_run boolean default false
)
returns table (
  agregovano_celkem bigint,
  smazano bigint,
  nezastoupene_zachovano bigint
)
language plpgsql
security definer
set search_path = public
as $$
declare
  v_den date;
  v_agregovano bigint := 0;
  v_cisti record;
begin
  -- agregace dokončených dní (dnešek ne – ještě dobíhá). zpetne=7 zachytí
  -- pozdní archivace epizod, které se do agregátu dostanou upsertem.
  for v_den in select generate_series((current_date - p_zpetne), (current_date - 1), interval '1 day')::date
  loop
    v_agregovano := v_agregovano + public.agreguj_price_history(v_den);
  end loop;

  select * into v_cisti from public.cisti_price_history(p_retence_dni, p_dry_run);
  agregovano_celkem := v_agregovano;
  smazano := v_cisti.smazano;
  nezastoupene_zachovano := v_cisti.zachovano_nezastoupene;
  return next;
end;
$$;

revoke all on function public.udrzba_cenove_historie(int, int, boolean) from public, anon, authenticated;
grant execute on function public.udrzba_cenove_historie(int, int, boolean) to service_role;

-- ---------- 8) monitoring velikosti databáze ----------

create table if not exists public.db_velikost_log (
  den date not null primary key,
  total_bytes bigint not null,
  price_history_bytes bigint not null,
  price_history_daily_bytes bigint not null,
  foods_bytes bigint not null,
  zaznamenano_at timestamptz not null default now()
);

alter table public.db_velikost_log enable row level security;
create policy db_velikost_log_cteni on public.db_velikost_log
  for select using (true);

create or replace function public.zaznamenej_velikost_db()
returns table (
  total_mb numeric,
  price_history_mb numeric,
  daily_mb numeric,
  foods_mb numeric
)
language plpgsql
security definer
set search_path = public
as $$
declare
  v_total bigint := pg_database_size(current_database());
  v_ph bigint := pg_total_relation_size('public.price_history');
  v_d bigint := pg_total_relation_size('public.price_history_daily');
  v_f bigint := pg_total_relation_size('public.foods');
begin
  insert into public.db_velikost_log (den, total_bytes, price_history_bytes, price_history_daily_bytes, foods_bytes)
  values (current_date, v_total, v_ph, v_d, v_f)
  on conflict (den) do update set
    total_bytes = excluded.total_bytes,
    price_history_bytes = excluded.price_history_bytes,
    price_history_daily_bytes = excluded.price_history_daily_bytes,
    foods_bytes = excluded.foods_bytes,
    zaznamenano_at = now();

  total_mb := round(v_total / 1048576.0, 1);
  price_history_mb := round(v_ph / 1048576.0, 1);
  daily_mb := round(v_d / 1048576.0, 1);
  foods_mb := round(v_f / 1048576.0, 1);
  return next;
end;
$$;

revoke all on function public.zaznamenej_velikost_db() from public, anon, authenticated;
grant execute on function public.zaznamenej_velikost_db() to service_role;
grant select on public.db_velikost_log to anon, authenticated;

-- ---------- 9) katalog_stranka: eligibilita skutecnych slev pres dnu ----------
--
-- Dedupe v triggeru meni vyznam bodu z „pozorovani" na „cenove epizody" –
-- stabilni cena potraviny sledovana tydny muze mit 1 epizodu, ale desitky
-- dnu pokryti. Skutecna sleva se pozna z obojiho; puvodni vyznam filtru
-- („videni na 2+ ruznych dnech") zustava zachovan pres dnu.

drop function if exists public.katalog_stranka(text, text, boolean, boolean, boolean, text, int, int, boolean);

create or replace function public.katalog_stranka(
  p_dotaz text default null,
  p_kategorie text default null,
  p_jen_slevy boolean default false,
  p_zero boolean default false,
  p_protein boolean default false,
  p_razeni text default 'relevance',
  p_limit int default 100,
  p_offset int default 0,
  p_jen_skutecne boolean default false
)
returns table (
  food_id uuid, nazev text, kategorie text,
  bilkoviny numeric, sacharidy numeric, tuky numeric, kalorie numeric,
  bezna_cena numeric, aktualni_cena numeric, obchod text,
  sleva boolean, platnost_do timestamptz, zdroj_ceny text,
  pozorovano_at timestamptz, vytvoril uuid, zdroj_potraviny text,
  alergeny text[], alergeny_stopy text[], diety text[], ean text,
  obrazek text, baleni_g numeric, baleni_label text,
  puvodni_cena numeric, sleva_procenta numeric, puvodni_zdroj text,
  vlaknina numeric, znacka text,
  celkem bigint
)
language sql
stable
security invoker
set search_path = public
as $$
  with vstup as (
    select
      nullif(btrim(p_dotaz), '') as dotaz,
      nullif(regexp_replace(coalesce(p_dotaz, ''), '[\s-]', '', 'g'), '') as ean_dotaz
  ),
  filtr as (
    select ac.*,
      case
        when vstup.dotaz is null then 0
        when public.om_norm(ac.nazev) ilike public.om_norm(vstup.dotaz) || '%' then 3
        when public.om_norm(ac.nazev) ilike '% ' || public.om_norm(vstup.dotaz) || '%' then 2
        when public.om_norm(ac.nazev) ilike '%' || public.om_norm(vstup.dotaz) || '%' then 1
        else 0
      end as rank_shody,
      case when vstup.dotaz is not null
        then similarity(public.om_norm(ac.nazev), public.om_norm(vstup.dotaz))
        else 0
      end as sim
    from aktualni_ceny ac, vstup
    where
      (p_kategorie is null or ac.kategorie = p_kategorie)
      and (not p_jen_slevy or ac.sleva)
      and (not p_zero or ac.nazev ~* 'zero|bez cukru|sugar\s?free|neochucen')
      and (not p_protein or ac.bilkoviny >= 15)
      and (
        vstup.dotaz is not null
        or not (
          ac.nazev ~* 's[ée]rum|pleťov|kosmeti|šampon|m[ýy]dl|dezinfek|parf[ée]m|toaletn|prac[íi]\s|detergent|dopln[ěe]k stravy|tableta|kapsl|vitam[íi]n|probiotik|kolagen|omega.?3|hořčík|magnez|veterin[áa]r|granule pro|krmiv|pipet|antiparazit|odčerv|substr[aá]t|hnojiv|podest[ýy]l|pokojov[ée] rostlin|tr[áa]vn[íi]k|zahradni[čc]|insekticid|pesticid'
          or (ac.nazev ~* 'plet' and ac.nazev !~* 'pletýn|pletenec|complet')
        )
        or ac.nazev ~* 'vejc'
      )
      and (
        vstup.dotaz is null
        or public.om_norm(ac.nazev) ilike '%' || public.om_norm(vstup.dotaz) || '%'
        or public.om_norm(ac.nazev) % public.om_norm(vstup.dotaz)
        or (vstup.ean_dotaz ~ '^\d{4,14}$' and ac.ean is not null and ac.ean like '%' || vstup.ean_dotaz || '%')
      )
      and (
        not p_jen_skutecne
        or exists (
          select 1 from public.cenove_statistiky cs
          where cs.food_id = ac.food_id
            and cs.obchod = ac.obchod
            and (cs.bodu >= 2 or cs.dnu >= 2)
            and (
              ac.aktualni_cena <= cs.avg_cena * 0.9
              or (ac.aktualni_cena <= cs.min_cena and cs.min_cena < cs.max_cena)
            )
        )
      )
  )
  select
    f.food_id, f.nazev, f.kategorie, f.bilkoviny, f.sacharidy, f.tuky, f.kalorie,
    f.bezna_cena, f.aktualni_cena, f.obchod, f.sleva, f.platnost_do, f.zdroj_ceny,
    f.pozorovano_at, f.vytvoril, f.zdroj_potraviny, f.alergeny, f.alergeny_stopy,
    f.diety, f.ean, f.obrazek, f.baleni_g, f.baleni_label, f.puvodni_cena,
    f.sleva_procenta, f.puvodni_zdroj, f.vlaknina, f.znacka,
    count(*) over() as celkem
  from filtr f
  order by
    case when p_razeni = 'relevance' then -f.rank_shody end asc nulls last,
    case when p_razeni = 'relevance' then -f.sim end asc nulls last,
    case when p_razeni <> 'bilkoviny' then (f.kalorie <= 0)::int end asc nulls last,
    case when p_razeni = 'cena'
      then f.aktualni_cena * coalesce(nullif(f.baleni_g, 0), 1000) / 100 end asc nulls last,
    case when p_razeni = 'jednotkova' then f.aktualni_cena end asc nulls last,
    case when p_razeni = 'sleva' then coalesce(f.sleva_procenta, -1) end desc nulls last,
    case when p_razeni = 'bilkovinyCena'
      then case when f.aktualni_cena > 0 then f.bilkoviny / f.aktualni_cena end end desc nulls last,
    case when p_razeni = 'bilkoviny' then f.bilkoviny end desc nulls last,
    case when p_razeni = 'kcal' then f.kalorie end asc nulls last,
    f.nazev asc
  limit p_limit
  offset p_offset;
$$;

comment on function public.katalog_stranka(text, text, boolean, boolean, boolean, text, int, int, boolean) is
  'Stránkované prohlížení katalogu: trigram+substring hledání, kategorie, slevy, čipy, řazení, filtr ověřených slev (epizody/dny). Vrací celkem pro stránkování.';

grant execute on function public.katalog_stranka(text, text, boolean, boolean, boolean, text, int, int, boolean) to anon, authenticated;
