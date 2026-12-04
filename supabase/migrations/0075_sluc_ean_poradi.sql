-- 0075: sluc_potraviny – oprava pořadí přenosu EAN.
--
-- ux_foods_ean je unique index: loserův EAN nešlo zkopírovat na keepera,
-- protože v okamžiku UPDATE ještě loser existoval → duplicate key (23505).
-- Projevilo se při prvním merge runu (3 ze 4 párů chybou). Fix: loserovo
-- ean vynulovat před hlavním UPDATE; hodnotu držíme v proměnné.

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
