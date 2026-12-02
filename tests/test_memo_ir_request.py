"""IR 요청 메모 → IR 요청 기록 (#52 확장 — `services/memo_intro.py`).

탭의 `N월 IR 요청` 칸 메모 중 **`전달` 이 붙은 기업**이 [딜소개·IR 메모 → 활동
이력] 단추로 손으로 적은 IR 요청 줄(`kind="ir_request"`, `source="manual"`)이 되어
월간 스타트업 발송(`ir_monthly.monthly_requests`)에 잡히는지를 잠근다(사용자 결정
2026-11-30 — `전달` 이 실제로 전달했다는 표시).

  1. `전달` 붙은 기업만 → `ir_request` 줄 · 월간 스타트업 발송이 센다
  2. `전달` 없는 회차 · `미전달` · `전달 예정` 은 안 적힘
  3. 시트에서 옮겨 온 같은 IR 요청 줄이 있으면 `already`
  4. 메모에서 지우면 그 IR 줄만 거두고 딜소개 줄은 그대로
  5. 칸 고르기 · 단추 — IR 칸만 있는 탭에도 선다 · 안내전화 칸은 안 읽음
  6. 목록 · 되돌리기 화면의 이름 · 다른 화면(미팅 없음 · 업무 보고 전달 수 · 단계)
  7. `전달` 기업은 앱 IR 요청(전달 완료)으로도 — 딜 진행 관리 · 업무 보고 `IR 요청` 수

이름 · 회사는 전부 지어낸 것이다(공개 저장소).
"""
from __future__ import annotations

import json
from datetime import date

import pytest

from app.services import manual_send, memo_intro

from .conftest import DEMO_PASSWORD

SHEET = "투자사 IR 시험 탭"
TODAY = date(2026, 10, 18)
INTRO = "10월 1차 딜소개"
IR = "10월 IR 요청"


@pytest.fixture()
def tab(db, users):
    """u1 의 탭 — 10월 딜소개 · 10월 IR 요청 · IR 요청기업 안내전화 · 10월 미팅 칸."""
    from app.models import ContactColumn, SheetOwner, VcContact
    from app.services import contact_columns as cc

    db.add(SheetOwner(label=SHEET, user_id=users["u1"].id,
                      layout=cc.INVESTOR_MONTHLY))
    cols = {}
    for pos, label in enumerate((INTRO, IR, "10월 IR 요청기업 미팅 안내전화",
                                 "10월 미팅")):
        cols[label] = ContactColumn(sheet=SHEET, label=label, position=pos, is_hidden=0)
        db.add(cols[label])
    people = {}
    for name in ("가담당", "나담당"):
        people[name] = VcContact(user_id=users["u1"].id, source_sheet=SHEET,
                                 name=name, firm="가나벤처스")
        db.add(people[name])
    db.commit()
    return {"cols": cols, **people}


def _memo(db, tab, person, values):
    from app.services import contact_columns as cc

    person.notes = json.dumps(
        {cc.note_key(tab["cols"][k].id): v for k, v in values.items()},
        ensure_ascii=False)
    db.commit()


def _plan(db):
    return memo_intro.plan(db, SHEET, today=TODAY)


def _run(db):
    p = _plan(db)
    memo_intro.apply(db, p)
    db.commit()
    return p


def _acts(db, kind=None):
    from app.models import ContactActivity

    q = db.query(ContactActivity).order_by(ContactActivity.id)
    if kind:
        q = q.filter(ContactActivity.kind == kind)
    return q.all()


# ── 1. `전달` 붙은 기업 → ir_request 줄 · 월간 스타트업 발송 ─────────────────

