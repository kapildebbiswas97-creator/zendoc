# ZENDOC Corporate AI Office Acceptance

**Acceptance milestone:** Full-platform real end-to-end acceptance  
**Branch:** `codex/zendoc-unified-platform-20261212`  
**Execution date:** 2026-12-12  
**Test environment:** Local Flask at `http://127.0.0.1:5000`, SQLite `instance/zendoc.db`  
**Synthetic test identities** (no real patient data, no real purchases, no external communications)

## Executive summary

- **33 Corporate Office agents** declared in `zendoc/corporate/organization.py`
- **Current status:** 2 PARTIAL, 31 NOT TESTED
- **2 PARTIAL agents** have limited, non-reproducible recorded-data evidence: AI_CEO and CFO_Cashflow_Analyst
- No Corporate AI agent achieves full PASS; all require external integration or runtime validation

The prior Corporate owner objective is described in [REAL_USER_DEMONSTRATION.md](REAL_USER_DEMONSTRATION.md), but its original command transcript is not retained. The cashflow agent attribution below follows the canonical [agent ledger](AGENT_BY_AGENT_ACCEPTANCE.md). This narrative is partial evidence, not a reproducible acceptance run.

## AI_CEO (PARTIAL)

- **Responsibility:** CEO-level corporate oversight, company snapshot, department status, knowledge search, signal digest, report generation
- **Registered tools:** company_snapshot, department_status, knowledge_search, signal_digest, report_generate
- **Permissions boundary:** `_department_permissions('ceo')`
- **Evidence:** Local Corporate owner objective executed an internal recorded-data report; AI_CEO invoked report generation and a report row was read back
- **Limitations:** Does not verify external research, audited finance, external distribution, model behavior, or full multi-role acceptance. No live company data or third-party market integration was tested.

## CFO_Cashflow_Analyst (PARTIAL)

- **Responsibility:** Budget analysis, finance snapshot, cashflow report
- **Registered tools:** finance_snapshot, cashflow_report
- **Permissions boundary:** `_department_permissions('cfo')`
- **Evidence:** The prior local objective is reported as invoking `cashflow_report` from recorded internal data; the original tool trace and command transcript are not retained.
- **Limitations:** No bank/invoice source or audited figures were connected. No live financial data, no reconciliation, no audited figures. Does not verify external financial integration.

## All other Corporate Office agents (NOT TESTED)

