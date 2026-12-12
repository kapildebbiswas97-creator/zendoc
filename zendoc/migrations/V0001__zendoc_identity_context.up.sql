-- Additive only. Target table/column signatures are checked by the operator
-- preflight before application. This installs helpers but enables no RLS yet.
CREATE SCHEMA zendoc_private;
REVOKE ALL ON SCHEMA zendoc_private FROM PUBLIC;
GRANT USAGE ON SCHEMA zendoc_private TO zendoc_runtime;

CREATE FUNCTION zendoc_private.current_actor_id()
RETURNS bigint
LANGUAGE sql STABLE SECURITY INVOKER
SET search_path = pg_catalog
AS $fn$
    SELECT NULLIF(pg_catalog.current_setting('zendoc.user_id', true), '')::bigint
$fn$;
REVOKE ALL ON FUNCTION zendoc_private.current_actor_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION zendoc_private.current_actor_id() TO zendoc_runtime;

CREATE FUNCTION zendoc_private.current_actor_role()
RETURNS text
LANGUAGE sql STABLE SECURITY INVOKER
SET search_path = pg_catalog
AS $fn$
    SELECT NULLIF(pg_catalog.current_setting('zendoc.role', true), '')
$fn$;
REVOKE ALL ON FUNCTION zendoc_private.current_actor_role() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION zendoc_private.current_actor_role() TO zendoc_runtime;

-- SECURITY DEFINER is narrowly scoped to resolving a hashed API credential.
-- It never returns token material and is executable only by zendoc_runtime.
CREATE FUNCTION zendoc_private.resolve_api_token(p_token_hash text, p_token_type text)
RETURNS TABLE(user_id bigint, role text)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog
AS $fn$
    SELECT u.id, u.role::text
    FROM public.api_tokens AS t
    JOIN public.users AS u ON u.id = t.user_id
    WHERE t.token_hash = p_token_hash
      AND t.token_type = p_token_type
      AND t.revoked_at IS NULL
      AND u.active = 1
    LIMIT 1
$fn$;
REVOKE ALL ON FUNCTION zendoc_private.resolve_api_token(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION zendoc_private.resolve_api_token(text, text) TO zendoc_runtime;
