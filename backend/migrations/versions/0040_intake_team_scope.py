"""Add optional team scope to server-to-server intake keys."""

from alembic import op

revision = "0040_intake_team_scope"
down_revision = "0039_team_specific_lead_forms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE crm.intake_keys ADD COLUMN IF NOT EXISTS team_id uuid"
    )
    op.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname='intake_keys_team_fk' AND conrelid='crm.intake_keys'::regclass
            ) THEN
                ALTER TABLE crm.intake_keys
                ADD CONSTRAINT intake_keys_team_fk
                FOREIGN KEY(org_id,team_id) REFERENCES crm.teams(org_id,id);
            END IF;
        END $$
    """)
    op.execute("GRANT UPDATE(team_id) ON crm.intake_keys TO crm_api")


def downgrade() -> None:
    raise RuntimeError("Intake team scope requires a reviewed forward migration")
