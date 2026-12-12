-- Secret material and consumed assertions are retained until an operator
-- explicitly rotates/removes them. This rollback refuses to erase either.
DO $rollback$
BEGIN
    IF EXISTS (SELECT 1 FROM zendoc_private.actor_signing_keys)
       OR EXISTS (SELECT 1 FROM zendoc_private.actor_assertion_nonces)
       OR EXISTS (SELECT 1 FROM zendoc_private.actor_context) THEN
        RAISE EXCEPTION 'refusing rollback: actor key or assertion state exists';
    END IF;
END
$rollback$;

-- Revert to the V0001 helpers only after dropping the transaction-bound
-- versions. Those GUC helpers remain unsuitable for RLS.
DROP FUNCTION zendoc_private.current_actor_role() RESTRICT;
DROP FUNCTION zendoc_private.current_actor_id() RESTRICT;
REVOKE ALL ON FUNCTION zendoc_private.bind_actor_assertion(bytea,bytea) FROM PUBLIC,zendoc_runtime;
REVOKE ALL ON FUNCTION zendoc_private.clear_actor_context() FROM PUBLIC,zendoc_runtime;
DROP FUNCTION zendoc_private.bind_actor_assertion(bytea,bytea) RESTRICT;
DROP FUNCTION zendoc_private.clear_actor_context() RESTRICT;
DROP TABLE zendoc_private.actor_context RESTRICT;
DROP TABLE zendoc_private.actor_assertion_nonces RESTRICT;
DROP TABLE zendoc_private.actor_signing_keys RESTRICT;
REVOKE CREATE ON SCHEMA zendoc_private FROM zendoc_identity_owner;
ALTER FUNCTION zendoc_private.resolve_api_token(text,text) OWNER TO zendoc_schema_owner;
CREATE FUNCTION zendoc_private.current_actor_id()
RETURNS bigint
LANGUAGE sql STABLE SECURITY INVOKER
SET search_path=pg_catalog
AS $fn$
    SELECT NULLIF(pg_catalog.current_setting('zendoc.user_id',true),'')::bigint
$fn$;
CREATE FUNCTION zendoc_private.current_actor_role()
RETURNS text
LANGUAGE sql STABLE SECURITY INVOKER
SET search_path=pg_catalog
AS $fn$
    SELECT NULLIF(pg_catalog.current_setting('zendoc.role',true),'')
$fn$;
GRANT EXECUTE ON FUNCTION zendoc_private.resolve_api_token(text,text) TO zendoc_runtime;
GRANT EXECUTE ON FUNCTION zendoc_private.current_actor_id() TO zendoc_runtime;
GRANT EXECUTE ON FUNCTION zendoc_private.current_actor_role() TO zendoc_runtime;
