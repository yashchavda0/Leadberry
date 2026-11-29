"""Add email verification and password recovery challenges."""

from alembic import op

revision = "0024_email_codes"
down_revision = "0023_platform_administration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE crm.app_users SET email_verified_at=now() WHERE password_hash IS NOT NULL AND email_verified_at IS NULL"
    )
    op.execute("""
        CREATE TABLE crm.email_codes (
            user_id uuid NOT NULL REFERENCES crm.app_users(id) ON DELETE CASCADE,
            purpose text NOT NULL CHECK (purpose IN ('verify', 'reset')),
            code_hash bytea NOT NULL,
            expires_at timestamptz NOT NULL,
            attempts integer NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, purpose)
        )
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON crm.email_codes TO crm_auth")


def downgrade() -> None:
    op.execute("DROP TABLE crm.email_codes")
