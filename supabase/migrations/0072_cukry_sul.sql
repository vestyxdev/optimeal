-- 0072: cukry + sůl – bulk import z OFF dumpu je vytěžuje, dosud se ztrácela.
--
-- Sloupce jsou nullable: staré řádky i eshop obohacení je nevyplňují,
-- částečná data jsou lepší než žádná. Frontend je zatím nezobrazuje –
-- případné UI je separátní práce, schéma je připraveno.

alter table public.foods
  add column if not exists cukry numeric,
  add column if not exists sul numeric;

comment on column public.foods.cukry is 'Cukry g/100 g (z OFF bulk importu; null = neznámo).';
comment on column public.foods.sul is 'Sůl g/100 g (z OFF bulk importu; null = neznámo).';

select pg_notify('pgrst', 'reload schema');
