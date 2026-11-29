"""Allow identity to remove expired authentication rate-limit entries."""

from alembic import op

revision = "0025_auth_rate_limit_cleanup"
down_revision = "0024_email_codes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT DELETE ON crm.auth_rate_limits TO crm_auth")


def downgrade() -> None:
    op.execute("REVOKE DELETE ON crm.auth_rate_limits FROM crm_auth")