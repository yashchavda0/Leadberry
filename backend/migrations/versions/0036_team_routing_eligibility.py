"""Separate team visibility from automatic assignment eligibility."""

from alembic import op

revision = "0036_team_routing_eligibility"
down_revision = "0035_lead_source_records"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE crm.team_memberships ADD COLUMN routing_enabled boolean NOT NULL DEFAULT true")
    op.execute("GRANT UPDATE ON crm.team_memberships TO crm_api")


def downgrade() -> None:
    raise RuntimeError("Team routing eligibility requires a reviewed forward migration")
