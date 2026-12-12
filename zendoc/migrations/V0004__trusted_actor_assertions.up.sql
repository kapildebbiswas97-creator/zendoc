-- Signed identity is separate from mutable session GUCs. This migration
-- installs no application-table RLS and grants no application-table access.
DO $preflight$
DECLARE identity_role record; runtime_role record;
BEGIN
    SELECT rolcanlogin,rolsuper,rolbypassrls INTO identity_role
      FROM pg_roles WHERE rolname='zendoc_identity_owner';
    SELECT rolcanlogin,rolsuper,rolbypassrls INTO runtime_role
      FROM pg_roles WHERE rolname='zendoc_runtime';
    IF identity_role IS NULL OR identity_role.rolcanlogin OR identity_role.rolsuper OR identity_role.rolbypassrls THEN
        RAISE EXCEPTION 'zendoc_identity_owner must exist as a NOLOGIN, non-superuser, non-BYPASSRLS role';
    END IF;
    IF runtime_role IS NULL OR NOT runtime_role.rolcanlogin OR runtime_role.rolsuper OR runtime_role.rolbypassrls THEN
        RAISE EXCEPTION 'zendoc_runtime must be a login role without superuser or BYPASSRLS';
    END IF;
    IF to_regprocedure('public.hmac(bytea,bytea,text)') IS NULL THEN
        RAISE EXCEPTION 'pgcrypto public.hmac(bytea,bytea,text) must be installed before trusted actor migration';
    END IF;
    IF NOT has_function_privilege('zendoc_identity_owner','public.hmac(bytea,bytea,text)','EXECUTE') THEN
        RAISE EXCEPTION 'zendoc_identity_owner requires EXECUTE on the approved pgcrypto HMAC function';
    END IF;
END
$preflight$;

