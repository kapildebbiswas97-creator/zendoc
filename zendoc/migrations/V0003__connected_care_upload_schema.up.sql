-- Schema-only on an empty reviewed bootstrap; an existing table/column is a
-- catalog mismatch and must be inventoried instead of accepted silently.
DO $block$
BEGIN
    IF to_regclass('public.diagnostic_bookings') IS NULL THEN
        RAISE EXCEPTION 'diagnostic_bookings must be created by the reviewed healthcare schema migration first';
    END IF;
END
$block$;

ALTER TABLE public.diagnostic_bookings
    ADD COLUMN appointment_id bigint REFERENCES public.appointments(id) ON DELETE SET NULL,
    ADD COLUMN consultation_id bigint REFERENCES public.consultation_requests(id) ON DELETE SET NULL;

CREATE TABLE public.direct_upload_intents (
    id text PRIMARY KEY,
    owner_id bigint NOT NULL,
    purpose text NOT NULL,
    pathname text NOT NULL UNIQUE,
    original_filename text NOT NULL,
    mime_type text NOT NULL,
    expected_size_bytes bigint NOT NULL,
    maximum_size_bytes bigint NOT NULL,
    target_id bigint,
    conversation_id bigint,
    status text NOT NULL DEFAULT 'pending',
    expires_at text NOT NULL,
    created_at text NOT NULL,
    completed_at text,
    processing_lease_until text,
    cleanup_attempts integer NOT NULL DEFAULT 0,
    cleanup_next_attempt_at text,
    cleanup_final_status text,
    cleanup_lease_until text,
    cleanup_object_done integer NOT NULL DEFAULT 0,
    cleanup_lock_done integer NOT NULL DEFAULT 0
);
CREATE INDEX idx_direct_upload_owner_status
    ON public.direct_upload_intents(owner_id,status,expires_at);
