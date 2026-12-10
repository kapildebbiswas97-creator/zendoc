"""ZENDOC Corporate AI Office.

Additive corporate operating layer built on the existing ZENDOC healthcare
platform. The human founder remains the sole approval authority. AI executives
coordinate deterministic internal work; they cannot publish externally, move
money, change production, or access patient-identifiable data through this
module.
"""
from .organization import (  # noqa: F401
    DEPARTMENTS,
    AGENTS,
    PERMISSION_CATALOG,
    get_department,
    get_corporate_agent,
    list_departments,
    list_corporate_agents,
)
from .schema import ensure_corporate_schema  # noqa: F401
