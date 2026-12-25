"""Second opinions on severity, duplicate reports, and units called back for a P1."""

from alembic import op

revision = "0007"
down_revision = "0006"

ASSIGNMENT = "'offered', 'accepted', 'rejected', 'expired', 'failed', 'cancelled', 'completed'"

UPGRADE = [
    # Who decided the severity, and for which reason from a fixed list.
    """ALTER TABLE incidents
        ADD severity_source text NOT NULL DEFAULT 'answers'
            CHECK (severity_source IN ('answers', 'words', 'model', 'dispatcher')),
        ADD severity_sign text,
        ADD model_asked_at timestamptz,
        ADD diverted boolean NOT NULL DEFAULT false,
        ADD duplicate_of bigint REFERENCES incidents CHECK (duplicate_of <> id),
        ADD duplicates_checked boolean NOT NULL DEFAULT false""",
    "UPDATE incidents SET duplicates_checked = true",
    "CREATE INDEX unchecked_duplicates ON incidents (id) WHERE NOT duplicates_checked",
    """CREATE TABLE duplicate_suggestions (
        incident_id bigint PRIMARY KEY REFERENCES incidents,
        other_id bigint NOT NULL REFERENCES incidents CHECK (other_id <> incident_id),
        score real NOT NULL,
        metres integer NOT NULL,
        dismissed_at timestamptz
    )""",
    "ALTER TABLE assignments DROP CONSTRAINT assignments_status_check",
    f"""ALTER TABLE assignments ADD CONSTRAINT assignments_status_check
        CHECK (status IN ({ASSIGNMENT}, 'diverted'))""",
]


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    op.execute("UPDATE assignments SET status = 'failed' WHERE status = 'diverted'")
    op.execute("ALTER TABLE assignments DROP CONSTRAINT assignments_status_check")
    op.execute(
        f"""ALTER TABLE assignments ADD CONSTRAINT assignments_status_check
            CHECK (status IN ({ASSIGNMENT}))"""
    )
    op.execute("DROP TABLE duplicate_suggestions")
    op.execute(
        """ALTER TABLE incidents DROP severity_source, DROP severity_sign, DROP model_asked_at,
           DROP diverted, DROP duplicate_of, DROP duplicates_checked"""
    )
