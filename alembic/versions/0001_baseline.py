"""Baseline: the complete StaffMind schema.

Revision ID: 0001_baseline
Revises: (none)

Creates every table, type, function, trigger, index and constraint the
application needs, plus the reference rows it ships with (the platform
organization, its email domain, and the industry list). New schema changes go
in new revisions on top of this one.

The SQL is executed at the driver level (`exec_driver_sql`) so `%` and `:name`
sequences inside function bodies are passed to PostgreSQL untouched.
Requires the `uuid-ossp`, `pg_trgm` and `vector` (pgvector) extensions to be
installable on the server.
"""

from __future__ import annotations

from alembic import op

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA_SQL = r"""
CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

CREATE EXTENSION IF NOT EXISTS "uuid-ossp" WITH SCHEMA public;

CREATE TYPE public.account_status_enum AS ENUM (
    'prospect',
    'active_customer',
    'inactive',
    'lost',
    'do_not_pursue'
);

CREATE TYPE public.action_intent_status_enum AS ENUM (
    'pending_approval',
    'approved',
    'executed',
    'rejected',
    'failed'
);

CREATE TYPE public.action_item_status_enum AS ENUM (
    'open',
    'completed',
    'cancelled'
);

CREATE TYPE public.activity_type_enum AS ENUM (
    'call',
    'meeting',
    'email',
    'chat',
    'task',
    'note',
    'other'
);

CREATE TYPE public.agent_gate_state_enum AS ENUM (
    'beta',
    'ga'
);

CREATE TYPE public.circuit_state_enum AS ENUM (
    'closed',
    'half_open',
    'open'
);

CREATE TYPE public.claim_artefact_status_enum AS ENUM (
    'not_started',
    'in_draft',
    'sent_to_customer',
    'in_redline',
    'countersigned',
    'cancelled'
);

CREATE TYPE public.claim_redline_state_enum AS ENUM (
    'none',
    'with_legal',
    'with_customer',
    'resolved'
);

CREATE TYPE public.close_outcome_enum AS ENUM (
    'won',
    'won_provisional',
    'lost'
);

CREATE TYPE public.closed_lost_reason_enum AS ENUM (
    'price',
    'budget',
    'competition',
    'project_cancelled',
    'decision_maker_change',
    'lack_of_funding',
    'customer_dislike',
    'other',
    'lost_to_incumbent',
    'budget_cut',
    'project_deferred',
    'timing_misaligned',
    'internal_build',
    'no_decision',
    'champion_left'
);

CREATE TYPE public.cs_handoff_status_enum AS ENUM (
    'pending',
    'acknowledged'
);

CREATE TYPE public.document_entity_type_enum AS ENUM (
    'account',
    'contact',
    'lead',
    'opportunity'
);

CREATE TYPE public.document_status_enum AS ENUM (
    'pending_upload',
    'uploaded',
    'scanning',
    'ready',
    'quarantined',
    'failed',
    'archived'
);

CREATE TYPE public.document_storage_provider_enum AS ENUM (
    'azure_blob'
);

CREATE TYPE public.engagement_type_enum AS ENUM (
    't_and_m',
    'fixed_bid',
    'managed_services',
    'mixed'
);

CREATE TYPE public.goal_status_enum AS ENUM (
    'active',
    'achieved',
    'abandoned'
);

CREATE TYPE public.hitl_status_enum AS ENUM (
    'not_required',
    'pending',
    'approved',
    'rejected',
    'overridden'
);

CREATE TYPE public.lead_status_enum AS ENUM (
    'new',
    'attempting_contact',
    'engaged',
    'qualified',
    'converted',
    'disqualified'
);

CREATE TYPE public.mql_status_enum AS ENUM (
    'pending',
    'agent_recommended',
    'approved',
    'rejected',
    'not_applicable'
);

CREATE TYPE public.notification_channel_enum AS ENUM (
    'teams',
    'email',
    'in_app'
);

CREATE TYPE public.notification_status_enum AS ENUM (
    'pending',
    'sent',
    'failed',
    'read'
);

CREATE TYPE public.opp_heat_enum AS ENUM (
    'sizzling',
    'hot',
    'warm',
    'cold',
    'comatose'
);

CREATE TYPE public.opp_stage_enum AS ENUM (
    'qualifying',
    'developing',
    'proposing',
    'closing'
);

CREATE TYPE public.opp_sub_status_enum AS ENUM (
    'negotiation',
    'bafo'
);

CREATE TYPE public.partner_type_enum AS ENUM (
    'solution',
    'technology'
);

CREATE TYPE public.quote_status_enum AS ENUM (
    'draft',
    'sent',
    'accepted',
    'declined',
    'superseded'
);

CREATE TYPE public.recording_provider_enum AS ENUM (
    'teams_native',
    'fireflies',
    'notion',
    'manual_upload'
);

CREATE TYPE public.revenue_band_enum AS ENUM (
    'unknown',
    'under_50m',
    'from_50m_to_250m',
    'from_250m_to_1b',
    'over_1b'
);

CREATE TYPE public.role_enum AS ENUM (
    'sales_rep',
    'pre_sales',
    'marketing_lead',
    'sales_ops',
    'sales_manager',
    'exec',
    'restricted_partner',
    'org_admin',
    'super_admin',
    'delivery_pmo_system',
    'delivery_pmo_user',
    'platform_admin',
    'staffing_head',
    'account_manager',
    'recruiter'
);

CREATE TYPE public.sql_status_enum AS ENUM (
    'pending',
    'approved',
    'rejected'
);

CREATE TYPE public.tag_approval_status_enum AS ENUM (
    'pending',
    'approved',
    'rejected'
);

CREATE TYPE public.tag_type_enum AS ENUM (
    'decision',
    'lesson',
    'action_item',
    'mention',
    'sentiment'
);

CREATE TYPE public.transcript_processed_enum AS ENUM (
    'pending',
    'processing',
    'processed',
    'failed'
);

CREATE FUNCTION public.pinacca_audit_immutable() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
  RAISE EXCEPTION 'audit_logs is append-only (Iron Rule 4 / NFR-06)';
END;
$$;

CREATE FUNCTION public.pinacca_normalize_name(name text) RETURNS text
    LANGUAGE sql IMMUTABLE
    AS $_$
  WITH once AS (
    SELECT regexp_replace(
             regexp_replace(
               regexp_replace(name, '[\s,.;]+$', ''),
               '[\s,]+(inc|inc\.|incorporated|llc|pvt|pvt\.|ltd|ltd\.|limited|gmbh|ag)\s*\.?\s*$', '', 'i'),
             '[\s,.;]+$', '') AS v
  ), twice AS (
    SELECT regexp_replace(
             regexp_replace(
               regexp_replace(v, '[\s,.;]+$', ''),
               '[\s,]+(inc|inc\.|incorporated|llc|pvt|pvt\.|ltd|ltd\.|limited|gmbh|ag)\s*\.?\s*$', '', 'i'),
             '[\s,.;]+$', '') AS v
    FROM once
  )
  SELECT lower(btrim(regexp_replace(v, '\s+', ' ', 'g'))) FROM twice;
$_$;

CREATE FUNCTION public.research_person_decisions_delete() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
            DELETE FROM agent_decisions
             WHERE org_id = OLD.org_id
               AND linked_entity_type = 'research_subjects'
               AND linked_entity_id = OLD.id;
            RETURN OLD;
        END;
        $$;

CREATE TABLE public.account_intelligence (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    account_id uuid NOT NULL,
    decision_makers jsonb DEFAULT '[]'::jsonb NOT NULL,
    recent_news jsonb DEFAULT '[]'::jsonb NOT NULL,
    sources jsonb DEFAULT '[]'::jsonb NOT NULL,
    web_search_used boolean DEFAULT false NOT NULL,
    captured_at timestamp with time zone NOT NULL,
    source_agent character varying(40),
    agent_decision_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.accounts (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    normalized_name character varying(255) NOT NULL,
    domain character varying(255),
    revenue_band public.revenue_band_enum,
    country character varying(100),
    region_id uuid,
    employee_count integer,
    public_revenue_usd numeric(18,2),
    parent_account_id uuid,
    is_sister_company boolean DEFAULT false NOT NULL,
    account_status public.account_status_enum DEFAULT 'prospect'::public.account_status_enum NOT NULL,
    owner_user_id uuid,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    phone character varying(50),
    website character varying(255),
    ownership character varying(30),
    address_street1 character varying(255),
    address_street2 character varying(255),
    address_city character varying(120),
    address_state character varying(120),
    address_postal_code character varying(20),
    description text,
    primary_contact_id uuid,
    industry_type_id uuid,
    source_system character varying(64),
    source_record_id character varying(128),
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    agreement_status character varying(20),
    agreement_date date,
    agreement_end_date date,
    CONSTRAINT ck_accounts_ck_accounts_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.action_intents (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    intent_type character varying(60) NOT NULL,
    actor_kind character varying(10) NOT NULL,
    actor_agent_id character varying(50),
    on_behalf_of_user_id uuid NOT NULL,
    subject_type character varying(40) NOT NULL,
    subject_id uuid,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    evidence_refs jsonb DEFAULT '[]'::jsonb NOT NULL,
    status public.action_intent_status_enum NOT NULL,
    idempotency_key character varying(128) NOT NULL,
    correlation_id uuid NOT NULL,
    approval_request_id uuid,
    agent_decision_id uuid,
    result jsonb,
    error text,
    executed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.action_items (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    source_activity_id uuid,
    opportunity_id uuid,
    lead_id uuid,
    owner_user_id uuid,
    owner_role character varying(50),
    description text NOT NULL,
    due_date date,
    status public.action_item_status_enum DEFAULT 'open'::public.action_item_status_enum NOT NULL,
    completed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    requirement_id uuid,
    account_id uuid,
    contact_id uuid,
    CONSTRAINT ck_action_items_ck_action_items_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.activities (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    activity_type public.activity_type_enum NOT NULL,
    subject character varying(500),
    body text,
    occurred_at timestamp with time zone NOT NULL,
    account_id uuid,
    contact_id uuid,
    lead_id uuid,
    opportunity_id uuid,
    participants jsonb,
    transcript_id uuid,
    extracted_by_agent boolean DEFAULT false NOT NULL,
    hitl_approved_at timestamp with time zone,
    hitl_approved_by_user_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    call_outcome character varying(20),
    owner_user_id uuid,
    owner_role character varying(50),
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    requirement_id uuid,
    meeting_source character varying(30),
    pain_points text,
    upcoming_projects text,
    CONSTRAINT ck_activities_ck_activities_at_least_one_link CHECK (((account_id IS NOT NULL) OR (contact_id IS NOT NULL) OR (lead_id IS NOT NULL) OR (opportunity_id IS NOT NULL))),
    CONSTRAINT ck_activities_ck_activities_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[]))),
    CONSTRAINT ck_activities_ck_activities_meeting_source_known CHECK (((meeting_source IS NULL) OR ((meeting_source)::text = ANY ((ARRAY['net_new_lead_list'::character varying, 'msa_new_manager'::character varying, 'msa_check_in'::character varying])::text[]))))
);

CREATE TABLE public.adoption_events (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    event_type character varying(100) NOT NULL,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    metadata jsonb
);

CREATE TABLE public.agent_decisions (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    agent_id character varying(50) NOT NULL,
    agent_version character varying(20) NOT NULL,
    triggered_by character varying(50) NOT NULL,
    input_summary text,
    output jsonb NOT NULL,
    confidence numeric(4,3) NOT NULL,
    rationale text,
    latency_ms integer NOT NULL,
    llm_provider character varying(50) NOT NULL,
    llm_cost_usd numeric(10,4),
    hitl_status public.hitl_status_enum DEFAULT 'not_required'::public.hitl_status_enum NOT NULL,
    hitl_decided_by_user_id uuid,
    hitl_decided_at timestamp with time zone,
    linked_entity_type character varying(50),
    linked_entity_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    prompt_version character varying(40),
    model_name character varying(100),
    input_hash character varying(64),
    CONSTRAINT ck_agent_decisions_ck_agent_decisions_confidence_range CHECK (((confidence >= (0)::numeric) AND (confidence <= (1)::numeric)))
);

CREATE TABLE public.agent_settings (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    agent_id character varying(40) NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    gate_state public.agent_gate_state_enum DEFAULT 'beta'::public.agent_gate_state_enum NOT NULL,
    confidence_threshold_override numeric(4,3),
    acceptance_rate_threshold_override numeric(4,3),
    override_rate_ceiling_override numeric(4,3),
    cost_ceiling_per_call_usd_override numeric(10,4),
    gate_state_changed_at timestamp with time zone,
    gate_state_changed_by_user_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.approval_requests (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    request_type character varying(50) NOT NULL,
    entity_type character varying(40) NOT NULL,
    entity_id uuid,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    rationale text NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    approver_role_required character varying(40) NOT NULL,
    requested_by_user_id uuid NOT NULL,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    sla_due_at timestamp with time zone NOT NULL,
    decided_by_user_id uuid,
    decided_at timestamp with time zone,
    decision_note text,
    executed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.audit_logs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid,
    action character varying(100) NOT NULL,
    entity_type character varying(50) NOT NULL,
    entity_id uuid,
    context jsonb DEFAULT '{}'::jsonb NOT NULL,
    ip_address inet,
    user_agent character varying(512),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.bob_snapshots (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    snapshot_at timestamp with time zone NOT NULL,
    period_start date NOT NULL,
    period_end date NOT NULL,
    salesperson_user_id uuid,
    service_offering_id uuid,
    bob_amount numeric(14,2) NOT NULL,
    currency character varying(3) NOT NULL,
    source_system character varying(50) NOT NULL,
    source_reference character varying(200),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.bookmarks (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    entity_type character varying(20) NOT NULL,
    entity_id uuid NOT NULL,
    label character varying(255) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.bulk_import_jobs (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    entity_type character varying(20) NOT NULL,
    file_name character varying(255) NOT NULL,
    status character varying(20) DEFAULT 'uploaded'::character varying NOT NULL,
    uploaded_by_user_id uuid NOT NULL,
    uploaded_at timestamp with time zone DEFAULT now() NOT NULL,
    total_rows integer DEFAULT 0 NOT NULL,
    rows_pending_review integer DEFAULT 0 NOT NULL,
    rows_accepted integer DEFAULT 0 NOT NULL,
    rows_rejected integer DEFAULT 0 NOT NULL,
    rows_committed integer DEFAULT 0 NOT NULL,
    rows_failed integer DEFAULT 0 NOT NULL,
    committed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    promise_open_deals boolean DEFAULT false NOT NULL
);

CREATE TABLE public.bulk_import_rows (
    id uuid NOT NULL,
    job_id uuid NOT NULL,
    row_number integer NOT NULL,
    raw_data jsonb NOT NULL,
    status character varying(20) DEFAULT 'pending_review'::character varying NOT NULL,
    matched_entity_id uuid,
    dedup_similarity numeric(5,3),
    validation_error text,
    committed_entity_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    org_id uuid NOT NULL
);

CREATE TABLE public.claim_status_surface (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    nda_status public.claim_artefact_status_enum,
    msa_status public.claim_artefact_status_enum,
    sow_status public.claim_artefact_status_enum,
    redline_state public.claim_redline_state_enum,
    last_synced_at timestamp with time zone NOT NULL,
    claim_object_ids jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.contacts (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    account_id uuid,
    first_name character varying(100),
    last_name character varying(100),
    email character varying(255),
    phone character varying(50),
    title character varying(150),
    linkedin_url text,
    is_primary boolean DEFAULT false NOT NULL,
    is_decision_maker boolean DEFAULT false NOT NULL,
    is_influencer boolean DEFAULT false NOT NULL,
    in_buying_committee boolean DEFAULT false NOT NULL,
    owner_user_id uuid,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    lifecycle_stage character varying(40),
    lead_status character varying(40),
    preferred_channel character varying(40),
    last_interaction_at timestamp with time zone,
    source_system character varying(64),
    source_record_id character varying(128),
    notes text,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    is_hiring_manager boolean DEFAULT false NOT NULL,
    contact_department character varying(150),
    reports_to character varying(150),
    team_size character varying(50),
    hires_for character varying(255),
    contact_source character varying(100),
    location character varying(150),
    next_follow_up_on date,
    next_follow_up_note character varying(500),
    CONSTRAINT ck_contacts_ck_contacts_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.customer_success_handoffs (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    account_id uuid NOT NULL,
    from_owner_user_id uuid,
    status public.cs_handoff_status_enum DEFAULT 'pending'::public.cs_handoff_status_enum NOT NULL,
    summary text,
    evidence_refs jsonb DEFAULT '[]'::jsonb NOT NULL,
    source_intent_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.deal_assessments (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    trigger character varying(40) NOT NULL,
    signals jsonb NOT NULL,
    risks jsonb DEFAULT '[]'::jsonb NOT NULL,
    risk_score integer DEFAULT 0 NOT NULL,
    narrative text,
    evidence_refs jsonb DEFAULT '[]'::jsonb NOT NULL,
    agent_decision_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.digest_subscriptions (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    digest_type character varying(40) NOT NULL,
    day_of_week integer,
    local_hour integer DEFAULT 8 NOT NULL,
    user_timezone character varying(64) DEFAULT 'UTC'::character varying NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    last_sent_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.documents (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    entity_type public.document_entity_type_enum NOT NULL,
    entity_id uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    uploaded_by_user_id uuid NOT NULL,
    original_filename character varying(255) NOT NULL,
    display_name character varying(255) NOT NULL,
    content_type character varying(255) NOT NULL,
    size_bytes bigint,
    checksum_sha256 character varying(64),
    storage_provider public.document_storage_provider_enum DEFAULT 'azure_blob'::public.document_storage_provider_enum NOT NULL,
    storage_container character varying(255) NOT NULL,
    storage_object_key character varying(1024) NOT NULL,
    status public.document_status_enum DEFAULT 'pending_upload'::public.document_status_enum NOT NULL,
    failure_reason text,
    archived_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    category character varying(32),
    tags character varying(32)[] DEFAULT '{}'::character varying[] NOT NULL
);

CREATE TABLE public.down_size_events (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    applied_at timestamp with time zone NOT NULL,
    applied_by_user_id uuid NOT NULL,
    original_tcv numeric(14,2) NOT NULL,
    new_tcv numeric(14,2) NOT NULL,
    currency character varying(3) NOT NULL,
    original_end_date date,
    new_end_date date,
    reason text,
    supporting_email_ref text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.email_templates (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    category character varying(80) DEFAULT 'General'::character varying NOT NULL,
    subject character varying(500) DEFAULT ''::character varying NOT NULL,
    body text DEFAULT ''::text NOT NULL,
    is_shared boolean DEFAULT true NOT NULL,
    author_user_id uuid,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.goals_aspirations (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    account_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    target_tcv numeric(14,2),
    target_currency character varying(3) NOT NULL,
    fiscal_year integer NOT NULL,
    status public.goal_status_enum DEFAULT 'active'::public.goal_status_enum NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.gtm_targets (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    fiscal_year integer NOT NULL,
    service_offering_id uuid NOT NULL,
    salesperson_user_id uuid,
    target_amount numeric(14,2) NOT NULL,
    currency character varying(3) NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    version_label character varying(100),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    quarter integer,
    region_id uuid
);

CREATE TABLE public.industry_types (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name character varying(100) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.integration_health (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    integration_name character varying(50) NOT NULL,
    circuit_state public.circuit_state_enum DEFAULT 'closed'::public.circuit_state_enum NOT NULL,
    last_failure_at timestamp with time zone,
    last_success_at timestamp with time zone,
    failure_streak integer DEFAULT 0 NOT NULL,
    degraded_mode_message text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.knowledge_articles (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    title character varying(255) NOT NULL,
    category character varying(80) DEFAULT 'General'::character varying NOT NULL,
    body text DEFAULT ''::text NOT NULL,
    tags text,
    is_published boolean DEFAULT true NOT NULL,
    author_user_id uuid,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.lead_sources (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    code character varying(40) NOT NULL,
    label character varying(100) NOT NULL,
    icon character varying(40),
    sort_order integer DEFAULT 0 NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    is_system boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.lead_statuses_display (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    code character varying(40) NOT NULL,
    label character varying(100) NOT NULL,
    color character varying(40) DEFAULT 'muted'::character varying NOT NULL,
    icon character varying(40),
    sort_order integer DEFAULT 0 NOT NULL,
    show_as_kpi_card boolean DEFAULT false NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.lead_sub_channels (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    source_channel character varying(40) NOT NULL,
    label character varying(100) NOT NULL,
    icon character varying(40),
    sort_order integer DEFAULT 0 NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.leads (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    subject character varying(500) NOT NULL,
    account_id uuid,
    primary_contact_id uuid,
    source_channel character varying(40),
    source_sub_channel character varying(100),
    status public.lead_status_enum DEFAULT 'new'::public.lead_status_enum NOT NULL,
    mql_status public.mql_status_enum DEFAULT 'pending'::public.mql_status_enum NOT NULL,
    mql_score numeric(5,2),
    mql_scored_at timestamp with time zone,
    sql_status public.sql_status_enum DEFAULT 'pending'::public.sql_status_enum NOT NULL,
    has_promise boolean DEFAULT false NOT NULL,
    first_contact_at timestamp with time zone,
    owner_user_id uuid,
    region_id uuid,
    converted_opportunity_id uuid,
    close_without_conversion_reason text,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    capture_duration_ms integer,
    estimated_value numeric(18,2),
    currency character(3),
    bant_state jsonb,
    contact_first_name character varying(100),
    contact_last_name character varying(100),
    contact_email character varying(255),
    contact_phone character varying(50),
    contact_title character varying(150),
    company_name character varying(255),
    description text,
    admin_removed_at timestamp with time zone,
    admin_removed_by uuid,
    source_system character varying(64),
    source_record_id character varying(128),
    mql_approved_at timestamp with time zone,
    mql_approved_by uuid,
    sql_approved_at timestamp with time zone,
    sql_approved_by uuid,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    staffing_type character varying(30),
    hiring_manager_contact_id uuid,
    lead_origin character varying(30),
    estimated_positions integer,
    est_bill_rate numeric(12,2),
    est_pay_rate numeric(12,2),
    est_salary numeric(14,2),
    est_fee_pct numeric(5,2),
    est_project_value numeric(14,2),
    est_project_cost numeric(14,2),
    company_website character varying(255),
    company_industry_type_id uuid,
    company_employee_count integer,
    company_city character varying(120),
    company_country character varying(2),
    lead_start character varying(20),
    CONSTRAINT ck_leads_ck_leads_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.llm_configs (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    provider_kind character varying(32) DEFAULT 'default'::character varying NOT NULL,
    base_url character varying(500) DEFAULT ''::character varying NOT NULL,
    api_key_encrypted text DEFAULT ''::text NOT NULL,
    default_model character varying(120) DEFAULT ''::character varying NOT NULL,
    embedding_model character varying(120) DEFAULT ''::character varying NOT NULL,
    routes jsonb DEFAULT '{}'::jsonb NOT NULL,
    enabled boolean DEFAULT false NOT NULL,
    last_test_at timestamp with time zone,
    last_test_ok boolean,
    last_test_message character varying(500) DEFAULT ''::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.meeting_transcripts (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    meeting_id character varying(100),
    provider public.recording_provider_enum NOT NULL,
    recorded_at timestamp with time zone NOT NULL,
    participants jsonb NOT NULL,
    transcript_text text NOT NULL,
    object_key text,
    consent_captured boolean DEFAULT false NOT NULL,
    consent_evidence_ref text,
    processed_status public.transcript_processed_enum DEFAULT 'pending'::public.transcript_processed_enum NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    embedding public.vector(1536),
    summary_json jsonb
);

CREATE TABLE public.migration_backfill_archive (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    revision character varying(64) NOT NULL,
    table_name character varying(63) NOT NULL,
    row_id uuid NOT NULL,
    row_json jsonb NOT NULL,
    recorded_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.migration_backfill_quarantine (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    revision character varying(64) NOT NULL,
    table_name character varying(63) NOT NULL,
    row_id uuid NOT NULL,
    reason character varying(500) NOT NULL,
    detail jsonb DEFAULT '{}'::jsonb NOT NULL,
    recorded_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.migration_backfill_undo (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    revision character varying(64) NOT NULL,
    table_name character varying(63) NOT NULL,
    column_name character varying(63) NOT NULL,
    row_id uuid NOT NULL,
    old_value text,
    new_value text,
    recorded_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.migration_runs (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    connector character varying(32) NOT NULL,
    entity character varying(32) NOT NULL,
    completed_at timestamp with time zone,
    rows_total integer DEFAULT 0 NOT NULL,
    rows_created integer DEFAULT 0 NOT NULL,
    rows_skipped integer DEFAULT 0 NOT NULL,
    error_count integer DEFAULT 0 NOT NULL,
    run_by_user_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.notifications (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    recipient_user_id uuid NOT NULL,
    channel public.notification_channel_enum NOT NULL,
    title character varying(255) NOT NULL,
    body text NOT NULL,
    linked_entity_type character varying(50),
    linked_entity_id uuid,
    status public.notification_status_enum DEFAULT 'pending'::public.notification_status_enum NOT NULL,
    sent_at timestamp with time zone,
    read_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.operations_reviews (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    trigger character varying(40) NOT NULL,
    fiscal_year integer,
    summary jsonb NOT NULL,
    escalations jsonb DEFAULT '[]'::jsonb NOT NULL,
    changed_since_prev jsonb DEFAULT '{}'::jsonb NOT NULL,
    narrative text,
    evidence_refs jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.opportunities (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    short_id character varying(20) NOT NULL,
    name character varying(255) NOT NULL,
    account_id uuid,
    primary_contact_id uuid,
    originating_lead_id uuid,
    owner_user_id uuid NOT NULL,
    pre_sales_lead_user_id uuid,
    service_offering_id uuid NOT NULL,
    stage public.opp_stage_enum DEFAULT 'qualifying'::public.opp_stage_enum NOT NULL,
    stage_changed_at timestamp with time zone DEFAULT now() NOT NULL,
    sub_status public.opp_sub_status_enum,
    heat public.opp_heat_enum DEFAULT 'cold'::public.opp_heat_enum NOT NULL,
    probability_pct integer DEFAULT 0 NOT NULL,
    has_promise boolean DEFAULT true NOT NULL,
    tcv_amount numeric(14,2),
    tcv_currency character varying(3) NOT NULL,
    expected_close_date date,
    engagement_type public.engagement_type_enum,
    rfp_flag boolean DEFAULT false NOT NULL,
    poc_required boolean DEFAULT false NOT NULL,
    region_id uuid,
    close_outcome public.close_outcome_enum,
    close_outcome_at timestamp with time zone,
    closed_lost_reason public.closed_lost_reason_enum,
    closed_lost_competitor character varying(255),
    closed_lost_notes text,
    is_pass_through boolean DEFAULT false NOT NULL,
    pass_through_sister_company_id uuid,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    proposal_url character varying(2048),
    handoff_pushed_at timestamp with time zone,
    notes text,
    closed_won_notes text,
    competitor_intel text,
    clm_request_id character varying(100),
    contract_id character varying(100),
    contract_number character varying(100),
    contract_status character varying(30),
    contract_value numeric(14,2),
    contract_currency character varying(3),
    contract_effective_date date,
    contract_expiration_date date,
    contract_renewal_date date,
    contract_last_sync_ts timestamp with time zone,
    source_system character varying(64),
    source_record_id character varying(128),
    closed_won_reasons character varying(255)[] DEFAULT '{}'::character varying[] NOT NULL,
    won_amount numeric(14,2),
    won_currency character varying(3),
    won_amount_source character varying(32),
    source_account_name character varying(255),
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    CONSTRAINT ck_opportunities_ck_opportunities_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[]))),
    CONSTRAINT ck_opportunities_ck_opportunities_probability_range CHECK (((probability_pct >= 0) AND (probability_pct <= 100))),
    CONSTRAINT ck_opportunities_won_amount_currency_together CHECK (((won_amount IS NULL) = (won_currency IS NULL)))
);

CREATE TABLE public.opportunity_goal_tags (
    opportunity_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    org_id uuid NOT NULL
);

CREATE TABLE public.opportunity_partners (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    partner_name character varying(255) NOT NULL,
    partner_type public.partner_type_enum NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.opportunity_service_offerings (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    service_offering_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.org_email_domains (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    domain character varying(255) NOT NULL,
    is_verified boolean DEFAULT false NOT NULL,
    is_primary boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.org_integration_configs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    connector character varying(40) NOT NULL,
    enabled boolean DEFAULT false NOT NULL,
    config jsonb DEFAULT '{}'::jsonb NOT NULL,
    secrets_encrypted jsonb DEFAULT '{}'::jsonb NOT NULL,
    secret_meta jsonb DEFAULT '{}'::jsonb NOT NULL,
    fallback_mode character varying(16) DEFAULT 'fail_closed'::character varying NOT NULL,
    last_test_at timestamp with time zone,
    last_test_ok boolean,
    last_test_message character varying(500) DEFAULT ''::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_org_integration_configs_ck_org_integration_fallback_mode CHECK (((fallback_mode)::text = ANY ((ARRAY['fail_closed'::character varying, 'platform'::character varying])::text[])))
);

CREATE TABLE public.org_webhook_endpoints (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    kind character varying(40) NOT NULL,
    public_token character varying(64) NOT NULL,
    secret_encrypted text DEFAULT ''::text NOT NULL,
    prev_secret_encrypted text DEFAULT ''::text NOT NULL,
    prev_secret_expires_at timestamp with time zone,
    signature_scheme character varying(24) DEFAULT 'hmac_sha256'::character varying NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    last_called_at timestamp with time zone,
    last_status character varying(24) DEFAULT ''::character varying NOT NULL,
    last_error character varying(500) DEFAULT ''::character varying NOT NULL,
    call_count integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.organizations (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    name character varying(255) NOT NULL,
    slug character varying(100) NOT NULL,
    domain character varying(255),
    logo_url character varying(2048),
    settings jsonb DEFAULT '{}'::jsonb NOT NULL,
    subscription_plan character varying(50) DEFAULT 'internal'::character varying NOT NULL,
    ai_budget_usd numeric(10,2) DEFAULT 500.00 NOT NULL,
    ai_spent_usd numeric(10,2) DEFAULT 0.00 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    status character varying(20) DEFAULT 'active'::character varying NOT NULL,
    status_reason character varying(500),
    status_changed_at timestamp with time zone,
    status_changed_by uuid,
    is_platform boolean DEFAULT false NOT NULL,
    sso_enforced boolean DEFAULT false NOT NULL,
    enabled_divisions character varying(16)[] DEFAULT ARRAY['services'::character varying(16), 'staffing'::character varying(16)] NOT NULL,
    CONSTRAINT ck_organizations_ck_organizations_ai_budget_non_negative CHECK ((ai_budget_usd >= (0)::numeric)),
    CONSTRAINT ck_organizations_ck_organizations_ai_spent_non_negative CHECK ((ai_spent_usd >= (0)::numeric)),
    CONSTRAINT ck_organizations_ck_organizations_enabled_divisions_valid CHECK (((cardinality(enabled_divisions) >= 1) AND (enabled_divisions <@ ARRAY['services'::character varying(16), 'staffing'::character varying(16)]))),
    CONSTRAINT ck_organizations_ck_organizations_slug_format CHECK (((slug)::text ~ '^[a-z0-9-]+$'::text)),
    CONSTRAINT ck_organizations_org_status_valid CHECK (((status)::text = ANY ((ARRAY['provisioning'::character varying, 'active'::character varying, 'suspended'::character varying, 'archived'::character varying])::text[])))
);

CREATE TABLE public.password_reset_tokens (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    token_hash character varying(64) NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    used_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.quotes (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    status public.quote_status_enum DEFAULT 'draft'::public.quote_status_enum NOT NULL,
    currency character varying(3) NOT NULL,
    amount numeric(14,2) NOT NULL,
    narrative text,
    artifact_url character varying(2048),
    validity_until date,
    sent_at timestamp with time zone,
    accepted_at timestamp with time zone,
    declined_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    document_sections jsonb,
    email_subject character varying(255),
    email_body text
);

CREATE TABLE public.regions (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    code character varying(16) NOT NULL,
    name character varying(100) NOT NULL,
    default_currency character varying(3) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    org_id uuid NOT NULL,
    source_region_id uuid
);

CREATE TABLE public.requirement_positions (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    requirement_id uuid NOT NULL,
    seq integer NOT NULL,
    outcome character varying(10) DEFAULT 'open'::character varying NOT NULL,
    outcome_reason text,
    decided_by_user_id uuid,
    decided_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    role_id uuid NOT NULL,
    start_date date,
    end_date date,
    loss_reason character varying(20),
    CONSTRAINT ck_requirement_positions_ck_requirement_positions_end_a_cbdb CHECK (((end_date IS NULL) OR (start_date IS NULL) OR (end_date >= start_date))),
    CONSTRAINT ck_requirement_positions_ck_requirement_positions_loss__c6c0 CHECK (((loss_reason IS NULL) OR ((loss_reason)::text = ANY ((ARRAY['rate'::character varying, 'competitor'::character varying, 'client_hold'::character varying, 'other'::character varying])::text[]))))
);

CREATE TABLE public.requirement_role_events (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    division character varying(16) DEFAULT 'staffing'::character varying NOT NULL,
    requirement_id uuid NOT NULL,
    role_id uuid NOT NULL,
    kind character varying(30) NOT NULL,
    occurred_on date NOT NULL,
    candidates integer NOT NULL,
    interview_round character varying(20),
    note text,
    logged_by_user_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    position_id uuid,
    CONSTRAINT ck_requirement_role_events_ck_requirement_role_events_c_f7c3 CHECK (((candidates >= 1) AND (candidates <= 100))),
    CONSTRAINT ck_requirement_role_events_ck_requirement_role_events_d_78e2 CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[]))),
    CONSTRAINT ck_requirement_role_events_ck_requirement_role_events_k_32d5 CHECK (((kind)::text = ANY ((ARRAY['sourcing'::character varying, 'submittal'::character varying, 'interview_scheduled'::character varying, 'interview_completed'::character varying, 'offer'::character varying])::text[]))),
    CONSTRAINT ck_requirement_role_events_ck_requirement_role_events_r_a339 CHECK (((interview_round IS NULL) OR ((interview_round)::text = ANY ((ARRAY['first'::character varying, 'second'::character varying, 'third'::character varying, 'final'::character varying, 'other'::character varying])::text[]))))
);

CREATE TABLE public.requirement_roles (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    division character varying(16) DEFAULT 'staffing'::character varying NOT NULL,
    requirement_id uuid NOT NULL,
    seq integer NOT NULL,
    title character varying(255) NOT NULL,
    staffing_type character varying(30) NOT NULL,
    stage character varying(20) DEFAULT 'open'::character varying NOT NULL,
    status character varying(10) DEFAULT 'open'::character varying NOT NULL,
    closed_at timestamp with time zone,
    start_date date,
    duration_months integer,
    skills text,
    work_mode character varying(20),
    location character varying(150),
    description text,
    bill_rate numeric(12,2),
    pay_rate numeric(12,2),
    vms_fee_pct numeric(5,2),
    salary numeric(14,2),
    fee_pct numeric(5,2),
    project_value numeric(14,2),
    project_cost numeric(14,2),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_requirement_roles_ck_requirement_roles_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.requirements (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    division character varying(16) DEFAULT 'staffing'::character varying NOT NULL,
    short_id character varying(20) NOT NULL,
    title character varying(255) NOT NULL,
    staffing_type character varying(30) NOT NULL,
    account_id uuid NOT NULL,
    lead_id uuid,
    hiring_manager_contact_id uuid,
    owner_user_id uuid NOT NULL,
    region_id uuid,
    location character varying(150),
    work_mode character varying(20),
    skills text,
    description text,
    status character varying(10) DEFAULT 'open'::character varying NOT NULL,
    closed_at timestamp with time zone,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    start_date date,
    duration_months integer,
    bill_rate numeric(12,2),
    pay_rate numeric(12,2),
    vms_fee_pct numeric(5,2),
    salary numeric(14,2),
    fee_pct numeric(5,2),
    project_value numeric(14,2),
    project_cost numeric(14,2),
    stage character varying(20) DEFAULT 'open'::character varying NOT NULL,
    CONSTRAINT ck_requirements_ck_requirements_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.research_competitors (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    subject_id uuid NOT NULL,
    competitor_subject_id uuid NOT NULL,
    snapshot text,
    source_title character varying(300),
    source_url character varying(1000),
    quote text,
    published_at date,
    added_by character varying(10) NOT NULL,
    removed_by_user boolean DEFAULT false NOT NULL,
    date_basis character varying(10) DEFAULT 'published'::character varying NOT NULL,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    CONSTRAINT ck_research_competitors_ck_research_competitors_date_basis CHECK (((date_basis)::text = ANY ((ARRAY['published'::character varying, 'read'::character varying])::text[]))),
    CONSTRAINT ck_research_competitors_ck_research_competitors_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.research_costs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    run_id uuid NOT NULL,
    subject_id uuid,
    company_subject_id uuid,
    agent character varying(40) NOT NULL,
    service character varying(30) NOT NULL,
    units integer NOT NULL,
    unit_kind character varying(20) NOT NULL,
    amount_usd numeric(10,4) NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    CONSTRAINT ck_research_costs_ck_research_costs_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.research_facts (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    subject_id uuid NOT NULL,
    run_id uuid NOT NULL,
    field character varying(40) NOT NULL,
    value text NOT NULL,
    value_number numeric(18,2),
    currency character varying(3),
    value_json jsonb,
    source_title character varying(300) NOT NULL,
    source_url character varying(1000) NOT NULL,
    quote text NOT NULL,
    published_at date NOT NULL,
    retrieved_at timestamp with time zone NOT NULL,
    service character varying(30) NOT NULL,
    date_basis character varying(10) DEFAULT 'published'::character varying NOT NULL,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    CONSTRAINT ck_research_facts_ck_research_facts_date_basis CHECK (((date_basis)::text = ANY ((ARRAY['published'::character varying, 'read'::character varying])::text[]))),
    CONSTRAINT ck_research_facts_ck_research_facts_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.research_items (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    subject_id uuid NOT NULL,
    run_id uuid NOT NULL,
    fingerprint character varying(64) NOT NULL,
    headline character varying(300) NOT NULL,
    summary text NOT NULL,
    kind character varying(20) NOT NULL,
    tone character varying(10) NOT NULL,
    material boolean NOT NULL,
    source_title character varying(300) NOT NULL,
    source_url character varying(1000) NOT NULL,
    quote text NOT NULL,
    published_at date NOT NULL,
    retrieved_at timestamp with time zone NOT NULL,
    service character varying(30) NOT NULL,
    source_count integer DEFAULT 1 NOT NULL,
    extra_sources jsonb DEFAULT '[]'::jsonb NOT NULL,
    company_confirmed boolean DEFAULT false NOT NULL,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    CONSTRAINT ck_research_items_ck_research_items_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.research_runs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    subject_id uuid,
    company_subject_id uuid,
    subject_kind character varying(10) NOT NULL,
    subject_label character varying(255),
    agent character varying(40) DEFAULT 'researcher'::character varying NOT NULL,
    trigger character varying(20) NOT NULL,
    status character varying(12) NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    prompt_version character varying(40) NOT NULL,
    model_name character varying(100) NOT NULL,
    input_hash character varying(64),
    sources_count integer DEFAULT 0 NOT NULL,
    note text,
    agent_decision_id uuid,
    missing_services jsonb,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    CONSTRAINT ck_research_runs_ck_research_runs_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.research_subjects (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    kind character varying(10) NOT NULL,
    display_name character varying(255) NOT NULL,
    normalized_name character varying(255) NOT NULL,
    website_domain character varying(255),
    company_number character varying(40),
    registry character varying(20),
    linkedin_url character varying(500),
    account_id uuid,
    lead_id uuid,
    contact_id uuid,
    company_subject_id uuid,
    origin character varying(20) NOT NULL,
    followed_by_user_id uuid,
    followed_at timestamp with time zone,
    watch boolean DEFAULT false NOT NULL,
    follow_competitors boolean DEFAULT false NOT NULL,
    newsroom_feed_url character varying(500),
    last_run_id uuid,
    last_sweep_at timestamp with time zone,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    CONSTRAINT ck_research_subjects_ck_research_subjects_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.research_views (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    user_id uuid NOT NULL,
    subject_id uuid,
    last_viewed_at timestamp with time zone NOT NULL,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    CONSTRAINT ck_research_views_ck_research_views_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.restricted_partners (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    sister_company_id uuid,
    allowed_account_ids uuid[],
    allowed_user_ids uuid[],
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.revenue_actuals (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    fiscal_year integer NOT NULL,
    fiscal_period integer NOT NULL,
    period_start date NOT NULL,
    period_end date NOT NULL,
    amount numeric(14,2) NOT NULL,
    currency character varying(3) NOT NULL,
    source character varying(20) NOT NULL,
    source_reference character varying(200),
    recognized_at timestamp with time zone NOT NULL,
    entered_by_user_id uuid,
    note text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.revenue_reviews (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    fiscal_year integer NOT NULL,
    trigger character varying(40) NOT NULL,
    metrics jsonb NOT NULL,
    insights jsonb DEFAULT '[]'::jsonb NOT NULL,
    narrative text,
    evidence_refs jsonb DEFAULT '[]'::jsonb NOT NULL,
    agent_decision_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.revenue_snapshots (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    fiscal_year integer NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.role_assignments (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    division character varying(16) DEFAULT 'staffing'::character varying NOT NULL,
    role_id uuid NOT NULL,
    user_id uuid NOT NULL,
    assigned_by_user_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_role_assignments_ck_role_assignments_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.sales_forecasts (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    tcv_amount numeric(14,2) NOT NULL,
    tcv_currency character varying(3) NOT NULL,
    probability_pct integer NOT NULL,
    expected_close_date date,
    stage public.opp_stage_enum NOT NULL,
    has_promise boolean NOT NULL,
    forecast_amount numeric(14,2) NOT NULL,
    forecast_currency character varying(3) NOT NULL,
    recomputed_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.sales_pairings (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    sales_user_id uuid NOT NULL,
    pre_sales_user_id uuid NOT NULL,
    service_offering_id uuid NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.saved_view_recipient_prefs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    view_id uuid NOT NULL,
    user_id uuid NOT NULL,
    is_default boolean DEFAULT false NOT NULL,
    is_hidden boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.saved_view_shares (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    view_id uuid NOT NULL,
    user_id uuid NOT NULL,
    shared_by_user_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.saved_views (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    entity character varying(32) NOT NULL,
    name character varying(120) NOT NULL,
    payload jsonb NOT NULL,
    is_default boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    visibility character varying(16) DEFAULT 'private'::character varying NOT NULL
);

CREATE TABLE public.service_offerings (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    name character varying(100) NOT NULL,
    code character varying(50) NOT NULL,
    parent_id uuid,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.sister_companies (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    name character varying(255) NOT NULL,
    account_id uuid,
    default_attribution_user_id uuid,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.sow_references (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    claim_sow_id character varying(100),
    docusign_envelope_id character varying(100),
    file_object_key text,
    signed_at timestamp with time zone,
    total_amount numeric(14,2) NOT NULL,
    currency character varying(3) NOT NULL,
    payment_terms jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.staffing_benchmarks (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    config jsonb NOT NULL,
    updated_by_user_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.staffmind_messages (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    session_id uuid NOT NULL,
    role character varying(12) NOT NULL,
    content text NOT NULL,
    citations jsonb DEFAULT '[]'::jsonb NOT NULL,
    tool_trace jsonb,
    proposed_action jsonb,
    action_intent_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.staffmind_sessions (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    title character varying(200) NOT NULL,
    anchors jsonb DEFAULT '{}'::jsonb NOT NULL,
    topic_summary text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.teams_channels (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    opportunity_id uuid NOT NULL,
    teams_channel_id character varying(100) NOT NULL,
    channel_name character varying(150) NOT NULL,
    is_archived boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.today_dismissals (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    fingerprint character varying(120) NOT NULL,
    reason character varying(40),
    snoozed_until timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.today_layouts (
    id uuid NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    widgets jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    CONSTRAINT ck_today_layouts_ck_today_layouts_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[])))
);

CREATE TABLE public.transcript_tags (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    transcript_id uuid NOT NULL,
    entity_type character varying(50) NOT NULL,
    entity_id uuid NOT NULL,
    tag_type public.tag_type_enum NOT NULL,
    tag_content text,
    confidence numeric(4,3) NOT NULL,
    approved_by_user_id uuid,
    approved_at timestamp with time zone,
    approval_status public.tag_approval_status_enum DEFAULT 'pending'::public.tag_approval_status_enum NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_transcript_tags_ck_transcript_tags_confidence_range CHECK (((confidence >= (0)::numeric) AND (confidence <= (1)::numeric)))
);

CREATE TABLE public.user_access_logs (
    id uuid NOT NULL,
    org_id uuid,
    user_id uuid,
    action character varying(64) NOT NULL,
    ip character varying(45),
    user_agent character varying(512),
    success boolean DEFAULT true NOT NULL,
    details jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.user_regions (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    user_id uuid NOT NULL,
    region_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.users (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL,
    org_id uuid NOT NULL,
    email character varying(255) NOT NULL,
    entra_object_id character varying(64),
    first_name character varying(100) NOT NULL,
    last_name character varying(100) NOT NULL,
    role public.role_enum NOT NULL,
    avatar_url character varying(2048),
    region_id uuid NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    is_locked boolean DEFAULT false NOT NULL,
    failed_login_attempts integer DEFAULT 0 NOT NULL,
    is_restricted_partner boolean DEFAULT false NOT NULL,
    pre_sales_pair_user_id uuid,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    password_hash character varying(255),
    username character varying(64),
    mobile_number character varying(32),
    department character varying(100),
    job_title character varying(100),
    work_location character varying(100),
    approval_status character varying(16) DEFAULT 'approved'::character varying NOT NULL,
    approval_decided_by uuid,
    approval_decided_at timestamp with time zone,
    approval_notes text,
    mfa_enabled boolean DEFAULT false NOT NULL,
    mfa_secret_encrypted character varying(255),
    mfa_enrolled_at timestamp with time zone,
    timezone character varying(64),
    requested_role character varying(32),
    requested_role_note text,
    data_scope character varying(16) DEFAULT 'organization'::character varying NOT NULL,
    division character varying(16) DEFAULT 'services'::character varying NOT NULL,
    hire_date date,
    reports_to_user_id uuid,
    CONSTRAINT ck_users_ck_users_division_known CHECK (((division)::text = ANY ((ARRAY['services'::character varying, 'staffing'::character varying])::text[]))),
    CONSTRAINT ck_users_ck_users_failed_login_non_negative CHECK ((failed_login_attempts >= 0)),
    CONSTRAINT ck_users_ck_users_reports_to_not_self CHECK (((reports_to_user_id IS NULL) OR (reports_to_user_id <> id)))
);

ALTER TABLE ONLY public.account_intelligence
    ADD CONSTRAINT pk_account_intelligence PRIMARY KEY (id);

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT pk_accounts PRIMARY KEY (id);

ALTER TABLE ONLY public.action_intents
    ADD CONSTRAINT pk_action_intents PRIMARY KEY (id);

ALTER TABLE ONLY public.action_items
    ADD CONSTRAINT pk_action_items PRIMARY KEY (id);

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT pk_activities PRIMARY KEY (id);

ALTER TABLE ONLY public.adoption_events
    ADD CONSTRAINT pk_adoption_events PRIMARY KEY (id);

ALTER TABLE ONLY public.agent_decisions
    ADD CONSTRAINT pk_agent_decisions PRIMARY KEY (id);

ALTER TABLE ONLY public.agent_settings
    ADD CONSTRAINT pk_agent_settings PRIMARY KEY (id);

ALTER TABLE ONLY public.approval_requests
    ADD CONSTRAINT pk_approval_requests PRIMARY KEY (id);

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT pk_audit_logs PRIMARY KEY (id);

ALTER TABLE ONLY public.bob_snapshots
    ADD CONSTRAINT pk_bob_snapshots PRIMARY KEY (id);

ALTER TABLE ONLY public.bookmarks
    ADD CONSTRAINT pk_bookmarks PRIMARY KEY (id);

ALTER TABLE ONLY public.bulk_import_jobs
    ADD CONSTRAINT pk_bulk_import_jobs PRIMARY KEY (id);

ALTER TABLE ONLY public.bulk_import_rows
    ADD CONSTRAINT pk_bulk_import_rows PRIMARY KEY (id);

ALTER TABLE ONLY public.claim_status_surface
    ADD CONSTRAINT pk_claim_status_surface PRIMARY KEY (id);

ALTER TABLE ONLY public.contacts
    ADD CONSTRAINT pk_contacts PRIMARY KEY (id);

ALTER TABLE ONLY public.customer_success_handoffs
    ADD CONSTRAINT pk_customer_success_handoffs PRIMARY KEY (id);

ALTER TABLE ONLY public.deal_assessments
    ADD CONSTRAINT pk_deal_assessments PRIMARY KEY (id);

ALTER TABLE ONLY public.digest_subscriptions
    ADD CONSTRAINT pk_digest_subscriptions PRIMARY KEY (id);

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT pk_documents PRIMARY KEY (id);

ALTER TABLE ONLY public.down_size_events
    ADD CONSTRAINT pk_down_size_events PRIMARY KEY (id);

ALTER TABLE ONLY public.email_templates
    ADD CONSTRAINT pk_email_templates PRIMARY KEY (id);

ALTER TABLE ONLY public.goals_aspirations
    ADD CONSTRAINT pk_goals_aspirations PRIMARY KEY (id);

ALTER TABLE ONLY public.gtm_targets
    ADD CONSTRAINT pk_gtm_targets PRIMARY KEY (id);

ALTER TABLE ONLY public.industry_types
    ADD CONSTRAINT pk_industry_types PRIMARY KEY (id);

ALTER TABLE ONLY public.integration_health
    ADD CONSTRAINT pk_integration_health PRIMARY KEY (id);

ALTER TABLE ONLY public.knowledge_articles
    ADD CONSTRAINT pk_knowledge_articles PRIMARY KEY (id);

ALTER TABLE ONLY public.lead_sources
    ADD CONSTRAINT pk_lead_sources PRIMARY KEY (id);

ALTER TABLE ONLY public.lead_statuses_display
    ADD CONSTRAINT pk_lead_statuses_display PRIMARY KEY (id);

ALTER TABLE ONLY public.lead_sub_channels
    ADD CONSTRAINT pk_lead_sub_channels PRIMARY KEY (id);

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT pk_leads PRIMARY KEY (id);

ALTER TABLE ONLY public.llm_configs
    ADD CONSTRAINT pk_llm_configs PRIMARY KEY (id);

ALTER TABLE ONLY public.meeting_transcripts
    ADD CONSTRAINT pk_meeting_transcripts PRIMARY KEY (id);

ALTER TABLE ONLY public.migration_backfill_archive
    ADD CONSTRAINT pk_migration_backfill_archive PRIMARY KEY (id);

ALTER TABLE ONLY public.migration_backfill_quarantine
    ADD CONSTRAINT pk_migration_backfill_quarantine PRIMARY KEY (id);

ALTER TABLE ONLY public.migration_backfill_undo
    ADD CONSTRAINT pk_migration_backfill_undo PRIMARY KEY (id);

ALTER TABLE ONLY public.migration_runs
    ADD CONSTRAINT pk_migration_runs PRIMARY KEY (id);

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT pk_notifications PRIMARY KEY (id);

ALTER TABLE ONLY public.operations_reviews
    ADD CONSTRAINT pk_operations_reviews PRIMARY KEY (id);

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT pk_opportunities PRIMARY KEY (id);

ALTER TABLE ONLY public.opportunity_goal_tags
    ADD CONSTRAINT pk_opportunity_goal_tags PRIMARY KEY (opportunity_id, goal_id);

ALTER TABLE ONLY public.opportunity_partners
    ADD CONSTRAINT pk_opportunity_partners PRIMARY KEY (id);

ALTER TABLE ONLY public.opportunity_service_offerings
    ADD CONSTRAINT pk_opportunity_service_offerings PRIMARY KEY (id);

ALTER TABLE ONLY public.org_email_domains
    ADD CONSTRAINT pk_org_email_domains PRIMARY KEY (id);

ALTER TABLE ONLY public.org_integration_configs
    ADD CONSTRAINT pk_org_integration_configs PRIMARY KEY (id);

ALTER TABLE ONLY public.org_webhook_endpoints
    ADD CONSTRAINT pk_org_webhook_endpoints PRIMARY KEY (id);

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT pk_organizations PRIMARY KEY (id);

ALTER TABLE ONLY public.password_reset_tokens
    ADD CONSTRAINT pk_password_reset_tokens PRIMARY KEY (id);

ALTER TABLE ONLY public.quotes
    ADD CONSTRAINT pk_quotes PRIMARY KEY (id);

ALTER TABLE ONLY public.regions
    ADD CONSTRAINT pk_regions PRIMARY KEY (id);

ALTER TABLE ONLY public.requirement_positions
    ADD CONSTRAINT pk_requirement_positions PRIMARY KEY (id);

ALTER TABLE ONLY public.requirement_role_events
    ADD CONSTRAINT pk_requirement_role_events PRIMARY KEY (id);

ALTER TABLE ONLY public.requirement_roles
    ADD CONSTRAINT pk_requirement_roles PRIMARY KEY (id);

ALTER TABLE ONLY public.requirements
    ADD CONSTRAINT pk_requirements PRIMARY KEY (id);

ALTER TABLE ONLY public.research_competitors
    ADD CONSTRAINT pk_research_competitors PRIMARY KEY (id);

ALTER TABLE ONLY public.research_costs
    ADD CONSTRAINT pk_research_costs PRIMARY KEY (id);

ALTER TABLE ONLY public.research_facts
    ADD CONSTRAINT pk_research_facts PRIMARY KEY (id);

ALTER TABLE ONLY public.research_items
    ADD CONSTRAINT pk_research_items PRIMARY KEY (id);

ALTER TABLE ONLY public.research_runs
    ADD CONSTRAINT pk_research_runs PRIMARY KEY (id);

ALTER TABLE ONLY public.research_subjects
    ADD CONSTRAINT pk_research_subjects PRIMARY KEY (id);

ALTER TABLE ONLY public.research_views
    ADD CONSTRAINT pk_research_views PRIMARY KEY (id);

ALTER TABLE ONLY public.restricted_partners
    ADD CONSTRAINT pk_restricted_partners PRIMARY KEY (id);

ALTER TABLE ONLY public.revenue_actuals
    ADD CONSTRAINT pk_revenue_actuals PRIMARY KEY (id);

ALTER TABLE ONLY public.revenue_reviews
    ADD CONSTRAINT pk_revenue_reviews PRIMARY KEY (id);

ALTER TABLE ONLY public.revenue_snapshots
    ADD CONSTRAINT pk_revenue_snapshots PRIMARY KEY (id);

ALTER TABLE ONLY public.role_assignments
    ADD CONSTRAINT pk_role_assignments PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_forecasts
    ADD CONSTRAINT pk_sales_forecasts PRIMARY KEY (id);

ALTER TABLE ONLY public.sales_pairings
    ADD CONSTRAINT pk_sales_pairings PRIMARY KEY (id);

ALTER TABLE ONLY public.saved_view_recipient_prefs
    ADD CONSTRAINT pk_saved_view_recipient_prefs PRIMARY KEY (id);

ALTER TABLE ONLY public.saved_view_shares
    ADD CONSTRAINT pk_saved_view_shares PRIMARY KEY (id);

ALTER TABLE ONLY public.saved_views
    ADD CONSTRAINT pk_saved_views PRIMARY KEY (id);

ALTER TABLE ONLY public.service_offerings
    ADD CONSTRAINT pk_service_offerings PRIMARY KEY (id);

ALTER TABLE ONLY public.sister_companies
    ADD CONSTRAINT pk_sister_companies PRIMARY KEY (id);

ALTER TABLE ONLY public.sow_references
    ADD CONSTRAINT pk_sow_references PRIMARY KEY (id);

ALTER TABLE ONLY public.staffing_benchmarks
    ADD CONSTRAINT pk_staffing_benchmarks PRIMARY KEY (id);

ALTER TABLE ONLY public.staffmind_messages
    ADD CONSTRAINT pk_staffmind_messages PRIMARY KEY (id);

ALTER TABLE ONLY public.staffmind_sessions
    ADD CONSTRAINT pk_staffmind_sessions PRIMARY KEY (id);

ALTER TABLE ONLY public.teams_channels
    ADD CONSTRAINT pk_teams_channels PRIMARY KEY (id);

ALTER TABLE ONLY public.today_dismissals
    ADD CONSTRAINT pk_today_dismissals PRIMARY KEY (id);

ALTER TABLE ONLY public.today_layouts
    ADD CONSTRAINT pk_today_layouts PRIMARY KEY (id);

ALTER TABLE ONLY public.transcript_tags
    ADD CONSTRAINT pk_transcript_tags PRIMARY KEY (id);

ALTER TABLE ONLY public.user_access_logs
    ADD CONSTRAINT pk_user_access_logs PRIMARY KEY (id);

ALTER TABLE ONLY public.user_regions
    ADD CONSTRAINT pk_user_regions PRIMARY KEY (id);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT pk_users PRIMARY KEY (id);

ALTER TABLE ONLY public.account_intelligence
    ADD CONSTRAINT uq_account_intelligence_account UNIQUE (org_id, account_id);

ALTER TABLE ONLY public.action_intents
    ADD CONSTRAINT uq_action_intents_org_idem UNIQUE (org_id, idempotency_key);

ALTER TABLE ONLY public.agent_settings
    ADD CONSTRAINT uq_agent_settings_org_agent UNIQUE (org_id, agent_id);

ALTER TABLE ONLY public.bookmarks
    ADD CONSTRAINT uq_bookmark UNIQUE (org_id, user_id, entity_type, entity_id);

ALTER TABLE ONLY public.bulk_import_rows
    ADD CONSTRAINT uq_bulk_import_rows_job_row UNIQUE (org_id, job_id, row_number);

ALTER TABLE ONLY public.claim_status_surface
    ADD CONSTRAINT uq_claim_status_surface_opportunity_id UNIQUE (org_id, opportunity_id);

ALTER TABLE ONLY public.digest_subscriptions
    ADD CONSTRAINT uq_digest_sub_user_type UNIQUE (org_id, user_id, digest_type);

ALTER TABLE ONLY public.gtm_targets
    ADD CONSTRAINT uq_gtm_targets_unique UNIQUE (org_id, fiscal_year, quarter, service_offering_id, salesperson_user_id, region_id, version);

ALTER TABLE ONLY public.industry_types
    ADD CONSTRAINT uq_industry_types_name UNIQUE (name);

ALTER TABLE ONLY public.integration_health
    ADD CONSTRAINT uq_integration_health_org_name UNIQUE (org_id, integration_name);

ALTER TABLE ONLY public.lead_sources
    ADD CONSTRAINT uq_lead_sources_org_code UNIQUE (org_id, code);

ALTER TABLE ONLY public.lead_statuses_display
    ADD CONSTRAINT uq_lead_statuses_display_org_code UNIQUE (org_id, code);

ALTER TABLE ONLY public.lead_sub_channels
    ADD CONSTRAINT uq_lead_sub_channels_org_channel_label UNIQUE (org_id, source_channel, label);

ALTER TABLE ONLY public.llm_configs
    ADD CONSTRAINT uq_llm_configs_org UNIQUE (org_id);

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT uq_opportunities_org_id_short_id UNIQUE (org_id, short_id);

ALTER TABLE ONLY public.opportunity_partners
    ADD CONSTRAINT uq_opportunity_partners_unique UNIQUE (org_id, opportunity_id, partner_name, partner_type);

ALTER TABLE ONLY public.opportunity_service_offerings
    ADD CONSTRAINT uq_opportunity_service_offerings_unique UNIQUE (org_id, opportunity_id, service_offering_id);

ALTER TABLE ONLY public.org_email_domains
    ADD CONSTRAINT uq_org_email_domains_domain UNIQUE (domain);

ALTER TABLE ONLY public.org_integration_configs
    ADD CONSTRAINT uq_org_integration_org_connector UNIQUE (org_id, connector);

ALTER TABLE ONLY public.org_webhook_endpoints
    ADD CONSTRAINT uq_org_webhook_org_kind UNIQUE (org_id, kind);

ALTER TABLE ONLY public.org_webhook_endpoints
    ADD CONSTRAINT uq_org_webhook_public_token UNIQUE (public_token);

ALTER TABLE ONLY public.requirement_positions
    ADD CONSTRAINT uq_requirement_positions_seq UNIQUE (requirement_id, seq);

ALTER TABLE ONLY public.requirement_roles
    ADD CONSTRAINT uq_requirement_roles_seq UNIQUE (requirement_id, seq);

ALTER TABLE ONLY public.requirements
    ADD CONSTRAINT uq_requirements_org_short_id UNIQUE (org_id, short_id);

ALTER TABLE ONLY public.research_competitors
    ADD CONSTRAINT uq_research_competitors_pair UNIQUE (org_id, subject_id, competitor_subject_id);

ALTER TABLE ONLY public.research_items
    ADD CONSTRAINT uq_research_items_fingerprint UNIQUE (org_id, subject_id, fingerprint);

ALTER TABLE ONLY public.research_views
    ADD CONSTRAINT uq_research_views_user_subject UNIQUE (org_id, user_id, subject_id);

ALTER TABLE ONLY public.revenue_actuals
    ADD CONSTRAINT uq_revenue_actuals_idem UNIQUE (org_id, opportunity_id, fiscal_year, fiscal_period, source_reference);

ALTER TABLE ONLY public.role_assignments
    ADD CONSTRAINT uq_role_assignments_role_user UNIQUE (role_id, user_id);

ALTER TABLE ONLY public.sales_forecasts
    ADD CONSTRAINT uq_sales_forecasts_opportunity_id UNIQUE (org_id, opportunity_id);

ALTER TABLE ONLY public.sales_pairings
    ADD CONSTRAINT uq_sales_pairing UNIQUE (org_id, sales_user_id, service_offering_id);

ALTER TABLE ONLY public.saved_views
    ADD CONSTRAINT uq_saved_view_name UNIQUE (org_id, user_id, entity, name);

ALTER TABLE ONLY public.saved_view_recipient_prefs
    ADD CONSTRAINT uq_saved_view_pref UNIQUE (view_id, user_id);

ALTER TABLE ONLY public.saved_view_shares
    ADD CONSTRAINT uq_saved_view_share UNIQUE (view_id, user_id);

ALTER TABLE ONLY public.service_offerings
    ADD CONSTRAINT uq_service_offerings_org_id_code UNIQUE (org_id, code);

ALTER TABLE ONLY public.staffing_benchmarks
    ADD CONSTRAINT uq_staffing_benchmarks_org UNIQUE (org_id);

ALTER TABLE ONLY public.teams_channels
    ADD CONSTRAINT uq_teams_channels_opportunity_id UNIQUE (org_id, opportunity_id);

ALTER TABLE ONLY public.today_dismissals
    ADD CONSTRAINT uq_today_dismissal UNIQUE (org_id, user_id, fingerprint);

ALTER TABLE ONLY public.today_layouts
    ADD CONSTRAINT uq_today_layout_division UNIQUE (org_id, user_id, division);

ALTER TABLE ONLY public.user_regions
    ADD CONSTRAINT uq_user_regions_user_region UNIQUE (user_id, region_id);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT uq_users_org_id_email UNIQUE (org_id, email);

CREATE INDEX ix_account_intelligence_account_id ON public.account_intelligence USING btree (account_id);

CREATE INDEX ix_account_intelligence_org_id ON public.account_intelligence USING btree (org_id);

CREATE INDEX ix_accounts_domain ON public.accounts USING btree (domain);

CREATE INDEX ix_accounts_industry_type_id ON public.accounts USING btree (industry_type_id);

CREATE INDEX ix_accounts_normalized_name ON public.accounts USING btree (normalized_name);

CREATE INDEX ix_accounts_normalized_name_trgm ON public.accounts USING gin (normalized_name public.gin_trgm_ops);

CREATE INDEX ix_accounts_org_division ON public.accounts USING btree (org_id, division);

CREATE INDEX ix_accounts_org_id ON public.accounts USING btree (org_id);

CREATE INDEX ix_accounts_region_id ON public.accounts USING btree (region_id);

CREATE INDEX ix_accounts_source_system ON public.accounts USING btree (org_id, source_system);

CREATE INDEX ix_action_intents_intent_type ON public.action_intents USING btree (intent_type);

CREATE INDEX ix_action_intents_org_id ON public.action_intents USING btree (org_id);

CREATE INDEX ix_action_intents_status ON public.action_intents USING btree (status);

CREATE INDEX ix_action_items_account_id ON public.action_items USING btree (account_id) WHERE (account_id IS NOT NULL);

CREATE INDEX ix_action_items_contact_id ON public.action_items USING btree (contact_id) WHERE (contact_id IS NOT NULL);

CREATE INDEX ix_action_items_org_division ON public.action_items USING btree (org_id, division);

CREATE INDEX ix_action_items_org_id ON public.action_items USING btree (org_id);

CREATE INDEX ix_action_items_requirement_id ON public.action_items USING btree (requirement_id) WHERE (requirement_id IS NOT NULL);

CREATE INDEX ix_activities_org_division ON public.activities USING btree (org_id, division);

CREATE INDEX ix_activities_org_id ON public.activities USING btree (org_id);

CREATE INDEX ix_activities_owner_user_id ON public.activities USING btree (owner_user_id);

CREATE INDEX ix_activities_requirement_id ON public.activities USING btree (requirement_id) WHERE (requirement_id IS NOT NULL);

CREATE INDEX ix_adoption_events_event_type ON public.adoption_events USING btree (event_type);

CREATE INDEX ix_adoption_events_occurred_at ON public.adoption_events USING btree (occurred_at);

CREATE INDEX ix_adoption_events_org_id ON public.adoption_events USING btree (org_id);

CREATE INDEX ix_adoption_events_org_occurred ON public.adoption_events USING btree (org_id, occurred_at);

CREATE INDEX ix_adoption_events_user_id ON public.adoption_events USING btree (user_id);

CREATE INDEX ix_agent_decisions_agent_id ON public.agent_decisions USING btree (agent_id);

CREATE INDEX ix_agent_decisions_org_id ON public.agent_decisions USING btree (org_id);

CREATE INDEX ix_agent_settings_org_id ON public.agent_settings USING btree (org_id);

CREATE INDEX ix_approval_requests_entity ON public.approval_requests USING btree (entity_type, entity_id);

CREATE INDEX ix_approval_requests_org_status ON public.approval_requests USING btree (org_id, status);

CREATE INDEX ix_audit_logs_action ON public.audit_logs USING btree (action);

CREATE INDEX ix_audit_logs_created_at ON public.audit_logs USING btree (created_at DESC);

CREATE INDEX ix_audit_logs_entity ON public.audit_logs USING btree (entity_type, entity_id);

CREATE INDEX ix_audit_logs_org_id ON public.audit_logs USING btree (org_id);

CREATE INDEX ix_bob_snapshots_org_id_period ON public.bob_snapshots USING btree (org_id, period_start, period_end);

CREATE INDEX ix_bookmarks_user_id ON public.bookmarks USING btree (user_id);

CREATE INDEX ix_bulk_import_jobs_org_id ON public.bulk_import_jobs USING btree (org_id);

CREATE INDEX ix_bulk_import_rows_job_id ON public.bulk_import_rows USING btree (job_id);

CREATE INDEX ix_bulk_import_rows_org_id ON public.bulk_import_rows USING btree (org_id);

CREATE INDEX ix_bulk_import_rows_status ON public.bulk_import_rows USING btree (status);

CREATE INDEX ix_contacts_account_id ON public.contacts USING btree (account_id);

CREATE INDEX ix_contacts_org_division ON public.contacts USING btree (org_id, division);

CREATE INDEX ix_contacts_org_id ON public.contacts USING btree (org_id);

CREATE INDEX ix_contacts_source_system ON public.contacts USING btree (org_id, source_system);

CREATE INDEX ix_cs_handoffs_account_id ON public.customer_success_handoffs USING btree (account_id);

CREATE INDEX ix_cs_handoffs_opportunity_id ON public.customer_success_handoffs USING btree (opportunity_id);

CREATE INDEX ix_cs_handoffs_org_id ON public.customer_success_handoffs USING btree (org_id);

CREATE INDEX ix_deal_assessments_opportunity_id ON public.deal_assessments USING btree (opportunity_id);

CREATE INDEX ix_deal_assessments_org_id ON public.deal_assessments USING btree (org_id);

CREATE INDEX ix_digest_subs_active ON public.digest_subscriptions USING btree (is_active);

CREATE INDEX ix_digest_subs_org ON public.digest_subscriptions USING btree (org_id);

CREATE INDEX ix_documents_org_entity ON public.documents USING btree (org_id, entity_type, entity_id);

CREATE INDEX ix_documents_org_entity_category ON public.documents USING btree (org_id, entity_type, entity_id, category);

CREATE INDEX ix_documents_org_id ON public.documents USING btree (org_id);

CREATE INDEX ix_down_size_events_opportunity_id ON public.down_size_events USING btree (opportunity_id);

CREATE INDEX ix_down_size_events_org_id ON public.down_size_events USING btree (org_id);

CREATE INDEX ix_email_templates_org_id ON public.email_templates USING btree (org_id);

CREATE INDEX ix_goals_aspirations_account_id ON public.goals_aspirations USING btree (account_id);

CREATE INDEX ix_goals_aspirations_org_id ON public.goals_aspirations USING btree (org_id);

CREATE INDEX ix_gtm_targets_org_id ON public.gtm_targets USING btree (org_id);

CREATE INDEX ix_knowledge_articles_org_id ON public.knowledge_articles USING btree (org_id);

CREATE INDEX ix_lead_sources_org_id ON public.lead_sources USING btree (org_id);

CREATE INDEX ix_lead_statuses_display_org_id ON public.lead_statuses_display USING btree (org_id);

CREATE INDEX ix_lead_sub_channels_org_channel ON public.lead_sub_channels USING btree (org_id, source_channel);

CREATE INDEX ix_leads_capture_duration_ms ON public.leads USING btree (capture_duration_ms) WHERE (capture_duration_ms IS NOT NULL);

CREATE INDEX ix_leads_org_admin_removed ON public.leads USING btree (org_id, admin_removed_at);

CREATE INDEX ix_leads_org_division ON public.leads USING btree (org_id, division);

CREATE INDEX ix_leads_org_id ON public.leads USING btree (org_id);

CREATE INDEX ix_leads_owner_user_id ON public.leads USING btree (owner_user_id);

CREATE INDEX ix_leads_source_system ON public.leads USING btree (org_id, source_system);

CREATE INDEX ix_leads_status ON public.leads USING btree (status);

CREATE INDEX ix_mba_revision ON public.migration_backfill_archive USING btree (revision, table_name);

CREATE INDEX ix_mbq_revision ON public.migration_backfill_quarantine USING btree (revision, table_name);

CREATE INDEX ix_mbu_revision ON public.migration_backfill_undo USING btree (revision, table_name);

CREATE INDEX ix_meeting_transcripts_org_id ON public.meeting_transcripts USING btree (org_id);

CREATE INDEX ix_migration_runs_org_id ON public.migration_runs USING btree (org_id);

CREATE INDEX ix_migration_runs_recent ON public.migration_runs USING btree (org_id, connector, entity, completed_at);

CREATE INDEX ix_notifications_org_user_status ON public.notifications USING btree (org_id, recipient_user_id, status);

CREATE INDEX ix_operations_reviews_fy ON public.operations_reviews USING btree (fiscal_year);

CREATE INDEX ix_operations_reviews_org_created ON public.operations_reviews USING btree (org_id, created_at);

CREATE INDEX ix_operations_reviews_org_id ON public.operations_reviews USING btree (org_id);

CREATE INDEX ix_opportunities_account_id ON public.opportunities USING btree (account_id);

CREATE INDEX ix_opportunities_clm_request_id ON public.opportunities USING btree (clm_request_id);

CREATE INDEX ix_opportunities_closed_won_reasons ON public.opportunities USING gin (closed_won_reasons);

CREATE INDEX ix_opportunities_contract_id ON public.opportunities USING btree (contract_id);

CREATE INDEX ix_opportunities_expected_close_date ON public.opportunities USING btree (expected_close_date);

CREATE INDEX ix_opportunities_org_division ON public.opportunities USING btree (org_id, division);

CREATE INDEX ix_opportunities_org_id ON public.opportunities USING btree (org_id);

CREATE INDEX ix_opportunities_owner_user_id ON public.opportunities USING btree (owner_user_id);

CREATE INDEX ix_opportunities_source_system ON public.opportunities USING btree (org_id, source_system);

CREATE INDEX ix_opportunities_stage ON public.opportunities USING btree (stage);

CREATE INDEX ix_opportunity_goal_tags_org_id ON public.opportunity_goal_tags USING btree (org_id);

CREATE INDEX ix_opportunity_partners_opportunity_id ON public.opportunity_partners USING btree (opportunity_id);

CREATE INDEX ix_opportunity_partners_org_id ON public.opportunity_partners USING btree (org_id);

CREATE INDEX ix_opportunity_service_offerings_opportunity_id ON public.opportunity_service_offerings USING btree (opportunity_id);

CREATE INDEX ix_opportunity_service_offerings_service_offering_id ON public.opportunity_service_offerings USING btree (service_offering_id);

CREATE INDEX ix_org_email_domains_org_id ON public.org_email_domains USING btree (org_id);

CREATE INDEX ix_org_integration_configs_org_id ON public.org_integration_configs USING btree (org_id);

CREATE INDEX ix_org_webhook_endpoints_org_id ON public.org_webhook_endpoints USING btree (org_id);

CREATE INDEX ix_organizations_domain ON public.organizations USING btree (domain);

CREATE INDEX ix_organizations_status ON public.organizations USING btree (status);

CREATE UNIQUE INDEX ix_password_reset_tokens_token_hash ON public.password_reset_tokens USING btree (token_hash);

CREATE INDEX ix_password_reset_tokens_user_id ON public.password_reset_tokens USING btree (user_id);

CREATE INDEX ix_quotes_opportunity_active ON public.quotes USING btree (opportunity_id, is_deleted);

CREATE INDEX ix_quotes_opportunity_id ON public.quotes USING btree (opportunity_id);

CREATE INDEX ix_quotes_org_id ON public.quotes USING btree (org_id);

CREATE INDEX ix_regions_org_id ON public.regions USING btree (org_id);

CREATE INDEX ix_requirement_positions_org_id ON public.requirement_positions USING btree (org_id);

CREATE INDEX ix_requirement_positions_requirement_id ON public.requirement_positions USING btree (requirement_id);

CREATE INDEX ix_requirement_positions_role ON public.requirement_positions USING btree (org_id, role_id);

CREATE INDEX ix_requirement_positions_won_dates ON public.requirement_positions USING btree (org_id, outcome, end_date);

CREATE INDEX ix_requirement_role_events_kind_day ON public.requirement_role_events USING btree (org_id, kind, occurred_on);

CREATE INDEX ix_requirement_role_events_org_id ON public.requirement_role_events USING btree (org_id);

CREATE INDEX ix_requirement_role_events_position ON public.requirement_role_events USING btree (org_id, position_id);

CREATE INDEX ix_requirement_role_events_role ON public.requirement_role_events USING btree (org_id, role_id, occurred_on);

CREATE INDEX ix_requirement_roles_org_id ON public.requirement_roles USING btree (org_id);

CREATE INDEX ix_requirement_roles_requirement ON public.requirement_roles USING btree (org_id, requirement_id);

CREATE INDEX ix_requirements_account_id ON public.requirements USING btree (account_id);

CREATE INDEX ix_requirements_division ON public.requirements USING btree (division);

CREATE INDEX ix_requirements_lead_id ON public.requirements USING btree (lead_id);

CREATE INDEX ix_requirements_org_id ON public.requirements USING btree (org_id);

CREATE INDEX ix_requirements_owner_user_id ON public.requirements USING btree (owner_user_id);

CREATE INDEX ix_research_competitors_org_division ON public.research_competitors USING btree (org_id, division);

CREATE INDEX ix_research_competitors_org_id ON public.research_competitors USING btree (org_id);

CREATE INDEX ix_research_costs_org_division ON public.research_costs USING btree (org_id, division);

CREATE INDEX ix_research_costs_org_id ON public.research_costs USING btree (org_id);

CREATE INDEX ix_research_costs_org_occurred ON public.research_costs USING btree (org_id, occurred_at);

CREATE INDEX ix_research_costs_org_subject_occurred ON public.research_costs USING btree (org_id, subject_id, occurred_at);

CREATE INDEX ix_research_facts_org_division ON public.research_facts USING btree (org_id, division);

CREATE INDEX ix_research_facts_org_id ON public.research_facts USING btree (org_id);

CREATE INDEX ix_research_facts_org_subject_field ON public.research_facts USING btree (org_id, subject_id, field);

CREATE INDEX ix_research_items_org_division ON public.research_items USING btree (org_id, division);

CREATE INDEX ix_research_items_org_id ON public.research_items USING btree (org_id);

CREATE INDEX ix_research_items_org_subject_published ON public.research_items USING btree (org_id, subject_id, published_at);

CREATE INDEX ix_research_runs_org_division ON public.research_runs USING btree (org_id, division);

CREATE INDEX ix_research_runs_org_id ON public.research_runs USING btree (org_id);

CREATE INDEX ix_research_subjects_normalized_name ON public.research_subjects USING btree (normalized_name);

CREATE INDEX ix_research_subjects_org_division ON public.research_subjects USING btree (org_id, division);

CREATE INDEX ix_research_subjects_org_domain ON public.research_subjects USING btree (org_id, website_domain);

CREATE INDEX ix_research_subjects_org_id ON public.research_subjects USING btree (org_id);

CREATE INDEX ix_research_subjects_website_domain ON public.research_subjects USING btree (website_domain);

CREATE INDEX ix_research_views_org_division ON public.research_views USING btree (org_id, division);

CREATE INDEX ix_research_views_org_id ON public.research_views USING btree (org_id);

CREATE INDEX ix_restricted_partners_org_id ON public.restricted_partners USING btree (org_id);

CREATE INDEX ix_revenue_actuals_org_fy_period ON public.revenue_actuals USING btree (org_id, fiscal_year, fiscal_period);

CREATE INDEX ix_revenue_actuals_org_opp ON public.revenue_actuals USING btree (org_id, opportunity_id);

CREATE INDEX ix_revenue_reviews_fy ON public.revenue_reviews USING btree (fiscal_year);

CREATE INDEX ix_revenue_reviews_org_id ON public.revenue_reviews USING btree (org_id);

CREATE INDEX ix_revenue_snapshots_fy ON public.revenue_snapshots USING btree (fiscal_year);

CREATE INDEX ix_revenue_snapshots_org_id ON public.revenue_snapshots USING btree (org_id);

CREATE INDEX ix_role_assignments_org_id ON public.role_assignments USING btree (org_id);

CREATE INDEX ix_role_assignments_role ON public.role_assignments USING btree (org_id, role_id);

CREATE INDEX ix_role_assignments_user ON public.role_assignments USING btree (org_id, user_id, role_id);

CREATE INDEX ix_sales_forecasts_org_id_close_date ON public.sales_forecasts USING btree (org_id, expected_close_date, has_promise);

CREATE INDEX ix_sales_pairings_org_id ON public.sales_pairings USING btree (org_id);

CREATE INDEX ix_sales_pairings_pre_sales_user_id ON public.sales_pairings USING btree (pre_sales_user_id);

CREATE INDEX ix_sales_pairings_sales_user_id ON public.sales_pairings USING btree (sales_user_id);

CREATE INDEX ix_sales_pairings_service_offering_id ON public.sales_pairings USING btree (service_offering_id);

CREATE INDEX ix_saved_view_shares_recipient ON public.saved_view_shares USING btree (org_id, user_id);

CREATE INDEX ix_saved_views_org_id ON public.saved_views USING btree (org_id);

CREATE INDEX ix_saved_views_owner_entity ON public.saved_views USING btree (org_id, user_id, entity);

CREATE INDEX ix_saved_views_user_id ON public.saved_views USING btree (user_id);

CREATE INDEX ix_service_offerings_org_id ON public.service_offerings USING btree (org_id);

CREATE INDEX ix_sow_references_org_id_opportunity_id ON public.sow_references USING btree (org_id, opportunity_id);

CREATE INDEX ix_staffmind_messages_org_id ON public.staffmind_messages USING btree (org_id);

CREATE INDEX ix_staffmind_messages_session_id ON public.staffmind_messages USING btree (session_id);

CREATE INDEX ix_staffmind_sessions_org_id ON public.staffmind_sessions USING btree (org_id);

CREATE INDEX ix_staffmind_sessions_user_id ON public.staffmind_sessions USING btree (user_id);

CREATE INDEX ix_svrp_user ON public.saved_view_recipient_prefs USING btree (org_id, user_id);

CREATE INDEX ix_today_dismissals_org_id ON public.today_dismissals USING btree (org_id);

CREATE INDEX ix_today_dismissals_user_id ON public.today_dismissals USING btree (user_id);

CREATE INDEX ix_today_layouts_user_id ON public.today_layouts USING btree (user_id);

CREATE INDEX ix_transcript_tags_org_id ON public.transcript_tags USING btree (org_id);

CREATE INDEX ix_user_access_logs_org_created ON public.user_access_logs USING btree (org_id, created_at);

CREATE INDEX ix_user_access_logs_user_created ON public.user_access_logs USING btree (user_id, created_at);

CREATE INDEX ix_user_regions_org_id ON public.user_regions USING btree (org_id);

CREATE INDEX ix_user_regions_region_id ON public.user_regions USING btree (region_id);

CREATE INDEX ix_user_regions_user_id ON public.user_regions USING btree (user_id);

CREATE INDEX ix_users_org_id ON public.users USING btree (org_id);

CREATE UNIQUE INDEX ix_users_org_username ON public.users USING btree (org_id, username) WHERE (username IS NOT NULL);

CREATE INDEX ix_users_region_id ON public.users USING btree (region_id);

CREATE INDEX ix_users_reports_to ON public.users USING btree (org_id, reports_to_user_id);

CREATE UNIQUE INDEX uq_accounts_org_id_id ON public.accounts USING btree (org_id, id);

CREATE UNIQUE INDEX uq_accounts_source_record ON public.accounts USING btree (org_id, source_system, source_record_id) WHERE ((source_system IS NOT NULL) AND (source_record_id IS NOT NULL));

CREATE UNIQUE INDEX uq_bulk_import_jobs_org_id_id ON public.bulk_import_jobs USING btree (org_id, id);

CREATE UNIQUE INDEX uq_contacts_source_record ON public.contacts USING btree (org_id, source_system, source_record_id) WHERE ((source_system IS NOT NULL) AND (source_record_id IS NOT NULL));

CREATE UNIQUE INDEX uq_goals_aspirations_org_id_id ON public.goals_aspirations USING btree (org_id, id);

CREATE UNIQUE INDEX uq_leads_source_record ON public.leads USING btree (org_id, source_system, source_record_id) WHERE ((source_system IS NOT NULL) AND (source_record_id IS NOT NULL));

CREATE UNIQUE INDEX uq_migration_runs_inflight ON public.migration_runs USING btree (org_id, connector, entity) WHERE (completed_at IS NULL);

CREATE UNIQUE INDEX uq_opportunities_org_id_id ON public.opportunities USING btree (org_id, id);

CREATE UNIQUE INDEX uq_opportunities_source_record ON public.opportunities USING btree (org_id, source_system, source_record_id) WHERE ((source_system IS NOT NULL) AND (source_record_id IS NOT NULL));

CREATE UNIQUE INDEX uq_organizations_single_platform ON public.organizations USING btree ((true)) WHERE is_platform;

CREATE UNIQUE INDEX uq_organizations_slug ON public.organizations USING btree (slug);

CREATE UNIQUE INDEX uq_regions_org_code ON public.regions USING btree (org_id, code);

CREATE UNIQUE INDEX uq_regions_org_id_id ON public.regions USING btree (org_id, id);

CREATE UNIQUE INDEX uq_requirement_positions_org_req_id ON public.requirement_positions USING btree (org_id, requirement_id, id);

CREATE UNIQUE INDEX uq_requirement_roles_org_id_id ON public.requirement_roles USING btree (org_id, id);

CREATE UNIQUE INDEX uq_requirement_roles_org_req_id ON public.requirement_roles USING btree (org_id, requirement_id, id);

CREATE UNIQUE INDEX uq_requirements_org_id_id ON public.requirements USING btree (org_id, id);

CREATE UNIQUE INDEX uq_research_subjects_account ON public.research_subjects USING btree (org_id, account_id) WHERE (account_id IS NOT NULL);

CREATE UNIQUE INDEX uq_research_subjects_contact ON public.research_subjects USING btree (org_id, contact_id) WHERE (contact_id IS NOT NULL);

CREATE UNIQUE INDEX uq_research_subjects_lead_kind ON public.research_subjects USING btree (org_id, lead_id, kind) WHERE (lead_id IS NOT NULL);

CREATE UNIQUE INDEX uq_research_views_feed ON public.research_views USING btree (org_id, user_id) WHERE (subject_id IS NULL);

CREATE UNIQUE INDEX uq_service_offerings_org_id_id ON public.service_offerings USING btree (org_id, id);

CREATE UNIQUE INDEX uq_users_org_entra_object_id ON public.users USING btree (org_id, entra_object_id) WHERE (entra_object_id IS NOT NULL);

CREATE UNIQUE INDEX uq_users_org_id_id ON public.users USING btree (org_id, id);

CREATE TRIGGER trg_audit_logs_immutable BEFORE DELETE OR UPDATE ON public.audit_logs FOR EACH ROW EXECUTE FUNCTION public.pinacca_audit_immutable();

CREATE TRIGGER trg_research_person_decisions_delete AFTER DELETE ON public.research_subjects FOR EACH ROW WHEN (((old.kind)::text = 'person'::text)) EXECUTE FUNCTION public.research_person_decisions_delete();

ALTER TABLE ONLY public.account_intelligence
    ADD CONSTRAINT fk_account_intelligence_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.account_intelligence
    ADD CONSTRAINT fk_account_intelligence_agent_decision_id_agent_decisions FOREIGN KEY (agent_decision_id) REFERENCES public.agent_decisions(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.account_intelligence
    ADD CONSTRAINT fk_account_intelligence_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT fk_accounts_deleted_by_users FOREIGN KEY (deleted_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT fk_accounts_industry_type_id FOREIGN KEY (industry_type_id) REFERENCES public.industry_types(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT fk_accounts_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT fk_accounts_owner_user_id_users FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT fk_accounts_parent_account_id_accounts FOREIGN KEY (parent_account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT fk_accounts_primary_contact FOREIGN KEY (primary_contact_id) REFERENCES public.contacts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT fk_accounts_region_id_regions FOREIGN KEY (region_id) REFERENCES public.regions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT fk_accounts_region_same_org FOREIGN KEY (org_id, region_id) REFERENCES public.regions(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.action_intents
    ADD CONSTRAINT fk_action_intents_agent_decision_id_agent_decisions FOREIGN KEY (agent_decision_id) REFERENCES public.agent_decisions(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.action_intents
    ADD CONSTRAINT fk_action_intents_approval_request_id_approval_requests FOREIGN KEY (approval_request_id) REFERENCES public.approval_requests(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.action_intents
    ADD CONSTRAINT fk_action_intents_on_behalf_of_user_id_users FOREIGN KEY (on_behalf_of_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.action_items
    ADD CONSTRAINT fk_action_items_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.action_items
    ADD CONSTRAINT fk_action_items_contact_id_contacts FOREIGN KEY (contact_id) REFERENCES public.contacts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.action_items
    ADD CONSTRAINT fk_action_items_lead_id_leads FOREIGN KEY (lead_id) REFERENCES public.leads(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.action_items
    ADD CONSTRAINT fk_action_items_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.action_items
    ADD CONSTRAINT fk_action_items_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.action_items
    ADD CONSTRAINT fk_action_items_owner_user_id_users FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.action_items
    ADD CONSTRAINT fk_action_items_requirement_id_requirements FOREIGN KEY (requirement_id) REFERENCES public.requirements(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.action_items
    ADD CONSTRAINT fk_action_items_source_activity_id_activities FOREIGN KEY (source_activity_id) REFERENCES public.activities(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_account_same_org FOREIGN KEY (org_id, account_id) REFERENCES public.accounts(org_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_contact_id_contacts FOREIGN KEY (contact_id) REFERENCES public.contacts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_hitl_approved_by_user_id_users FOREIGN KEY (hitl_approved_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_lead_id_leads FOREIGN KEY (lead_id) REFERENCES public.leads(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_opportunity_same_org FOREIGN KEY (org_id, opportunity_id) REFERENCES public.opportunities(org_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_owner_user_id_users FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_requirement_id_requirements FOREIGN KEY (requirement_id) REFERENCES public.requirements(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.activities
    ADD CONSTRAINT fk_activities_requirement_same_org FOREIGN KEY (org_id, requirement_id) REFERENCES public.requirements(org_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.adoption_events
    ADD CONSTRAINT fk_adoption_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.adoption_events
    ADD CONSTRAINT fk_adoption_events_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.agent_decisions
    ADD CONSTRAINT fk_agent_decisions_hitl_decided_by_user_id_users FOREIGN KEY (hitl_decided_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.agent_decisions
    ADD CONSTRAINT fk_agent_decisions_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.agent_settings
    ADD CONSTRAINT fk_agent_settings_gate_state_changed_by_user_id_users FOREIGN KEY (gate_state_changed_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.agent_settings
    ADD CONSTRAINT fk_agent_settings_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.approval_requests
    ADD CONSTRAINT fk_approval_requests_decided_by_user_id_users FOREIGN KEY (decided_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.approval_requests
    ADD CONSTRAINT fk_approval_requests_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.approval_requests
    ADD CONSTRAINT fk_approval_requests_requested_by_user_id_users FOREIGN KEY (requested_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT fk_audit_logs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT fk_audit_logs_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.bob_snapshots
    ADD CONSTRAINT fk_bob_snapshots_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.bob_snapshots
    ADD CONSTRAINT fk_bob_snapshots_salesperson_user_id_users FOREIGN KEY (salesperson_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.bob_snapshots
    ADD CONSTRAINT fk_bob_snapshots_service_offering_id_service_offerings FOREIGN KEY (service_offering_id) REFERENCES public.service_offerings(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.bookmarks
    ADD CONSTRAINT fk_bookmarks_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.bulk_import_jobs
    ADD CONSTRAINT fk_bulk_import_jobs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.bulk_import_jobs
    ADD CONSTRAINT fk_bulk_import_jobs_uploaded_by_user_id_users FOREIGN KEY (uploaded_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.bulk_import_rows
    ADD CONSTRAINT fk_bulk_import_rows_job_id_bulk_import_jobs FOREIGN KEY (job_id) REFERENCES public.bulk_import_jobs(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.bulk_import_rows
    ADD CONSTRAINT fk_bulk_import_rows_job_id_same_org FOREIGN KEY (org_id, job_id) REFERENCES public.bulk_import_jobs(org_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.bulk_import_rows
    ADD CONSTRAINT fk_bulk_import_rows_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.claim_status_surface
    ADD CONSTRAINT fk_claim_status_surface_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.claim_status_surface
    ADD CONSTRAINT fk_claim_status_surface_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.contacts
    ADD CONSTRAINT fk_contacts_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.contacts
    ADD CONSTRAINT fk_contacts_account_same_org FOREIGN KEY (org_id, account_id) REFERENCES public.accounts(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.contacts
    ADD CONSTRAINT fk_contacts_deleted_by_users FOREIGN KEY (deleted_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.contacts
    ADD CONSTRAINT fk_contacts_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.contacts
    ADD CONSTRAINT fk_contacts_owner_user_id_users FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.customer_success_handoffs
    ADD CONSTRAINT fk_customer_success_handoffs_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.customer_success_handoffs
    ADD CONSTRAINT fk_customer_success_handoffs_from_owner_user_id_users FOREIGN KEY (from_owner_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.customer_success_handoffs
    ADD CONSTRAINT fk_customer_success_handoffs_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.deal_assessments
    ADD CONSTRAINT fk_deal_assessments_agent_decision_id_agent_decisions FOREIGN KEY (agent_decision_id) REFERENCES public.agent_decisions(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.deal_assessments
    ADD CONSTRAINT fk_deal_assessments_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.digest_subscriptions
    ADD CONSTRAINT fk_digest_subscriptions_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.digest_subscriptions
    ADD CONSTRAINT fk_digest_subscriptions_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT fk_documents_deleted_by_users FOREIGN KEY (deleted_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT fk_documents_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT fk_documents_owner_user_id_users FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.documents
    ADD CONSTRAINT fk_documents_uploaded_by_user_id_users FOREIGN KEY (uploaded_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.down_size_events
    ADD CONSTRAINT fk_down_size_events_applied_by_user_id_users FOREIGN KEY (applied_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.down_size_events
    ADD CONSTRAINT fk_down_size_events_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.down_size_events
    ADD CONSTRAINT fk_down_size_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.email_templates
    ADD CONSTRAINT fk_email_templates_author_user_id_users FOREIGN KEY (author_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.email_templates
    ADD CONSTRAINT fk_email_templates_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.goals_aspirations
    ADD CONSTRAINT fk_goals_aspirations_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.goals_aspirations
    ADD CONSTRAINT fk_goals_aspirations_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.gtm_targets
    ADD CONSTRAINT fk_gtm_targets_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.gtm_targets
    ADD CONSTRAINT fk_gtm_targets_region_id FOREIGN KEY (region_id) REFERENCES public.regions(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.gtm_targets
    ADD CONSTRAINT fk_gtm_targets_region_same_org FOREIGN KEY (org_id, region_id) REFERENCES public.regions(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.gtm_targets
    ADD CONSTRAINT fk_gtm_targets_salesperson_user_id_users FOREIGN KEY (salesperson_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.gtm_targets
    ADD CONSTRAINT fk_gtm_targets_service_offering_id_service_offerings FOREIGN KEY (service_offering_id) REFERENCES public.service_offerings(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.integration_health
    ADD CONSTRAINT fk_integration_health_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.knowledge_articles
    ADD CONSTRAINT fk_knowledge_articles_author_user_id_users FOREIGN KEY (author_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.knowledge_articles
    ADD CONSTRAINT fk_knowledge_articles_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.lead_sources
    ADD CONSTRAINT fk_lead_sources_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.lead_statuses_display
    ADD CONSTRAINT fk_lead_statuses_display_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.lead_sub_channels
    ADD CONSTRAINT fk_lead_sub_channels_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_admin_removed_by_users FOREIGN KEY (admin_removed_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_company_industry_type_id_industry_types FOREIGN KEY (company_industry_type_id) REFERENCES public.industry_types(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_deleted_by_users FOREIGN KEY (deleted_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_hiring_manager_contact FOREIGN KEY (hiring_manager_contact_id) REFERENCES public.contacts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_mql_approved_by_users FOREIGN KEY (mql_approved_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_owner_user_id_users FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_primary_contact_id_contacts FOREIGN KEY (primary_contact_id) REFERENCES public.contacts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_region_id_regions FOREIGN KEY (region_id) REFERENCES public.regions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_region_same_org FOREIGN KEY (org_id, region_id) REFERENCES public.regions(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.leads
    ADD CONSTRAINT fk_leads_sql_approved_by_users FOREIGN KEY (sql_approved_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.llm_configs
    ADD CONSTRAINT fk_llm_configs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.meeting_transcripts
    ADD CONSTRAINT fk_meeting_transcripts_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.migration_runs
    ADD CONSTRAINT fk_migration_runs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.migration_runs
    ADD CONSTRAINT fk_migration_runs_run_by_user_id_users FOREIGN KEY (run_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT fk_notifications_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT fk_notifications_recipient_user_id_users FOREIGN KEY (recipient_user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_account_same_org FOREIGN KEY (org_id, account_id) REFERENCES public.accounts(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_deleted_by_users FOREIGN KEY (deleted_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_originating_lead_id_leads FOREIGN KEY (originating_lead_id) REFERENCES public.leads(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_owner_user_id_users FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_pre_sales_lead_user_id_users FOREIGN KEY (pre_sales_lead_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_primary_contact_id_contacts FOREIGN KEY (primary_contact_id) REFERENCES public.contacts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_region_id_regions FOREIGN KEY (region_id) REFERENCES public.regions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_region_same_org FOREIGN KEY (org_id, region_id) REFERENCES public.regions(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_service_offering_id_service_offerings FOREIGN KEY (service_offering_id) REFERENCES public.service_offerings(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.opportunities
    ADD CONSTRAINT fk_opportunities_service_offering_same_org FOREIGN KEY (org_id, service_offering_id) REFERENCES public.service_offerings(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.opportunity_goal_tags
    ADD CONSTRAINT fk_opportunity_goal_tags_goal_id_goals_aspirations FOREIGN KEY (goal_id) REFERENCES public.goals_aspirations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.opportunity_goal_tags
    ADD CONSTRAINT fk_opportunity_goal_tags_goal_id_same_org FOREIGN KEY (org_id, goal_id) REFERENCES public.goals_aspirations(org_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.opportunity_goal_tags
    ADD CONSTRAINT fk_opportunity_goal_tags_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.opportunity_goal_tags
    ADD CONSTRAINT fk_opportunity_goal_tags_opportunity_id_same_org FOREIGN KEY (org_id, opportunity_id) REFERENCES public.opportunities(org_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.opportunity_goal_tags
    ADD CONSTRAINT fk_opportunity_goal_tags_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.opportunity_partners
    ADD CONSTRAINT fk_opportunity_partners_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.opportunity_partners
    ADD CONSTRAINT fk_opportunity_partners_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.opportunity_service_offerings
    ADD CONSTRAINT fk_opportunity_service_offerings_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.opportunity_service_offerings
    ADD CONSTRAINT fk_opportunity_service_offerings_service_offering_id_se_3f0b FOREIGN KEY (service_offering_id) REFERENCES public.service_offerings(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.org_email_domains
    ADD CONSTRAINT fk_org_email_domains_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.org_integration_configs
    ADD CONSTRAINT fk_org_integration_configs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.org_webhook_endpoints
    ADD CONSTRAINT fk_org_webhook_endpoints_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT fk_organizations_status_changed_by_users FOREIGN KEY (status_changed_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.password_reset_tokens
    ADD CONSTRAINT fk_password_reset_tokens_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.quotes
    ADD CONSTRAINT fk_quotes_deleted_by_users FOREIGN KEY (deleted_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.quotes
    ADD CONSTRAINT fk_quotes_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.quotes
    ADD CONSTRAINT fk_quotes_opportunity_same_org FOREIGN KEY (org_id, opportunity_id) REFERENCES public.opportunities(org_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.regions
    ADD CONSTRAINT fk_regions_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.regions
    ADD CONSTRAINT fk_regions_source_region_id_regions FOREIGN KEY (source_region_id) REFERENCES public.regions(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.requirement_positions
    ADD CONSTRAINT fk_requirement_positions_decided_by FOREIGN KEY (decided_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.requirement_positions
    ADD CONSTRAINT fk_requirement_positions_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.requirement_positions
    ADD CONSTRAINT fk_requirement_positions_requirement FOREIGN KEY (requirement_id) REFERENCES public.requirements(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.requirement_positions
    ADD CONSTRAINT fk_requirement_positions_requirement_same_org FOREIGN KEY (org_id, requirement_id) REFERENCES public.requirements(org_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.requirement_positions
    ADD CONSTRAINT fk_requirement_positions_role_same_requirement FOREIGN KEY (org_id, requirement_id, role_id) REFERENCES public.requirement_roles(org_id, requirement_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.requirement_role_events
    ADD CONSTRAINT fk_requirement_role_events_logged_by_same_org FOREIGN KEY (org_id, logged_by_user_id) REFERENCES public.users(org_id, id) ON DELETE SET NULL (logged_by_user_id);

ALTER TABLE ONLY public.requirement_role_events
    ADD CONSTRAINT fk_requirement_role_events_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.requirement_role_events
    ADD CONSTRAINT fk_requirement_role_events_position_same_requirement FOREIGN KEY (org_id, requirement_id, position_id) REFERENCES public.requirement_positions(org_id, requirement_id, id) ON DELETE SET NULL (position_id);

ALTER TABLE ONLY public.requirement_role_events
    ADD CONSTRAINT fk_requirement_role_events_role_same_requirement FOREIGN KEY (org_id, requirement_id, role_id) REFERENCES public.requirement_roles(org_id, requirement_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.requirement_roles
    ADD CONSTRAINT fk_requirement_roles_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.requirement_roles
    ADD CONSTRAINT fk_requirement_roles_requirement_same_org FOREIGN KEY (org_id, requirement_id) REFERENCES public.requirements(org_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.requirements
    ADD CONSTRAINT fk_requirements_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.requirements
    ADD CONSTRAINT fk_requirements_account_same_org FOREIGN KEY (org_id, account_id) REFERENCES public.accounts(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.requirements
    ADD CONSTRAINT fk_requirements_deleted_by_users FOREIGN KEY (deleted_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.requirements
    ADD CONSTRAINT fk_requirements_hiring_manager_contact FOREIGN KEY (hiring_manager_contact_id) REFERENCES public.contacts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.requirements
    ADD CONSTRAINT fk_requirements_lead_id_leads FOREIGN KEY (lead_id) REFERENCES public.leads(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.requirements
    ADD CONSTRAINT fk_requirements_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.requirements
    ADD CONSTRAINT fk_requirements_owner_user_id_users FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.requirements
    ADD CONSTRAINT fk_requirements_region_id_regions FOREIGN KEY (region_id) REFERENCES public.regions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.research_competitors
    ADD CONSTRAINT fk_research_competitors_competitor_subject_id_research_subjects FOREIGN KEY (competitor_subject_id) REFERENCES public.research_subjects(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_competitors
    ADD CONSTRAINT fk_research_competitors_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.research_competitors
    ADD CONSTRAINT fk_research_competitors_subject_id_research_subjects FOREIGN KEY (subject_id) REFERENCES public.research_subjects(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_costs
    ADD CONSTRAINT fk_research_costs_company_subject_id_research_subjects FOREIGN KEY (company_subject_id) REFERENCES public.research_subjects(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.research_costs
    ADD CONSTRAINT fk_research_costs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.research_costs
    ADD CONSTRAINT fk_research_costs_run_id_research_runs FOREIGN KEY (run_id) REFERENCES public.research_runs(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_costs
    ADD CONSTRAINT fk_research_costs_subject_id_research_subjects FOREIGN KEY (subject_id) REFERENCES public.research_subjects(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.research_facts
    ADD CONSTRAINT fk_research_facts_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.research_facts
    ADD CONSTRAINT fk_research_facts_run_id_research_runs FOREIGN KEY (run_id) REFERENCES public.research_runs(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_facts
    ADD CONSTRAINT fk_research_facts_subject_id_research_subjects FOREIGN KEY (subject_id) REFERENCES public.research_subjects(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_items
    ADD CONSTRAINT fk_research_items_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.research_items
    ADD CONSTRAINT fk_research_items_run_id_research_runs FOREIGN KEY (run_id) REFERENCES public.research_runs(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_items
    ADD CONSTRAINT fk_research_items_subject_id_research_subjects FOREIGN KEY (subject_id) REFERENCES public.research_subjects(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_runs
    ADD CONSTRAINT fk_research_runs_agent_decision_id_agent_decisions FOREIGN KEY (agent_decision_id) REFERENCES public.agent_decisions(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.research_runs
    ADD CONSTRAINT fk_research_runs_company_subject_id_research_subjects FOREIGN KEY (company_subject_id) REFERENCES public.research_subjects(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.research_runs
    ADD CONSTRAINT fk_research_runs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.research_runs
    ADD CONSTRAINT fk_research_runs_subject_id_research_subjects FOREIGN KEY (subject_id) REFERENCES public.research_subjects(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.research_subjects
    ADD CONSTRAINT fk_research_subjects_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_subjects
    ADD CONSTRAINT fk_research_subjects_company_subject_id_research_subjects FOREIGN KEY (company_subject_id) REFERENCES public.research_subjects(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.research_subjects
    ADD CONSTRAINT fk_research_subjects_contact_id_contacts FOREIGN KEY (contact_id) REFERENCES public.contacts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_subjects
    ADD CONSTRAINT fk_research_subjects_followed_by_user_id_users FOREIGN KEY (followed_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.research_subjects
    ADD CONSTRAINT fk_research_subjects_lead_id_leads FOREIGN KEY (lead_id) REFERENCES public.leads(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_subjects
    ADD CONSTRAINT fk_research_subjects_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.research_views
    ADD CONSTRAINT fk_research_views_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.research_views
    ADD CONSTRAINT fk_research_views_subject_id_research_subjects FOREIGN KEY (subject_id) REFERENCES public.research_subjects(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.research_views
    ADD CONSTRAINT fk_research_views_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.restricted_partners
    ADD CONSTRAINT fk_restricted_partners_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.restricted_partners
    ADD CONSTRAINT fk_restricted_partners_sister_company_id_sister_companies FOREIGN KEY (sister_company_id) REFERENCES public.sister_companies(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.revenue_actuals
    ADD CONSTRAINT fk_revenue_actuals_entered_by_user_id_users FOREIGN KEY (entered_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.revenue_actuals
    ADD CONSTRAINT fk_revenue_actuals_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.revenue_actuals
    ADD CONSTRAINT fk_revenue_actuals_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.revenue_reviews
    ADD CONSTRAINT fk_revenue_reviews_agent_decision_id_agent_decisions FOREIGN KEY (agent_decision_id) REFERENCES public.agent_decisions(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.role_assignments
    ADD CONSTRAINT fk_role_assignments_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.role_assignments
    ADD CONSTRAINT fk_role_assignments_role_same_org FOREIGN KEY (org_id, role_id) REFERENCES public.requirement_roles(org_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.role_assignments
    ADD CONSTRAINT fk_role_assignments_user_same_org FOREIGN KEY (org_id, user_id) REFERENCES public.users(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.sales_forecasts
    ADD CONSTRAINT fk_sales_forecasts_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sales_forecasts
    ADD CONSTRAINT fk_sales_forecasts_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.sales_pairings
    ADD CONSTRAINT fk_sales_pairings_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.sales_pairings
    ADD CONSTRAINT fk_sales_pairings_pre_sales_user_id_users FOREIGN KEY (pre_sales_user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sales_pairings
    ADD CONSTRAINT fk_sales_pairings_sales_user_id_users FOREIGN KEY (sales_user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sales_pairings
    ADD CONSTRAINT fk_sales_pairings_service_offering_id_service_offerings FOREIGN KEY (service_offering_id) REFERENCES public.service_offerings(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.saved_view_shares
    ADD CONSTRAINT fk_saved_view_shares_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.saved_view_shares
    ADD CONSTRAINT fk_saved_view_shares_shared_by FOREIGN KEY (shared_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.saved_view_shares
    ADD CONSTRAINT fk_saved_view_shares_user_id FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.saved_view_shares
    ADD CONSTRAINT fk_saved_view_shares_view_id FOREIGN KEY (view_id) REFERENCES public.saved_views(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.saved_views
    ADD CONSTRAINT fk_saved_views_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.saved_views
    ADD CONSTRAINT fk_saved_views_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.service_offerings
    ADD CONSTRAINT fk_service_offerings_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.service_offerings
    ADD CONSTRAINT fk_service_offerings_parent_id_service_offerings FOREIGN KEY (parent_id) REFERENCES public.service_offerings(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sister_companies
    ADD CONSTRAINT fk_sister_companies_account_id_accounts FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sister_companies
    ADD CONSTRAINT fk_sister_companies_default_attribution_user_id_users FOREIGN KEY (default_attribution_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.sister_companies
    ADD CONSTRAINT fk_sister_companies_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.sow_references
    ADD CONSTRAINT fk_sow_references_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sow_references
    ADD CONSTRAINT fk_sow_references_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.staffing_benchmarks
    ADD CONSTRAINT fk_staffing_benchmarks_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.staffing_benchmarks
    ADD CONSTRAINT fk_staffing_benchmarks_updated_by_same_org FOREIGN KEY (org_id, updated_by_user_id) REFERENCES public.users(org_id, id) ON DELETE SET NULL (updated_by_user_id);

ALTER TABLE ONLY public.staffmind_messages
    ADD CONSTRAINT fk_staffmind_messages_action_intent_id_action_intents FOREIGN KEY (action_intent_id) REFERENCES public.action_intents(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.staffmind_messages
    ADD CONSTRAINT fk_staffmind_messages_session_id_staffmind_sessions FOREIGN KEY (session_id) REFERENCES public.staffmind_sessions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.staffmind_sessions
    ADD CONSTRAINT fk_staffmind_sessions_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.saved_view_recipient_prefs
    ADD CONSTRAINT fk_svrp_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.saved_view_recipient_prefs
    ADD CONSTRAINT fk_svrp_user_id FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.saved_view_recipient_prefs
    ADD CONSTRAINT fk_svrp_view_id FOREIGN KEY (view_id) REFERENCES public.saved_views(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.teams_channels
    ADD CONSTRAINT fk_teams_channels_opportunity_id_opportunities FOREIGN KEY (opportunity_id) REFERENCES public.opportunities(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.teams_channels
    ADD CONSTRAINT fk_teams_channels_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.today_dismissals
    ADD CONSTRAINT fk_today_dismissals_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.today_layouts
    ADD CONSTRAINT fk_today_layouts_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.transcript_tags
    ADD CONSTRAINT fk_transcript_tags_approved_by_user_id_users FOREIGN KEY (approved_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.transcript_tags
    ADD CONSTRAINT fk_transcript_tags_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.transcript_tags
    ADD CONSTRAINT fk_transcript_tags_transcript_id_meeting_transcripts FOREIGN KEY (transcript_id) REFERENCES public.meeting_transcripts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.user_access_logs
    ADD CONSTRAINT fk_user_access_logs_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.user_access_logs
    ADD CONSTRAINT fk_user_access_logs_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.user_regions
    ADD CONSTRAINT fk_user_regions_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.user_regions
    ADD CONSTRAINT fk_user_regions_region_id_regions FOREIGN KEY (region_id) REFERENCES public.regions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.user_regions
    ADD CONSTRAINT fk_user_regions_region_same_org FOREIGN KEY (org_id, region_id) REFERENCES public.regions(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.user_regions
    ADD CONSTRAINT fk_user_regions_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_approval_decided_by FOREIGN KEY (approval_decided_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_deleted_by_users FOREIGN KEY (deleted_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_org_id_organizations FOREIGN KEY (org_id) REFERENCES public.organizations(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_pre_sales_pair_user_id_users FOREIGN KEY (pre_sales_pair_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_region_id_regions FOREIGN KEY (region_id) REFERENCES public.regions(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_region_same_org FOREIGN KEY (org_id, region_id) REFERENCES public.regions(org_id, id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_reports_to_same_org FOREIGN KEY (org_id, reports_to_user_id) REFERENCES public.users(org_id, id) ON DELETE SET NULL (reports_to_user_id);
"""

