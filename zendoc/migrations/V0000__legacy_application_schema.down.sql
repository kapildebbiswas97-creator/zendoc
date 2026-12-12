-- Refuse schema rollback if any baseline table contains application data.
DO $rollback$
DECLARE table_name text; row_count bigint;
BEGIN
    FOREACH table_name IN ARRAY ARRAY[
        'agent_actions',
        'agent_alerts',
        'agent_approvals',
        'agent_runs',
        'agent_task_attempts',
        'agent_tasks',
        'agent_tool_calls',
        'ai_conversations',
        'ai_interactions',
        'ai_sdk_requests',
        'ambulance_requests',
        'api_rate_limit_buckets',
        'api_tokens',
        'appointment_slot_claims',
        'appointments',
        'audit_logs',
        'automation_action_ledger',
        'automation_rules',
        'benefit_estimation_records',
        'beta_invitations',
        'business_api_clients',
        'business_api_keys',
        'business_api_usage',
        'campaign_enrollments',
        'care_action_events',
        'care_actions',
        'care_invoices',
        'care_journey_events',
        'care_journeys',
        'care_outcomes',
        'carefin_case_events',
        'carefin_cases',
        'carefin_partner_events',
        'communication_permissions',
        'connect_call_ice',
        'connect_calls',
        'consent_grants',
        'consultation_messages',
        'consultation_requests',
        'consultation_rooms',
        'conversation_participants',
        'conversations',
        'corporate_agents',
        'corporate_approvals',
        'corporate_audit',
        'corporate_audit_chain',
        'corporate_content_assets',
        'corporate_knowledge_documents',
        'corporate_messages',
        'corporate_objectives',
        'corporate_permissions',
        'corporate_reports',
        'corporate_system_state',
        'corporate_tasks',
        'data_ingestion_batches',
        'data_refresh_tasks',
        'device_ingestion_keys',
        'device_ingestion_receipts',
        'diagnostic_bookings',
        'diagnostic_catalog',
        'diagnostic_offers',
        'doctor_availability',
        'duplicate_account_groups',
        'evaluation_case_versions',
        'exercises',
        'family_access_grants',
        'family_care_tasks',
        'family_members',
        'fitness_pose_feedback',
        'fitness_pose_sessions',
        'fitness_profiles',
        'fulfilment_plan_items',
        'fulfilment_plans',
        'geography_entity_links',
        'geography_import_regions',
        'geography_nodes',
        'geography_relationships',
        'health_access_grant_context',
        'health_access_grants',
        'health_cohort_members',
        'health_cohorts',
        'health_commerce_clicks',
        'health_devices',
        'health_metrics',
        'health_shop_saved_items',
        'health_social_blocks',
        'health_social_comments',
        'health_social_follows',
        'health_social_likes',
        'health_social_posts',
        'health_social_reports',
        'health_social_saves',
        'health_social_stories',
        'health_timeline_events',
        'home_health_assignments',
        'home_health_provider_services',
        'home_health_requests',
        'hospital_bed_events',
        'hospital_beds',
        'hydration_logs',
        'identity_verification_cases',
        'identity_verification_events',
        'institution_pilot_events',
        'institution_pilot_milestones',
        'institution_pilot_usage_snapshots',
        'institution_pilots',
        'insurance_coverage_requests',
        'integration_health_checks',
        'integration_probe_runs',
        'inventory_observations',
        'medical_knowledge_chunks',
        'medical_knowledge_documents',
        'medical_knowledge_ingestions',
        'medical_records',
        'medication_skus',
        'medicine_orders',
        'medicine_reminders',
        'mental_wellness_checkins',
        'mental_wellness_journal',
        'message_attachments',
        'message_receipts',
        'messages',
        'model_candidates',
        'model_evaluation_results',
        'model_evaluation_runs',
        'model_execution_logs',
        'network_sites',
        'notification_deliveries',
        'notifications',
        'nutrition_logs',
        'order_events',
        'organization_benefit_plans',
        'organization_locations',
        'organization_memberships',
        'partner_api_audit_events',
        'partner_booking_handoffs',
        'partner_slot_holds',
        'patient_health_profiles',
        'payment_events',
        'pilot_cohort_memberships',
        'pilot_feedback_reports',
        'platform_events',
        'prescription_items',
        'prescriptions',
        'preventive_care_plans',
        'prior_authorization_requests',
        'product_analytics_events',
        'product_feedback',
        'provider_invitations',
        'provider_network_prospects',
        'provider_onboarding_events',
        'provider_organizations',
        'provider_profiles',
        'provider_schedules',
        'provider_verification_evidence',
        'public_data_refresh_state',
        'public_entity_claims',
        'public_health_campaigns',
        'public_healthcare_entities',
        'referral_events',
        'referrals',
        'report_metadata',
        'report_results',
        'request_observations',
        'saved_locations',
        'schema_migrations',
        'staff_profiles',
        'staff_task_events',
        'staff_tasks',
        'startup_financial_entries',
        'startup_financial_snapshots',
        'transport_partner_assignments',
        'user_email_verifications',
        'user_policy_acceptances',
        'users',
        'verified_reviews',
        'video_search_history',
        'workout_plan_items',
        'workout_plans',
        'workout_session_items',
        'workout_sessions',
        'workout_set_logs'
    ] LOOP
        EXECUTE format('SELECT count(*) FROM public.%I', table_name) INTO row_count;
        IF row_count > 0 THEN
            RAISE EXCEPTION 'refusing rollback: baseline table % contains rows', table_name;
        END IF;
    END LOOP;
