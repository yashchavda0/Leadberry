"""Persist review requests for ambiguous returning leads."""

from alembic import op

revision = "0033_lead_enquiry_matching"
down_revision = "0032_lead_enquiries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE crm.lead_enquiry_reviews (
            org_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            lead_id uuid,
            channel text NOT NULL,
            name text NOT NULL DEFAULT '',
            company text NOT NULL DEFAULT '',
            phone text NOT NULL DEFAULT '',
            email text NOT NULL DEFAULT '',
            product text NOT NULL DEFAULT '',
            enquiry text NOT NULL DEFAULT '',
            source_provider text NOT NULL,
            source_record_id text,
            payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            reason text NOT NULL,
            status text NOT NULL DEFAULT 'pending',
            created_by uuid,
            resolved_by uuid,
            resolved_lead_id uuid,
            received_at timestamptz NOT NULL DEFAULT now(),
            created_at timestamptz NOT NULL DEFAULT now(),
            resolved_at timestamptz,
            PRIMARY KEY(org_id,id),
            FOREIGN KEY(org_id,lead_id) REFERENCES crm.leads(org_id,id) ON DELETE SET NULL,
            FOREIGN KEY(org_id,resolved_lead_id) REFERENCES crm.leads(org_id,id) ON DELETE SET NULL,
            FOREIGN KEY(org_id,created_by) REFERENCES crm.organization_memberships(org_id,id),
            FOREIGN KEY(org_id,resolved_by) REFERENCES crm.organization_memberships(org_id,id),
            CONSTRAINT lead_enquiry_review_reason CHECK(reason IN ('ambiguous','archived','conflict')),
            CONSTRAINT lead_enquiry_review_status CHECK(status IN ('pending','linked','created','dismissed'))
        )
    """)
    op.execute(
        "CREATE INDEX lead_enquiry_reviews_pending ON crm.lead_enquiry_reviews(org_id,status,received_at DESC,id DESC)"
    )
    op.execute("ALTER TABLE crm.lead_enquiry_reviews ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE crm.lead_enquiry_reviews FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_boundary ON crm.lead_enquiry_reviews USING(org_id=crm.current_org_id()) WITH CHECK(org_id=crm.current_org_id())"
    )
    op.execute(
        "CREATE TRIGGER immutable_org BEFORE UPDATE ON crm.lead_enquiry_reviews FOR EACH ROW EXECUTE FUNCTION crm.prevent_tenant_reparenting()"
    )
    op.execute(
        "GRANT SELECT,INSERT,UPDATE ON crm.lead_enquiry_reviews TO crm_api,crm_worker"
    )


def downgrade() -> None:
    raise RuntimeError("Lead enquiry matching requires a reviewed forward migration")
