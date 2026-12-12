"""Store individual enquiries for returning leads."""

from alembic import op

revision = "0032_lead_enquiries"
down_revision = "0031_individual_lead_download"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE crm.lead_enquiries (
            org_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            lead_id uuid NOT NULL,
            product text NOT NULL DEFAULT '',
            enquiry text NOT NULL DEFAULT '',
            source_provider text NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(),
            created_at timestamptz NOT NULL DEFAULT now(),
            reviewed_at timestamptz,
            reviewed_by uuid,
            PRIMARY KEY(org_id,id),
            FOREIGN KEY(org_id,lead_id) REFERENCES crm.leads(org_id,id) ON DELETE CASCADE,
            FOREIGN KEY(org_id,reviewed_by) REFERENCES crm.organization_memberships(org_id,id)
        )
    """)
    op.execute(
        "CREATE INDEX lead_enquiries_recent ON crm.lead_enquiries(org_id,lead_id,received_at DESC,id DESC)"
    )
    op.execute(
        "CREATE INDEX leads_match_phone ON crm.leads(org_id,crm.repeat_phone_key(phone))"
    )
    op.execute(
        "CREATE INDEX leads_match_email ON crm.leads(org_id,lower(btrim(email)))"
    )
    op.execute("ALTER TABLE crm.lead_enquiries ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE crm.lead_enquiries FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_boundary ON crm.lead_enquiries USING(org_id=crm.current_org_id()) WITH CHECK(org_id=crm.current_org_id())"
    )
    op.execute(
        "CREATE TRIGGER immutable_org BEFORE UPDATE ON crm.lead_enquiries FOR EACH ROW EXECUTE FUNCTION crm.prevent_tenant_reparenting()"
    )
    op.execute("""
        DO $$
        DECLARE tenant record;
        BEGIN
            FOR tenant IN SELECT organization_id FROM crm.organization_directory LOOP
                PERFORM set_config('app.org_id', tenant.organization_id::text, true);
                INSERT INTO crm.lead_enquiries(org_id,lead_id,product,enquiry,source_provider,received_at,created_at,reviewed_at)
                SELECT org_id,id,product,enquiry,source_provider,received_at,created_at,created_at
                FROM crm.leads WHERE org_id=tenant.organization_id;
            END LOOP;
            PERFORM set_config('app.org_id', '', true);
        END $$
    """)
    op.execute("GRANT SELECT,INSERT,UPDATE ON crm.lead_enquiries TO crm_api,crm_worker")
    op.execute("""
        CREATE FUNCTION crm.record_initial_lead_enquiry() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog,crm AS $$
        BEGIN
            INSERT INTO crm.lead_enquiries(org_id,lead_id,product,enquiry,source_provider,received_at,created_at,reviewed_at)
            VALUES(NEW.org_id,NEW.id,NEW.product,NEW.enquiry,NEW.source_provider,NEW.received_at,NEW.created_at,NEW.created_at);
            RETURN NEW;
        END $$
    """)
    op.execute(
        "CREATE TRIGGER leads_initial_enquiry AFTER INSERT ON crm.leads FOR EACH ROW EXECUTE FUNCTION crm.record_initial_lead_enquiry()"
    )


def downgrade() -> None:
    raise RuntimeError("Lead enquiries require a reviewed forward migration")
