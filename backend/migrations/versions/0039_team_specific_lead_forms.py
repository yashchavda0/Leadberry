"""Add team-specific lead form drafts, revisions, assignments, and lead provenance."""

from alembic import op

revision = "0039_team_specific_lead_forms"
down_revision = "0038_work_time_privileges"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE crm.intake_keys ADD COLUMN team_id uuid")
    op.execute(
        "ALTER TABLE crm.intake_keys ADD CONSTRAINT intake_keys_team_fk "
        "FOREIGN KEY(org_id,team_id) REFERENCES crm.teams(org_id,id)"
    )
    op.execute(
        "ALTER TABLE crm.leads ADD COLUMN form_team_id uuid",
    )
    op.execute(
        "ALTER TABLE crm.leads ADD COLUMN form_revision integer NOT NULL DEFAULT 0 CHECK(form_revision>=0)",
    )
    op.execute(
        "ALTER TABLE crm.leads ADD CONSTRAINT leads_form_team_fk "
        "FOREIGN KEY(org_id,form_team_id) REFERENCES crm.teams(org_id,id)",
    )

    op.execute("""
        CREATE TABLE crm.team_lead_form_assignments (
            org_id uuid NOT NULL REFERENCES crm.organizations(id),
            team_id uuid NOT NULL,
            form_team_id uuid,
            updated_by uuid,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(org_id,team_id),
            FOREIGN KEY(org_id,team_id) REFERENCES crm.teams(org_id,id) ON DELETE CASCADE,
            FOREIGN KEY(org_id,form_team_id) REFERENCES crm.teams(org_id,id),
            FOREIGN KEY(org_id,updated_by) REFERENCES crm.organization_memberships(org_id,id),
            CHECK(form_team_id IS NULL OR form_team_id=team_id)
        )
    """)

    op.execute("""
        CREATE TABLE crm.team_lead_form_drafts (
            org_id uuid NOT NULL,
            team_id uuid NOT NULL,
            version integer NOT NULL CHECK(version>0),
            published_revision integer NOT NULL DEFAULT 0 CHECK(published_revision>=0),
            definition jsonb NOT NULL CHECK(jsonb_typeof(definition)='object'),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(org_id,team_id),
            FOREIGN KEY(org_id,team_id) REFERENCES crm.teams(org_id,id) ON DELETE CASCADE
        )
    """)

    op.execute("""
        CREATE TABLE crm.team_lead_form_revisions (
            org_id uuid NOT NULL,
            team_id uuid NOT NULL,
            revision integer NOT NULL CHECK(revision>0),
            definition jsonb NOT NULL CHECK(jsonb_typeof(definition)='object'),
            published_by uuid NOT NULL,
            published_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(org_id,team_id,revision),
            FOREIGN KEY(org_id,team_id) REFERENCES crm.teams(org_id,id) ON DELETE CASCADE,
            FOREIGN KEY(org_id,published_by) REFERENCES crm.organization_memberships(org_id,id)
        )
    """)

    op.execute("""
        CREATE TABLE crm.team_lead_custom_fields (
            org_id uuid NOT NULL,
            team_id uuid NOT NULL,
            field_key text NOT NULL,
            label text NOT NULL,
            field_type text NOT NULL,
            options jsonb NOT NULL DEFAULT '[]',
            position integer NOT NULL DEFAULT 0,
            is_active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(org_id,team_id,field_key),
            FOREIGN KEY(org_id,team_id) REFERENCES crm.teams(org_id,id) ON DELETE CASCADE,
            CHECK(field_key ~ '^(builtin:|custom:|field_[A-Za-z0-9_-]+)'),
            CHECK(field_type IN ('text','textarea','number','integer','email','phone','url','date','datetime','time','boolean','select','radio','multiselect','checkboxes'))
        )
    """)

    for table in (
        "team_lead_form_assignments",
        "team_lead_form_drafts",
        "team_lead_form_revisions",
        "team_lead_custom_fields",
    ):
        op.execute(f"ALTER TABLE crm.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE crm.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_boundary ON crm.{table} "
            "USING(org_id=crm.current_org_id()) WITH CHECK(org_id=crm.current_org_id())"
        )
        op.execute(
            f"CREATE TRIGGER immutable_org BEFORE UPDATE ON crm.{table} "
            "FOR EACH ROW EXECUTE FUNCTION crm.prevent_tenant_reparenting()"
        )

    op.execute(
        "GRANT SELECT,INSERT,UPDATE,DELETE ON crm.team_lead_form_assignments TO crm_api"
    )
    op.execute(
        "GRANT SELECT,INSERT,UPDATE ON crm.team_lead_form_drafts TO crm_api"
    )
    op.execute("GRANT SELECT,INSERT ON crm.team_lead_form_revisions TO crm_api")
    op.execute(
        "GRANT SELECT,INSERT,UPDATE,DELETE ON crm.team_lead_custom_fields TO crm_api"
    )
    op.execute("GRANT UPDATE(team_id) ON crm.intake_keys TO crm_api")
    op.execute("GRANT UPDATE(form_team_id,form_revision) ON crm.leads TO crm_api")


def downgrade() -> None:
    raise RuntimeError(
        "Team-specific form configuration requires a reviewed forward migration"
    )
