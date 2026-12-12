-- Dedicated synthetic-data table for explicitly guarded non-production checks.
-- No RLS is enabled here. Actor identity and per-table tenant policies must be
-- reviewed and database-tested before any RLS flag is applied.
CREATE TABLE public.zendoc_persistence_verification (
    owner_id bigint NOT NULL,
    run_id text NOT NULL,
    test_key text NOT NULL,
    test_value text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, test_key)
);
