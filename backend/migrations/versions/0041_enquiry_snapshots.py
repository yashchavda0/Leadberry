"""Preserve submitted answers on newly recorded enquiries."""

from alembic import op

revision = "0041_enquiry_snapshots"
down_revision = "0040_intake_team_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE crm.lead_enquiries ADD COLUMN answers jsonb CHECK(answers IS NULL OR jsonb_typeof(answers)='object')"
    )
    op.execute("ALTER TABLE crm.lead_enquiries ADD COLUMN form_team_id uuid")
    op.execute(
        "ALTER TABLE crm.lead_enquiries ADD COLUMN form_revision integer CHECK(form_revision IS NULL OR form_revision>=0)"
    )
    op.execute("ALTER TABLE crm.lead_enquiries ADD COLUMN team_id uuid")
    op.execute("""
      CREATE TABLE crm.enquiry_display_fields (
        org_id uuid NOT NULL REFERENCES crm.organizations(id),
        form_scope text NOT NULL,
        field_key text NOT NULL,
        PRIMARY KEY(org_id,form_scope,field_key)
      )
    """)
    op.execute("ALTER TABLE crm.enquiry_display_fields ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE crm.enquiry_display_fields FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_boundary ON crm.enquiry_display_fields USING(org_id=crm.current_org_id()) WITH CHECK(org_id=crm.current_org_id())"
    )
    op.execute(
        "CREATE TRIGGER immutable_org BEFORE UPDATE ON crm.enquiry_display_fields FOR EACH ROW EXECUTE FUNCTION crm.prevent_tenant_reparenting()"
    )
    op.execute("GRANT SELECT,INSERT,DELETE ON crm.enquiry_display_fields TO crm_api")
    op.execute("""
        CREATE OR REPLACE FUNCTION crm.record_initial_lead_enquiry() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog,crm AS $$
        BEGIN
            INSERT INTO crm.lead_enquiries
              (org_id,lead_id,product,enquiry,source_provider,received_at,created_at,reviewed_at,
               answers,form_team_id,form_revision,team_id)
            VALUES
              (NEW.org_id,NEW.id,NEW.product,NEW.enquiry,NEW.source_provider,NEW.received_at,NEW.created_at,NEW.created_at,
               jsonb_build_object('name',NEW.name,'company',NEW.company,'phone',NEW.phone,
                 'email',NEW.email,'city',NEW.city,'state',NEW.state,'address',NEW.address,
                 'product',NEW.product,'enquiry',NEW.enquiry,'tags',NEW.tags,'custom_fields',NEW.custom_fields),
               NEW.form_team_id,NEW.form_revision,NEW.team_id);
            RETURN NEW;
        END $$
    """)


def downgrade() -> None:
    raise RuntimeError("Enquiry snapshots require a reviewed forward migration")
