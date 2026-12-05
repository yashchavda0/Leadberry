"""Version organization lead forms independently from lead answers."""

from alembic import op

revision = "0028_lead_form_builder"
down_revision = "0027_session_activity_days"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE crm.lead_form_drafts (
            org_id uuid PRIMARY KEY REFERENCES crm.organizations(id),
            version integer NOT NULL CHECK(version>0),
            published_revision integer NOT NULL DEFAULT 0 CHECK(published_revision>=0),
            definition jsonb NOT NULL CHECK(jsonb_typeof(definition)='object'),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE crm.lead_form_revisions (
            org_id uuid NOT NULL REFERENCES crm.organizations(id),
            revision integer NOT NULL CHECK(revision>0),
            definition jsonb NOT NULL CHECK(jsonb_typeof(definition)='object'),
            published_by uuid NOT NULL,
            published_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(org_id,revision),
            FOREIGN KEY(org_id,published_by) REFERENCES crm.organization_memberships(org_id,id)
        )
    """)
    for table in ("lead_form_drafts", "lead_form_revisions"):
        op.execute(f"ALTER TABLE crm.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE crm.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_boundary ON crm.{table} USING(org_id=crm.current_org_id()) WITH CHECK(org_id=crm.current_org_id())"
        )
        op.execute(
            f"CREATE TRIGGER immutable_org BEFORE UPDATE ON crm.{table} FOR EACH ROW EXECUTE FUNCTION crm.prevent_tenant_reparenting()"
        )
    op.execute("GRANT SELECT,INSERT,UPDATE ON crm.lead_form_drafts TO crm_api")
    op.execute("GRANT SELECT,INSERT ON crm.lead_form_revisions TO crm_api")
    op.execute(
        "ALTER TABLE crm.lead_custom_fields DROP CONSTRAINT lead_custom_fields_field_type_check"
    )
    op.execute(
        "ALTER TABLE crm.lead_custom_fields ADD CONSTRAINT lead_custom_fields_field_type_check CHECK(field_type IN ('text','textarea','number','integer','email','phone','url','date','datetime','time','boolean','select','radio','multiselect','checkboxes'))"
    )


def downgrade() -> None:
    raise RuntimeError(
        "Form revisions contain configuration history; use a reviewed forward migration"
    )
