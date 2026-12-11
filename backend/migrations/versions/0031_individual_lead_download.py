"""Allow individual lead downloads independently of bulk export."""

from alembic import op

revision = "0031_individual_lead_download"
down_revision = "0030_deleted_memberships"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO crm.permissions(code,module,page,action,description) VALUES ('leads.download','leads','leads','download','Download individual lead details')"
    )


def downgrade() -> None:
    raise RuntimeError("Lead download grants require a reviewed forward migration")
