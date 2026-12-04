"""투자사 명단 줄의 명함 이미지 보기.

이미지는 머리 바이트만 맞춘 지어낸 바이트다. 이름 · 회사도 지어낸 값(공개 저장소).
"""
from __future__ import annotations

import pytest

from .conftest import DEMO_PASSWORD

SHEET = "명함 시험 명단"
PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png-body"
JPG = b"\xff\xd8\xff\xe0" + b"fake-jpg-body"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    """명함은 암호화해서 둔다 — 시험용 열쇠(진짜 값 아님)."""
    monkeypatch.setenv("DEALFLOW_SECRET_KEY", "test-only-secret-key-not-real")


@pytest.fixture()
def rows(db, users):
    from app.models import SheetOwner, VcContact
    from app.services import contact_columns as cc

    u1, u2 = users["u1"], users["u2"]
    db.add(SheetOwner(label=SHEET, user_id=u1.id, layout=cc.INVESTOR))
    made = {}
    for name, owner in (("가담당", u1), ("나담당", u1), ("마담당", u2)):
        row = VcContact(user_id=owner.id, source_sheet=SHEET, name=name,
                        firm="가나벤처스", connect_stage="connected",
                        channel_kakao=1, kakao_room_name=f"{name} 방")
        db.add(row)
        made[name] = row
    db.commit()
    return made


@pytest.fixture()
def team(client, rows):
    client.post("/login", data={"phone": "01000000001",
                                "password": DEMO_PASSWORD})
    return client


# ── 서비스 ──────────────────────────────────────────────────────────────────

def test_set_card_받는_형식(db, rows):
    from app.services import contact_card as cc

    assert cc.set_card(db, rows["가담당"].id, PNG).mime == "image/png"
    assert cc.set_card(db, rows["나담당"].id, JPG).mime == "image/jpeg"


@pytest.mark.parametrize("data", [b"", b"GIF89a-not-allowed", b"\xff\xd8",
                                  b"\x89PNG", b"x" * 100])
def test_set_card_못_받는_값(db, rows, data):
    from app.services import contact_card as cc

    with pytest.raises(ValueError):
        cc.set_card(db, rows["가담당"].id, data)


def test_set_card_너무_크면_거절(db, rows):
    from app.services import contact_card as cc

    ok = PNG + b"0" * (cc.MAX_BYTES - len(PNG))
    assert cc.set_card(db, rows["가담당"].id, ok)
    with pytest.raises(ValueError):
        cc.set_card(db, rows["가담당"].id, ok + b"0")


def test_set_card_없는_줄(db, rows):
    from app.services import contact_card as cc

    with pytest.raises(ValueError):
        cc.set_card(db, 99999, PNG)


def test_set_card_두_번_넣으면_한_줄(db, rows):
    from app.models import ContactCard
    from app.services import contact_card as cc

    cid = rows["가담당"].id
    cc.set_card(db, cid, PNG)
    cc.set_card(db, cid, JPG, user_id=1)
    db.commit()
    got = db.query(ContactCard).filter_by(contact_id=cid).all()
    assert len(got) == 1
    assert got[0].mime == "image/jpeg"
    from app.services import secret_box
    assert secret_box.open_bytes(got[0].data) == JPG


def test_card_ids_있는_줄만(db, rows):
    from app.services import contact_card as cc

    cc.set_card(db, rows["가담당"].id, PNG)
    db.commit()
    ids = [r.id for r in rows.values()]
    assert cc.card_ids(db, ids) == {rows["가담당"].id}
    assert cc.card_ids(db, []) == set()


# ── 보기 API ────────────────────────────────────────────────────────────────

def test_주인은_명함을_본다(team, db, rows):
    from app.services import contact_card as cc

    cc.set_card(db, rows["가담당"].id, JPG)
    db.commit()
    res = team.get(f"/api/contacts/{rows['가담당'].id}/card")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/jpeg"
    assert res.content == JPG
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["content-disposition"] == "inline"


def test_남의_줄은_404(team, db, rows):
    from app.services import contact_card as cc

    cc.set_card(db, rows["마담당"].id, PNG)
    db.commit()
    assert team.get(f"/api/contacts/{rows['마담당'].id}/card").status_code == 404


def test_명함_없는_줄은_404(team, rows):
    assert team.get(f"/api/contacts/{rows['가담당'].id}/card").status_code == 404


def test_저장된_mime_이_이상하면_404(team, db, rows):
    from app.models import ContactCard

    from app.services import secret_box

    db.add(ContactCard(contact_id=rows["가담당"].id, mime="text/html",
                       data=secret_box.seal_bytes(b"<script>")))
    db.commit()
    assert team.get(f"/api/contacts/{rows['가담당'].id}/card").status_code == 404