def test_only_delivered_companies_become_manual_ir_request_rows(db, tab):
    _memo(db, tab, tab["가담당"], {IR: (
        "10/8 샘플가 전달, 샘플나 요청\n"
        "10/14 [요청] 샘플다, 샘플라 → [전달]")})

    p = _run(db)
    assert [(i["kind"], i["day"], i["companies"], i["count"]) for i in p["add"]] == [
        ("ir_request", "2026-10-08", ["샘플가"], 1),
        ("ir_request", "2026-10-14", ["샘플다", "샘플라"], 2)]

    rows = _acts(db)
    assert [(a.kind, a.source, a.happened_at, a.companies) for a in rows] == [
        ("ir_request", "manual", "2026-10-08", ["샘플가"]),
        ("ir_request", "manual", "2026-10-14", ["샘플다", "샘플라"])]
    first = rows[0]
    assert first.batch_key == memo_intro.batch_key(tab["cols"][IR].id, "2026-10-08")
    assert first.content == f"IR 요청 — {memo_intro.BY_MEMO} · 1개사"
    assert first.month == "2026-10" and first.company_count == 1
    assert first.raw_text == "10/8 샘플가 전달, 샘플나 요청"
    # 리마인드는 안 세운다 · IR 자료 전달 줄은 만들지 않는다.
    assert first.sequence_trace is None
    assert {a.kind for a in rows} == {"ir_request"}

    # 몇 번 돌려도 같다.
    again = _run(db)
    assert again["add"] == [] and again["retract"] == []
    assert len(_acts(db)) == 2


def test_rounds_without_delivery_are_not_written(db, tab):
    _memo(db, tab, tab["가담당"], {
        # 딜소개 목록을 IR 칸에 붙여 넣은 것 · 요청만 · 안 보냈다는 말 · 보낼 예정.
        IR: ("10/7 샘플가, 샘플나, 샘플다\n10/8 샘플라 요청\n"
             "10/9 샘플마 미전달\n10/10 샘플바 전달 예정"),
        INTRO: "10/7 샘플가, 샘플나, 샘플다",
    })

    p = _run(db)
    assert [(i["kind"], i["day"]) for i in p["add"]] == [("deal_intro", "2026-10-07")]
    assert _acts(db, "ir_request") == []


def test_dates_and_start_apply_to_ir_rounds_too(db, tab):
    _memo(db, tab, tab["가담당"], {IR: (
        "샘플가 전달\n9/30 샘플나 전달\n10/25 샘플다 전달\n10/11 전달")})

    p = _plan(db)
    assert [i["raw"] for i in p["no_date"]] == ["샘플가 전달"]
    assert [i["day"] for i in p["before_start"]] == ["2026-09-30"]
    assert [i["day"] for i in p["future"]] == ["2026-10-25"]
    assert [i["day"] for i in p["no_company"]] == ["2026-10-11"]
    assert p["add"] == []


def test_monthly_startup_report_counts_the_memo_ir_request(db, tab):
    from app.models import IrCompany
    from app.services import ir_monthly

    db.add_all([IrCompany(name="샘플가"), IrCompany(name="샘플다")])
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/7 샘플가 전달"})
    _memo(db, tab, tab["나담당"], {IR: "10/14 샘플가 전달, 샘플다 전달"})

    assert ir_monthly.monthly_requests(db, "2026-10").by_company == {}
    _run(db)

    got = ir_monthly.monthly_requests(db, "2026-10").by_company
    ids = {c.name: c.id for c in db.query(IrCompany).all()}
    assert sorted(r.date for r in got[ids["샘플가"]]) == ["2026-10-07", "2026-10-14"]
    assert [r.date for r in got[ids["샘플다"]]] == ["2026-10-14"]


# ── 3. 시트 줄과 같은 회차 ─────────────────────────────────────────────────

def test_same_round_imported_from_the_sheet_is_already_there(db, tab):
    from app.models import ContactActivity

    person = tab["가담당"]
    db.add(ContactActivity(contact_id=person.id, kind="ir_request", source="import",
                           content="샘플가", happened_at="2026-10-07",
                           month="2026-10", company_count=1,
                           company_names=json.dumps(["샘플가"], ensure_ascii=False)))
    db.commit()
    _memo(db, tab, person, {IR: "10/7 샘플가 전달\n10/14 샘플나 전달"})

    p = _run(db)
    assert [i["day"] for i in p["already"]] == ["2026-10-07"]
    assert [i["day"] for i in p["add"]] == ["2026-10-14"]
    assert sorted((a.happened_at, a.source) for a in _acts(db)) == [
        ("2026-10-07", "import"), ("2026-10-14", "manual")]


