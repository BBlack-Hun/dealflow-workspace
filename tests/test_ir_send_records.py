"""요청 줄 없이 보낸 IR 자료 → 전달 완료 요청 줄 (12/02 — `pipeline.close_requests_for` · `record_sent`).

카톡으로 요청받고 앱에 [IR 요청] 없이 바로 [자료 보내기]로 보낸 건은 `IrRequest` 에
자국이 없어 딜 진행 관리 · 미팅 요청 확인 · 업무 보고 어디에도 안 섰다. 보낸 뒤 닫을
요청이 없던 기업은 전달 완료 줄을 만든다. 이름 · 회사는 지어낸 것이다(공개 저장소).
"""
from __future__ import annotations

import json
from datetime import date

import pytest

from .conftest import DEMO_PASSWORD

DAY = date(2026, 10, 14)


@pytest.fixture()
def sent(db, users):
    from app.models import (DealBatch, DealBatchCompany, IrCompany, SendJob, VcContact)

    contact = VcContact(user_id=users["u1"].id, name="가담당", firm="가나벤처스")
    agri, medi = IrCompany(name="샘플애그"), IrCompany(name="샘플메디")
    batch = DealBatch(user_id=users["u1"].id, title="자료", sent_date=DAY.isoformat(),
                      series_a_names=json.dumps(["샘플시리즈"], ensure_ascii=False))
    db.add_all([contact, agri, medi, batch])
    db.flush()
    db.add_all([DealBatchCompany(batch_id=batch.id, company_id=agri.id, position=1),
                DealBatchCompany(batch_id=batch.id, company_id=medi.id, position=2)])
    job = SendJob(user_id=users["u1"].id, kind="ir_delivery", batch_id=batch.id, status="done")
    db.add(job)
    db.commit()
    return {"contact": contact, "agri": agri, "medi": medi, "job": job}


def _rows(db):
    from app.models import IrRequest

    db.expire_all()
    return db.query(IrRequest).order_by(IrRequest.id).all()


def test_companies_without_a_request_get_a_delivered_row(db, users, sent):
    from app.models import IrRequest
    from app.services import pipeline

    # 샘플애그만 요청받아 둔 상태 — 그것은 닫고, 나머지 둘은 새 전달 줄.
    db.add(IrRequest(user_id=users["u1"].id, contact_id=sent["contact"].id,
                     company_id=sent["agri"].id, company_name="샘플애그",
                     requested_at="2026-10-10", status="open"))
    db.commit()

    closed = pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    db.commit()
    assert closed == 1
    assert [(r.company_name, r.company_id, r.requested_at, r.status, r.delivered_at, r.note)
            for r in _rows(db)] == [
        ("샘플애그", sent["agri"].id, "2026-10-10", "delivered", "2026-10-14", None),
        ("샘플메디", sent["medi"].id, "2026-10-14", "delivered", "2026-10-14",
         pipeline.SENT_WITHOUT_REQUEST),
        ("샘플시리즈", None, "2026-10-14", "delivered", "2026-10-14",
         pipeline.SENT_WITHOUT_REQUEST)]
    assert {r.user_id for r in _rows(db)} == {users["u1"].id}

    # 같은 날 또 불려도(메일 · 카톡 둘 다, 다시 보냄) 한 번.
    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    db.commit()
    assert len(_rows(db)) == 3


def test_the_deal_screen_and_report_now_see_it(db, users, sent):
    from app.services import pipeline, report

    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    db.commit()
    rows = pipeline.request_rows(db, users["u1"], DAY)
    assert sorted((r["company_name"], r["status"]) for r in rows) == [
        ("샘플메디", "delivered"), ("샘플시리즈", "delivered"), ("샘플애그", "delivered")]
    got = report.monthly(db, 2026, 10, users["u1"], DAY)
    assert (got["ir_requested"], got["ir_delivered"]) == (3, 3)


def test_a_later_resend_on_another_day_is_a_new_delivery(db, users, sent):
    from app.services import pipeline

    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, date(2026, 11, 3))
    db.commit()
    assert sorted(r.delivered_at for r in _rows(db) if r.company_name == "샘플메디") == [
        "2026-10-14", "2026-11-03"]


def test_the_delivered_list_shows_everything_behind_a_more_button(client, db, users, sent):
    """제목은 N건인데 20줄만 그려져 나머지를 볼 길이 없었다 — 숨겨 두고 [더 보기] 로 편다."""
    from app.models import IrRequest

    today = date.today().isoformat()      # 지난 줄(기한 지남)은 한도를 늘린다 — 오늘 것으로
    for i in range(25):
        db.add(IrRequest(user_id=users["u1"].id, contact_id=sent["contact"].id,
                         company_name=f"샘플{i:02d}", requested_at=today,
                         status="delivered", delivered_at=today))
    db.commit()
    client.post("/login", data={"phone": "01000000001", "password": DEMO_PASSWORD})
    page = client.get("/ir").text
    table = page[page.index('id="delivered-table"'):]
    table = table[:table.index("</table>")]
    assert table.count("<tr class=") == 25
    assert table.count(" more-row") == 5 and table.count("more-row\" hidden") == 5
    assert "더 보기 — 나머지 5건" in page


