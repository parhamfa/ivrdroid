"""Add caller lookup for calls that arrive through a virtual line; additive and rollback-safe."""
from alembic import op
import sqlalchemy as sa

revision = "0012_caller_lookup"
down_revision = "0011_email_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "caller_lookup_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("lines_encrypted", sa.Text(), nullable=True),
        sa.Column("token_encrypted", sa.Text(), nullable=True),
        sa.Column("last_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_check_status", sa.String(24), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_by", sa.String(320), nullable=False),
        sa.CheckConstraint("id = 1", name="caller_lookup_settings_singleton"),
    )
    # Call records stay untouched: the caller a line reports is kept beside the call, never in it.
    op.create_table(
        "caller_lookups",
        sa.Column("call_id", sa.String(80), sa.ForeignKey("call_records.id"), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("origin_encrypted", sa.Text(), nullable=True),
        sa.Column("provider_call_id", sa.String(64), nullable=True),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('pending', 'matched', 'hidden', 'not_found', 'ambiguous')",
            name="caller_lookups_status",
        ),
    )
    op.create_index("ix_caller_lookups_status_next", "caller_lookups", ["status", "next_attempt_at"])


def downgrade() -> None:
    op.drop_index("ix_caller_lookups_status_next", table_name="caller_lookups")
    op.drop_table("caller_lookups")
    op.drop_table("caller_lookup_settings")
