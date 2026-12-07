-- 0076: dvě opravy najednou.
--
-- a) sluc_potraviny nepřenášela kategorii – keeper (eshop řádek, typicky
--    'ostatni') po absorpci správně zařazeného OFF losera nechal kategorii
--    umřít s loserem. Stejná třída chyby jako makra v 0074. Fix: kategorie
--    se přebírá z losera, pokud je keeperovo 'ostatni' a loserovo smysluplná.
--
-- b) price_observations je záměrně efemérní (purge maže neobnovené/expirované
--    řádky) – historie cen nikde neexistovala. Nová archivní tabulka
--    price_history + BEFORE DELETE trigger, který kopíruje řádek včetně
--    denormalizovaného názvu a EANu potraviny (přežije i smazání potraviny
--    při merge). Trigger je záměrně bezpodmínečný: archivace nesmí záviset
--    na tom, že každá budoucí delete cesta bude disciplinovaná.

-- ---------- a) kategorie v merge ----------

create or replace function public.sluc_potraviny(keeper uuid, loser uuid)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_prevedeno jsonb := '{}'::jsonb;
  v_n integer;
  v_loser_ean text;
begin
  if keeper = loser then
    raise exception 'keeper a loser jsou stejna potravina';
  end if;
  if not exists (select 1 from foods where id = keeper) then
    raise exception 'keeper % neexistuje', keeper;
  end if;
  if not exists (select 1 from foods where id = loser) then
    raise exception 'loser % neexistuje', loser;
  end if;

  -- loserovo ean si odložit a z řádku ho sundat – jinak by ho nešlo
  -- přenést na keepera přes unique index (loser ještě existuje)
  select ean into v_loser_ean from foods where id = loser;
  if v_loser_ean is not null then
    update foods set ean = null where id = loser;
  end if;

  delete from price_observations po
  using price_observations kp
  where po.food_id = loser and kp.food_id = keeper
    and po.retailer_id is not distinct from kp.retailer_id
    and po.pozorovano_at = kp.pozorovano_at;
  get diagnostics v_n = row_count;
  v_prevedeno := jsonb_set(v_prevedeno, '{price_observations_kolidujici}', to_jsonb(v_n));

  update price_observations set food_id = keeper where food_id = loser;
  get diagnostics v_n = row_count;
  v_prevedeno := jsonb_set(v_prevedeno, '{price_observations}', to_jsonb(v_n));

  update diary_entries set food_id = keeper where food_id = loser;
  get diagnostics v_n = row_count;
  v_prevedeno := jsonb_set(v_prevedeno, '{diary_entries}', to_jsonb(v_n));

  update recipe_ingredients set food_id = keeper where food_id = loser;
  get diagnostics v_n = row_count;
  v_prevedeno := jsonb_set(v_prevedeno, '{recipe_ingredients}', to_jsonb(v_n));

  update shopping_list_items set food_id = keeper where food_id = loser;
  get diagnostics v_n = row_count;
  v_prevedeno := jsonb_set(v_prevedeno, '{shopping_list_items}', to_jsonb(v_n));

  update pantry_items set food_id = keeper where food_id = loser;
  get diagnostics v_n = row_count;
  v_prevedeno := jsonb_set(v_prevedeno, '{pantry_items}', to_jsonb(v_n));

  update pinned_staples set food_id = keeper where food_id = loser;
  get diagnostics v_n = row_count;
  v_prevedeno := jsonb_set(v_prevedeno, '{pinned_staples}', to_jsonb(v_n));

  update foods set
    ean = coalesce(foods.ean, v_loser_ean),
    znacka = coalesce(foods.znacka, l.znacka),
    vlaknina = coalesce(foods.vlaknina, l.vlaknina),
    obrazek = coalesce(foods.obrazek, l.obrazek),
    baleni_g = coalesce(foods.baleni_g, l.baleni_g),
    kategorie = case
      when foods.kategorie = 'ostatni' and l.kategorie is distinct from 'ostatni'
        then l.kategorie
      else foods.kategorie
    end,
    kalorie = case when foods.kalorie > 0 then foods.kalorie else l.kalorie end,
    bilkoviny = case when foods.bilkoviny > 0 then foods.bilkoviny else l.bilkoviny end,
    sacharidy = case when foods.sacharidy > 0 then foods.sacharidy else l.sacharidy end,
    tuky = case when foods.tuky > 0 then foods.tuky else l.tuky end,
    cukry = coalesce(foods.cukry, l.cukry),
    sul = coalesce(foods.sul, l.sul),
    alergeny = case
      when foods.alergeny is null or array_length(foods.alergeny, 1) is null then l.alergeny
      else foods.alergeny
    end
  from (select * from foods where id = loser) l
  where foods.id = keeper;

  delete from foods where id = loser;

  return v_prevedeno;
end;
$$;

revoke execute on function public.sluc_potraviny(uuid, uuid) from public, anon, authenticated;
grant execute on function public.sluc_potraviny(uuid, uuid) to service_role;

-- ---------- b) historie cen ----------

create table if not exists public.price_history (
  id bigint generated always as identity primary key,
  obs_id bigint,
  food_id uuid,          -- záměrně bez FK: potravina může v merge zaniknout
  food_nazev text,       -- denormalizováno, aby historie dávala smysl i potom
  ean text,
  retailer_id uuid,
  cena numeric not null,
  je_sleva boolean,
  platnost_do date,
  zdroj text,
  pozorovano_at timestamptz not null,
  puvodni_cena numeric,
  baleni_g numeric,
  kupi_slug text,
  puvodni_zdroj text,
  podezrele boolean,
  produkt_url text,
  archivovano_at timestamptz not null default now()
);

-- dedupe pojistka: stejné pozorování nesmí v archivu ležet dvakrát
-- (kdyby někdy došlo k re-insertu téže observace)
create unique index if not exists ux_price_history_obs
  on public.price_history (food_id, retailer_id, pozorovano_at)
  where retailer_id is not null;
create unique index if not exists ux_price_history_obs_bez_retailera
  on public.price_history (food_id, pozorovano_at)
  where retailer_id is null;
create index if not exists ix_price_history_food on public.price_history (food_id, pozorovano_at desc);
create index if not exists ix_price_history_ean on public.price_history (ean) where ean is not null;

alter table public.price_history enable row level security;
-- čtení veřejné (ceny jsou veřejná data), zápis jen service role / trigger
create policy price_history_cteni on public.price_history
  for select using (true);

create or replace function public.archivuj_pozorovani() returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.price_history (
    obs_id, food_id, food_nazev, ean, retailer_id, cena, je_sleva,
    platnost_do, zdroj, pozorovano_at, puvodni_cena, baleni_g,
    kupi_slug, puvodni_zdroj, podezrele, produkt_url
  )
  select
    old.id, old.food_id, f.nazev, f.ean, old.retailer_id, old.cena, old.je_sleva,
    old.platnost_do, old.zdroj, old.pozorovano_at, old.puvodni_cena, old.baleni_g,
    old.kupi_slug, old.puvodni_zdroj, old.podezrele, old.produkt_url
  from (select 1) x
  left join public.foods f on f.id = old.food_id
  on conflict do nothing;
  return old;
end;
$$;

drop trigger if exists trg_archivuj_pozorovani on public.price_observations;
create trigger trg_archivuj_pozorovani
  before delete on public.price_observations
  for each row execute function public.archivuj_pozorovani();
