"""Finalize least-privilege grants for work-time persistence."""

from alembic import op

revision = "0038_work_time_privileges"
down_revision = "0037_work_time_and_notifications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT UPDATE(work_schedule,updated_at) ON crm.organization_settings TO crm_api"
    )
    op.execute("GRANT INSERT,DELETE ON crm.session_heartbeat_receipts TO crm_auth")
    op.execute(
        "GRANT SELECT(org_id,session_id) ON crm.session_heartbeat_receipts TO crm_auth"
    )


def downgrade() -> None:
    raise RuntimeError(
        "Work-time privilege adjustments require a reviewed forward migration"
    )
