-- 0077: Cenová inteligence nad price_history – statistiky pro badge
-- „skutečná sleva / nejnižší cena / běžná cena (fake sleva) / zdražení"
-- a server-side filtr „Pouze skutečné slevy" v katalogu.
--
-- a) cenove_statistiky: agregace price_history per (food_id, obchod).
--    Obchod jako JMÉNO – aktualni_ceny nese obchod jménem a frontend
--    tak nemusí řešit mapování id. price_history je archivní tabulka
--    (trigger z 0076), pozorování z ní jsou kompletní zdroj pravdy.
--
-- b) katalog_stranka: nový parametr p_jen_skutecne – jen řádky, jejichž
--    aktuální cena je aspoň 10 % pod historickým průměrem daného obchodu
--    NEBO je historickým minimem (a min < max, jinak je minimum prázdný
--    výrok). Vyžaduje bodu >= 2 – jediný záznam není signál.
--
-- Výkon: agregace 50k řádků je pro PG triviální (~ms), join přes
-- ix_price_history_food; stats CTE se materializuje jednou na dotaz.

create or replace view public.cenove_statistiky as
select
  ph.food_id,
  r.nazev as obchod,
  avg(ph.cena)::numeric(10, 2) as avg_cena,
  min(ph.cena)::numeric(10, 2) as min_cena,
  max(ph.cena)::numeric(10, 2) as max_cena,
  count(*)::int as bodu
from public.price_history ph
join public.retailers r on r.id = ph.retailer_id
where ph.cena > 0
  and ph.podezrele is not true
group by ph.food_id, r.nazev;

comment on view public.cenove_statistiky is
  'Historické cenové statistiky per (potravina, obchod-jméno) z archivu price_history – zdroj pro badge ověření slev.';

-- čtení veřejné (ceny jsou veřejná data, stejně jako aktualni_ceny)
grant select on public.cenove_statistiky to anon, authenticated;

drop function if exists public.katalog_stranka(text, text, boolean, boolean, boolean, text, int, int);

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
            and cs.bodu >= 2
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
  'Stránkované prohlížení katalogu: trigram+substring hledání, kategorie, slevy, čipy, řazení, filtr ověřených slev. Vrací celkem pro stránkování.';

-- create or replace se stejnou signaturou nepřepíše při přidání parametru –
-- stará 8-parametr varianta by zůstala viset jako overload. Všechny parametry
-- mají default, takže 9-param forma obsluhuje i staré volání; starou zahodit,
-- ať v databázi neexistují dvě verze pravdy najednou.
grant execute on function public.katalog_stranka(text, text, boolean, boolean, boolean, text, int, int, boolean) to anon, authenticated;
