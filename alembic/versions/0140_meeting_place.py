"""미팅 장소 — `meetings.at_startup` · `meetings.place`

요청(11/30): "미팅 구글캘린더에 등록할때 투자사 주소도 포함!(디폴트) / 가끔씩
스타트업쪽에서 하는 경우도 있는데 이건 체크 박스로 체크할것". 기본은 투자사 쪽이라
0 으로 채운다 — 이미 잡힌 미팅은 지금처럼 담당자 주소가 장소가 된다. 체크하면
캘린더 장소가 `place`(사람이 적은 스타트업 주소)로 바뀐다. IR 기업 현황에는 기업
주소 칸이 없어 미팅에 적는다.

빈 DB 는 `0001_initial` 이 `create_all()` 로 만든다 — 칸이 있는지 보고 붙인다.
되돌리기: 칸을 뗀다(장소가 다시 투자사 주소로 돌아갈 뿐 미팅 줄은 그대로다).

Revision ID: 0140_meeting_place
Revises: 0139_contact_firm_ceo
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0140_meeting_place"
down_revision = "0139_contact_firm_ceo"
branch_labels = None
depends_on = None

TABLE = "meetings"


def _columns() -> set:
    inspector = sa.inspect(op.get_bind())
    if TABLE not in inspector.get_table_names():
        return set()
    return {c["name"] for c in inspector.get_columns(TABLE)}


def upgrade() -> None:
    have = _columns()
    if not have:
        return
    if "at_startup" not in have:
        op.add_column(TABLE, sa.Column("at_startup", sa.Integer(), nullable=False,
                                       server_default="0"))
    if "place" not in have:
        op.add_column(TABLE, sa.Column("place", sa.String(), nullable=True))


def downgrade() -> None:
    have = _columns()
    drop = [c for c in ("place", "at_startup") if c in have]
    if drop:
        with op.batch_alter_table(TABLE) as batch:
            for column in drop:
                batch.drop_column(column)
