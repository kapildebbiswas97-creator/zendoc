DO $block$
BEGIN
    IF to_regclass('public.direct_upload_intents') IS NOT NULL
       AND EXISTS (SELECT 1 FROM public.direct_upload_intents) THEN
        RAISE EXCEPTION 'refusing rollback: direct upload intent rows exist';
    END IF;
    IF to_regclass('public.diagnostic_bookings') IS NOT NULL THEN
        IF EXISTS (SELECT 1 FROM public.diagnostic_bookings WHERE appointment_id IS NOT NULL OR consultation_id IS NOT NULL) THEN
            RAISE EXCEPTION 'refusing rollback: diagnostic appointment or consultation links exist';
        END IF;
    END IF;
END
$block$;

DROP TABLE IF EXISTS public.direct_upload_intents;
DROP INDEX IF EXISTS public.idx_direct_upload_owner_status;
ALTER TABLE public.diagnostic_bookings DROP COLUMN IF EXISTS appointment_id;
ALTER TABLE public.diagnostic_bookings DROP COLUMN IF EXISTS consultation_id;
