-- Dedicated synthetic-data table for explicitly guarded non-production checks.
-- It has no FK or data path into patient records and is protected by RLS.
CREATE TABLE public.zendoc_persistence_verification (
    owner_id bigint NOT NULL,
    run_id text NOT NULL,
    test_key text NOT NULL,
    test_value text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, test_key)
);
ALTER TABLE public.zendoc_persistence_verification ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.zendoc_persistence_verification FORCE ROW LEVEL SECURITY;
CREATE POLICY zendoc_persistence_verification_owner
    ON public.zendoc_persistence_verification
    FOR ALL TO zendoc_runtime
    USING (owner_id = zendoc_private.current_actor_id())
    WITH CHECK (owner_id = zendoc_private.current_actor_id());
GRANT SELECT, INSERT, UPDATE, DELETE ON public.zendoc_persistence_verification TO zendoc_runtime;