END
$rollback$;

DROP TABLE public.partner_slot_holds RESTRICT;
DROP TABLE public.hospital_bed_events RESTRICT;
DROP TABLE public.health_access_grant_context RESTRICT;
DROP TABLE public.diagnostic_bookings RESTRICT;
DROP TABLE public.consultation_rooms RESTRICT;
DROP TABLE public.consultation_messages RESTRICT;
DROP TABLE public.order_events RESTRICT;
DROP TABLE public.workout_set_logs RESTRICT;
DROP TABLE public.public_entity_claims RESTRICT;
DROP TABLE public.provider_verification_evidence RESTRICT;
DROP TABLE public.provider_schedules RESTRICT;
DROP TABLE public.provider_onboarding_events RESTRICT;
DROP TABLE public.provider_network_prospects RESTRICT;
DROP TABLE public.partner_booking_handoffs RESTRICT;
DROP TABLE public.hospital_beds RESTRICT;
DROP TABLE public.home_health_assignments RESTRICT;
DROP TABLE public.health_access_grants RESTRICT;
DROP TABLE public.consultation_requests RESTRICT;
DROP TABLE public.appointment_slot_claims RESTRICT;
DROP TABLE public.fulfilment_plan_items RESTRICT;
DROP TABLE public.medicine_orders RESTRICT;
DROP TABLE public.partner_api_audit_events RESTRICT;
DROP TABLE public.business_api_usage RESTRICT;
DROP TABLE public.referral_events RESTRICT;
DROP TABLE public.workout_session_items RESTRICT;
DROP TABLE public.staff_task_events RESTRICT;
DROP TABLE public.staff_profiles RESTRICT;
DROP TABLE public.provider_profiles RESTRICT;
DROP TABLE public.inventory_observations RESTRICT;
DROP TABLE public.diagnostic_offers RESTRICT;
DROP TABLE public.appointments RESTRICT;
DROP TABLE public.prescription_items RESTRICT;
DROP TABLE public.fulfilment_plans RESTRICT;
DROP TABLE public.medical_knowledge_chunks RESTRICT;
DROP TABLE public.transport_partner_assignments RESTRICT;
DROP TABLE public.business_api_keys RESTRICT;
DROP TABLE public.corporate_messages RESTRICT;
DROP TABLE public.corporate_content_assets RESTRICT;
DROP TABLE public.corporate_approvals RESTRICT;
DROP TABLE public.message_receipts RESTRICT;
DROP TABLE public.message_attachments RESTRICT;
DROP TABLE public.connect_call_ice RESTRICT;
DROP TABLE public.referrals RESTRICT;
DROP TABLE public.care_outcomes RESTRICT;
DROP TABLE public.care_action_events RESTRICT;
DROP TABLE public.model_evaluation_results RESTRICT;
DROP TABLE public.product_feedback RESTRICT;
DROP TABLE public.workout_sessions RESTRICT;
DROP TABLE public.workout_plan_items RESTRICT;
DROP TABLE public.campaign_enrollments RESTRICT;
DROP TABLE public.staff_tasks RESTRICT;
DROP TABLE public.organization_memberships RESTRICT;
DROP TABLE public.organization_locations RESTRICT;
DROP TABLE public.organization_benefit_plans RESTRICT;
DROP TABLE public.report_results RESTRICT;
DROP TABLE public.report_metadata RESTRICT;
DROP TABLE public.prescriptions RESTRICT;
DROP TABLE public.medical_knowledge_ingestions RESTRICT;
DROP TABLE public.institution_pilot_usage_snapshots RESTRICT;
DROP TABLE public.institution_pilot_milestones RESTRICT;
DROP TABLE public.institution_pilot_events RESTRICT;
DROP TABLE public.business_api_clients RESTRICT;
DROP TABLE public.identity_verification_events RESTRICT;
DROP TABLE public.health_social_saves RESTRICT;
DROP TABLE public.health_social_likes RESTRICT;
DROP TABLE public.health_social_comments RESTRICT;
DROP TABLE public.device_ingestion_receipts RESTRICT;
DROP TABLE public.device_ingestion_keys RESTRICT;
DROP TABLE public.health_cohort_members RESTRICT;
DROP TABLE public.fitness_pose_feedback RESTRICT;
DROP TABLE public.family_care_tasks RESTRICT;
DROP TABLE public.family_access_grants RESTRICT;
DROP TABLE public.data_refresh_tasks RESTRICT;
DROP TABLE public.corporate_tasks RESTRICT;
DROP TABLE public.messages RESTRICT;
DROP TABLE public.conversation_participants RESTRICT;
DROP TABLE public.connect_calls RESTRICT;
DROP TABLE public.carefin_partner_events RESTRICT;
DROP TABLE public.carefin_case_events RESTRICT;
DROP TABLE public.care_journey_events RESTRICT;
DROP TABLE public.care_actions RESTRICT;
DROP TABLE public.payment_events RESTRICT;
DROP TABLE public.ai_sdk_requests RESTRICT;
DROP TABLE public.agent_task_attempts RESTRICT;
DROP TABLE public.agent_approvals RESTRICT;
DROP TABLE public.agent_tool_calls RESTRICT;
DROP TABLE public.agent_actions RESTRICT;
DROP TABLE public.model_evaluation_runs RESTRICT;
DROP TABLE public.product_analytics_events RESTRICT;
DROP TABLE public.geography_relationships RESTRICT;
DROP TABLE public.geography_entity_links RESTRICT;
DROP TABLE public.corporate_audit_chain RESTRICT;
DROP TABLE public.automation_action_ledger RESTRICT;
DROP TABLE public.workout_plans RESTRICT;
DROP TABLE public.video_search_history RESTRICT;
DROP TABLE public.verified_reviews RESTRICT;
DROP TABLE public.user_policy_acceptances RESTRICT;
DROP TABLE public.user_email_verifications RESTRICT;
DROP TABLE public.startup_financial_snapshots RESTRICT;
DROP TABLE public.startup_financial_entries RESTRICT;
DROP TABLE public.saved_locations RESTRICT;
DROP TABLE public.request_observations RESTRICT;
DROP TABLE public.public_health_campaigns RESTRICT;
DROP TABLE public.provider_organizations RESTRICT;
DROP TABLE public.provider_invitations RESTRICT;
DROP TABLE public.prior_authorization_requests RESTRICT;
DROP TABLE public.preventive_care_plans RESTRICT;
DROP TABLE public.platform_events RESTRICT;
DROP TABLE public.pilot_feedback_reports RESTRICT;
DROP TABLE public.pilot_cohort_memberships RESTRICT;
DROP TABLE public.patient_health_profiles RESTRICT;
DROP TABLE public.nutrition_logs RESTRICT;
DROP TABLE public.notifications RESTRICT;
DROP TABLE public.notification_deliveries RESTRICT;
DROP TABLE public.model_execution_logs RESTRICT;
DROP TABLE public.mental_wellness_journal RESTRICT;
DROP TABLE public.mental_wellness_checkins RESTRICT;
DROP TABLE public.medicine_reminders RESTRICT;
DROP TABLE public.medical_records RESTRICT;
DROP TABLE public.medical_knowledge_documents RESTRICT;
DROP TABLE public.integration_probe_runs RESTRICT;
DROP TABLE public.insurance_coverage_requests RESTRICT;
DROP TABLE public.institution_pilots RESTRICT;
DROP TABLE public.identity_verification_cases RESTRICT;
DROP TABLE public.hydration_logs RESTRICT;
DROP TABLE public.home_health_requests RESTRICT;
DROP TABLE public.home_health_provider_services RESTRICT;
DROP TABLE public.health_timeline_events RESTRICT;
DROP TABLE public.health_social_stories RESTRICT;
DROP TABLE public.health_social_reports RESTRICT;
DROP TABLE public.health_social_posts RESTRICT;
DROP TABLE public.health_social_follows RESTRICT;
DROP TABLE public.health_social_blocks RESTRICT;
DROP TABLE public.health_shop_saved_items RESTRICT;
DROP TABLE public.health_metrics RESTRICT;
DROP TABLE public.health_devices RESTRICT;
DROP TABLE public.health_commerce_clicks RESTRICT;
DROP TABLE public.health_cohorts RESTRICT;
DROP TABLE public.fitness_profiles RESTRICT;
DROP TABLE public.fitness_pose_sessions RESTRICT;
DROP TABLE public.family_members RESTRICT;
DROP TABLE public.duplicate_account_groups RESTRICT;
DROP TABLE public.doctor_availability RESTRICT;
DROP TABLE public.data_ingestion_batches RESTRICT;
DROP TABLE public.corporate_system_state RESTRICT;
DROP TABLE public.corporate_permissions RESTRICT;
DROP TABLE public.corporate_objectives RESTRICT;
DROP TABLE public.conversations RESTRICT;
DROP TABLE public.consent_grants RESTRICT;
DROP TABLE public.communication_permissions RESTRICT;
DROP TABLE public.carefin_cases RESTRICT;
DROP TABLE public.care_journeys RESTRICT;
DROP TABLE public.care_invoices RESTRICT;
DROP TABLE public.beta_invitations RESTRICT;
DROP TABLE public.benefit_estimation_records RESTRICT;
DROP TABLE public.audit_logs RESTRICT;
DROP TABLE public.api_tokens RESTRICT;
DROP TABLE public.ambulance_requests RESTRICT;
DROP TABLE public.ai_interactions RESTRICT;
DROP TABLE public.ai_conversations RESTRICT;
DROP TABLE public.agent_tasks RESTRICT;
DROP TABLE public.agent_runs RESTRICT;
DROP TABLE public.agent_alerts RESTRICT;
DROP TABLE public.schema_migrations RESTRICT;
DROP TABLE public.public_healthcare_entities RESTRICT;
DROP TABLE public.public_data_refresh_state RESTRICT;
DROP TABLE public.network_sites RESTRICT;
DROP TABLE public.model_candidates RESTRICT;
DROP TABLE public.integration_health_checks RESTRICT;
DROP TABLE public.geography_import_regions RESTRICT;
DROP TABLE public.geography_nodes RESTRICT;
DROP TABLE public.medication_skus RESTRICT;
DROP TABLE public.exercises RESTRICT;
DROP TABLE public.evaluation_case_versions RESTRICT;
DROP TABLE public.diagnostic_catalog RESTRICT;
DROP TABLE public.corporate_reports RESTRICT;
DROP TABLE public.corporate_knowledge_documents RESTRICT;
DROP TABLE public.corporate_audit RESTRICT;
DROP TABLE public.corporate_agents RESTRICT;
DROP TABLE public.automation_rules RESTRICT;
DROP TABLE public.api_rate_limit_buckets RESTRICT;
DROP TABLE public.users RESTRICT;
