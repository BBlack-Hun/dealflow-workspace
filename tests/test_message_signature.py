"""투자사에 가는 글 **맨 아래 서명**(문구 종류 `signature`, 선택 · 12/08).

1. 서명 문구가 없으면(또는 비었으면) 지금까지와 글자 하나 다르지 않다.
2. 있으면 딜 소개는 기업 목록 **아래**, 맨 끝에 붙는다 — 미리보기 = 발송 목록.
3. 리마인드 · 미팅 요청 · 자료 전달 · 선호 묻기 · 미팅 후기 · 딜 소싱도 같은 함수라 다 붙는다.
4. `after_day1` 한 통이 있으면 서명은 그 끝 — 메일(한 글로 이음)에서도 맨 끝이다.
5. A3 채널방 TOP·핵심 딜 글도 맺음 줄 아래에 붙는다.

이름·회사명·문구는 전부 가상이다(공개 저장소).
"""
from __future__ import annotations

import pytest

from .conftest import DEMO_PASSWORD

SIGN = "가나다 ASSET 서명 한 줄\n홈페이지: https://example.com"


@pytest.fixture()
def seed(client, db, users):
    from app.models import IrCompany, VcContact

    company = IrCompany(name="샘플애그", sector_major="애그테크", series="Seed",
                        one_liner="B2B 농산물 선도거래 플랫폼", summary="요약문",
                        summary_status="done", revenue_recent=12)
    contact = VcContact(user_id=users["u1"].id, name="홍길동", title="심사역",
                        firm="가나벤처스", kakao_room_name="홍길동 심사역님 가나벤처스",
                        room_verified="verified", email="hong@example.com")
    db.add_all([company, contact])
    db.commit()
    client.post("/login", data={"phone": "01000000001", "password": DEMO_PASSWORD})
    return {"company_ids": [company.id], "contact_ids": [contact.id]}


def _sign(db, user_id=None, body=SIGN):
    """팀 기본(user_id 없음)이 기본 — 운영에도 팀 기본 하나로 둔다."""
    from app.models import MessageTemplate
    from app.routers.deals import SIGNATURE_KIND

    db.add(MessageTemplate(user_id=user_id, kind=SIGNATURE_KIND, body=body, is_active=1))
    db.commit()


def _preview(client, seed, **extra):
    r = client.post("/api/deals/preview", json={**seed, **extra})
    assert r.status_code == 200, r.text
    return r.json()["previews"][0]


def test_without_the_template_nothing_changes(client, db, seed, users):
    from app.routers import deals

    before = _preview(client, seed)
    samples = {m: deals.sample_message(db, users["u1"], m) for m in deals.MODE_TEMPLATE_KIND}
    _sign(db, body="  \n")
    assert _preview(client, seed)["message"] == before["message"]
    assert {m: deals.sample_message(db, users["u1"], m)
            for m in deals.MODE_TEMPLATE_KIND} == samples


def test_deal_intro_ends_with_the_signature_under_the_companies(client, db, seed, users):
    from app.models import SendItem

    body = _preview(client, seed)["message"].strip()
    assert "[기업1]" in body
    _sign(db)

    shown = _preview(client, seed)
    assert shown["message"] == f"{body}\n\n{SIGN}\n"
    assert shown["parts"] == []

    r = client.post("/api/deals/send", json={**seed, "title": "회차"})
    assert r.status_code == 200, r.text
    item = db.query(SendItem).filter_by(job_id=r.json()["job_id"]).one()
    assert (item.message, item.parts_json) == (shown["message"], None)


def test_every_investor_mode_ends_with_it(client, db, seed, users):
    from app.routers import deals

    _sign(db)
    for mode in deals.MODE_TEMPLATE_KIND:
        assert deals.sample_message(db, users["u1"], mode).endswith(f"\n\n{SIGN}\n"), mode
    for mode in ("remind", "meeting", "ask", "ir"):
        assert _preview(client, seed, mode=mode)["message"].endswith(f"\n\n{SIGN}\n"), mode


def test_with_after_day1_the_signature_is_still_last(client, db, seed, users):
    from app.models import MessageTemplate
    from app.routers.deals import AFTER_DAY1_KIND

    body = _preview(client, seed)["message"].strip()
    _sign(db)
    db.add(MessageTemplate(user_id=users["u1"].id, kind=AFTER_DAY1_KIND,
                           body="한 통 더", is_active=1))
    db.commit()
    assert _preview(client, seed)["parts"] == [body, f"한 통 더\n\n{SIGN}"]
    # 메일은 통을 한 글로 잇는다 — 서명이 글 가운데에 끼지 않는다
    assert _preview(client, seed, channel="email")["message"].endswith(f"한 통 더\n\n{SIGN}\n")


def test_channel_top_post_ends_with_it(db, users):
    from app.services.automations import channel_top

    plain = channel_top.message([], 0, 0)
    assert channel_top.message([], 0, 0, sign="  ") == plain
    assert channel_top.message([], 0, 0, sign=SIGN) == f"{plain.rstrip()}\n\n{SIGN}\n"


def test_own_signature_wins_and_the_kind_is_on_the_template_screen(client, db, seed, users):
    from app.routers import deals, templates_crud

    assert templates_crud.KIND_LABELS[deals.SIGNATURE_KIND] in client.get("/templates").text
    _sign(db)
    _sign(db, users["u1"].id, body="내 서명")
    message = _preview(client, seed)["message"]
    assert message.endswith("\n\n내 서명\n") and SIGN not in message
