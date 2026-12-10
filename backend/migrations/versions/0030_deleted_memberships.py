"""Retain deleted memberships separately from deactivated memberships."""

from alembic import op

revision = "0030_deleted_memberships"
down_revision = "0029_lead_access_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE crm.organization_memberships DROP CONSTRAINT organization_memberships_status_check")
    op.execute("ALTER TABLE crm.organization_memberships ADD CONSTRAINT organization_memberships_status_check CHECK (status IN ('invited','active','disabled','deleted'))")


def downgrade() -> None:
    raise RuntimeError("Deleted memberships require a reviewed forward migration")