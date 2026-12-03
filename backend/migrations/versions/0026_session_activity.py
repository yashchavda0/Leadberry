"""Track authenticated session activity and termination reasons."""

from alembic import op

revision = "0026_session_activity"
down_revision = "0025_auth_rate_limit_cleanup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE crm.auth_sessions ADD COLUMN last_activity_at timestamptz NOT NULL DEFAULT now()"
    )
    op.execute(
        "ALTER TABLE crm.auth_sessions ADD COLUMN active_seconds bigint NOT NULL DEFAULT 0 CHECK(active_seconds>=0)"
    )
    op.execute("ALTER TABLE crm.auth_sessions ADD COLUMN ended_at timestamptz")
    op.execute(
        "ALTER TABLE crm.auth_sessions ADD COLUMN end_reason text CHECK(end_reason IN ('logout','idle_timeout','revoked','expired','password_reset'))"
    )
    op.execute(
        "CREATE INDEX sessions_activity ON crm.auth_sessions(org_id,last_activity_at) WHERE ended_at IS NULL AND revoked_at IS NULL"
    )
    op.execute(
        "GRANT UPDATE(last_activity_at,active_seconds,ended_at,end_reason) ON crm.auth_sessions TO crm_auth"
    )


def downgrade() -> None:
    raise RuntimeError(
        "Session activity downgrade would destroy audit data; use a reviewed forward migration"
    )
