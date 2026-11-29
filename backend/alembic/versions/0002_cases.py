"""Cases: investigations opened from findings, with append-only notes and evidence.

Revision ID: 0002
Revises: 0001
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EVIDENCE_KINDS = "'invoice', 'e_way_bill', 'payment_record', 'delivery_record', 'correspondence', 'other'"


def _id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _created_by() -> sa.Column:
    return sa.Column("created_by", sa.Text(), server_default=sa.text("'analyst'"), nullable=False)


def _is_synthetic() -> sa.Column:
    return sa.Column("is_synthetic", sa.Boolean(), server_default=sa.text("false"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "cases",
        _id(),
        sa.Column("case_number", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'open'"), nullable=False),
        sa.Column("priority", sa.Text(), nullable=False),
        sa.Column("loop_key", sa.Text(), nullable=True),
        sa.Column("finding_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("closure_reason", sa.Text(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        _created_by(),
        _is_synthetic(),
        _created_at(),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cases")),
        sa.UniqueConstraint("case_number", name=op.f("uq_cases_case_number")),
        sa.CheckConstraint("char_length(btrim(title)) BETWEEN 1 AND 200", name=op.f("ck_cases_title_length")),
        sa.CheckConstraint("status IN ('open', 'in_review', 'closed')", name=op.f("ck_cases_status_valid")),
        sa.CheckConstraint("priority IN ('low', 'medium', 'high')", name=op.f("ck_cases_priority_valid")),
        sa.CheckConstraint(
            "loop_key IS NULL OR char_length(loop_key) BETWEEN 1 AND 2000", name=op.f("ck_cases_loop_key_length")
        ),
        sa.CheckConstraint("jsonb_typeof(finding_snapshot) = 'object'", name=op.f("ck_cases_snapshot_is_object")),
        sa.CheckConstraint(
            "closure_reason IS NULL OR char_length(btrim(closure_reason)) BETWEEN 1 AND 1000",
            name=op.f("ck_cases_closure_reason_length"),
        ),
        sa.CheckConstraint("char_length(btrim(created_by)) BETWEEN 1 AND 100", name=op.f("ck_cases_created_by_length")),
        sa.CheckConstraint(
            "(status = 'closed' AND closure_reason IS NOT NULL AND closed_at IS NOT NULL) "
            "OR (status <> 'closed' AND closure_reason IS NULL AND closed_at IS NULL)",
            name=op.f("ck_cases_closed_consistency"),
        ),
    )
    op.create_index(op.f("ix_cases_status"), "cases", ["status"])
    op.create_index(op.f("ix_cases_created_at"), "cases", ["created_at"])
    # Only one case may be active (not closed) for the same trading loop.
    op.create_index(
        op.f("ix_cases_one_active_per_loop"),
        "cases",
        ["loop_key"],
        unique=True,
        postgresql_where=sa.text("loop_key IS NOT NULL AND status <> 'closed'"),
    )

    op.create_table(
        "case_companies",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("case_id", "position", name=op.f("pk_case_companies")),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], name=op.f("fk_case_companies_case_id_cases"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_case_companies_company_id_companies"), ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("case_id", "company_id", name=op.f("uq_case_companies_case_company")),
        sa.CheckConstraint("position BETWEEN 0 AND 99", name=op.f("ck_case_companies_position_valid")),
    )
    op.create_index(op.f("ix_case_companies_company"), "case_companies", ["company_id"])

    op.create_table(
        "case_transactions",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("transaction_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("case_id", "position", name=op.f("pk_case_transactions")),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], name=op.f("fk_case_transactions_case_id_cases"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id"],
            ["transactions.id"],
            name=op.f("fk_case_transactions_transaction_id_transactions"),
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("case_id", "transaction_id", name=op.f("uq_case_transactions_case_transaction")),
        sa.CheckConstraint("position BETWEEN 0 AND 99", name=op.f("ck_case_transactions_position_valid")),
    )
    op.create_index(op.f("ix_case_transactions_transaction"), "case_transactions", ["transaction_id"])

    op.create_table(
        "case_notes",
        _id(),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        _created_by(),
        _is_synthetic(),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_notes")),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], name=op.f("fk_case_notes_case_id_cases"), ondelete="RESTRICT"
        ),
        sa.CheckConstraint("char_length(btrim(body)) BETWEEN 1 AND 5000", name=op.f("ck_case_notes_body_length")),
        sa.CheckConstraint(
            "char_length(btrim(created_by)) BETWEEN 1 AND 100", name=op.f("ck_case_notes_created_by_length")
        ),
    )
    op.create_index(op.f("ix_case_notes_case_created"), "case_notes", ["case_id", "created_at"])

    op.create_table(
        "case_evidence_items",
        _id(),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("transaction_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("reference", sa.Text(), nullable=True),
        sa.Column("received_on", sa.Date(), nullable=True),
        _created_by(),
        _is_synthetic(),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_case_evidence_items")),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], name=op.f("fk_case_evidence_items_case_id_cases"), ondelete="RESTRICT"
        ),
        # Evidence may only point at a transaction that belongs to the same case. When
        # transaction_id is NULL the item is about the case as a whole and this is not checked.
        sa.ForeignKeyConstraint(
            ["case_id", "transaction_id"],
            ["case_transactions.case_id", "case_transactions.transaction_id"],
            name=op.f("fk_case_evidence_items_case_id_case_transactions"),
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(f"kind IN ({EVIDENCE_KINDS})", name=op.f("ck_case_evidence_items_kind_valid")),
        sa.CheckConstraint(
            "char_length(btrim(description)) BETWEEN 1 AND 2000", name=op.f("ck_case_evidence_items_description_length")
        ),
        sa.CheckConstraint(
            "reference IS NULL OR char_length(btrim(reference)) BETWEEN 1 AND 200",
            name=op.f("ck_case_evidence_items_reference_length"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(created_by)) BETWEEN 1 AND 100", name=op.f("ck_case_evidence_items_created_by_length")
        ),
    )
    op.create_index(op.f("ix_case_evidence_items_case_created"), "case_evidence_items", ["case_id", "created_at"])
    op.create_index(op.f("ix_case_evidence_items_transaction"), "case_evidence_items", ["transaction_id"])

    # Notes and evidence are append-only, like the audit log: a correction is a new row.
    op.execute(
        """
        CREATE FUNCTION append_only_block_changes() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
        END;
        $$;
        """
    )
    for table in ("case_notes", "case_evidence_items"):
        op.execute(
            f"""
            CREATE TRIGGER {table}_no_row_changes
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION append_only_block_changes();
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER {table}_no_truncate
            BEFORE TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION append_only_block_changes();
            """
        )


def downgrade() -> None:
    op.drop_table("case_evidence_items")  # also removes its triggers
    op.drop_table("case_notes")
    op.drop_table("case_transactions")
    op.drop_table("case_companies")
    op.drop_table("cases")
    op.execute("DROP FUNCTION append_only_block_changes()")