def test_a_deal_intro_row_does_not_count_as_the_ir_request(db, tab):
    """같은 날 같은 기업이라도 갈래가 다르면 다른 줄이다 — 딜소개가 있다고 IR 요청이
    `이미 있음` 이 되면 안 된다."""
    from app.models import ContactActivity

    person = tab["가담당"]
    db.add(ContactActivity(contact_id=person.id, kind="deal_intro", source="import",
                           content="샘플가", happened_at="2026-10-07",
                           month="2026-10", company_count=1,
                           company_names=json.dumps(["샘플가"], ensure_ascii=False)))
    db.commit()
    _memo(db, tab, person, {IR: "10/7 샘플가 전달"})

    p = _run(db)
    assert [(i["kind"], i["day"]) for i in p["add"]] == [("ir_request", "2026-10-07")]
    assert len(_acts(db, "ir_request")) == 1


# ── 4. 메모를 고치면 ───────────────────────────────────────────────────────

def test_removing_an_ir_round_retracts_only_that_ir_row(db, tab):
    from app.models import including_undone

    person = tab["가담당"]
    _memo(db, tab, person, {INTRO: "10/7 샘플가",
                            IR: "10/7 샘플나 전달\n10/14 샘플다 전달"})
    _run(db)
    assert len(_acts(db)) == 3

    # `전달` 을 지워도(아직 안 보냄으로 고침) 그 줄을 거둔다.
    _memo(db, tab, person, {INTRO: "10/7 샘플가",
                            IR: "10/7 샘플나 전달\n10/14 샘플다 요청"})
    p = _run(db)
    assert [(r["kind"], r["day"]) for r in memo_intro.view(p)["retract"]] == [
        ("ir_request", "2026-10-14")]
    assert p["add"] == []
    assert sorted((a.kind, a.happened_at) for a in _acts(db)) == [
        ("deal_intro", "2026-10-07"), ("ir_request", "2026-10-07")]
    with including_undone(db):
        gone = [a for a in _acts(db) if a.happened_at == "2026-10-14"]
    assert len(gone) == 1 and gone[0].undone_at


def test_an_undone_ir_row_is_not_revived(db, tab):
    person = tab["가담당"]
    _memo(db, tab, person, {IR: "10/7 샘플가 전달"})
    _run(db)
    key = memo_intro.batch_key(tab["cols"][IR].id, "2026-10-07")
    rows = manual_send.rows_of(db, key, contact_id=person.id)
    # 목록 · 되돌리기 화면은 `IR 요청` 으로 부른다.
    assert manual_send.undo_plan(db, rows)["kind_label"] == "IR 요청"
    assert [b["kind_label"] for b in manual_send.batches(db, [person.id])] == ["IR 요청"]
    manual_send.undo(db, rows)
    db.commit()

    p = _run(db)
    assert [i["day"] for i in p["undone"]] == ["2026-10-07"]
    assert p["add"] == [] and _acts(db) == []


# ── 5. 칸 고르기 · 단추 ────────────────────────────────────────────────────

def test_column_picking(db, tab):
    cols = list(tab["cols"].values())
    # 딜소개 칸 판정은 그대로다.
    assert [c.label for c in memo_intro.target_columns(cols)] == [INTRO]
    # IR 요청 칸은 업무 보고 `IR 자료 전달함` 과 같은 판정 — 안내전화 · 미팅 칸은 아니다.
    assert [(c.label, k) for c, k in memo_intro.memo_columns(cols)] == [
        (INTRO, "deal_intro"), (IR, "ir_request")]


def test_the_guide_call_column_is_not_read(db, tab):
    _memo(db, tab, tab["가담당"], {"10월 IR 요청기업 미팅 안내전화": "10/7 샘플가 전달"})
    assert _plan(db)["add"] == []


