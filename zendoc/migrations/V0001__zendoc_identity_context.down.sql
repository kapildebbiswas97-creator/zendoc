-- No CASCADE: rollback refuses to remove the schema if later objects depend on it.
DROP FUNCTION zendoc_private.resolve_api_token(text, text);
DROP FUNCTION zendoc_private.current_actor_role();
DROP FUNCTION zendoc_private.current_actor_id();
DROP SCHEMA zendoc_private;
