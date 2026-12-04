-- 0073: rozšíření taxonomie kategorií o 3 nové hodnoty.
--
-- Po bulk importu (91k potravin) sedělo 47k řádků v 'ostatni' – ne protože
-- by nešly zařadit, ale protože 7-bucket taxonomie počítala jen se základními
-- surovinami. Reálná distribuce OFF tagů ukázala tři velké hmoty:
--   sladkosti_snacky  – čokolády, bonbony, chipsy, zmrzlina, tyčinky (~12k)
--   omacky_prisady    – omáčky, pomazánky, oleje, sladidla, koření (~7k)
--   hotova_jidla      – pizzy, mražená jídla, ready meals, polévky (~4k)
-- Meal-plán generátor je ignoruje (nejsou to suroviny do jídel), což je
-- správné chování; jde o katalogové/prohledávací kategorie.

alter table public.foods drop constraint if exists foods_kategorie_check;

alter table public.foods add constraint foods_kategorie_check check (
  kategorie = any (array[
    'maso_ryby', 'mlecne_vyrobky', 'ovoce_zelenina', 'peckoviny_obily',
    'suchary_testoviny', 'napoje', 'ostatni',
    'sladkosti_snacky', 'omacky_prisady', 'hotova_jidla'
  ]::text[])
);

select pg_notify('pgrst', 'reload schema');
