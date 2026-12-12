# PostgreSQL Tenant Policy Matrix

Captured and declared table schemas mapped: **187**.

This is a complete candidate inventory, not an approved authorization policy. A column name or foreign key does not prove tenant ownership. Every row remains `RLS OFF / NOT APPROVED` until routes, services, jobs, token scopes, patient consent, organization membership, and support/admin access are reviewed and tested against a disposable PostgreSQL database.

| Table | Direct actor candidates | Organization candidates | Foreign-key scope paths | Candidate classification | RLS decision |
| --- | --- | --- | --- | --- | --- |
| agent_actions | actor_id | — | None → users.None; None → agent_runs.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| agent_alerts | — | — | None → users.None; None → users.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| agent_approvals | actor_id, requested_by_user_id, approver_user_id | — | None → users.None; None → users.None; None → agent_tasks.None; None → users.None; None → users.None; None → agent_runs.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| agent_runs | actor_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| agent_task_attempts | — | — | None → agent_tasks.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| agent_task_dependencies | created_by | — | None → users.None; None → agent_tasks.None; None → agent_tasks.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| agent_task_events | actor_id | — | None → users.None; None → agent_task_evidence.None; None → agent_tasks.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| agent_task_evidence | verified_by | — | None → users.None; None → agent_tasks.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| agent_tasks | requested_by | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| agent_tool_calls | actor_id | — | None → users.None; None → agent_runs.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| ai_conversations | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| ai_interactions | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| ai_sdk_requests | user_id | — | None → ai_conversations.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| ambulance_requests | patient_id, requested_by | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| api_rate_limit_buckets | — | — | — | System/tenant scope unknown; review required | OFF — review required |
| api_tokens | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| appointment_slot_claims | provider_id | — | None → appointments.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| appointments | patient_id, provider_id | organization_id, organization_location_id | None → organization_locations.None; None → provider_organizations.None; None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| audit_logs | actor_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| automation_action_ledger | — | — | None → users.None; None → automation_rules.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| automation_rules | — | — | — | System/tenant scope unknown; review required | OFF — review required |
| benefit_estimation_records | patient_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| beta_invitations | — | — | None → users.None; None → users.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| business_api_clients | created_by | — | None → users.None; None → institution_pilots.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| business_api_keys | created_by | — | None → users.None; None → business_api_clients.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| business_api_usage | — | — | None → business_api_keys.None; None → business_api_clients.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| campaign_enrollments | patient_id | — | None → users.None; None → public_health_campaigns.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| care_action_events | actor_id | — | None → users.None; None → care_actions.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| care_actions | patient_id, owner_id, created_by | — | None → users.None; None → users.None; None → users.None; None → care_journeys.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| care_invoices | patient_id, payee_user_id, created_by | — | None → users.None; None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| care_journey_events | actor_id | — | None → users.None; None → care_journeys.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| care_journeys | patient_id, created_by | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| care_outcomes | patient_id, created_by | — | None → users.None; None → users.None; None → users.None; None → care_journeys.None; None → care_actions.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| carefin_case_events | actor_id | — | None → users.None; None → carefin_cases.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| carefin_cases | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| carefin_partner_events | — | — | None → carefin_cases.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| communication_permissions | requester_id, target_user_id, created_by | — | None → users.None; None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| connect_call_ice | user_id | — | None → users.None; None → connect_calls.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| connect_calls | — | — | None → users.None; None → users.None; None → conversations.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| consent_grants | — | — | None → users.None; None → users.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| consultation_messages | sender_id | — | None → medical_records.None; None → users.None; None → consultation_requests.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| consultation_requests | patient_id, doctor_id | organization_id, organization_location_id | None → organization_locations.None; None → provider_organizations.None; None → appointments.None; None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| consultation_rooms | — | organization_id, organization_location_id | None → organization_locations.None; None → provider_organizations.None; None → consultation_requests.None | Organization scoped candidate; membership lookup required | OFF — review required |
| conversation_participants | user_id | — | None → users.None; None → conversations.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| conversations | created_by | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| corporate_agents | — | — | — | Corporate founder scope candidate; owner relationship required | OFF — review required |
| corporate_approvals | decided_by | — | None → users.None; None → agent_approvals.None; None → corporate_tasks.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| corporate_audit | — | — | — | Corporate founder scope candidate; owner relationship required | OFF — review required |
| corporate_audit_chain | — | — | None → corporate_audit.None | Corporate founder scope candidate; owner relationship required | OFF — review required |
| corporate_content_assets | — | — | None → corporate_tasks.None | Corporate founder scope candidate; owner relationship required | OFF — review required |
| corporate_knowledge_documents | — | — | — | Corporate founder scope candidate; owner relationship required | OFF — review required |
| corporate_messages | — | — | None → corporate_tasks.None | Corporate founder scope candidate; owner relationship required | OFF — review required |
| corporate_objectives | — | — | None → users.None | Corporate founder scope candidate; owner relationship required | OFF — review required |
| corporate_permissions | granted_by | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| corporate_reports | — | — | — | Corporate founder scope candidate; owner relationship required | OFF — review required |
| corporate_system_state | — | — | None → users.None | Corporate founder scope candidate; owner relationship required | OFF — review required |
| corporate_tasks | created_by | — | None → users.None; None → agent_tasks.None; None → corporate_objectives.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| data_ingestion_batches | requested_by | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| data_refresh_tasks | created_by | — | None → users.None; None → data_ingestion_batches.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| device_ingestion_keys | — | — | None → health_devices.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| device_ingestion_receipts | — | — | None → health_metrics.None; None → health_devices.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| diagnostic_bookings | patient_id, booked_by | organization_id, organization_location_id | None → consultation_requests.None; None → appointments.None; None → organization_locations.None; None → provider_organizations.None; None → medical_records.None; None → diagnostic_catalog.None; None → users.None; None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| diagnostic_catalog | — | — | — | Global/reference candidate; write authority still requires review | OFF — review required |
| diagnostic_offers | — | organization_id, organization_location_id | None → organization_locations.None; None → provider_organizations.None; None → diagnostic_catalog.None; None → users.None | Organization scoped candidate; membership lookup required | OFF — review required |
| direct_upload_intents | owner_id | — | — | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| doctor_availability | doctor_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| duplicate_account_groups | primary_user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| evaluation_case_versions | — | — | — | System/tenant scope unknown; review required | OFF — review required |
| exercises | — | — | — | System/tenant scope unknown; review required | OFF — review required |
| family_access_grants | — | — | None → family_members.None; None → users.None; None → users.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| family_care_tasks | user_id | — | None → family_members.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| family_members | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| fitness_pose_feedback | — | — | None → fitness_pose_sessions.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| fitness_pose_sessions | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| fitness_profiles | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| fulfilment_plan_items | pharmacy_id | — | None → users.None; None → medication_skus.None; None → prescription_items.None; None → fulfilment_plans.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| fulfilment_plans | patient_id, actor_id | — | None → prescriptions.None; None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| geography_entity_links | — | — | None → geography_nodes.None | Global/reference candidate; write authority still requires review | OFF — review required |
| geography_import_regions | — | — | — | Global/reference candidate; write authority still requires review | OFF — review required |
| geography_nodes | — | — | None → geography_nodes.None | Global/reference candidate; write authority still requires review | OFF — review required |
| geography_relationships | — | — | None → geography_nodes.None; None → geography_nodes.None | Global/reference candidate; write authority still requires review | OFF — review required |
| health_access_grant_context | granted_by | — | None → users.None; None → health_access_grants.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| health_access_grants | patient_id, provider_id | — | None → provider_profiles.None; None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| health_cohort_members | patient_id | — | None → users.None; None → health_cohorts.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| health_cohorts | created_by | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| health_commerce_clicks | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| health_devices | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| health_metrics | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| health_shop_saved_items | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| health_social_blocks | — | — | None → users.None; None → users.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| health_social_comments | — | — | None → users.None; None → health_social_posts.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| health_social_follows | — | — | None → users.None; None → users.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| health_social_likes | user_id | — | None → users.None; None → health_social_posts.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| health_social_posts | — | — | None → users.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| health_social_reports | — | — | None → users.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| health_social_saves | user_id | — | None → users.None; None → health_social_posts.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| health_social_stories | — | — | None → users.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| health_timeline_events | patient_id, created_by | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| home_health_assignments | provider_id | — | None → users.None; None → provider_profiles.None; None → users.None; None → home_health_requests.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| home_health_provider_services | provider_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| home_health_requests | patient_id, requested_by | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| hospital_bed_events | — | — | None → users.None; None → hospital_beds.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| hospital_beds | created_by | — | None → users.None; None → users.None; None → provider_profiles.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| hydration_logs | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| identity_verification_cases | user_id | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| identity_verification_events | actor_id | — | None → users.None; None → identity_verification_cases.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| institution_pilot_events | actor_id | — | None → users.None; None → institution_pilots.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| institution_pilot_milestones | created_by | — | None → users.None; None → institution_pilots.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| institution_pilot_usage_snapshots | created_by | — | None → users.None; None → institution_pilots.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| institution_pilots | created_by | organization_name, organization_type | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| insurance_coverage_requests | patient_id, requested_by | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| integration_health_checks | — | — | — | Global/reference candidate; write authority still requires review | OFF — review required |
| integration_probe_runs | — | — | None → users.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| inventory_observations | pharmacy_id | organization_id, organization_location_id | None → organization_locations.None; None → provider_organizations.None; None → medication_skus.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| medical_knowledge_chunks | — | — | None → medical_knowledge_documents.None; None → medical_knowledge_ingestions.None | Global/reference candidate; write authority still requires review | OFF — review required |
| medical_knowledge_documents | — | — | None → medical_knowledge_documents.None; None → users.None; None → users.None | Global/reference candidate; write authority still requires review | OFF — review required |
| medical_knowledge_embeddings | — | — | chunk_uid → medical_knowledge_chunks(chunk_uid) | Inherited scope candidate through medical knowledge chunk/document | OFF — review required |
| medical_knowledge_ingestions | created_by | — | None → users.None; None → medical_knowledge_documents.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| medical_records | owner_id | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| medication_skus | — | — | — | Global/reference candidate; write authority still requires review | OFF — review required |
| medicine_orders | patient_id, pharmacy_id | organization_id, organization_location_id | None → organization_locations.None; None → provider_organizations.None; None → prescriptions.None; None → fulfilment_plans.None; None → medical_records.None; None → users.None; None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| medicine_reminders | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| mental_wellness_checkins | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| mental_wellness_journal | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| message_attachments | — | — | None → medical_records.None; None → messages.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| message_receipts | user_id | — | None → users.None; None → messages.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| messages | sender_id | — | None → users.None; None → conversations.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| model_candidates | — | — | — | Global/reference candidate; write authority still requires review | OFF — review required |
| model_evaluation_results | — | — | None → model_evaluation_runs.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| model_evaluation_runs | requested_by | — | None → users.None; None → model_candidates.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| model_execution_logs | actor_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| network_sites | — | — | — | Global/reference candidate; write authority still requires review | OFF — review required |
| notification_deliveries | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| notifications | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| nutrition_logs | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| order_events | — | — | None → medicine_orders.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| organization_benefit_plans | created_by | organization_id | None → users.None; None → provider_organizations.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| organization_locations | — | organization_id | None → provider_organizations.None | Organization scoped candidate; membership lookup required | OFF — review required |
| organization_memberships | user_id, requested_by, approved_by | organization_id | None → users.None; None → users.None; None → users.None; None → provider_organizations.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| partner_api_audit_events | actor_user_id | — | None → users.None; None → business_api_keys.None; None → business_api_clients.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| partner_booking_handoffs | — | — | None → provider_profiles.None; None → business_api_clients.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| partner_slot_holds | — | — | None → partner_booking_handoffs.None; None → provider_profiles.None; None → business_api_clients.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| patient_health_profiles | patient_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| payment_events | — | — | None → care_invoices.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| pilot_cohort_memberships | created_by | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| pilot_feedback_reports | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| platform_events | actor_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| prescription_items | — | — | None → medication_skus.None; None → prescriptions.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| prescriptions | patient_id | — | None → medical_records.None; None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| preventive_care_plans | patient_id, created_by | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| prior_authorization_requests | patient_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| product_analytics_events | user_id | — | None → geography_nodes.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| product_feedback | user_id | — | None → users.None; None → product_analytics_events.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| provider_invitations | accepted_user_id | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| provider_network_prospects | linked_user_id, created_by | organization_name | None → users.None; None → provider_profiles.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| provider_onboarding_events | actor_id | — | None → users.None; None → provider_profiles.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| provider_organizations | owner_user_id | organization_uid, organization_type | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| provider_profiles | user_id | organization, organization_id, organization_location_id | None → organization_locations.None; None → provider_organizations.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| provider_schedules | — | organization_id, organization_location_id | None → organization_locations.None; None → provider_organizations.None; None → provider_profiles.None | Organization scoped candidate; membership lookup required | OFF — review required |
| provider_verification_evidence | — | — | None → users.None; None → users.None; None → provider_profiles.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| public_data_refresh_state | — | — | — | Global/reference candidate; write authority still requires review | OFF — review required |
| public_entity_claims | — | — | None → users.None; None → users.None; None → provider_profiles.None; None → public_healthcare_entities.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| public_health_campaigns | created_by | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| public_healthcare_entities | — | — | — | Global/reference candidate; write authority still requires review | OFF — review required |
| referral_events | actor_id | — | None → users.None; None → referrals.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| referrals | patient_id, created_by | — | None → users.None; None → users.None; None → users.None; None → users.None; None → care_actions.None; None → care_journeys.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| report_metadata | — | — | None → medical_records.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| report_results | created_by | — | None → users.None; None → medical_records.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| request_observations | actor_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| saved_locations | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| schema_migrations | — | — | — | System/tenant scope unknown; review required | OFF — review required |
| staff_profiles | user_id | organization_id, organization_location_id | None → organization_locations.None; None → provider_organizations.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| staff_task_events | actor_id | — | None → users.None; None → staff_tasks.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| staff_tasks | requested_by, patient_id | organization_id | None → provider_organizations.None; None → users.None; None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| startup_financial_entries | created_by | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| startup_financial_snapshots | created_by | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| transport_partner_assignments | — | — | None → users.None; None → business_api_clients.None; None → ambulance_requests.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| user_email_verifications | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| user_policy_acceptances | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| users | duplicate_of_user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| verified_reviews | user_id, provider_id | — | None → users.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| video_search_history | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| workout_plan_items | — | — | None → exercises.None; None → workout_plans.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| workout_plans | user_id | — | None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| workout_session_items | — | — | None → exercises.None; None → workout_sessions.None | Inherited scope candidate through listed foreign keys | OFF — review required |
| workout_sessions | user_id | — | None → workout_plans.None; None → users.None | Actor scoped candidate; confirm meaning and relationship | OFF — review required |
| workout_set_logs | — | — | None → exercises.None; None → workout_session_items.None; None → workout_sessions.None | Inherited scope candidate through listed foreign keys | OFF — review required |

## Required policy decisions

- Resolve the authenticated actor through the signed assertion bridge; ordinary user-set GUCs are not trusted.
- Define a policy per table, including read, insert, update, delete, service worker, owner, emergency, consent, and support paths.
- Verify cross-tenant read, insert, update, and delete denial plus valid same-tenant access using a disposable PostgreSQL database.
- Grant runtime table privileges only with an approved policy and test evidence; no runtime application-table grants are in the bootstrap file.
- Do not enable RLS from this generated matrix. The table-specific candidate columns need source-code and domain-owner review.