def test_로그인_안_하면_기존_API_와_같은_거절(client, rows):
    base = client.get(f"/api/contacts/{rows['가담당'].id}")
    res = client.get(f"/api/contacts/{rows['가담당'].id}/card")
    assert res.status_code == base.status_code
    assert res.status_code in (401, 403)


# ── 표 ──────────────────────────────────────────────────────────────────────

def test_표에는_명함_있는_줄에만_링크(team, db, rows):
    from app.services import contact_card as cc

    cc.set_card(db, rows["가담당"].id, PNG)
    db.commit()
    html = team.get("/contacts", params={"sheet": SHEET}).text
    assert f'href="/api/contacts/{rows["가담당"].id}/card"' in html
    assert f'href="/api/contacts/{rows["나담당"].id}/card"' not in html
    assert html.count('class="card-link') == 1


def test_contact_rows_has_card(db, users, rows):
    from app.routers.contacts import contact_rows
    from app.services import contact_card as cc

    cc.set_card(db, rows["가담당"].id, PNG)
    db.commit()
    got = {r["name"]: r["has_card"] for r in contact_rows(db, users["u1"])}
    assert got == {"가담당": True, "나담당": False}


# ── 줄 삭제 ─────────────────────────────────────────────────────────────────

def test_줄을_지우면_명함도_지워진다(team, db, rows):
    from app.models import ContactCard
    from app.services import contact_card as cc

    cid = rows["가담당"].id
    cc.set_card(db, cid, PNG)
    db.commit()
    assert team.delete(f"/api/contacts/{cid}").status_code == 200
    db.expire_all()
    assert db.query(ContactCard).filter_by(contact_id=cid).count() == 0


# ── 암호화 ──────────────────────────────────────────────────────────────────

def test_DB_에는_평문이_아니다(db, rows):
    from app.models import ContactCard
    from app.services import contact_card as cc

    cc.set_card(db, rows["가담당"].id, PNG)
    db.commit()
    stored = db.query(ContactCard).one().data
    assert stored != PNG and b"fake-png-body" not in stored


def test_열쇠가_없으면_set_card_거절(db, rows, monkeypatch):
    from app.models import ContactCard
    from app.services import contact_card as cc

    monkeypatch.setenv("DEALFLOW_SECRET_KEY", "")
    with pytest.raises(ValueError):
        cc.set_card(db, rows["가담당"].id, PNG)
    assert db.query(ContactCard).count() == 0


def test_풀_수_없으면_404(team, db, rows, monkeypatch):
    from app.services import contact_card as cc

    cc.set_card(db, rows["가담당"].id, PNG)
    db.commit()
    monkeypatch.setenv("DEALFLOW_SECRET_KEY", "a-different-test-key")
    assert team.get(f"/api/contacts/{rows['가담당'].id}/card").status_code == 404


def test_card_key_is_separate_from_mail_password_key(monkeypatch):
    """같은 바탕값이라도 명함 잠금과 메일 비밀번호 잠금은 서로를 풀지 못한다."""
    from app.services import secret_box

    monkeypatch.setenv("DEALFLOW_SECRET_KEY", "test-only-secret-key-not-real")
    sealed_img = secret_box.seal_bytes(b"\x89PNG\r\n\x1a\nfake")
    assert secret_box.open_bytes(sealed_img) == b"\x89PNG\r\n\x1a\nfake"
    with pytest.raises(secret_box.CannotOpen):
        secret_box.open_(sealed_img.decode("ascii"))
    sealed_pw = secret_box.seal("pw")
    with pytest.raises(secret_box.CannotOpen):
        secret_box.open_bytes(sealed_pw.encode("ascii"))


# ── 올리기 · 바꾸기 · 지우기 (상세 창 `명함` 탭) ─────────────────────────────

def _put(client, cid, data, name="card.png", mime="image/png", **kw):
    return client.put(f"/api/contacts/{cid}/card",
                      files={"file": (name, data, mime)}, **kw)


def test_올리면_암호화해_저장하고_보기로_같은_바이트(team, db, rows):
    from app.models import ContactCard

    cid = rows["가담당"].id
    res = _put(team, cid, PNG)
    assert res.status_code == 200 and res.json()["has_card"] is True
    stored = db.query(ContactCard).filter_by(contact_id=cid).one()
    assert stored.data != PNG and stored.created_by is not None
    got = team.get(f"/api/contacts/{cid}/card")
    assert got.status_code == 200 and got.content == PNG