SEED_SQL = r"""
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('c2e91759-035a-4fc9-b0f9-55ba9e92ae9c', 'Aerospace & Defense', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('b3024e07-8eea-4886-8011-8207393ea9e8', 'Agriculture', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('f029680f-5644-45b6-bb88-7ab1eded66a3', 'Automotive', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('ad39fcf8-29a3-42ff-b75f-4beccb02a2e1', 'Banking', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('9f803668-2e62-4a9b-bbbf-304e3c0923e6', 'Biotechnology', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('aea6bcb7-11b0-476d-b4c8-381b835a7aa7', 'Chemicals', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('db3e66c0-3561-471e-97ed-a12c0819aec7', 'Construction', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('ca977b81-7f4f-4af3-b23d-c4678e017be4', 'Consumer Goods', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('9c21adec-83d7-4d00-8841-42be8e278d26', 'E-commerce', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('75f3d9ab-7210-4bb6-9cfa-3eee743ee15a', 'Education', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('341c7493-7cc9-4bd5-868e-f67934ab2b59', 'Energy & Utilities', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('f3c83b64-8c30-411e-8f73-828ebe8001c6', 'Financial Services', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('1310e0b9-66d1-458e-b728-1096a9df0cc4', 'Food & Beverage', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('642f90b3-2b92-44b4-84a6-50c9fcf66c43', 'Government & Public Sector', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('44a78bea-1a57-408a-889d-7e74f366b9f9', 'Healthcare', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('5e42c731-177d-4388-a542-76644fe0e7ad', 'Hospitality & Travel', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('7bcc0d15-c666-44c2-b477-cd06153672cc', 'Information Technology', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('cd762920-e6ad-43cb-b53d-2f46c1937468', 'Insurance', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('7feb6d8b-cbdd-4099-aec1-6144f5d707a8', 'Legal Services', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('0ee43713-3816-4243-a9bf-bc0fe4f77014', 'Logistics & Transportation', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('17ca294c-19f0-4b7f-b3f1-8d0e4f7bfe61', 'Manufacturing', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('e1d296ea-aacd-4a68-bcd6-e812e1034b62', 'Media & Entertainment', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('7ce3b3fb-1f62-4a33-a4b8-19c5f6ea6545', 'Mining & Metals', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('5cf7af0c-ffa4-495e-8bbb-f497183f1cfd', 'Non-Profit', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('a21a25ca-7b98-4373-8b0f-b02f3719a364', 'Oil & Gas', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('da52d1de-6d19-4f5a-a54c-4c0c288ffed2', 'Pharmaceuticals', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('7bfa3bed-7e6e-4d5f-9a56-e34a7542017f', 'Professional Services', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('70ed675e-79d0-4864-ad03-4a3e5ed1ea91', 'Real Estate', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('5f6ca611-0640-405d-a9de-74860da6a18d', 'Retail', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('1fc1510c-850e-43d8-9918-4d450af9b878', 'Software & SaaS', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('36a6d5e8-fbb2-4157-8f08-176a1a2e1f16', 'Telecommunications', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');
INSERT INTO public.industry_types (id, name, is_active, created_at, updated_at) VALUES ('6df1b408-44e5-495f-abcb-193e759fdddb', 'Textiles & Apparel', true, '2026-12-16 22:50:22.367152+05:30', '2026-12-16 22:50:22.367152+05:30');

INSERT INTO public.organizations (id, name, slug, domain, logo_url, settings, subscription_plan, ai_budget_usd, ai_spent_usd, created_at, updated_at, status, status_reason, status_changed_at, status_changed_by, is_platform, sso_enforced, enabled_divisions) VALUES ('154062b3-e715-4a98-8b99-b739d78cfd21', 'Platform', 'platform', NULL, NULL, '{}', 'internal', 0.00, 0.00, '2026-12-16 22:50:22.43226+05:30', '2026-12-16 22:50:22.43226+05:30', 'active', NULL, NULL, NULL, true, false, '{services,staffing}');

INSERT INTO public.org_email_domains (id, org_id, domain, is_verified, is_primary, created_at, updated_at) VALUES ('d3412824-d489-43b7-a609-9560cd4c9b91', '154062b3-e715-4a98-8b99-b739d78cfd21', 'platform.pinacca.com', true, true, '2026-12-16 22:50:22.446627+05:30', '2026-12-16 22:50:22.446627+05:30');
"""


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql(SCHEMA_SQL)
    bind.exec_driver_sql(SEED_SQL)


def downgrade() -> None:
    raise NotImplementedError(
        "The baseline cannot be downgraded: it would drop every table. "
        "Drop and recreate the database instead."
    )
