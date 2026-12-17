"""Link copied lead records without changing existing leads."""

from alembic import op

revision = "0042_lead_copy_groups"
down_revision = "0041_enquiry_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE crm.leads ADD COLUMN copy_group_id uuid")
    op.execute(
        "CREATE INDEX leads_copy_group ON crm.leads(org_id, (COALESCE(copy_group_id,id))) WHERE archived_at IS NULL"
    )
    op.execute(
        "GRANT INSERT(copy_group_id),UPDATE(copy_group_id) ON crm.leads TO crm_api"
    )


def downgrade() -> None:
    raise RuntimeError("Lead copy groups require a reviewed forward migration")
