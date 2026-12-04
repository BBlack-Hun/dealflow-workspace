"""투자사 명단 줄의 명함 이미지 — `contact_cards`

줄마다 한 장(`contact_id` 유일). 보기만 만든다 — 이미지는 운영에서 스크립트가
`services/contact_card.set_card` 로 넣는다.

빈 DB 는 `0001_initial` 이 `create_all()` 로 만든다 — 표가 있는지 보고 만든다.
되돌리기: 표를 지운다(명함 이미지만 사라지고 담당자 줄은 그대로다).

Revision ID: 0141_contact_card
Revises: 0140_meeting_place
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0141_contact_card"
down_revision = "0140_meeting_place"
branch_labels = None
depends_on = None

TABLE = "contact_cards"
INDEX = "ix_contact_cards_contact_id"


def _tables() -> set:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if TABLE in _tables():
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("contact_id", sa.Integer(), sa.ForeignKey("vc_contacts.id"),
                  nullable=False),
        sa.Column("mime", sa.String(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"),
                  nullable=True),
    )
    op.create_index(INDEX, TABLE, ["contact_id"], unique=True)


def downgrade() -> None:
    if TABLE in _tables():
        op.drop_index(INDEX, table_name=TABLE)
        op.drop_table(TABLE)
