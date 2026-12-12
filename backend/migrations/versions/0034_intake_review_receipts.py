"""Allow website intake retries to reference queued review requests."""

from alembic import op

revision = "0034_intake_review_receipts"
down_revision = "0033_lead_enquiry_matching"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE crm.intake_receipts ALTER COLUMN lead_id DROP NOT NULL")
    op.execute("ALTER TABLE crm.intake_receipts ADD COLUMN review_id uuid")
    op.execute(
        "ALTER TABLE crm.intake_receipts ADD CONSTRAINT intake_receipt_review_fk FOREIGN KEY(org_id,review_id) REFERENCES crm.lead_enquiry_reviews(org_id,id)"
    )


def downgrade() -> None:
    raise RuntimeError("Intake review receipts require a reviewed forward migration")
