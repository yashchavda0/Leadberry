"""Allow explicitly granted access to individual leads."""

from alembic import op

revision = "0029_lead_access_grants"
down_revision = "0028_lead_form_builder"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE crm.lead_access_grants (
            org_id uuid NOT NULL,
            lead_id uuid NOT NULL,
            membership_id uuid NOT NULL,
            granted_by uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (org_id,lead_id,membership_id),
            FOREIGN KEY (org_id,lead_id) REFERENCES crm.leads(org_id,id) ON DELETE CASCADE,
            FOREIGN KEY (org_id,membership_id) REFERENCES crm.organization_memberships(org_id,id),
            FOREIGN KEY (org_id,granted_by) REFERENCES crm.organization_memberships(org_id,id)
        )
    """)
    op.execute("CREATE INDEX lead_access_member ON crm.lead_access_grants(org_id,membership_id,lead_id)")
    op.execute("ALTER TABLE crm.lead_access_grants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE crm.lead_access_grants FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_boundary ON crm.lead_access_grants USING(org_id=crm.current_org_id()) WITH CHECK(org_id=crm.current_org_id())")
    op.execute("CREATE TRIGGER immutable_org BEFORE UPDATE ON crm.lead_access_grants FOR EACH ROW EXECUTE FUNCTION crm.prevent_tenant_reparenting()")
    op.execute("GRANT SELECT,INSERT,DELETE ON crm.lead_access_grants TO crm_api")


def downgrade() -> None:
    raise RuntimeError("Lead access grants require a reviewed forward migration")