def test_the_button_stands_on_a_tab_with_only_an_ir_request_column(client, db, users):
    from app.models import ContactColumn, SheetOwner, VcContact

    db.add(SheetOwner(label="IR 칸만 있는 탭", user_id=users["u1"].id))
    db.add(ContactColumn(sheet="IR 칸만 있는 탭", label="11월 IR 요청", position=0,
                         is_hidden=0))
    db.add(VcContact(user_id=users["u1"].id, source_sheet="IR 칸만 있는 탭",
                     name="마담당", firm="가나벤처스"))
    db.commit()
    client.post("/login", data={"phone": "01000000001", "password": DEMO_PASSWORD})

    got = client.get("/contacts?sheet=IR 칸만 있는 탭")
    assert got.status_code == 200
    assert 'id="memo-intro-btn"' in got.text
    assert "딜소개·IR 메모 → 활동 이력" in got.text


def test_api_preview_then_confirm(client, db, tab, monkeypatch):
    monkeypatch.setattr("app.clock.today", lambda: TODAY)
    _memo(db, tab, tab["가담당"], {INTRO: "10/7 샘플가",
                                   IR: "10/7 샘플가\n10/9 샘플나 전달"})
    client.post("/login", data={"phone": "01000000001", "password": DEMO_PASSWORD})

    got = client.post("/api/contacts/memo-intro", json={"sheet": SHEET, "confirm": False})
    assert got.status_code == 200, got.text
    plan = got.json()["plan"]
    assert plan["rounds"] == [{"column": INTRO, "day": "2026-10-07", "people": 1},
                              {"column": IR, "day": "2026-10-09", "people": 1}]
    assert _acts(db) == []

    got = client.post("/api/contacts/memo-intro", json={"sheet": SHEET, "confirm": True})
    assert got.status_code == 200 and got.json()["added"] == 2
    # 샘플나는 IR 기업 현황에 없어 앱 요청으로는 안 옮긴다(명단 기록으로 남는다).
    assert got.json()["adopted"] == 0
    assert [e["company"] for e in plan["adopt_unknown"]] == ["샘플나"]
    db.expire_all()
    assert sorted(a.kind for a in _acts(db)) == ["deal_intro", "ir_request"]


# ── 6. 다른 화면 ───────────────────────────────────────────────────────────

def test_other_screens_do_not_count_the_memo_twice(db, tab, users):
    """같은 칸을 이미 읽는 화면 — 미팅 없음 목록 · 업무 보고 `IR 자료 전달함` · 진행 단계."""
    from app.models import IrCompany
    from app.services import deal_stage, ir_no_meeting, memo_delivered, report

    db.add(IrCompany(name="샘플가"))
    db.commit()
    person = tab["가담당"]
    _memo(db, tab, person, {IR: "10/7 샘플가 전달"})

    before_rows, _ = ir_no_meeting.rows(db, None, TODAY)
    before_sent = report.monthly(db, 2026, 10, None, TODAY)["ir_delivered"]
    before_stage = deal_stage.of_many(db, [person.id], today=TODAY)
    _run(db)
    after_rows, _ = ir_no_meeting.rows(db, None, TODAY)

    # 앱 요청으로 옮겨져 같은 줄이 `앱` 으로 선다 — 두 줄이 되지 않는다.
    strip = lambda rs: [(r["company"], r["count"]) for r in rs]
    assert strip(after_rows) == strip(before_rows) == [("샘플가", 1)]
    assert [r["src_label"] for r in before_rows] == ["명단 기록"]
    assert [r["src_label"] for r in after_rows] == ["앱"]
    # 업무 보고 전달 수는 그대로(명단 1 → 앱 1) · 단계도 그대로.
    assert before_sent == 1
    assert report.monthly(db, 2026, 10, None, TODAY)["ir_delivered"] == before_sent
    assert memo_delivered.month_count(db, 2026, 10, None, TODAY)["count"] == 0
    assert deal_stage.of_many(db, [person.id], today=TODAY) == before_stage


# ── 7. `전달` 기업 → 앱 IR 요청(전달 완료) ──────────────────────────────────

def _requests(db):
    from app.models import IrRequest

    return db.query(IrRequest).order_by(IrRequest.id).all()


