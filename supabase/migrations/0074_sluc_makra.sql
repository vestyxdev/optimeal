-- 0074: sluc_potraviny doplní i nutriční hodnoty z losera.
--
-- Původní verze (0066) přenášela jen ean/značku/vlákninu/obrázek/balení/
-- alergeny. Po EAN-backfillu eshopových řádků by exact-EAN merge mohl
-- zvolit jako keepera eshop řádek bez makr a OFF nutriky by zanikly
-- s loserem. Zdvojná ochrana: dedupe scoring preferuje řádek s makry
-- (+5) a merge funkce sama zkopíruje makra, když je keeper nemá.
-- Makra jsou NOT NULL s default 0 – coalesce nefunguje, proto case when.

create or replace function public.sluc_potraviny(keeper uuid, loser uuid)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_prevedeno jsonb := '{}'::jsonb;
  v_n integer;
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
    ean = coalesce(foods.ean, l.ean),
    znacka = coalesce(foods.znacka, l.znacka),
    vlaknina = coalesce(foods.vlaknina, l.vlaknina),
    obrazek = coalesce(foods.obrazek, l.obrazek),
    baleni_g = coalesce(foods.baleni_g, l.baleni_g),
    -- nutriky: keeperovy nulové/prázdné hodnoty přepiš loserovými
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
