"""The outbox, notifications, and the analytics copy built from events."""

from alembic import op

revision = "0004"
down_revision = "0003"

UPGRADE = [
    # The trace that began with the caller's click, so the dispatcher can continue it.
    "ALTER TABLE incidents ADD traceparent text",
    """CREATE TABLE outbox_events (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        event_id uuid NOT NULL UNIQUE,
        incident_id bigint NOT NULL,
        type text NOT NULL,
        version smallint NOT NULL,
        occurred_at timestamptz NOT NULL,
        payload jsonb NOT NULL,
        traceparent text,
        sent_at timestamptz
    )""",
    "CREATE INDEX unsent_events ON outbox_events (id) WHERE sent_at IS NULL",
    "CREATE INDEX sent_events ON outbox_events (sent_at) WHERE sent_at IS NOT NULL",
    """CREATE TABLE notifications (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        event_id uuid NOT NULL,
        user_id bigint NOT NULL REFERENCES users,
        incident_id bigint NOT NULL,
        message text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        read_at timestamptz,
        UNIQUE (event_id, user_id)
    )""",
    "CREATE INDEX notifications_of_user ON notifications (user_id, id)",
    # Everything below is a copy made from Kafka, and can be deleted and rebuilt.
    """CREATE TABLE trip_events (
        event_id uuid PRIMARY KEY,
        incident_id bigint NOT NULL,
        type text NOT NULL,
        occurred_at timestamptz NOT NULL,
        severity smallint NOT NULL,
        trip_status text
    )""",
    "CREATE INDEX trip_events_incident ON trip_events (incident_id)",
    "CREATE INDEX trip_events_type_time ON trip_events (type, occurred_at)",
    """CREATE TABLE analytics_offsets (
        partition integer PRIMARY KEY,
        next_offset bigint NOT NULL
    )""",
]


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE analytics_offsets, trip_events, notifications, outbox_events")
    op.execute("ALTER TABLE incidents DROP traceparent")