def test_delivered_companies_also_become_app_ir_requests(db, tab, users):
    """딜 진행 관리 · 업무 보고 `IR 요청` 은 앱 요청만 읽는다 — 그 줄도 만든다(12/02)."""
    from app.models import IrCompany
    from app.services import pipeline, report

    db.add_all([IrCompany(name="샘플가"), IrCompany(name="샘플다")])
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: (
        "10/8 샘플가 전달, 샘플나 요청\n"
        "10/14 [요청] 샘플다, 샘플라 → [전달]")})
    before = report.monthly(db, 2026, 10, users["u1"], TODAY)
    assert (before["ir_requested"], before["ir_delivered"]) == (0, 3)

    p = _run(db)
    assert [(e["company"], e["date"]) for e in p["adopt"]] == [
        ("샘플가", "2026-10-08"), ("샘플다", "2026-10-14")]
    # 샘플라는 IR 기업 현황에 없다 — 옮기지 않고 명단 기록으로 남긴다.
    assert [e["company"] for e in p["adopt_unknown"]] == ["샘플라"]
    ids = {c.name: c.id for c in db.query(IrCompany).all()}
    assert [(r.user_id, r.contact_id, r.company_id, r.company_name, r.requested_at,
             r.status, r.delivered_at, r.note) for r in _requests(db)] == [
        (users["u1"].id, tab["가담당"].id, ids["샘플가"], "샘플가", "2026-10-08",
         "delivered", "2026-10-08", "명단 기록에서 옮김"),
        (users["u1"].id, tab["가담당"].id, ids["샘플다"], "샘플다", "2026-10-14",
         "delivered", "2026-10-14", "명단 기록에서 옮김")]

    # 딜 진행 관리 IR 전달기업에 선다.
    rows = pipeline.request_rows(db, users["u1"], TODAY)
    assert sorted((r["company_name"], r["status"]) for r in rows) == [
        ("샘플가", "delivered"), ("샘플다", "delivered")]
    # 업무 보고: IR 요청 2 · 전달 수는 그대로 3(앱 2 + 명단 1).
    after = report.monthly(db, 2026, 10, users["u1"], TODAY)
    assert (after["ir_requested"], after["ir_delivered"]) == (2, 3)
    assert after["ir_delivered_memo"] == 1

    # 몇 번 눌러도 한 번 — 앱 기록과 겹치는 것은 다시 안 옮긴다.
    again = _run(db)
    assert again["adopt"] == [] and len(_requests(db)) == 2


def test_only_rounds_from_the_start_up_to_today_are_adopted(db, tab):
    from app.models import IrCompany

    db.add_all([IrCompany(name=n) for n in ("샘플가", "샘플나", "샘플다")])
    db.commit()
    # 시작 달 이전 · 앞날 · 기업 없는 회차는 옮기지 않는다(활동 이력과 같은 범위).
    _memo(db, tab, tab["가담당"], {IR: "9/30 샘플가 전달\n10/25 샘플나 전달\n10/11 전달"})
    p = _run(db)
    assert p["adopt"] == [] and _requests(db) == []


