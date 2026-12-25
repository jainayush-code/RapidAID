"""Indexes that the first load test showed were missing."""

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    # Asked on every search for a unit: who has refused this incident? The older indexes cover
    # only active rows, so each search read the whole table, and it grows with every trip.
    op.execute("CREATE INDEX assignments_of_incident ON assignments (incident_id)")
    op.execute("CREATE INDEX bed_holds_of_incident ON bed_holds (incident_id)")


def downgrade() -> None:
    op.execute("DROP INDEX assignments_of_incident, bed_holds_of_incident")
