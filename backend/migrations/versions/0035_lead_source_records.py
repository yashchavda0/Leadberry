"""Map marketplace source records to canonical CRM leads."""

from alembic import op

revision = "0035_lead_source_records"
down_revision = "0034_intake_review_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE crm.lead_source_records (
            org_id uuid NOT NULL,
            lead_id uuid NOT NULL,
            integration_id uuid NOT NULL,
            source_record_id text NOT NULL,
            first_seen_at timestamptz NOT NULL DEFAULT now(),
            last_seen_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(org_id, integration_id, source_record_id),
            FOREIGN KEY(org_id,lead_id) REFERENCES crm.leads(org_id,id) ON DELETE CASCADE,
            FOREIGN KEY(org_id,integration_id) REFERENCES crm.marketplace_accounts(org_id,id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX lead_source_records_lead ON crm.lead_source_records(org_id,lead_id)")
    op.execute("""
        INSERT INTO crm.lead_source_records(org_id,lead_id,integration_id,source_record_id,first_seen_at,last_seen_at)
        SELECT org_id,id,integration_id,source_record_id,COALESCE(first_fetched_at,received_at,created_at),COALESCE(last_fetched_at,updated_at,created_at)
        FROM crm.leads
        WHERE integration_id IS NOT NULL AND NULLIF(source_record_id,'') IS NOT NULL
        ON CONFLICT DO NOTHING
    """)
    op.execute("ALTER TABLE crm.lead_source_records ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE crm.lead_source_records FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_boundary ON crm.lead_source_records USING(org_id=crm.current_org_id()) WITH CHECK(org_id=crm.current_org_id())")
    op.execute("CREATE TRIGGER immutable_org BEFORE UPDATE ON crm.lead_source_records FOR EACH ROW EXECUTE FUNCTION crm.prevent_tenant_reparenting()")
    op.execute("GRANT SELECT,INSERT,UPDATE ON crm.lead_source_records TO crm_api,crm_worker")


def downgrade() -> None:
    raise RuntimeError("Lead source identity mapping requires a reviewed forward migration")
