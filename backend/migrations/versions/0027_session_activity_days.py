"""Store active session time per organization calendar day."""

from alembic import op

revision = "0027_session_activity_days"
down_revision = "0026_session_activity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE crm.session_activity_days (
            org_id uuid NOT NULL,
            session_id uuid NOT NULL,
            activity_day date NOT NULL,
            active_seconds bigint NOT NULL DEFAULT 0 CHECK(active_seconds>=0),
            PRIMARY KEY(org_id,session_id,activity_day),
            FOREIGN KEY(org_id,session_id) REFERENCES crm.auth_sessions(org_id,id) ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE crm.session_activity_days ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE crm.session_activity_days FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_boundary ON crm.session_activity_days USING (org_id=crm.current_org_id()) WITH CHECK (org_id=crm.current_org_id())"
    )
    op.execute(
        "CREATE TRIGGER immutable_org BEFORE UPDATE ON crm.session_activity_days FOR EACH ROW EXECUTE FUNCTION crm.prevent_tenant_reparenting()"
    )
    op.execute(
        "CREATE INDEX session_activity_day ON crm.session_activity_days(org_id,activity_day,session_id)"
    )
    op.execute("GRANT SELECT,INSERT,UPDATE ON crm.session_activity_days TO crm_auth")


def downgrade() -> None:
    raise RuntimeError(
        "Daily session activity downgrade would destroy audit data; use a reviewed forward migration"
    )