def test_other_accounts_sends_are_left_as_before(db, users, sent):
    """김정훈 계정(`RECORD_SENT_USERS`)만 — 다른 팀원 계정의 잡은 요청을 닫기만 한다."""
    from app.services import pipeline

    assert users["u1"].id in pipeline.RECORD_SENT_USERS
    assert users["u2"].id not in pipeline.RECORD_SENT_USERS
    sent["job"].user_id = users["u2"].id
    db.commit()
    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    db.commit()
    assert _rows(db) == []


def test_the_ceo_monthly_letter_does_not_list_them_as_requests(db, users, sent):
    """대표에게 나가는 '요청한 투자사' 글에는 안 싣는다 — 청하지 않았는데 먼저 보낸 것도
    섞일 수 있다(12/02, 넣을지는 사용자 결정 대기)."""
    from app.services import ir_monthly, pipeline

    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    db.commit()
    got = ir_monthly.monthly_requests(db, "2026-10", cumulative=True)
    assert got.by_company == {}


def test_an_open_request_on_a_colleagues_row_of_the_same_person(db, users, sent):
    """같은 분(투자사+이름)이 팀원 명단에 따로 있고 그 줄에 요청받음이 있다 — 겹친 줄을 안 만든다."""
    from app.models import IrRequest, VcContact
    from app.services import pipeline

    twin = VcContact(user_id=users["u2"].id, name="가 담당", firm="가나벤처스")
    db.add(twin)
    db.flush()
    db.add(IrRequest(user_id=users["u2"].id, contact_id=twin.id, company_id=sent["medi"].id,
                     company_name="샘플메디", requested_at="2026-10-10", status="open"))
    db.commit()
    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    db.commit()
    assert sorted((r.company_name, r.status) for r in _rows(db)) == [
        ("샘플메디", "open"), ("샘플시리즈", "delivered"), ("샘플애그", "delivered")]


def test_a_dropped_request_is_closed_when_it_actually_goes(db, users, sent):
    """사람이 '보내지 않음' 으로 둔 기업이 회차에 실려 나갔다 — 실제로 나갔으니 그 줄을 전달로
    닫는다(겹친 줄을 만들지도, 기록을 빠뜨리지도 않는다). 오래전 것이어도 같다."""
    from app.models import IrRequest
    from app.services import pipeline

    db.add(IrRequest(user_id=users["u1"].id, contact_id=sent["contact"].id,
                     company_id=sent["medi"].id, company_name="샘플메디",
                     requested_at="2026-03-05", status="dropped"))
    db.commit()
    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    db.commit()
    assert sorted((r.company_name, r.status, r.delivered_at) for r in _rows(db)) == [
        ("샘플메디", "delivered", "2026-10-14"), ("샘플시리즈", "delivered", "2026-10-14"),
        ("샘플애그", "delivered", "2026-10-14")]


def test_a_request_closed_by_name_is_not_doubled_on_a_second_call(db, users, sent):
    """열린 요청이 같은 이름의 다른 기업 줄(중복 기업)을 가리켜도 — 닫기와 같은 맞춤(번호 또는 이름)."""
    from app.models import IrCompany, IrRequest
    from app.services import pipeline

    dup = IrCompany(name="샘플메디")
    db.add(dup)
    db.flush()
    db.add(IrRequest(user_id=users["u1"].id, contact_id=sent["contact"].id, company_id=dup.id,
                     company_name="샘플메디", requested_at="2026-10-10", status="open"))
    db.commit()
    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    db.commit()
    assert sorted(r.company_name for r in _rows(db)) == ["샘플메디", "샘플시리즈", "샘플애그"]


def test_other_accounts_keep_their_dropped_rows(db, users, sent):
    """보내지 않음 줄을 닫는 것도 김정훈 계정만 — 다른 팀원 잡은 예전처럼 열린 요청만 닫는다."""
    from app.models import IrRequest
    from app.services import pipeline

    sent["job"].user_id = users["u2"].id
    db.add(IrRequest(user_id=users["u2"].id, contact_id=sent["contact"].id,
                     company_id=sent["medi"].id, company_name="샘플메디",
                     requested_at="2026-10-10", status="dropped"))
    db.commit()
    pipeline.close_requests_for(db, sent["job"], sent["contact"].id, DAY)
    db.commit()
    assert [(r.company_name, r.status) for r in _rows(db)] == [("샘플메디", "dropped")]
