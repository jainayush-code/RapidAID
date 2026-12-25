"""The switch for surge mode."""

from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE city_mode (
            id smallint PRIMARY KEY CHECK (id = 1),
            surge boolean NOT NULL DEFAULT false,
            changed_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("INSERT INTO city_mode (id) VALUES (1)")


def downgrade() -> None:
    op.execute("DROP TABLE city_mode")