| Agent ID | Responsibility | Registered tools | Permissions boundary | Evidence |
|---|---|---|---|---|
| CMO_Content_Manager | Content Manager | marketing_content_draft, knowledge_search, external_communication_request | _department_permissions('cmo') | No task submitted; no output, persistence, failure, or recovery evidence |
| CMO_SEO_Researcher | SEO & Audience Researcher | marketing_keyword_research, knowledge_search | _department_permissions('cmo') | No task submitted |
| CMO_Social_Manager | Social Media Manager | marketing_social_plan, knowledge_search | _department_permissions('cmo') | No task submitted |
| CMO_Marketing_Analyst | Marketing Analytics Agent | signal_digest, company_snapshot | _department_permissions('cmo') | No task submitted |
| CRO_Lead_Researcher | Lead & Prospect Researcher | partner_pipeline_snapshot, knowledge_search | _department_permissions('cro') | No task submitted |
| CRO_Sales_Responder | Sales Follow-up Writer | sales_followup_draft, knowledge_search, external_communication_request | _department_permissions('cro') | No task submitted |
| CRO_Partnership_Manager | Partnership Manager | partnership_brief_draft, partner_pipeline_snapshot | _department_permissions('cro') | No task submitted |
| CRO_Customer_Success | Customer Success Agent | support_queue_snapshot, knowledge_search | _department_permissions('cro') | No task submitted |
| COO_Operations_Manager | Operations Manager | operations_snapshot, department_status | _department_permissions('coo') | No task submitted |
| COO_Workflow_Coordinator | Workflow Coordinator | workflow_health_report, department_status | _department_permissions('coo') | No task submitted |
| COO_SOP_Writer | SOP Writer | sop_draft, knowledge_search | _department_permissions('coo') | No task submitted |
| COO_Quality_Control | Quality Control Agent | quality_checklist, workflow_health_report | _department_permissions('coo') | No task submitted |
| CFO_Invoice_Manager | Invoice Draft Manager | invoice_draft, finance_snapshot, financial_commitment_request | _department_permissions('cfo') | No task submitted |
| CFO_Budget_Analyst | Budget Analyst | finance_snapshot, cashflow_report | _department_permissions('cfo') | No individual task retained; NOT TESTED |
| CTO_Engineering_Manager | Engineering Manager | engineering_plan_draft, technical_doc_draft | _department_permissions('cto') | No task submitted |
| CTO_Testing_Coordinator | Testing Coordinator | test_inventory_snapshot, release_checklist | _department_permissions('cto') | No task submitted |
| CTO_Release_Coordinator | Release Coordinator | release_checklist, workflow_health_report, production_change_request | _department_permissions('cto') | No task submitted |
| CTO_Documentation_Agent | Technical Documentation Agent | technical_doc_draft, knowledge_search | _department_permissions('cto') | No task submitted |
| CISO_Access_Auditor | Access Control Auditor | permission_audit_report, audit_trail_report | _department_permissions('ciso') | No task submitted |
| CISO_Vulnerability_Researcher | Dependency Review Researcher | dependency_review_checklist, audit_trail_report | _department_permissions('ciso') | No task submitted |
| CISO_Privacy_Monitor | Privacy Monitoring Agent | privacy_control_review, permission_audit_report | _department_permissions('ciso') | No task submitted |
| CISO_Audit_Trail_Monitor | Audit Trail Monitor | audit_trail_report, permission_audit_report | _department_permissions('ciso') | No task submitted |
| CPO_Product_Manager | Product Manager | requirements_draft, company_snapshot | _department_permissions('cpo') | No task submitted |
| CPO_Product_Researcher | Product Researcher | product_feedback_summary, knowledge_search | _department_permissions('cpo') | No task submitted |
| CPO_Feedback_Manager | Feedback Manager | product_feedback_summary, knowledge_search | _department_permissions('cpo') | No task submitted |
| CPO_Accessibility_Auditor | Accessibility Auditor | accessibility_checklist, knowledge_search | _department_permissions('cpo') | No task submitted |
| CHRO_Workforce_Coordinator | Workforce Coordinator | workforce_snapshot, company_snapshot | _department_permissions('chro') | No task submitted |
| CHRO_Policy_Assistant | HR Policy Assistant | hr_policy_draft, knowledge_search | _department_permissions('chro') | No task submitted |
| CHRO_Training_Coordinator | Training Coordinator | training_plan_draft, knowledge_search | _department_permissions('chro') | No task submitted |
| CHRO_Onboarding_Coordinator | Onboarding Coordinator | onboarding_checklist, workforce_snapshot | _department_permissions('chro') | No task submitted |

## Required evidence to close remaining records

For each NOT TESTED agent: execute a meaningful real task in a disposable tenant; record actual tool calls without payload/secret leakage; verify the result independently; assert task/evidence persistence; inject safe failure and exercise permitted recovery; test unauthorized actions; record exact command, environment, task ID and correlation ID. Corporate agents requiring external access (marketing_content_draft with external_communication_request, partner_pipeline_snapshot, finance_snapshot with real bank data, cashflow_report with audited figures) remain BLOCKED until an authorized nonproduction integration exists.

Current reproducible regression: `python -m pytest tests/test_specialist_durable_dispatch_v1.py tests/test_specialist_workflow_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_unified_execution_service_v1.py tests/test_shared_execution_journal_v1.py -q` (27 passed at the recorded run).
