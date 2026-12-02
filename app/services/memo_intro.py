"""딜소개 메모 → 활동 이력 (개선 과제 #52).

## 왜 만드나

그룹웨어(앱 발송)로 딜을 보내지 않고 **개인적으로 보낸 뒤 탭의 월별 칸**
(`10월 1차 딜소개`)에 메모로 적는 탭이 있다. 그 메모는 `VcContact.notes` 의
글일 뿐이라 활동 이력 · 업무 보고 · 대시보드 어디에도 안 잡힌다.

## 새로 세는 자리를 만들지 않는다

메모의 회차 하나를 **손으로 보낸 기록 한 줄**(`source="manual"`)로 옮긴다.
그러면 업무 보고(`report._sends`) · 대시보드 · 팀 현황이 이미 세고
(`manual_send.counted`), 담당자 이력의 [되돌리기] 도 그대로 선다
(`manual_send.undoable`). 판정도 있던 것을 지난다 —

  * 회차 가르기 · 기업 쪼개기: `sheet_import.parse_activity_cell`(시트 가져오기와 같은 함수)
  * 이미 있나: `manual_send.existing`(같은 사람 · 날짜 · 기업, 출처 무관)
  * 거두기: `manual_send.undo`(되돌리기와 같은 숨김)

## 같은 입력이면 몇 번 돌려도 결과가 같다

나중에 밤 배치가 이 `plan` · `apply` 를 그대로 부른다. 그래서 한 번 적은 줄은
"이미 있음" 으로, 사람이 되돌린 줄은 "되돌림" 으로 빠지고, 메모에서 지워진
회차의 줄만 거둔다.

## `N월 IR 요청` 칸도 같이 옮긴다

같은 탭에 IR 요청도 메모로만 적는다. 그 칸은 앱 어디에도 안 잡혀서 **월간
스타트업 발송**(`ir_monthly.monthly_requests` — `kind="ir_request"` 를 출처
상관없이 센다)에 그 달 요청이 통째로 빠졌다. 그래서 IR 요청 칸의 회차를
`kind="ir_request"` 의 손으로 적은 줄로 옮긴다. 날짜 규칙 · 이미 있나 · 거두기는
딜소개 칸과 같다.

★ **`전달` 이 붙은 기업만** 옮긴다(사용자 결정 2026-11-30 — "마지막에 '전달'이라고
쓰여진 부분이 실제로 전달을 했다는 의미"). 칸 글은 업무 보고의 `IR 자료 전달함` 이
같은 칸을 읽는 판정(`memo_delivered.parse` — `[전달]` 태그 · `미전달`/`전달 예정`
제외)으로 읽는다. `전달` 이 없는 회차는 적지 않는다 — 그 칸에 딜소개 목록을 그대로
붙여 넣은 줄도 실제로 있었고, 그것을 IR 요청으로 세면 기업 대표에게 "이 투자사가
IR 을 요청했다" 는 거짓 글이 나간다.

IR 자료 전달(`ir_delivery`) 줄은 만들지 않는다 — 업무 보고는 보고를 열 때 같은
칸을 읽어 이미 센다(`memo_delivered.month_count`).

## `전달` 기업은 앱 IR 요청(전달 완료)으로도 옮긴다 (2026-12-02)

활동 이력 줄만으로는 **딜 진행 관리**(IR 자료 요청 · IR 전달기업 · 미팅 요청 확인)와
업무 보고 `IR 요청` 수에 안 잡혔다 — 둘 다 앱 요청(`IrRequest`)만 읽는다. 그래서 같은
칸의 `전달` 기업을 `IR 요청 후 미팅 없음` 의 [앱 기록으로] 와 **같은 줄**
(`memo_delivered.to_request`)로도 만든다(`adopt`). 판정도 그 단추와 같다 —

  * 읽기: `memo_delivered.entries`(업무 보고 전달 수 · 미팅 없음 목록이 읽는 그 줄)
  * 이미 있나: `memo_delivered.overlaps`(같은 사람 · 달 · 기업의 앱 전달 기록) — 옮긴
    뒤에는 명단 쪽이 저절로 빠져 업무 보고 전달 수는 그대로다
  * IR 기업 현황에서 찾은 기업만 — 못 찾은 이름은 명단 기록으로 남는다(`adopt_unknown`).
    오타 이름으로 옮겨 두면 메모를 고친 뒤 고친 이름이 또 옮겨져 두 번 센다.
  * **이 탭의 IR 칸에서 온 것만**(`column_id`) — 다른 탭 칸까지 읽으면 그 탭 담당의 줄이
    섞여 권한 확인(`_owned`)에 걸려 단추 전체가 막히거나 남의 담당으로 요청이 생긴다.
  * 날짜를 적은 회차만 — 활동 이력도 날짜 없는 회차는 건너뛴다(지어낸 1일을 안 쓴다).
  * 같은 사람(투자사+이름 — `overlaps` 와 같은 키) · 기업의 앱 줄을 먼저 본다. 기업은
    양쪽 다 기업 번호가 있으면 번호로만, 아니면 이름 비교키로 본다. 메모 날짜 **이전에
    요청받은** 줄만, 이 차례로 —
      - **내 담당의 요청받음(open)** 줄이면 새로 만들지 않고 그 줄을 메모 날짜로 닫는다
        (`adopt_close` · `pipeline.deliver` — [전달] 단추와 같은 함수, 비고에 `CLOSE_NOTE`).
        사람에게 [전달] 을 누르게 하면 전달일이 그날로 적혀 다음 판에 또 옮겨진다.
      - 다른 팀원의 요청받음 줄이면 손대지 않고 건너뛴다(`adopt_open`).
      - 전달 · 드랍 줄이 있으면 건너뛴다(`adopt_done`). 달이 달라도 같은 건으로 본다
        (전달을 늦게 눌렀다) — 몇 달 뒤 다시 보낸 건이면 업무 보고에는 명단 기록으로 남는다.
  * 한 판 안에서 같은 사람 · 기업 · 달은 한 번(비슷한 이름 둘이 같은 기업으로 찾아진다).
  * 없는 날짜(`11/31`)는 건너뛴다 — 활동 이력도 `날짜 없음` 으로 뺀다.

옮기거나 닫은 줄(`memo_delivered.MEMO_MARKS`)은 A2 미팅 요청 자동화의 기준일로 쓰지 않는다
(`automations/meeting_request.anchors`) — 손으로 보내는 탭이라 앱이 또 청하면 같은 말이
두 번 나간다. 딜 진행 관리 · 업무 보고의 `미팅 요청 안 보냄` 표시는 그대로 선다.

리마인드는 세우지 않는다(딜소개 줄과 같다). 월간 스타트업 발송은 같은 심사역 × 기업을
한 줄로 치므로(`ir_monthly.monthly_requests`) 활동 이력 줄과 겹쳐도 한 번이다.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..models import (SOURCE_MANUAL, ContactActivity, IrCompany, IrRequest, SeriesACompany,
                      VcContact, including_undone)
from . import (company_names, contact_columns, manual_send, memo_delivered,
               monthly_columns, pipeline, sheet_import, sheet_owner)
from .ir_monthly import _Index
from .pipeline import SENT_STATUSES

#: 이 날 이전 회차는 건너뛴다 — 3~9월 소급은 하지 않기로 했다(#52).
START = "2026-10-01"

#: 묶음 표시 `memo-{칸번호}-{날짜}`. 칸번호로 **어느 칸에서 온 줄인지** 안다 —
#: 메모를 고쳤을 때 그 칸에서 온 줄만 거둔다.
PREFIX = "memo-"

#: 업무 보고 · 이력에 서는 이름. 앱 발송도 손으로 고른 판도 아닌 것이 보여야 한다.
BY_MEMO = f"{manual_send.BY_HAND}(메모)"

#: 오늘 뒤로 이만큼 안의 날짜는 **앞날**(미리 적어 둔 회차)로 보고 건너뛴다.
#: 그보다 먼 날짜는 지난해의 그 날이다(1월에 읽는 `12/28`).
FUTURE_DAYS = 31

DEAL_INTRO = manual_send.DEAL_INTRO
IR_REQUEST = sheet_import.KIND_IR_REQUEST

#: 갈래마다 활동 이력에 서는 이름.
LABELS = {DEAL_INTRO: manual_send.KIND_LABELS[DEAL_INTRO], IR_REQUEST: "IR 요청"}


def target_columns(columns) -> list:
    """**딜소개** 메모를 읽을 칸 — 이름 앞에 `N월` 이 있고 `딜소개` 가 든 칸(숨긴 칸 제외).

    달은 **이름으로만** 본다. `ContactColumn.month`·`kind` 는 비었거나 틀린 칸이
    있다. IR 요청 칸은 `memo_delivered.target_columns` 가 고른다(`memo_columns`).
    """
    return [c for c in columns
            if not c.is_hidden
            and monthly_columns.month_of(c.label) is not None
            and "딜소개" in (c.label or "").replace(" ", "")]


def memo_columns(columns) -> list:
    """이 단추가 읽는 칸 전부 — `[(칸, 갈래)]`, 탭의 칸 차례 그대로.

    딜소개 칸은 `target_columns`, IR 요청 칸은 업무 보고의 `IR 자료 전달함` 이 같은
    칸을 읽는 판정(`memo_delivered.target_columns`)을 그대로 쓴다 — 두 곳이 IR 요청
    칸을 다르게 고르면 한쪽에만 잡히는 칸이 생긴다. 두 쪽에 다 걸리는 칸은 딜소개로 읽는다.
    """
    intro = {c.id for c in target_columns(columns)}
    ir = {c.id for c in memo_delivered.target_columns(columns)}
    return [(c, DEAL_INTRO if c.id in intro else IR_REQUEST)
            for c in columns if c.id in intro or c.id in ir]


def _rounds(text: str, kind: str, year: int) -> list:
    """칸 글 → 회차 `[(월, 일) 또는 None, 기업들, 개수, 원문]`.

    딜소개 칸은 시트 가져오기와 같은 `sheet_import.parse_activity_cell`, IR 요청 칸은
    **`전달` 이 붙은 회차 · 기업만**(`memo_delivered.parse`) — `전달` 없는 회차는 안 싣는다.
    """
    out = []
    if kind == DEAL_INTRO:
        for entry in sheet_import.parse_activity_cell(text, None, kind, year):
            md = ((int(entry.happened_at[5:7]), int(entry.happened_at[8:10]))
                  if entry.happened_at else None)
            out.append((md, entry.companies, entry.company_count, entry.raw_text or ""))
        return out
    for chunk in company_names.rounds(text):
        # 회차마다 원문을 남기려고 한 회차씩 읽는다(판정은 `memo_delivered.parse` 그대로).
        for md, names in memo_delivered.parse(chunk.raw):
            out.append((md, names, len(names), chunk.raw))
    return out


def batch_key(column_id: int, day: str) -> str:
    return f"{PREFIX}{column_id}-{day}"


def is_memo(key: Optional[str]) -> bool:
    return bool(key) and key.startswith(PREFIX)


def _column_of(key: str) -> Optional[int]:
    head = key[len(PREFIX):].split("-", 1)[0]
    return int(head) if head.isdigit() else None


def resolve_day(month: int, day: int, today: date) -> Optional[date]:
    """`M/D` 의 해를 정한다 — **오늘 이전에서 가장 가까운 그 날.**

    다만 오늘 뒤 `FUTURE_DAYS` 안이면 그 날을 그대로 돌려준다(부르는 쪽이 앞날로
    건너뛴다). 미리 적어 둔 `10/25` 를 작년 것으로 읽으면 안 된다.
    없는 날짜(`2/30`)면 `None`.
    """
    for year in range(today.year + 1, today.year - 5, -1):
        try:
            got = date(year, month, day)
        except ValueError:
            continue
        if got <= today + timedelta(days=FUTURE_DAYS):
            return got
    return None


def _key(contact_id: int, kind: str, day: str, names, count) -> tuple:
    return (contact_id, kind, day, tuple(names or ()), count)


def plan(db: Session, sheet: str, today: Optional[date] = None) -> dict:
    """무엇을 적고 거둘지 **세어만 본다.** 한 줄도 안 쓴다.

    돌려주는 것: 회차 목록 `add`(새로 적음) · `already`(이미 있음) ·
    `undone`(사람이 되돌림 — 다시 안 살린다) · `no_date` · `no_company` ·
    `before_start` · `future`(건너뜀), 거둘 줄 `retract`(ORM 줄), 그리고 권한을
    봐야 할 담당자 번호 `contact_ids`. 회차마다 `kind`(`deal_intro` | `ir_request`)가
    붙는다. IR 요청 칸은 `전달` 이 붙은 회차만 회차로 센다(`_rounds`).
    """
    today = today or clock.today()
    cols = memo_columns(contact_columns.month_columns(db, sheet, create=False))
    people = [c for c in db.execute(select(VcContact)).scalars()
              if sheet in sheet_owner.labels_of(c.source_sheet)]
    out = {k: [] for k in ("add", "already", "undone", "no_date", "no_company",
                           "before_start", "future", "retract")}
    out.update(sheet=sheet, columns=[c.label for c, _kind in cols], start=START)
    touched = set()
    wanted = set()
    pending: List[dict] = []
    for person in people:
        notes = contact_columns.load_notes(person.notes)
        for col, kind in cols:
            text = notes.get(contact_columns.note_key(col.id), "")
            for md, names, count, raw in _rounds(text, kind, today.year):
                touched.add(person.id)
                item = {"contact_id": person.id, "name": person.name or "",
                        "firm": person.firm or "", "column_id": col.id,
                        "column": col.label, "kind": kind, "raw": raw,
                        "day": "", "companies": names, "count": count}
                got = resolve_day(md[0], md[1], today) if md else None
                if got is None:
                    out["no_date"].append(item)
                    continue
                item["day"] = got.isoformat()
                if got > today:
                    out["future"].append(item)
                elif item["day"] < START:
                    out["before_start"].append(item)
                elif not count:
                    out["no_company"].append(item)
                else:
                    key = _key(person.id, kind, item["day"], names, count)
                    if key not in wanted:      # 같은 회차를 두 칸에 적었다
                        wanted.add(key)
                        pending.append(item)

    # 그 칸에서 온 줄 중 **지금 메모에 없는** 것만 거둔다. 시트 · 앱 줄은 안 본다.
    col_ids = {c.id for c, _kind in cols}
    retract = [
        row for row in db.execute(
            select(ContactActivity).where(
                ContactActivity.contact_id.in_([p.id for p in people] or [0]),
                ContactActivity.source == SOURCE_MANUAL,
                ContactActivity.batch_key.like(f"{PREFIX}%"))
            .order_by(ContactActivity.id)).scalars()
        if _column_of(row.batch_key) in col_ids
        and _key(row.contact_id, row.kind, row.happened_at, row.companies,
                 row.company_count) not in wanted]

    for item in pending:
        names = item["companies"]
        args = (db, item["contact_id"], item["kind"], item["day"])
        kw = {"company_names": names or None,
              "company_count": None if names else item["count"]}
        found = manual_send.existing(*args, **kw)
        if found is not None:
            # 개수만 적은 회차(`3개사`)는 이름 든 줄과도 맞는다 — 그 줄을 이 회차의
            # 기록으로 남긴다(거두면 다음 판에 또 적혀 결과가 판마다 달라진다).
            if found in retract:
                retract.remove(found)
            out["already"].append(item)
            continue
        with including_undone(db):
            gone = manual_send.existing(*args, **kw)
        # shortcut: 메모를 고쳤다 되돌려 놓으면 앞서 거둔 줄도 '되돌림' 으로 빠진다
        # (사람의 되돌리기와 거두기를 가르는 표시가 없다). 문제가 되면 거둔 줄에 표시를 남긴다.
        (out["undone"] if gone is not None else out["add"]).append(item)

    out["retract"] = retract
    ir_cols = {c.id for c in memo_delivered.target_columns(
        contact_columns.month_columns(db, sheet, create=False))}
    (out["adopt"], out["adopt_unknown"], out["adopt_close"],
     out["adopt_open"], out["adopt_done"]) = _adoptable(db, people, ir_cols, today)
    out["contact_ids"] = sorted(touched | {row.contact_id for row in retract}
                                | {e["contact_id"] for e in out["adopt"] + out["adopt_close"]})
    return out


def _real_day(value: str) -> bool:
    try:
        return bool(value) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _adoptable(db: Session, people, ir_cols, today: date) -> tuple:
    """앱 IR 요청으로 옮길 명단 기록 — `(새로 만들 것, IR 목록에서 못 찾은 것,
    내 요청받음 줄을 메모 날짜로 닫을 것, 다른 팀원 요청받음 줄이라 건너뛴 것,
    앱에 전달 줄이 이미 있어 건너뛴 것)`.

    shortcut: 메모에서 `전달` 을 지우거나 날짜 · 기업을 고쳐도 옮긴 앱 요청은 안 거둔다
    ([앱 기록으로] 와 같다) — 고친 회차는 다시 옮겨질 수 있어 딜 진행 관리에서 지운다.
    밤 배치로 돌리게 되면 `ADOPT_NOTE` 줄에 칸 · 회차를 남겨 거두는 판을 더한다.
    """
    by_id = {p.id: p for p in people}
    rows = [e for e in memo_delivered.entries(db, today)
            if e["contact_id"] in by_id and e["column_id"] in ir_cols
            and e["company"] and _real_day(e["date"]) and START <= e["date"] <= today.isoformat()]
    if not rows:
        return [], [], [], [], []
    app = memo_delivered.app_delivered(db)
    index = _Index(db.execute(select(IrCompany)).scalars().all(),
                   db.execute(select(SeriesACompany.name)).scalars())
    # 앱 줄을 **사람**(투자사+이름)으로 묶는다 — 같은 심사역이 다른 탭에 따로 있어도 같은 사람.
    app_rows: dict = {}
    for req, contact in db.execute(
            select(IrRequest, VcContact).join(VcContact, VcContact.id == IrRequest.contact_id)
            .where(IrRequest.status.in_(("open",) + tuple(SENT_STATUSES)))).all():
        app_rows.setdefault(memo_delivered._person(contact), []).append(req)
    adopt, unknown, close, waiting, done, seen = [], [], [], [], [], set()
    for e in rows:
        person = by_id[e["contact_id"]]
        # 담당은 명단 주인 — 주인 표가 없는 탭이면 그 줄의 담당자(빈 담당으로 넣지 않는다).
        owner = e["owner"] or person.user_id
        company_id = index.find(e["company"])[0]
        item = {**e, "owner": owner, "company_id": company_id, "name": person.name or ""}
        key = memo_delivered._key(e["company"])

        def same_company(r) -> bool:
            # 양쪽 다 기업 번호가 있으면 번호로만 — 이름 부분 일치로 `샘플가` 메모가
            # `샘플가랩` 요청을 닫으면 안 보낸 요청이 목록에서 사라진다.
            if company_id and r.company_id:
                return r.company_id == company_id
            return memo_delivered._same_company(key, memo_delivered._key(r.company_name))

        same = [r for r in app_rows.get(e["person"], [])
                if (r.requested_at or "") <= e["date"] and same_company(r)]
        if any(r.status != "open" and (r.delivered_at or "")[:10] == e["date"] for r in same):
            continue                # 이 회차는 이미 앱에 있다(옮겼거나 그날 전달) — 또 닫지 않는다
        opened = sorted((r for r in same if r.status == "open"),
                        key=lambda r: r.requested_at or "")
        # 요청받음 줄을 먼저 본다 — 예전 전달 줄 뒤에 다시 들어온 요청이 남아 있으면 이 메모가
        # 그것을 보낸 것이다.
        mine = [r for r in opened if r.user_id == owner]
        if mine:
            close.append({**item, "close_id": mine[0].id})
        elif opened:
            waiting.append(item)
        elif memo_delivered.overlaps(e, app):
            continue                # 이미 옮긴 줄 · 같은 달 앱 전달 — 매번 밝히면 소음이다
        elif same:
            done.append(item)       # 앱에 이미 전달 줄 — 달이 달라도 같은 건으로 본다
        elif not company_id:
            unknown.append(item)
        elif (e["person"], company_id, e["month"]) not in seen:
            seen.add((e["person"], company_id, e["month"]))
            adopt.append(item)
    return adopt, unknown, close, waiting, done


def _content(kind: str, count: int) -> str:
    return f"{LABELS.get(kind, kind)} — {BY_MEMO} · {count}개사"


def apply(db: Session, p: dict) -> dict:
    """`plan` 대로 적고 거둔다. 리마인드는 세우지 않는다. 커밋은 부르는 쪽이 한다."""
    for item in p["add"]:
        day, names = item["day"], item["companies"]
        kind = item.get("kind", DEAL_INTRO)
        db.add(ContactActivity(
            contact_id=item["contact_id"], kind=kind, source=SOURCE_MANUAL,
            content=_content(kind, item["count"]), happened_at=day, month=day[:7],
            weekday=sheet_import.weekday_of(day),
            company_names=manual_send._payload(names) if names else None,
            company_count=item["count"], raw_text=item["raw"],
            batch_key=batch_key(item["column_id"], day)))
    undone = manual_send.undo(db, p["retract"])
    adopt = p.get("adopt", [])
    for e in adopt:
        db.add(memo_delivered.to_request(e, e["company_id"], None))
    closed = 0
    for e in p.get("adopt_close", []):
        req = db.get(IrRequest, e["close_id"])
        if req is None or req.status != "open":     # 같은 판의 앞 회차가 이미 닫았다
            continue
        pipeline.deliver(db, req, when=date.fromisoformat(e["date"]))
        req.note = (f"{req.note} · " if req.note else "") + memo_delivered.CLOSE_NOTE
        closed += 1
    db.flush()
    note = f"{len(p['add'])}줄 적음 · {undone.rows}줄 거둠"
    if adopt:
        note += f" · IR 전달 기록 {len(adopt)}건"
    if closed:
        note += f" · 요청받음 {closed}건 전달 처리"
    return {"added": len(p["add"]), "retracted": undone.rows, "adopted": len(adopt),
            "closed": closed, "note": note}


def view(p: dict) -> dict:
    """화면 · API 가 싣는 모양(JSON). 거둘 줄은 사람이 읽을 것만 남긴다."""
    rounds = Counter((i["column"], i["day"]) for i in p["add"])
    return {
        **{k: v for k, v in p.items() if k != "retract"},
        "rounds": [{"column": c, "day": d, "people": n}
                   for (c, d), n in sorted(rounds.items(), key=lambda t: t[0][1])],
        "retract": [{"contact_id": r.contact_id,
                     "name": r.contact.name if r.contact else "",
                     "kind": r.kind,
                     "day": r.happened_at, "companies": r.companies,
                     "count": r.company_count} for r in p["retract"]],
    }
