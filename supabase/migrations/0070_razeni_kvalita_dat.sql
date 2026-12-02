-- 0070: Kvalita dat v řazení katalogu a hledání.
--
-- Dva problémy po explozi katalogu (15,7k potravin, ~6,4k bez nutric):
--
-- 1) katalog_stranga řazení 'kcal' (Nejnižší kcal/100 g): kalorie=0 znamená
--    NEZNÁMO (neobohacené SKU), ne nula – ale vzestupné řazení je dávalo
--    první, jako by šlo o dietní produkty. Stráví se nakonec.
-- 2) hledej_potraviny: trigramová podobnost je jediný signál kvality řazení –
--    neobohacené SKU (kalorie=0) soupeří s kompletními potravinami rovnocenně.
--    Měkká penalizace ×0.85: přesný zásah neobohacené položky pořád najdeš,
--    ale kompletní potravina vypadává dřív při podobné shodě.

create or replace function public.hledej_potraviny(dotaz text, max_vysledku int default 30)
returns table (
  food_id uuid,
  nazev text,
  kategorie text,
  kalorie numeric,
  bilkoviny numeric,
  sacharidy numeric,
  tuky numeric,
  vlaknina numeric,
  znacka text,
  baleni_g numeric,
  baleni_label text,
  ean text,
  podobnost real
)
language sql stable security invoker set search_path = public as $$
  select
    f.id, f.nazev, f.kategorie, f.kalorie, f.bilkoviny, f.sacharidy, f.tuky,
    f.vlaknina, f.znacka, f.baleni_g, f.baleni_label, f.ean,
    similarity(public.om_norm(f.nazev), public.om_norm(dotaz)) as podobnost
  from public.foods f
  where f.schvaleno
    and length(trim(dotaz)) >= 2
    and (
      public.om_norm(f.nazev) % public.om_norm(dotaz)
      or public.om_norm(f.nazev) like '%' || public.om_norm(dotaz) || '%'
    )
  order by
    -- prefix shoda > podobnost (měkká penalizace řádků bez nutric) > abeceda
    (public.om_norm(f.nazev) like public.om_norm(dotaz) || '%') desc,
    similarity(public.om_norm(f.nazev), public.om_norm(dotaz))
      * case when f.kalorie > 0 then 1.0 else 0.85 end desc,
    f.nazev
  limit greatest(1, least(max_vysledku, 100))
$$;

revoke all on function public.hledej_potraviny(text, int) from public;
grant execute on function public.hledej_potraviny(text, int) to anon, authenticated;

comment on function public.hledej_potraviny(text, int) is
  'Trigramový fulltext hledání potravin – diakritika-insenzitivní (unaccent+lower), prefix shody první, měkká penalizace řádků bez nutric.';

create or replace function public.katalog_stranka(
  p_dotaz text default null,
  p_kategorie text default null,
  p_jen_slevy boolean default false,
  p_zero boolean default false,
  p_protein boolean default false,
  p_razeni text default 'relevance',
  p_limit int default 100,
  p_offset int default 0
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
        -- při hledání je záměr uživatele důležitější než heuristika
        vstup.dotaz is not null
        -- procházení bez dotazu: nepotraviny (drogerie/kosmetika z feedů)
        -- schovat, kromě vejce s omega-3. PG regex nemá lookahead –
        -- plet(?!ýn) řeší samostatná větev; výjimky complet/pletenec
        -- vrací celozrnné výrobky a pečivo, které „plet" chytá omylem.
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
    -- relevance při hledání: rank shody, pak trigramová podobnost
    case when p_razeni = 'relevance' then -f.rank_shody end asc nulls last,
    case when p_razeni = 'relevance' then -f.sim end asc nulls last,
    -- potraviny bez nutric nakonec. Kalorie=0 je NEZNÁMO, ne nula – platí
    -- i pro řazení 'kcal', kde by se jinak neobohacené SKU tvářily jako
    -- dietní produkty s nulovou energií.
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

comment on function public.katalog_stranka is
  'Stránkované prohlížení katalogu: trigram+substring hledání, kategorie, slevy, čipy, řazení. Vrací celkem pro stránkování.';

grant execute on function public.katalog_stranka(text, text, boolean, boolean, boolean, text, int, int) to anon, authenticated;
