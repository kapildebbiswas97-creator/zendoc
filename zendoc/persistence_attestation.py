from __future__ import annotations


def persistence_attestation(
    *,
    environment: str,
    engine: str,
    durability: str | None,
    explicit_verified: bool,
    require_durable_database: bool,
    database_reachable: bool,
    migrations_ready: bool,
    schema_ready: bool,
) -> dict:
    if explicit_verified:
        return {"verified": True, "source": "explicit_operator_attestation"}

    # Connectivity and a ready schema prove availability, not persistence across
    # process restart/redeployment. Keep verification false until the independent
    # persistence, backup, and recovery checks have been recorded by an operator.
    return {"verified": False, "source": "not_verified"}