def test_다시_올리면_바꿔_넣는다(team, db, rows):
    from app.models import ContactCard

    cid = rows["가담당"].id
    assert _put(team, cid, PNG).status_code == 200
    assert _put(team, cid, JPG, "card.jpg", "image/jpeg").status_code == 200
    db.expire_all()
    assert db.query(ContactCard).filter_by(contact_id=cid).count() == 1
    got = team.get(f"/api/contacts/{cid}/card")
    assert got.headers["content-type"] == "image/jpeg" and got.content == JPG


def test_남의_줄에는_못_올리고_못_지운다(team, db, rows):
    from app.models import ContactCard
    from app.services import contact_card as cc

    cid = rows["마담당"].id
    assert _put(team, cid, PNG).status_code == 404
    cc.set_card(db, cid, JPG)
    db.commit()
    assert team.delete(f"/api/contacts/{cid}/card").status_code == 404
    db.expire_all()
    assert db.query(ContactCard).filter_by(contact_id=cid).count() == 1


@pytest.mark.parametrize("data", [b"GIF89a-not-allowed", b"", b"<svg onload=1>"])
def test_PNG_JPEG_가_아니면_400_과_까닭(team, db, rows, data):
    from app.models import ContactCard

    res = _put(team, rows["가담당"].id, data, "card.png", "image/png")
    assert res.status_code == 400 and res.json()["detail"]
    assert db.query(ContactCard).count() == 0


def test_너무_크면_400(team, db, rows):
    from app.models import ContactCard
    from app.services import contact_card as cc

    big = PNG + b"\0" * cc.MAX_BYTES
    res = _put(team, rows["가담당"].id, big)
    assert res.status_code == 400 and "큽니다" in res.json()["detail"]
    assert db.query(ContactCard).count() == 0


def test_지우면_보기는_404_없는_것을_지우면_404(team, db, rows):
    cid = rows["가담당"].id
    assert _put(team, cid, PNG).status_code == 200
    res = team.delete(f"/api/contacts/{cid}/card")
    assert res.status_code == 200 and res.json()["has_card"] is False
    assert team.get(f"/api/contacts/{cid}/card").status_code == 404
    assert team.delete(f"/api/contacts/{cid}/card").status_code == 404


def test_다른_사이트에서_온_올리기는_막는다(team, db, rows):
    from app.models import ContactCard

    res = _put(team, rows["가담당"].id, PNG,
               headers={"origin": "https://evil.example"})
    assert res.status_code == 403
    assert db.query(ContactCard).count() == 0


def test_로그인_안_하면_못_올린다(client, db, rows):
    from app.models import ContactCard

    assert _put(client, rows["가담당"].id, PNG).status_code in (401, 403)
    assert db.query(ContactCard).count() == 0


def test_줄_조회에_명함_유무(team, db, rows):
    cid = rows["가담당"].id
    assert team.get(f"/api/contacts/{cid}").json()["contact"]["has_card"] is False
    _put(team, cid, PNG)
    assert team.get(f"/api/contacts/{cid}").json()["contact"]["has_card"] is True


def test_명함_탭은_투자사_화면에만(team, rows):
    html = team.get("/contacts", params={"sheet": SHEET}).text
    assert 'id="card-tab"' in html and 'data-panel="card"' in html
    assert 'id="card-tab"' not in team.get("/startup").text


def test_관리자가_남의_줄에_올리고_지우면_수정_기록에_남는다_이미지는_안_실린다(u1_admin, client, db, rows):
    import json

    from app.models import EditLog

    client.post("/login", data={"phone": "01000000001", "password": DEMO_PASSWORD})
    cid = rows["마담당"].id                       # u2 의 줄 — 관리자(u1)는 고칠 수 있다
    assert _put(client, cid, PNG).status_code == 200
    assert client.delete(f"/api/contacts/{cid}/card").status_code == 200
    logs = db.query(EditLog).filter_by(table_name="contact_cards").all()
    assert {lg.action for lg in logs} >= {"create", "delete"}
    for lg in logs:
        assert b"fake-png-body".decode() not in (lg.changes_json or "")
        # 이미지(`data`)는 값이 실리지 않는다 — 형식(`mime`)만 값이 남는다.
        assert all("before" not in c and "after" not in c
                   for c in json.loads(lg.changes_json or "[]")
                   if c.get("field") == "data")


def test_팀원_화면_보기_중에_올리면_올린_사람은_관리자(u1_admin, client, db, rows, users):
    from app.models import ContactCard

    client.post("/login", data={"phone": "01000000001", "password": DEMO_PASSWORD})
    client.cookies.set("dealflow_view_as", str(users["u2"].id))
    cid = rows["마담당"].id
    assert _put(client, cid, PNG).status_code == 200
    assert db.query(ContactCard).filter_by(contact_id=cid).one().created_by == users["u1"].id
