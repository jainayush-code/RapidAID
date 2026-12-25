"""Keep what happened, so dispatch can pick a hospital with the right specialty."""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute(
        """ALTER TABLE incidents ADD kind text NOT NULL DEFAULT 'illness'
           CHECK (kind IN ('accident', 'chest_pain', 'injury', 'illness', 'transfer'))"""
    )
    # The default only filled existing rows; new ones must say what happened.
    op.execute("ALTER TABLE incidents ALTER kind DROP DEFAULT")


def downgrade() -> None:
    op.execute("ALTER TABLE incidents DROP kind")
