"""PostgreSQL tables for the workspace application. Idempotent and additive."""

MIGRATION = """
CREATE TABLE IF NOT EXISTS app_users (
    id uuid PRIMARY KEY,
    email text NOT NULL UNIQUE,
    name text NOT NULL,
    password_hash text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS app_workspaces (
    id uuid PRIMARY KEY,
    tenant text NOT NULL UNIQUE,
    name text NOT NULL,
    sending_domain text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS app_memberships (
    user_id uuid NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL REFERENCES app_workspaces(id) ON DELETE CASCADE,
    role text NOT NULL DEFAULT 'owner',
    PRIMARY KEY (user_id, workspace_id)
);
CREATE TABLE IF NOT EXISTS app_sessions (
    digest text PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL REFERENCES app_workspaces(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS app_sessions_expiry ON app_sessions (expires_at);

CREATE TABLE IF NOT EXISTS app_lists (
    id uuid PRIMARY KEY,
    tenant text NOT NULL,
    name text NOT NULL,
    description text NOT NULL DEFAULT '',
    source_filename text NOT NULL DEFAULT '',
    email_column text NOT NULL,
    columns jsonb NOT NULL DEFAULT '[]',
    next_row integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS app_lists_tenant ON app_lists (tenant, created_at DESC);
CREATE TABLE IF NOT EXISTS app_contacts (
    id bigserial PRIMARY KEY,
    list_id uuid NOT NULL REFERENCES app_lists(id) ON DELETE CASCADE,
    row_number integer NOT NULL,
    email text NOT NULL,
    normalized_email text,
    fields jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (list_id, row_number)
);
CREATE INDEX IF NOT EXISTS app_contacts_email ON app_contacts (list_id, normalized_email);

CREATE TABLE IF NOT EXISTS app_runs (
    job_id uuid PRIMARY KEY REFERENCES verification_jobs(id) ON DELETE CASCADE,
    list_id uuid NOT NULL REFERENCES app_lists(id) ON DELETE CASCADE,
    tenant text NOT NULL,
    profile text NOT NULL,
    contact_count integer NOT NULL,
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS app_runs_list ON app_runs (list_id, created_at DESC);
CREATE TABLE IF NOT EXISTS app_run_rows (
    job_id uuid NOT NULL REFERENCES app_runs(job_id) ON DELETE CASCADE,
    source_row integer NOT NULL,
    contact_id bigint NOT NULL REFERENCES app_contacts(id) ON DELETE CASCADE,
    PRIMARY KEY (job_id, source_row)
);
CREATE INDEX IF NOT EXISTS app_run_rows_contact ON app_run_rows (job_id, contact_id);

CREATE TABLE IF NOT EXISTS app_suppressions (
    id bigserial PRIMARY KEY,
    tenant text NOT NULL,
    scope text NOT NULL CHECK (scope IN ('EMAIL', 'DOMAIN')),
    value text NOT NULL,
    reason text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT 'manual',
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant, scope, value)
);

CREATE TABLE IF NOT EXISTS app_evidence_imports (
    id uuid PRIMARY KEY,
    tenant text NOT NULL,
    source text NOT NULL,
    filename text NOT NULL DEFAULT '',
    sha256 text NOT NULL,
    mapping_version text NOT NULL,
    observed_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    counts jsonb NOT NULL DEFAULT '{}',
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant, sha256)
);
CREATE TABLE IF NOT EXISTS app_evidence (
    import_id uuid NOT NULL REFERENCES app_evidence_imports(id) ON DELETE CASCADE,
    tenant text NOT NULL,
    normalized_email text NOT NULL,
    mailbox text NOT NULL,
    vendor_status text NOT NULL,
    vendor_reason text NOT NULL DEFAULT '',
    flags jsonb NOT NULL DEFAULT '{}',
    observed_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (import_id, normalized_email)
);
CREATE INDEX IF NOT EXISTS app_evidence_lookup
    ON app_evidence (tenant, normalized_email, observed_at DESC);

CREATE TABLE IF NOT EXISTS app_campaigns (
    id uuid PRIMARY KEY,
    tenant text NOT NULL,
    name text NOT NULL,
    list_id uuid REFERENCES app_lists(id) ON DELETE SET NULL,
    profile text NOT NULL,
    status text NOT NULL DEFAULT 'DRAFT'
        CHECK (status IN ('DRAFT', 'ACTIVE', 'PAUSED', 'COMPLETED')),
    sending_domain text NOT NULL DEFAULT '',
    notes text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS app_campaigns_tenant ON app_campaigns (tenant, created_at DESC);
CREATE TABLE IF NOT EXISTS app_releases (
    id uuid PRIMARY KEY,
    campaign_id uuid NOT NULL REFERENCES app_campaigns(id) ON DELETE CASCADE,
    tenant text NOT NULL,
    wave integer NOT NULL,
    job_id uuid,
    status text NOT NULL DEFAULT 'READY' CHECK (status IN ('READY', 'SENT', 'CANCELLED')),
    row_count integer NOT NULL,
    manifest jsonb NOT NULL,
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    sent_at timestamptz,
    UNIQUE (campaign_id, wave)
);
CREATE TABLE IF NOT EXISTS app_release_rows (
    release_id uuid NOT NULL REFERENCES app_releases(id) ON DELETE CASCADE,
    campaign_id uuid NOT NULL,
    contact_id bigint,
    email text NOT NULL,
    normalized_email text NOT NULL,
    fields jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (release_id, normalized_email),
    UNIQUE (campaign_id, normalized_email)
);
CREATE TABLE IF NOT EXISTS app_campaign_events (
    id bigserial PRIMARY KEY,
    campaign_id uuid NOT NULL REFERENCES app_campaigns(id) ON DELETE CASCADE,
    tenant text NOT NULL,
    normalized_email text NOT NULL,
    classification text NOT NULL,
    occurred_at timestamptz NOT NULL,
    smtp_code text NOT NULL DEFAULT '',
    enhanced_status text NOT NULL DEFAULT '',
    message_id text NOT NULL DEFAULT '',
    UNIQUE (campaign_id, normalized_email, classification, occurred_at, message_id)
);

-- Release safety (release-v2): pinned policy, setup approval, approval hash, reconciliation.
ALTER TABLE app_campaigns ADD COLUMN IF NOT EXISTS profile_version text;
ALTER TABLE app_campaigns ADD COLUMN IF NOT EXISTS setup_approved_at timestamptz;
ALTER TABLE app_campaigns ADD COLUMN IF NOT EXISTS setup_approved_by uuid
    REFERENCES app_users(id) ON DELETE SET NULL;
ALTER TABLE app_campaigns ADD COLUMN IF NOT EXISTS pause_owner text NOT NULL DEFAULT '';
ALTER TABLE app_releases DROP CONSTRAINT IF EXISTS app_releases_status_check;
ALTER TABLE app_releases ADD CONSTRAINT app_releases_status_check CHECK (status IN
    ('READY', 'APPROVED', 'SENT', 'RECONCILED', 'CANCELLED', 'STALE'));
ALTER TABLE app_releases ADD COLUMN IF NOT EXISTS approved_at timestamptz;
ALTER TABLE app_releases ADD COLUMN IF NOT EXISTS approved_by uuid
    REFERENCES app_users(id) ON DELETE SET NULL;
ALTER TABLE app_releases ADD COLUMN IF NOT EXISTS csv_sha256 text;
ALTER TABLE app_releases ADD COLUMN IF NOT EXISTS handed_off_at timestamptz;
ALTER TABLE app_releases ADD COLUMN IF NOT EXISTS stale_reasons jsonb;
ALTER TABLE app_releases ADD COLUMN IF NOT EXISTS esp_preview jsonb;
ALTER TABLE app_releases ADD COLUMN IF NOT EXISTS reconciled_at timestamptz;
ALTER TABLE app_releases ADD COLUMN IF NOT EXISTS reconciled_by uuid
    REFERENCES app_users(id) ON DELETE SET NULL;
ALTER TABLE app_releases ADD COLUMN IF NOT EXISTS reconciliation jsonb;
ALTER TABLE app_release_rows ADD COLUMN IF NOT EXISTS source_row integer;
ALTER TABLE app_release_rows ADD COLUMN IF NOT EXISTS evidence_import_id uuid;
ALTER TABLE app_release_rows ADD COLUMN IF NOT EXISTS evidence_observed_at timestamptz;
ALTER TABLE app_runs ADD COLUMN IF NOT EXISTS degraded_ack_by uuid
    REFERENCES app_users(id) ON DELETE SET NULL;
ALTER TABLE app_runs ADD COLUMN IF NOT EXISTS degraded_ack_at timestamptz;
"""
