"""Add organization work schedules, heartbeat receipts, and email outbox."""

from alembic import op

revision = "0037_work_time_and_notifications"
down_revision = "0036_team_routing_eligibility"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE crm.organization_settings ADD COLUMN work_schedule jsonb "
        "CHECK(work_schedule IS NULL OR jsonb_typeof(work_schedule)='object')"
    )
    op.execute(
        "GRANT UPDATE(work_schedule,updated_at) ON crm.organization_settings TO crm_api"
    )
    op.execute("""
        CREATE TABLE crm.session_heartbeat_receipts (
            org_id uuid NOT NULL,
            session_id uuid NOT NULL,
            heartbeat_id uuid NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(org_id,session_id,heartbeat_id),
            FOREIGN KEY(org_id,session_id) REFERENCES crm.auth_sessions(org_id,id) ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE crm.session_heartbeat_receipts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE crm.session_heartbeat_receipts FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_boundary ON crm.session_heartbeat_receipts "
        "USING(org_id=crm.current_org_id()) WITH CHECK(org_id=crm.current_org_id())"
    )
    op.execute(
        "GRANT INSERT,DELETE ON crm.session_heartbeat_receipts TO crm_auth"
    )
    op.execute(
        "GRANT SELECT(org_id,session_id) ON crm.session_heartbeat_receipts TO crm_auth"
    )
    op.execute("""
        CREATE TABLE crm.email_outbox (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            org_id uuid NOT NULL REFERENCES crm.organizations(id) ON DELETE CASCADE,
            event_id uuid NOT NULL,
            recipient text NOT NULL,
            subject text NOT NULL,
            text_body text NOT NULL,
            html_body text NOT NULL,
            status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','processing','sent')),
            attempt_count integer NOT NULL DEFAULT 0 CHECK(attempt_count>=0),
            available_at timestamptz NOT NULL DEFAULT now(),
            lease_until timestamptz,
            last_error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            sent_at timestamptz,
            UNIQUE(org_id,event_id,recipient)
        )
    """)
    op.execute("ALTER TABLE crm.email_outbox ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE crm.email_outbox FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_boundary ON crm.email_outbox "
        "USING(org_id=crm.current_org_id()) WITH CHECK(org_id=crm.current_org_id())"
    )
    op.execute(
        "CREATE INDEX email_outbox_ready ON crm.email_outbox(org_id,available_at,created_at) "
        "WHERE status IN ('queued','processing')"
    )
    op.execute("GRANT INSERT ON crm.email_outbox TO crm_auth")
    op.execute("GRANT SELECT,UPDATE ON crm.email_outbox TO crm_worker")


def downgrade() -> None:
    raise RuntimeError(
        "Work schedules, heartbeat receipts, and notification history require a reviewed forward migration"
    )
