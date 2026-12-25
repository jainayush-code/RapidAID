"""Alerts for the dispatcher, and what is needed to replace a unit during a trip."""

from alembic import op

revision = "0003"
down_revision = "0002"

UPGRADE = [
    # Set again when a unit is lost, so alerts measure this wait and not the whole trip.
    "ALTER TABLE incidents ADD waiting_since timestamptz NOT NULL DEFAULT now()",
    "UPDATE incidents SET waiting_since = created_at",
    "ALTER TABLE incidents ADD patient_aboard boolean NOT NULL DEFAULT false",
    "ALTER TABLE dispatch_decisions ADD assignment_id bigint REFERENCES assignments",
    """CREATE TABLE alerts (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        incident_id bigint NOT NULL REFERENCES incidents,
        kind text NOT NULL
            CHECK (kind IN ('p1_not_accepted', 'no_unit', 'signal_lost', 'breakdown')),
        created_at timestamptz NOT NULL DEFAULT now(),
        acknowledged_at timestamptz,
        resolved_at timestamptz
    )""",
    """CREATE UNIQUE INDEX one_open_alert_per_kind ON alerts (incident_id, kind)
        WHERE resolved_at IS NULL""",
    """CREATE INDEX active_incidents ON incidents (id)
        WHERE status NOT IN ('completed', 'cancelled')""",
]


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP INDEX active_incidents")
    op.execute("DROP TABLE alerts")
    op.execute("ALTER TABLE dispatch_decisions DROP assignment_id")
    op.execute("ALTER TABLE incidents DROP patient_aboard, DROP waiting_since")
