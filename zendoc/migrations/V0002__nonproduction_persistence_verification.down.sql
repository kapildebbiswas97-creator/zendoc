-- This table is introduced solely for synthetic non-production verification.
-- No application tables or records are referenced or removed.
DO $rollback$
BEGIN
    IF EXISTS (SELECT 1 FROM public.zendoc_persistence_verification) THEN
        RAISE EXCEPTION 'refusing rollback: verification rows exist';
    END IF;
END
$rollback$;
DROP TABLE public.zendoc_persistence_verification;