CREATE TABLE zendoc_private.actor_signing_keys (
    key_id text PRIMARY KEY,
    secret bytea NOT NULL,
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE zendoc_private.actor_assertion_nonces (
    nonce uuid PRIMARY KEY,
    actor_id bigint NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX actor_assertion_nonces_expiry ON zendoc_private.actor_assertion_nonces(expires_at);
CREATE TABLE zendoc_private.actor_context (
    backend_pid integer NOT NULL,
    transaction_id bigint NOT NULL,
    actor_id bigint NOT NULL,
    actor_role text NOT NULL,
    expires_at timestamptz NOT NULL,
    bound_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (backend_pid,transaction_id)
);

REVOKE ALL ON SCHEMA zendoc_private FROM PUBLIC;
GRANT USAGE ON SCHEMA zendoc_private TO zendoc_runtime,zendoc_identity_owner;
GRANT CREATE ON SCHEMA zendoc_private TO zendoc_identity_owner;
REVOKE ALL ON TABLE zendoc_private.actor_signing_keys,
    zendoc_private.actor_assertion_nonces,zendoc_private.actor_context FROM PUBLIC,zendoc_runtime;
GRANT SELECT (id,role,active) ON public.users TO zendoc_identity_owner;
GRANT SELECT (user_id,token_hash,token_type,revoked_at) ON public.api_tokens TO zendoc_identity_owner;

CREATE OR REPLACE FUNCTION zendoc_private.bind_actor_assertion(p_payload bytea,p_signature bytea)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog
AS $fn$
DECLARE
    claims jsonb;
    v_actor_id bigint;
    v_actor_role text;
    v_expiry bigint;
    v_nonce uuid;
    v_key_id text;
    v_key bytea;
    v_expected bytea;
    v_difference integer := 0;
    v_index integer;
    v_user_role text;
    v_user_active bigint;
BEGIN
    IF p_payload IS NULL OR p_signature IS NULL OR octet_length(p_signature) <> 32 THEN
        RAISE EXCEPTION 'invalid';
    END IF;
    claims := convert_from(p_payload,'UTF8')::jsonb;
    v_actor_id := (claims->>'actor_id')::bigint;
    v_actor_role := lower(claims->>'role');
    v_expiry := (claims->>'expires_at')::bigint;
    v_nonce := (claims->>'nonce')::uuid;
    v_key_id := claims->>'key_id';
    IF v_actor_id < 1 OR v_actor_role IS NULL
       OR v_actor_role NOT IN ('patient','doctor','hospital','pharmacy','government','admin')
       OR v_key_id IS NULL OR v_nonce IS NULL OR v_expiry IS NULL
       OR v_expiry <= extract(epoch FROM statement_timestamp())::bigint
       OR v_expiry > extract(epoch FROM statement_timestamp())::bigint + 300 THEN
        RAISE EXCEPTION 'invalid';
    END IF;
    SELECT secret INTO v_key FROM zendoc_private.actor_signing_keys
      WHERE key_id=v_key_id AND active=true;
    IF v_key IS NULL THEN RAISE EXCEPTION 'invalid'; END IF;
    v_expected := public.hmac(p_payload,v_key,'sha256');
    IF octet_length(v_expected) <> octet_length(p_signature) THEN RAISE EXCEPTION 'invalid'; END IF;
    FOR v_index IN 0..octet_length(v_expected)-1 LOOP
        v_difference := v_difference | (get_byte(v_expected,v_index) # get_byte(p_signature,v_index));
    END LOOP;
    IF v_difference <> 0 THEN RAISE EXCEPTION 'invalid'; END IF;

    SELECT role::text,active::bigint INTO v_user_role,v_user_active
      FROM public.users WHERE id=v_actor_id;
    IF v_user_role IS NULL OR v_user_active <> 1 OR v_user_role <> v_actor_role THEN
        RAISE EXCEPTION 'invalid';
    END IF;

    DELETE FROM zendoc_private.actor_assertion_nonces
      WHERE expires_at < statement_timestamp() - interval '1 day';
    INSERT INTO zendoc_private.actor_assertion_nonces(nonce,actor_id,expires_at)
      VALUES (v_nonce,v_actor_id,to_timestamp(v_expiry));
    DELETE FROM zendoc_private.actor_context WHERE backend_pid=pg_backend_pid();
    INSERT INTO zendoc_private.actor_context(backend_pid,transaction_id,actor_id,actor_role,expires_at)
      VALUES (pg_backend_pid(),txid_current(),v_actor_id,v_actor_role,to_timestamp(v_expiry));
    RETURN true;
EXCEPTION WHEN OTHERS THEN
    RAISE EXCEPTION 'actor assertion rejected' USING ERRCODE='28000';
END
$fn$;

CREATE OR REPLACE FUNCTION zendoc_private.clear_actor_context()
RETURNS void
LANGUAGE sql SECURITY DEFINER
SET search_path=pg_catalog
AS $fn$
    DELETE FROM zendoc_private.actor_context
     WHERE backend_pid=pg_backend_pid()
$fn$;

CREATE OR REPLACE FUNCTION zendoc_private.current_actor_id()
RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog
AS $fn$
    SELECT actor_id FROM zendoc_private.actor_context
     WHERE backend_pid=pg_backend_pid() AND transaction_id=txid_current()
       AND expires_at>statement_timestamp()
     LIMIT 1
$fn$;

CREATE OR REPLACE FUNCTION zendoc_private.current_actor_role()
RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog
AS $fn$
    SELECT actor_role FROM zendoc_private.actor_context
     WHERE backend_pid=pg_backend_pid() AND transaction_id=txid_current()
       AND expires_at>statement_timestamp()
     LIMIT 1
$fn$;

ALTER TABLE zendoc_private.actor_signing_keys OWNER TO zendoc_identity_owner;
ALTER TABLE zendoc_private.actor_assertion_nonces OWNER TO zendoc_identity_owner;
ALTER TABLE zendoc_private.actor_context OWNER TO zendoc_identity_owner;
ALTER FUNCTION zendoc_private.bind_actor_assertion(bytea,bytea) OWNER TO zendoc_identity_owner;
ALTER FUNCTION zendoc_private.clear_actor_context() OWNER TO zendoc_identity_owner;
ALTER FUNCTION zendoc_private.current_actor_id() OWNER TO zendoc_identity_owner;
ALTER FUNCTION zendoc_private.current_actor_role() OWNER TO zendoc_identity_owner;
ALTER FUNCTION zendoc_private.resolve_api_token(text,text) OWNER TO zendoc_identity_owner;

REVOKE ALL ON FUNCTION zendoc_private.bind_actor_assertion(bytea,bytea) FROM PUBLIC;
REVOKE ALL ON FUNCTION zendoc_private.clear_actor_context() FROM PUBLIC;
REVOKE ALL ON FUNCTION zendoc_private.current_actor_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION zendoc_private.current_actor_role() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION zendoc_private.bind_actor_assertion(bytea,bytea) TO zendoc_runtime;
GRANT EXECUTE ON FUNCTION zendoc_private.clear_actor_context() TO zendoc_runtime;
GRANT EXECUTE ON FUNCTION zendoc_private.current_actor_id() TO zendoc_runtime;
GRANT EXECUTE ON FUNCTION zendoc_private.current_actor_role() TO zendoc_runtime;
