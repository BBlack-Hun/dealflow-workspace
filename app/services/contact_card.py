"""투자사 명단 줄의 명함 이미지 — 줄마다 한 장.

보기(`GET /api/contacts/{id}/card`)와 올리기·지우기(`PUT`·`DELETE` 같은 주소, 상세 창
`명함` 탭)가 이 함수들을 부른다. 운영 스크립트도 `set_card` 를 쓸 수 있다.
commit 은 부르는 쪽이 한다.
"""
from __future__ import annotations

from typing import Iterable, Optional, Set

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ContactCard, VcContact
from . import secret_box
from ..clock import now_iso as _now_iso

MAX_BYTES = 3 * 1024 * 1024

_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"


def sniff_mime(data: bytes) -> Optional[str]:
    """머리 바이트로 PNG · JPEG 만 알아본다. 그 밖은 None."""
    if not data:
        return None
    if data.startswith(_PNG):
        return "image/png"
    if data.startswith(_JPEG):
        return "image/jpeg"
    return None


def set_card(db: Session, contact_id: int, data: bytes,
             user_id: Optional[int] = None) -> ContactCard:
    """그 줄의 명함을 넣는다(검사는 원본으로, 저장은 암호화). 이미 있으면 바꿔 넣는다. flush 까지만 한다."""
    if not data:
        raise ValueError("이미지가 비어 있습니다")
    if len(data) > MAX_BYTES:
        raise ValueError("이미지가 너무 큽니다")
    mime = sniff_mime(data)
    if mime is None:
        raise ValueError("PNG 또는 JPEG 만 넣을 수 있습니다")
    if not secret_box.available():
        raise ValueError("서버에 비밀값이 없어 명함을 저장하지 않았습니다")
    if db.get(VcContact, contact_id) is None:
        raise ValueError("담당자 줄을 찾을 수 없습니다")
    sealed = secret_box.seal_bytes(data)  # DB 에는 잠근 바이트만 둔다
    card = get_card(db, contact_id)
    if card is None:
        card = ContactCard(contact_id=contact_id, mime=mime, data=sealed,
                           created_by=user_id)
        db.add(card)
    else:
        card.mime = mime
        card.data = sealed
        card.created_by = user_id
        card.created_at = _now_iso()   # 바꿔 넣은 때 — 처음 넣은 때가 남으면 헷갈린다
    db.flush()
    return card


def delete_card(db: Session, contact_id: int) -> bool:
    """그 줄의 명함을 지운다. 지운 것이 있으면 True. flush 까지만 한다.

    **줄로 지운다**(한꺼번에 지우기 문장이 아니라 `db.delete`). 그래야 수정 기록이
    `삭제` 를 남긴다(`edit_log` 는 flush 를 지나는 줄만 본다) — 관리자가 남의 줄
    명함을 지운 것이 거기 말고 안 남는다.
    """
    card = get_card(db, contact_id)
    if card is None:
        return False
    db.delete(card)
    db.flush()
    return True


def get_card(db: Session, contact_id: int) -> Optional[ContactCard]:
    return db.execute(select(ContactCard).where(
        ContactCard.contact_id == contact_id)).scalar_one_or_none()


def card_ids(db: Session, contact_ids: Iterable[int]) -> Set[int]:
    """명함이 있는 줄 번호만. 이미지 바이트는 읽지 않는다."""
    ids = list(contact_ids)
    if not ids:
        return set()
    return {int(i) for i in db.execute(
        select(ContactCard.contact_id).where(ContactCard.contact_id.in_(ids))
    ).scalars().all()}
