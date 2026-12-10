# Corporate Agent Registry

**Source of truth:** `zendoc/corporate/organization.py`, `AGENTS`, `DEPARTMENTS`, and `CorporateAgentDefinition`.

| Level | Registry keys | Count |
|---|---|---:|
| CEO | `AI_CEO` | 1 |
| Executives | `AI_CMO`, `AI_CRO`, `AI_COO`, `AI_CFO`, `AI_CTO`, `AI_CISO`, `AI_CPO`, `AI_CHRO` | 8 |
| Specialists | 3 per department across the eight operating departments | 24 |
| Departments | `ceo`, `cmo`, `cro`, `coo`, `cfo`, `cto`, `ciso`, `cpo`, `chro` | 9 |

Registry initialization asserts nine departments, 33 agents, nine executive entries (CEO included), and 24 specialists. The eight operating executives were promoted from the source implementation's existing department manager definitions; specialists retain their existing keys, descriptions, tool permissions, and department assignment. The corporate schema seeds only canonical registry keys and retires noncanonical rows rather than deleting them.

Every definition includes a responsibility, allowed tools, permissions, department, and output contract. Executive roles receive department status reporting. Specialist access remains bounded by tool registration and permission checks. Registry/count tests and an all-eight-executives assignment test are in `tests/test_corporate_os_v1.py`.

The counts and registration are verified in code/tests; live PostgreSQL seeding and operational availability in a deployed system are unverified.