def test_an_app_request_already_there_is_not_adopted_again(db, tab, users):
    """[앱 기록으로] 로 이미 옮겼거나 앱에서 전달한 건은 그대로 둔다."""
    from app.models import IrCompany, IrRequest

    db.add(IrCompany(name="샘플가"))
    db.add(IrRequest(user_id=users["u1"].id, contact_id=tab["가담당"].id,
                     company_name="샘플가", requested_at="2026-10-02",
                     status="delivered", delivered_at="2026-10-08"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/8 샘플가 전달"})
    p = _run(db)
    assert p["adopt"] == [] and len(_requests(db)) == 1


# ── 8. 리뷰에서 잡은 경우(12/02) — 다른 탭 · 요청받음 줄 · 날짜 없음 · 같은 기업 · A2 ──

TAB_B = "투자사 IR 다른 탭"


def _other_tab(db, owner_id, labels=(IR,)):
    from app.models import ContactColumn, SheetOwner
    from app.services import contact_columns as cc

    db.add(SheetOwner(label=TAB_B, user_id=owner_id, layout=cc.INVESTOR_MONTHLY))
    cols = {}
    for pos, label in enumerate(labels):
        cols[label] = ContactColumn(sheet=TAB_B, label=label, position=pos, is_hidden=0)
        db.add(cols[label])
    db.flush()
    return cols


def _note(db, person, values):
    from app.services import contact_columns as cc

    person.notes = json.dumps({cc.note_key(c.id): v for c, v in values.items()},
                              ensure_ascii=False)
    db.commit()


def test_other_tabs_ir_column_is_not_read(client, db, tab, users, monkeypatch):
    """두 탭에 걸친 사람 — 다른 탭 IR 칸의 메모는 그 탭 단추가 옮긴다.

    읽으면 ① 남의 담당 줄이 권한 확인에 걸려 이 탭 단추가 통째로 404,
    ② 내 담당이어도 다른 탭 주인 이름으로 요청이 생긴다.
    """
    from app.models import IrCompany, VcContact

    monkeypatch.setattr("app.clock.today", lambda: TODAY)
    cols_b = _other_tab(db, users["u2"].id)
    db.add(IrCompany(name="샘플가"))
    theirs = VcContact(user_id=users["u2"].id, name="다담당", firm="다벤처스",
                       source_sheet=f"{SHEET},{TAB_B}")
    mine = VcContact(user_id=users["u1"].id, name="라담당", firm="라벤처스",
                     source_sheet=f"{SHEET},{TAB_B}")
    db.add_all([theirs, mine])
    db.flush()
    _note(db, theirs, {cols_b[IR]: "10/8 샘플가 전달"})
    _note(db, mine, {cols_b[IR]: "10/9 샘플가 전달"})
    _memo(db, tab, tab["가담당"], {INTRO: "10/7 샘플나"})

    client.post("/login", data={"phone": "01000000001", "password": DEMO_PASSWORD})
    got = client.post("/api/contacts/memo-intro", json={"sheet": SHEET, "confirm": True})
    assert got.status_code == 200, got.text
    assert got.json()["plan"]["adopt"] == [] and got.json()["adopted"] == 0
    assert _requests(db) == []


def test_my_open_app_request_is_closed_on_the_memo_date(db, tab, users):
    """내 담당의 요청받음 줄은 새 줄 대신 메모 날짜로 닫는다 — 같은 건이 두 줄이 안 된다."""
    from app.models import IrCompany, IrRequest
    from app.services import memo_delivered, report
    from app.services.automations import meeting_request

    db.add(IrCompany(name="샘플가"))
    db.add(IrRequest(user_id=users["u1"].id, contact_id=tab["가담당"].id,
                     company_name="샘플가", requested_at="2026-09-29", status="open"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/8 샘플가 전달"})

    p = _run(db)
    assert p["adopt"] == [] and [e["company"] for e in p["adopt_close"]] == ["샘플가"]
    assert [(r.status, r.requested_at, r.delivered_at, r.delivered_time, r.note)
            for r in _requests(db)] == [
        ("delivered", "2026-09-29", "2026-10-08", None, memo_delivered.CLOSE_NOTE)]
    assert report.monthly(db, 2026, 9, users["u1"], TODAY)["ir_requested"] == 1
    # 손으로 보내는 탭의 줄 — A2 기준일이 아니다.
    assert meeting_request.anchors(db, "2026-10-01") == {}
    # 다시 눌러도 그대로.
    again = _run(db)
    assert again["adopt"] == again["adopt_close"] == [] and len(_requests(db)) == 1


def test_an_app_request_delivered_in_another_month_is_the_same_case(db, tab, users):
    """[전달] 을 늦게 눌러 전달 달이 메모 달과 달라도 같은 건 — 또 옮기지 않는다."""
    from app.models import IrCompany, IrRequest

    db.add(IrCompany(name="샘플가"))
    db.add(IrRequest(user_id=users["u1"].id, contact_id=tab["가담당"].id,
                     company_name="샘플가", requested_at="2026-09-29",
                     status="delivered", delivered_at="2026-09-30"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/8 샘플가 전달"})
    p = _run(db)
    assert p["adopt"] == p["adopt_close"] == [] and len(_requests(db)) == 1
    assert [e["company"] for e in p["adopt_done"]] == ["샘플가"]


def test_a_repeat_request_after_an_earlier_delivery_is_closed(db, tab, users):
    """앞서 전달한 뒤 같은 기업을 다시 요청받은 줄 — 그 뒤 메모 전달이 그것을 닫는다."""
    from app.models import IrCompany, IrRequest

    db.add(IrCompany(name="샘플가"))
    db.add_all([
        IrRequest(user_id=users["u1"].id, contact_id=tab["가담당"].id, company_name="샘플가",
                  requested_at="2026-10-02", status="delivered", delivered_at="2026-10-03"),
        IrRequest(user_id=users["u1"].id, contact_id=tab["가담당"].id, company_name="샘플가",
                  requested_at="2026-10-09", status="open")])
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/14 샘플가 전달"})
    p = _run(db)
    assert len(p["adopt_close"]) == 1 and p["adopt"] == []
    assert [(r.requested_at, r.status, r.delivered_at) for r in _requests(db)] == [
        ("2026-10-02", "delivered", "2026-10-03"), ("2026-10-09", "delivered", "2026-10-14")]


def test_an_open_request_is_not_closed_when_the_round_is_already_recorded(db, tab, users):
    """이 회차를 이미 옮겼는데(#580 · [앱 기록으로]) 같은 건의 요청받음 줄이 남아 있다 —
    또 닫으면 같은 전달이 두 줄이 된다."""
    from app.models import IrCompany, IrRequest
    from app.services import memo_delivered

    db.add(IrCompany(name="샘플가"))
    db.add_all([
        IrRequest(user_id=users["u1"].id, contact_id=tab["가담당"].id, company_name="샘플가",
                  requested_at="2026-10-02", status="open"),
        IrRequest(user_id=users["u1"].id, contact_id=tab["가담당"].id, company_name="샘플가",
                  requested_at="2026-10-08", status="delivered", delivered_at="2026-10-08",
                  note=memo_delivered.ADOPT_NOTE)])
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/8 샘플가 전달"})
    p = _run(db)
    assert p["adopt"] == p["adopt_close"] == []
    assert sorted(r.status for r in _requests(db)) == ["delivered", "open"]


def test_a_similar_named_companys_request_is_not_closed(db, tab, users):
    """`샘플가` 메모가 `샘플가랩` 요청을 닫으면 안 된다 — 둘 다 기업 번호가 있으면 번호로 본다."""
    from app.models import IrCompany, IrRequest

    ga, lab = IrCompany(name="샘플가"), IrCompany(name="샘플가랩")
    db.add_all([ga, lab])
    db.flush()
    db.add(IrRequest(user_id=users["u1"].id, contact_id=tab["가담당"].id, company_id=lab.id,
                     company_name="샘플가랩", requested_at="2026-10-02", status="open"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/8 샘플가 전달"})
    p = _run(db)
    assert p["adopt_close"] == [] and [e["company"] for e in p["adopt"]] == ["샘플가"]
    assert sorted((r.company_name, r.status) for r in _requests(db)) == [
        ("샘플가", "delivered"), ("샘플가랩", "open")]


def test_a_request_that_came_after_the_memo_date_is_left_open(db, tab, users):
    """메모 전달 뒤에 새로 들어온 요청은 아직 안 보낸 것 — 닫지 않는다."""
    from app.models import IrCompany, IrRequest

    db.add(IrCompany(name="샘플가"))
    db.add(IrRequest(user_id=users["u1"].id, contact_id=tab["가담당"].id,
                     company_name="샘플가", requested_at="2026-10-15", status="open"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/8 샘플가 전달"})
    p = _run(db)
    assert p["adopt_close"] == [] and len(p["adopt"]) == 1
    assert sorted((r.requested_at, r.status) for r in _requests(db)) == [
        ("2026-10-08", "delivered"), ("2026-10-15", "open")]


def test_a_colleagues_open_request_for_the_same_person_is_not_touched(db, tab, users):
    """같은 심사역(투자사+이름)이 다른 팀원 탭에 따로 있고 거기 요청받음 줄이 있다."""
    from app.models import IrCompany, IrRequest, VcContact

    db.add(IrCompany(name="샘플가"))
    twin = VcContact(user_id=users["u2"].id, name="가담당", firm="가나벤처스",
                     source_sheet=TAB_B)
    db.add(twin)
    db.flush()
    db.add(IrRequest(user_id=users["u2"].id, contact_id=twin.id, company_name="샘플가",
                     requested_at="2026-10-02", status="open"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/8 샘플가 전달"})
    p = _run(db)
    assert p["adopt"] == p["adopt_close"] == []
    assert [e["company"] for e in p["adopt_open"]] == ["샘플가"]
    assert [r.status for r in _requests(db)] == ["open"]


def test_an_app_row_with_the_same_company_number_but_other_spelling(db, tab, users):
    from app.models import IrCompany, IrRequest

    company = IrCompany(name="샘플가")
    db.add(company)
    db.flush()
    db.add(IrRequest(user_id=users["u1"].id, contact_id=tab["가담당"].id,
                     company_id=company.id, company_name="SampleGa",
                     requested_at="2026-10-02", status="delivered", delivered_at="2026-10-03"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/8 샘플가 전달"})
    p = _run(db)
    assert p["adopt"] == [] and len(_requests(db)) == 1


def test_an_impossible_date_is_not_adopted(db, tab):
    from app.models import IrCompany

    db.add(IrCompany(name="샘플가"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "11/31 샘플가 전달"})
    p = memo_intro.plan(db, SHEET, today=date(2026, 12, 2))
    assert p["adopt"] == [] and p["adopt_close"] == []


def test_a_round_without_a_date_is_not_adopted(db, tab):
    """활동 이력도 날짜 없는 회차는 건너뛴다 — 지어낸 1일로 요청을 만들지 않는다."""
    from app.models import IrCompany

    db.add(IrCompany(name="샘플가"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "샘플가 전달"})
    p = _run(db)
    assert [i["raw"] for i in p["no_date"]] == ["샘플가 전달"]
    assert p["adopt"] == [] and _requests(db) == []


def test_two_spellings_of_one_company_make_one_request(db, tab):
    from app.models import IrCompany

    db.add(IrCompany(name="샘플가"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/8 샘플가 전달\n10/9 샘플가랩 전달"})
    _run(db)
    assert [r.company_name for r in _requests(db)] == ["샘플가"]


def test_a_tab_without_an_owner_row_uses_the_contacts_owner(db, users):
    """주인 표가 없는 탭 — 빈 담당(NOT NULL)으로 넣다 죽지 않고 그 줄의 담당자로."""
    from app.models import ContactColumn, IrCompany, VcContact

    col = ContactColumn(sheet=TAB_B, label=IR, position=0, is_hidden=0)
    db.add_all([col, IrCompany(name="샘플가")])
    person = VcContact(user_id=users["u2"].id, name="마담당", firm="마벤처스",
                       source_sheet=TAB_B)
    db.add(person)
    db.flush()
    _note(db, person, {col: "10/8 샘플가 전달"})

    memo_intro.apply(db, memo_intro.plan(db, TAB_B, today=TODAY))
    db.commit()
    assert [(r.user_id, r.company_name) for r in _requests(db)] == [(users["u2"].id, "샘플가")]


def test_adopted_rows_do_not_start_the_meeting_request_automation(db, tab, users):
    """손으로 보내는 탭 — 옮긴 줄로 A2 가 미팅 요청 카톡을 또 잡으면 안 된다."""
    from app.models import IrCompany, IrRequest
    from app.services.automations import meeting_request

    db.add(IrCompany(name="샘플가"))
    db.add(IrRequest(user_id=users["u1"].id, contact_id=tab["나담당"].id,
                     company_name="샘플나", requested_at="2026-10-05",
                     status="delivered", delivered_at="2026-10-06"))
    db.commit()
    _memo(db, tab, tab["가담당"], {IR: "10/8 샘플가 전달"})
    _run(db)
    assert len(_requests(db)) == 2

    got = meeting_request.anchors(db, "2026-10-01")
    assert got == {tab["나담당"].id: "2026-10-06"}     # 앱에서 전달한 줄만 기준일
