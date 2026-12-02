"""IR 요청 · 미팅 — 딜소개 뒤에 오는 일.

딜소개를 보내면 답이 온다. "이 기업 자료 주세요"(IR 요청), "한번 뵙죠"(미팅).
받은 것을 놓치면 그 회차에서 가장 뜨거운 반응을 흘려보내는 셈이다.

여기서 정하는 것은 세 가지다.
- **열린 것이 먼저 보인다.** 요청받고 안 보낸 건, 오늘 미팅, 결과를 물을 때가 된 건.
- **미팅이 끝나면 열흘 뒤 결과를 묻는다.** 그 열흘을 사람이 기억하지 않아도 되게.
- **답이 왔으면 리마인드를 멈춘다.** IR 요청이 왔는데 "지난번 공유드린
  기업들 검토 중…"이 또 나가면 상대는 이쪽이 자기 답을 못 봤다고 생각한다.
"""
from __future__ import annotations

import json
import re
from datetime import date, time, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import clock
from ..models import (ContactActivity, IrCompany, IrRequest, Meeting, SendItem,
                      SendJob, SeriesACompany, User, VcContact)
from . import amount, cadence, calendar_link, deal_numbers
from .sheet_import import normalize_company_name

# 미팅이 끝나고 결과를 물어보기까지. 운영에서 쓰던 간격 그대로다.
MEETING_FOLLOWUP_DAYS = 10

#: IR 자료를 전달하고 **미팅 요청을 보내기까지**. 이 수를 아는 곳은 여기 하나다 —
#: 화면 안내문도 이 값을 읽는다(`report.html` · `ir.html`). 코드와 화면이 다른
#: 날짜를 말하면 "7일이라며 왜 9일째에 뜨나" 를 아무도 못 푼다.
#:
#: **달력 7일이다 — 영업일이 아니다.** 위 `MEETING_FOLLOWUP_DAYS` 는
#: `cadence.next_business_day` 를 지나 주말을 건너뛰지만, 여기는 안 건넌다.
#: 이건 **나가는 발송의 날짜**가 아니라 "안 보낸 지 며칠 됐나" 를 세는 자다 —
#: 주말을 빼면 금요일에 보낸 자료가 다음다음 주 화요일에야 지난 것이 되어,
#: 열흘이 지나도록 아무 말이 없는 건이 화면 어디에도 안 뜬다.
IR_MEETING_ASK_DAYS = 7

#: **손으로 보냈다고 표시한 자국** — `ContactActivity.kind`.
#:
#: 미팅 요청은 앱을 안 거치고 카톡에서 사람이 바로 보내는 일이 흔하다. 그것을
#: 적을 자리가 없으면 「안 보냄」이 영영 떠 있고, 거짓으로 뜨는 숫자는 곧
#: 아무도 안 본다.
#:
#: **새 표도 새 칸도 만들지 않는다.** `kind` 는 글자 칸이라 이주가 필요 없다
#: (`ir_attach.record_delivery` 의 `ir_delivery` 와 같은 방식).
MEETING_ASK_KIND = "meeting_ask"
#: 그 줄에 적는 말. 이력을 훑는 사람이 **앱이 보낸 것과 구별**할 수 있어야 한다.
#: (DB 에 글자로 쌓이는 이력이라 아래 화면 문구를 바꿀 때 같이 바꾸지 않았다 —
#: 투자사 관리 현황의 활동 이력에 이미 이 말로 수백 줄이 서 있다.)
MEETING_ASK_BY_HAND = "미팅 요청 — 카톡으로 직접 보냄"

#: **IR 자료 검토 요청**(#79 · 10/28 담당자 '추천대로') — 자료를 보낸 뒤 "검토해 보셨는지"
#: 묻는 글. 흐름은 IR 자료 전달 → 검토 요청 → (상태 `IR 자료 검토 요청 완료`) → 미팅 요청.
#:
#: 이 한 글자를 세 자리가 같이 쓴다 — 문구 종류(`message_templates.kind` · 문구 관리에서
#: 팀이 쓴다), 앱이 보낸 회차의 표시(`SendJob.topic` — 잡 종류는 리마인드처럼
#: `deal_intro`, 단계 2), 사람이 손으로 보냈다고 표시한 자국(`ContactActivity.kind`).
#: 그래서 새 표 · 새 칸 · 이주가 없다(`MEETING_ASK_KIND` 와 같은 방식).
IR_REVIEW_KIND = "ir_review_request"
IR_REVIEW_BY_HAND = "IR 자료 검토 요청 — 카톡으로 직접 보냄"

#: 딜 진행 관리 「IR 전달기업」의 차례(11/14 사용자) — 자료 전달 **5~6일 뒤** 검토 요청,
#: 검토 요청 **4~5일 뒤(또는 그 뒤)** 미팅 요청. 각 구간의 첫날부터 빨간 경보다.
#: 업무 보고 · 자동화 A2 는 그대로 `IR_MEETING_ASK_DAYS`(전달 뒤 7일)를 본다.
IR_REVIEW_ASK_DAYS = 5
MEETING_AFTER_REVIEW_DAYS = 4

# ── 딜 진행 관리의 **보이는 말** (10/17 회의 · 개선 과제 #35~#44) ──────────────
#
# 상태 코드(`open`·`delivered`)도, DB 값도, 주소도 그대로다 — **화면에 서는 말만**
# 바꿨다. 말을 짓는 자리를 여기 한 곳으로 모은다: `/ir` · 업무 보고 · 엑셀 보고 ·
# 투자사 활동 이력이 같은 말을 읽어야 한 화면만 옛말로 남는 일이 없다.
#
#   요청받음            → IR 자료 요청 받음
#   전달함              → IR 자료 전달 완료
#   미팅 요청 보냄      → 회의실 미팅 톡 요청 보냄 완료
#   미팅 요청 안 보냄   → 회의실 미팅 톡 요청 미완료 (· N일 — 지난 날을 그대로 센다)
#   미팅 잡기           → 회의실 미팅 잡기
#   보냈음으로 표시     → IR 자료 검토 요청 보냄
#
# #79(10/28 '추천대로') — 자료 전달 뒤 먼저 **IR 자료 검토 요청**이 나간다.
#   검토 요청 보냄      → IR 자료 검토 요청 완료 · 날짜
#   검토 요청 안 보냄   → IR 자료 검토 요청 미완료 (· N일 — `/ir` 「전달한 자료」의 경보)
#   [IR 자료 검토 요청 보냄]  → 이제 **검토 요청**을 손으로 보냈다는 표시다
#   [미팅 요청 보냄]          → 미팅 요청을 손으로 보냈다는 표시(예전 그 단추의 일)
LABEL_REQUESTED = "IR 자료 요청 받음"
LABEL_DELIVERED = "IR 자료 전달 완료"
LABEL_ASKED = "회의실 미팅 톡 요청 보냄 완료"
LABEL_NOT_ASKED = "회의실 미팅 톡 요청 미완료"
LABEL_BOOK_MEETING = "회의실 미팅 잡기"
LABEL_MARK_ASKED = "IR 자료 검토 요청 보냄"
LABEL_REVIEWED = "IR 자료 검토 요청 완료"
LABEL_NOT_REVIEWED = "IR 자료 검토 요청 미완료"
LABEL_MARK_MEETING = "미팅 요청 보냄"
LABEL_MEETING_ASK = "미팅 요청"

REQUEST_STATUS = {
    "open": LABEL_REQUESTED,
    "delivered": LABEL_DELIVERED,
    "dropped": "보내지 않음",
    # #116 2차 — 자료는 보냈는데 미팅 없이 끝났다. 사람이 `IR 요청 후 미팅 없음` 의
    # 드랍 의심에서 확정한다(`ir_no_meeting.DROP_SUSPECT_DAYS`). `dropped` 와 다르다 —
    # 그쪽은 자료를 안 보냈다.
    "lost": "중단",
}
#: **자료가 나간** 요청 상태 — 전달 수 · 딜 단계는 드랍도 보낸 것으로 센다. 미팅 요청
#: 재촉(`meeting_ask_state` · A2)은 `delivered` 만 본다 — 드랍은 끝난 일이다.
SENT_STATUSES = ("delivered", "lost")
MEETING_STATUS = {
    "scheduled": "예정",
    "done": "완료",
    "canceled": "취소",
}
MEETING_KINDS = {"first": "1차 미팅", "second": "2차 미팅", "etc": "기타"}

#: 만나는 방식 — **캘린더 제목 앞머리의 세 번째 자리**가 이 값이다.
#: 같은 표의 `kind`·`status`·`outcome` 과 같은 방식이다(DB 에는 코드, 화면에는
#: 우리말). 비어 있으면 `안 정함` 이고 제목에서 그 자리가 슬래시째 빠진다 —
#: 둘 중 하나를 기본값으로 두면 아무도 안 고른 미팅이 `대면` 으로 나간다.
MEETING_MODES = {"in_person": "대면", "video": "화상"}

#: 갈 곳이 없는 방식. 이 미팅만 모인 날은 **캘린더에 장소를 안 넣는다** —
#: 사무실 주소를 장소로 넣으면 아침에 그것을 본 사람이 그리로 나선다.
#: 어느 말이 화상인지 아는 곳은 여기 하나다(`calendar_link` 는 `remote` 참/거짓만 받는다).
REMOTE_MODES = {"video"}
#: 미팅 결과 — **고를 수 있는 것은 이 셋이다**(#176 · #183 — 사용자가 정한 말과 차례).
#: DB 에는 예전 코드 그대로 남는다(`거절`→`pass` · `보류`→`hold` · `투자 검토`→`investing`)
#: — 자동 발송(A7)·재접촉이 코드로 가르므로 말만 바꿨다. 빈칸은 `결과 미정`.
OUTCOME_CHOICES = {
    "pass": "투자 의사 없음",
    "hold": "투자 보류",
    "investing": "투자 검토 진행",
}
#: 화면에 이름을 붙일 결과 — 고르는 셋 + 예전에 고를 수 있던 `검토 중`. 이미 그렇게
#: 적힌 미팅이 있어 이름은 남긴다(고르는 목록에서만 뺐다). A7 은 이 값을 빈칸처럼
#: `아직 모름` 으로 본다(`automations/meeting_review.ASKABLE_OUTCOMES`).
OUTCOMES = {**OUTCOME_CHOICES, "reviewing": "검토 중"}


def _key(name: Optional[str]) -> str:
    return normalize_company_name(name or "").replace(" ", "").lower()


def match_company(db: Session, name: str) -> Optional[IrCompany]:
    """이름으로 우리 DB 의 기업을 찾는다. 못 찾아도 요청은 남긴다.

    투자사가 다른 이름으로 부르거나 아직 등록 안 된 기업일 수 있다.
    못 찾았다고 기록을 버리면 요청을 놓친다.
    """
    key = _key(name)
    if not key:
        return None
    for company in db.execute(select(IrCompany)).scalars().all():
        if _key(company.name) == key:
            return company
    return None


def series_a_names(db: Session) -> Dict[str, str]:
    """Series A 이상 딜 소싱 기업 — `{비교용 이름: 그 탭에 적힌 이름}`.

    딜 진행 관리에서 이 기업도 골라 IR 요청·전달을 적는다(사용자 요청 10/22 —
    딜 소싱으로 받은 딜의 IR 도 전달한다). **IR 기업 현황에 줄을 만들지 않는다**:
    고른 이름은 IR 기업 현황에 없는 기업을 적어 온 그 길로 `company_id` 없이
    적히고, Series A 줄은 이 이름으로 그때그때 잇는다(`SeriesACompany` 머리말 —
    섞으면 딜 소개 목록에 받기만 한 기업이 뜬다).

    IR 기업 현황에 같은 이름(`_key` — `deal_history._key` 와 같은 규칙)이 있으면
    **뺀다** — 그 이름은 `match_company` 가 IR 줄에 잇는다. IR 쪽이 딜소개 불가면
    후보에서 둘 다 빠진다.
    """
    return {key: row.name.strip() for key, row in series_a_rows(db).items()}


def series_a_rows(db: Session) -> Dict[str, SeriesACompany]:
    """`series_a_names` 의 같은 기업들 — `{비교용 이름: 그 기업의 Series A 줄}`.

    한 기업이 여러 번 받은 딜이면 줄이 여럿이다(한 줄이 받은 딜 한 건). 그중
    **IR 자료 파일 이름을 적은 줄**을 고른다(여럿이면 먼저 들어온 줄) — [자료 보내기]가
    그 줄의 파일을 붙인다(0118). 아무 줄에도 없으면 먼저 들어온 줄이다.
    """
    ir = {_key(n) for n in db.execute(select(IrCompany.name)).scalars()}
    out: Dict[str, SeriesACompany] = {}
    for row in db.execute(select(SeriesACompany).order_by(SeriesACompany.id)).scalars():
        key = _key(row.name)
        if not key or key in ir:
            continue
        if key not in out or ((row.ir_file_name or "").strip()
                              and not (out[key].ir_file_name or "").strip()):
            out[key] = row
    return out


def company_finder(db: Session):
    """표의 줄 → 그 기업(`IrCompany` · `SeriesACompany`) — 이어진 IR 번호 → IR 기업명 →
    Series A 같은 이름. 없으면 None.

    표 하나를 그릴 때 **한 번** 부르고 줄마다 묻는다(질의는 여기서 끝난다). 값은
    저장하지 않고 그때그때 읽는다 — IR 기업 현황에서 고치면 다음 화면이 바로 따른다(#118).
    """
    ir = db.execute(select(IrCompany).order_by(IrCompany.id)).scalars().all()
    by_id = {c.id: c for c in ir}
    by_key: Dict[str, IrCompany] = {}
    for c in ir:
        by_key.setdefault(_key(c.name), c)
    sa = series_a_rows(db)

    def find(company_id: Optional[int], name: Optional[str]):
        key = _key(name)
        return by_id.get(company_id or 0) or (
            (by_key.get(key) or sa.get(key)) if key else None)
    return find


def raise_target(company) -> str:
    """표에 실을 투자유치희망금액 — `18.3억` · `5~10억`(`amount.phrase`). 없거나 못 읽으면 빈칸."""
    return (amount.phrase(company.raise_target) if company is not None else None) or ""


def followup_date(done_on: date) -> date:
    """미팅 결과를 물어볼 날. 주말이면 다음 영업일로 민다.

    **날짜 단위 일이다.** 미팅이 몇 시였는지와 무관하게 며칠 뒤에 묻는다 —
    시각이 끼어들면 오후 미팅만 하루 밀리는 식으로 갈린다.
    """
    return cadence.next_business_day(done_on + timedelta(days=MEETING_FOLLOWUP_DAYS))


def clean_time(value: Optional[str]) -> Optional[str]:
    """적어 넣은 시각을 `HH:MM` 으로 정리한다. 못 읽으면 **버린다**.

    시각은 **비어 있어도 된다.** 날짜만 아는 단계가 실제로 있고("다음 주쯤"),
    필수로 만들면 그 단계를 기록할 수 없다. 그리고 못 읽은 값을 `00:00` 같은
    것으로 채우면 **자정 미팅**이 생긴다 — 지어낸 값은 화면에서 진짜처럼
    읽히므로, 모르면 비어 있는 것이 정확하다.

    `<input type="time">` 은 `HH:MM` 또는 `HH:MM:SS` 를 보낸다. 초는 버린다 —
    쓰는 곳이 없는데 칸마다 길이가 다르면 문자열로 견주는 자리만 어려워진다.
    """
    text = (value or "").strip()
    if not text:
        return None
    try:
        return time.fromisoformat(text).strftime("%H:%M")
    except ValueError:
        return None


def when_label(scheduled_at: Optional[str], scheduled_time: Optional[str]) -> str:
    """화면에 적는 `날짜 시각`. 시각을 모르면 날짜만 — 빈칸이 정확하다."""
    return f"{scheduled_at or ''} {scheduled_time or ''}".strip()


# --- 조회 -------------------------------------------------------------------

def _contact_map(db: Session, ids: List[int]) -> Dict[int, VcContact]:
    if not ids:
        return {}
    return {
        c.id: c for c in db.execute(
            select(VcContact).where(VcContact.id.in_(ids))
        ).scalars().all()
    }


def meeting_ask_state(db: Session, requests, *,
                      today: Optional[date] = None) -> Dict[int, dict]:
    """자료를 받은 **담당자마다** 미팅 요청을 보냈는가. ★ 판정하는 곳은 여기 하나다.

    돌려주는 것은 `{담당자 id: {...}}` — 자료를 전달받은 담당자만 들어 있다.

        delivered_at  마지막으로 자료를 받은 날
        requests      그 담당자가 자료를 받은 **요청 줄 수** (보통 1)
        asked         미팅 요청을 보냈는가
        asked_at      보냈으면 그 날 (안 보냈으면 빈 글자)
        due           보내야 하는 날 (= 전달일 + `IR_MEETING_ASK_DAYS`)
        overdue       안 보냈는데 그 날이 지났다
        days          마지막 전달일에서 **오늘까지 지난 날** (상한 없음)
        reviewed      IR 자료 검토 요청을 보냈는가(#79 — 앱 발송 · 손으로 보냄 표시)
        reviewed_at   보냈으면 그 날 (안 보냈으면 빈 글자)
        review_days   검토 요청에서 오늘까지 지난 날 (안 보냈으면 None)
        review_due    둘 다 안 보냈고 전달 뒤 `IR_REVIEW_ASK_DAYS` 가 됐다 — 검토 요청 차례
        meeting_due   검토 요청 뒤 미팅 요청을 안 보냈고 `MEETING_AFTER_REVIEW_DAYS` 가 됐다

    `asked` · `overdue` 는 **미팅 요청**만 본다 — 업무 보고의 수 · 자동화 A2 가 그 뜻으로
    읽는다. 검토 요청을 보낸 줄의 경보를 거두는 것은 `/ir` 쪽이다(`request_rows`).

    ## 왜 이 판정이 필요한가

    자료를 전달하면 리마인드 시퀀스가 멈춘다(`cadence` 가 `responded` 로
    닫는다 — 상대가 답을 했으니 맞는 동작이다). 그런데 그 뒤에 미팅 요청을
    안 보내면 그 담당자는 `오늘 보낼 리마인드` 에도 `오늘 할 일` 에도 다시 안
    뜬다. **자료만 보내 놓고 아무 말 없이 끝나는 길**이 열려 있었다.

    ## 왜 `send_items` 로 판정하는가 — 새 칸을 안 만든다

    `IrRequest` 에 `meeting_asked_at` 같은 칸을 두면 "화면은 보냄인데 실제로는
    발송기가 꺼져 있어 한 통도 안 나간" 상태가 만들어진다. 이 저장소가 반복해
    겪은 사고라 `auto_send` 도 같은 이유로 `sent` 를 따로 두지 않는다 —
    **실제로 나갔는지는 `send_items` 만 안다.**

    ## 왜 담당자 단위인가

    미팅 요청 문구는 기업 목록을 쓰지 않는다(`deals.MODES_WITH_COMPANIES` 에
    미팅이 없다). 한 투자사가 기업 3곳 자료를 받아도 나가는 카톡은 **한 통**이라,
    `IrRequest` 줄마다 세면 한 번 보낸 것이 세 번으로 보인다.

    ## 왜 **마지막** 전달일에 맞추는가

    첫 전달일에 맞추면, 3월에 미팅 요청을 한 번 보낸 담당자는 그 뒤 자료를
    몇 번을 더 받아도 영영 안 뜬다 — 새로 보낸 자료가 소리 없이 묻힌다.
    자료를 새로 보냈으면 그 뒤에 다시 말을 붙이는 것이 이 흐름이다.

    ## 아는 흠

    `stage == 3` 은 **미팅 요청과 미팅 후기가 함께 쓴다**
    (`deals.FOLLOW_UP_MODES`). 후기를 보냈다면 미팅은 이미 끝난 뒤이므로
    재촉할 것이 없다 — 안 뜨는 쪽으로 틀리는 것이라 그대로 둔다.
    `stage` 를 더 쪼개는 일은 지난달 숫자를 건드리므로 여기서 하지 않는다.
    """
    today = today or date.today()

    # ── 언제부터 세는가 — 담당자별 **마지막 전달일** ──────────────────────
    #
    # 줄 수(`lines`)도 여기서 함께 센다. 화면이 따로 세면 판과 표의 수가 또
    # 갈린다 — 받은 줄을 아는 곳은 이 함수뿐이니(요청 줄을 받는다) 세는 것도
    # 여기 한 번이다.
    anchors: Dict[int, str] = {}
    lines: Dict[int, int] = {}
    for row in requests:
        if row.status != "delivered":
            continue
        lines[row.contact_id] = lines.get(row.contact_id, 0) + 1
        day = (row.delivered_at or "")[:10]
        if day and day > anchors.get(row.contact_id, ""):
            anchors[row.contact_id] = day
    if not anchors:
        return {}

    ids = list(anchors)
    # ── 보냈다는 근거 두 가지 ────────────────────────────────────────────
    # 자리는 둘이지만 **판정은 여기 한 번**이다. 읽는 화면이 각자 세면
    # 업무 보고와 IR 화면이 서로 다른 수를 말한다.
    asked: Dict[int, str] = {}
    reviewed: Dict[int, str] = {}

    def _note(contact_id: int, when: Optional[str], seen: Dict[int, str] = asked) -> None:
        day = (when or "")[:10]
        if day and day > seen.get(contact_id, ""):
            seen[contact_id] = day

    # ① 앱이 내보낸 것. `sent` 인 것만 — 대기·실패는 안 나간 것이다.
    for contact_id, when in db.execute(
        select(SendItem.contact_id, func.max(SendItem.sent_at))
        .where(SendItem.contact_id.in_(ids),
               SendItem.stage == cadence.STAGE_MEETING,
               SendItem.status == "sent",
               SendItem.sent_at.isnot(None))
        .group_by(SendItem.contact_id)
    ).all():
        _note(contact_id, when)

    # ② 사람이 카톡에서 직접 보내고 표시한 것.
    for contact_id, when in db.execute(
        select(ContactActivity.contact_id, func.max(ContactActivity.happened_at))
        .where(ContactActivity.contact_id.in_(ids),
               ContactActivity.kind == MEETING_ASK_KIND,
               ContactActivity.happened_at.isnot(None))
        .group_by(ContactActivity.contact_id)
    ).all():
        _note(contact_id, when)

    # ③④ IR 자료 검토 요청(#79) — 앱이 보낸 것(회차 표시 `topic`)과 손으로 보냄 표시.
    for contact_id, when in db.execute(
        select(SendItem.contact_id, func.max(SendItem.sent_at))
        .join(SendJob, SendJob.id == SendItem.job_id)
        .where(SendItem.contact_id.in_(ids), SendJob.topic == IR_REVIEW_KIND,
               SendItem.status == "sent", SendItem.sent_at.isnot(None))
        .group_by(SendItem.contact_id)
    ).all():
        _note(contact_id, when, reviewed)
    for contact_id, when in db.execute(
        select(ContactActivity.contact_id, func.max(ContactActivity.happened_at))
        .where(ContactActivity.contact_id.in_(ids),
               ContactActivity.kind == IR_REVIEW_KIND,
               ContactActivity.happened_at.isnot(None))
        .group_by(ContactActivity.contact_id)
    ).all():
        _note(contact_id, when, reviewed)

    out: Dict[int, dict] = {}
    now = today.isoformat()
    for contact_id, delivered in anchors.items():
        when = asked.get(contact_id, "")
        ok = bool(when) and when >= delivered
        review = reviewed.get(contact_id, "")
        review_ok = bool(review) and review >= delivered
        try:
            since = date.fromisoformat(delivered)
            due = (since + timedelta(days=IR_MEETING_ASK_DAYS)).isoformat()
            # **지난 날을 그대로 센다**(10/17 회의 #39). 예전에는 7일이 지나면
            # `{기한}일 지남` 이라는 **고정된 말**만 떠서 8일째든 40일째든 같아
            # 보였다. 상한도 초기화도 없다 — 마지막 전달일에서 오늘까지다.
            days = max(0, (today - since).days)
            # 검토 요청 뒤에도 날을 센다(11/14) — 미팅 요청을 언제 보낼지 보이게.
            review_days = (max(0, (today - date.fromisoformat(review)).days)
                           if review_ok else None)
        except ValueError:
            # 날짜가 깨진 줄 하나 때문에 화면이 죽지 않는다. 셀 수 없으면
            # 재촉하지도 않는다 — 근거 없는 경보가 제일 나쁘다.
            due = ""
            days = review_days = None
        out[contact_id] = {
            "delivered_at": delivered,
            # 이 담당자가 자료를 받은 **요청 줄 수**. 사람 수와 줄 수가 왜
            # 다른지를 화면이 말할 수 있게 하는 값이다(보통 1).
            "requests": lines.get(contact_id, 0),
            "asked": ok,
            "asked_at": when if ok else "",
            "due": due,
            "overdue": bool(not ok and due and now >= due),
            "days": days,
            "reviewed": review_ok,
            "reviewed_at": review if review_ok else "",
            "review_days": review_days,
            "review_due": bool(not ok and not review_ok and days is not None
                               and days >= IR_REVIEW_ASK_DAYS),
            "meeting_due": bool(not ok and review_days is not None
                                and review_days >= MEETING_AFTER_REVIEW_DAYS),
        }
    return out


def meeting_ask_note(state: Optional[dict]) -> Tuple[str, str]:
    """자료를 받은 담당자에게 **회의실 미팅 톡 요청까지 갔는가** — 한 줄 글과 색.

    ★ 이 글자를 짓는 곳은 여기 하나다. `/ir` 의 「전달한 자료」 표 · 업무 보고
    화면 · 엑셀 보고가 **같은 문자열**을 받아 쓴다(`report.meeting_ask_note` 는
    이 함수를 그대로 부른다).

        회의실 미팅 톡 요청 보냄 완료 · 2026-09-10     ok
        회의실 미팅 톡 요청 미완료 · 12일               bad  (7일이 지났다)
        회의실 미팅 톡 요청 미완료 · 3일                warn (아직 기한 안)

    **날 수는 늘 지난 날 그대로다**(`meeting_ask_state` 의 `days`). 예전에는
    지난 건에 `{기한}일 지남` 이라는 고정된 말이, 안 지난 건에는 `…까지` 가 떠서
    며칠째인지가 어디에도 안 보였다. 빛깔만 기한(`IR_MEETING_ASK_DAYS`)을 본다.
    """
    if not state:
        return "", ""
    if state["asked"]:
        return f"{LABEL_ASKED} · {state['asked_at']}", "ok"
    days = state.get("days")
    tail = f" · {days}일" if days is not None else ""
    return f"{LABEL_NOT_ASKED}{tail}", ("bad" if state["overdue"] else "warn")


def delivered_notes(state: Optional[dict]) -> List[Tuple[str, str]]:
    """`/ir` 「전달한 자료」 상태 칸의 줄들 `[(글, 색)]` — 검토 요청 · 미팅 요청(#79).

        IR 자료 검토 요청 완료 · 2026-09-10       ok
        회의실 미팅 톡 요청 보냄 완료 · 2026-09-12  ok   (`meeting_ask_note` 그대로)
        회의실 미팅 톡 요청 미완료 · 검토 요청 후 3일  bad / warn  (검토 요청만 나갔으면)
        IR 자료 검토 요청 미완료 · 12일            bad / warn  (둘 다 아직이면 이 한 줄)

    빛깔은 그 차례가 됐는가다 — `review_due`(전달 뒤 5일) · `meeting_due`(검토 요청 뒤 4일).
    """
    if not state:
        return []
    out = []
    if state.get("reviewed"):
        out.append((f"{LABEL_REVIEWED} · {state['reviewed_at']}", "ok"))
    if state["asked"]:
        out.append(meeting_ask_note(state))
    elif state.get("reviewed"):
        rd = state.get("review_days")
        tail = f" · 검토 요청 후 {rd}일" if rd is not None else ""
        out.append((f"{LABEL_NOT_ASKED}{tail}", "bad" if state["meeting_due"] else "warn"))
    if out:
        return out
    days = state.get("days")
    tail = f" · {days}일" if days is not None else ""
    return [(f"{LABEL_NOT_REVIEWED}{tail}", "bad" if state["review_due"] else "warn")]


def record_meeting_ask(db: Session, contact_id: int,
                       when: Optional[date] = None,
                       kind: str = MEETING_ASK_KIND) -> bool:
    """미팅 요청을 **사람이 직접 보냈다**고 이력에 적는다. 새로 적었으면 `True`.

    **같은 날 두 번 눌러도 한 줄이다** — `ir_attach.record_delivery` 와 같은
    방식이고, 그 판정은 `manual_send.existing` **한 곳**이다(손으로 적는 길도
    같은 함수를 지난다). 같은 줄이 두 번 쌓이면 이력이 아니라 소음이다.

    기업은 안 본다 — 미팅 요청 카톡은 담당자당 한 통이고 딸 기업이 없다.

    `kind=IR_REVIEW_KIND` 면 **IR 자료 검토 요청**을 손으로 보냈다는 표시다(#79 — 같은 길).

    커밋은 부르는 쪽이 한다(다른 변경과 한 번에 묶을 수 있게).
    """
    from .manual_send import existing

    day = (when or date.today()).isoformat()
    if existing(db, contact_id, kind, day) is not None:
        return False
    db.add(ContactActivity(
        contact_id=contact_id, kind=kind, source="system",
        content=IR_REVIEW_BY_HAND if kind == IR_REVIEW_KIND else MEETING_ASK_BY_HAND,
        happened_at=day, month=day[:7]))
    return True


def request_rows(db: Session, user: User,
                 today: Optional[date] = None) -> List[dict]:
    rows = db.execute(
        select(IrRequest).where(IrRequest.user_id == user.id)
        .order_by(IrRequest.status != "open", IrRequest.requested_at.desc())
    ).scalars().all()
    contacts = _contact_map(db, [r.contact_id for r in rows])
    # 날짜는 **받아서 쓴다** — 실제 시계에 기대면 특정 날에만 깨지는 검사가 된다.
    today = today or date.today()

    out = []
    for row in rows:
        contact = contacts.get(row.contact_id)
        waited = None
        try:
            waited = (today - date.fromisoformat(row.requested_at)).days
        except (TypeError, ValueError):
            pass
        out.append({
            "id": row.id,
            "contact_id": row.contact_id,
            "name": contact.name if contact else "-",
            "title": (contact.title or "") if contact else "",
            "firm": (contact.firm or "") if contact else "",
            "company_name": row.company_name,
            "company_id": row.company_id,
            "ir_file": "",
            # Series A 탭에 적힌 이름 — 화면이 `Series A` 딱지로 그 줄에 잇는다.
            "series_a": "",
            # 그 Series A 줄 번호 — [자료 보내기]가 이 번호로 그 줄의 IR 자료를 붙인다.
            "series_a_id": None,
            "requested_at": row.requested_at,
            "waited": waited,
            # 사흘 넘게 안 보냈으면 눈에 띄어야 한다.
            "overdue": bool(row.status == "open" and waited is not None and waited >= 3),
            "status": row.status,
            "status_label": REQUEST_STATUS.get(row.status, row.status),
            "delivered_at": row.delivered_at or "",
            "note": row.note or "",
        })

    # ── 미팅 요청을 보냈는가 ────────────────────────────────────────────
    # 판정은 `meeting_ask_state` 한 곳이 한다. 여기서는 그 답을 줄에 붙이기만
    # 한다 — 화면이 다시 세면 업무 보고와 수가 갈린다.
    #
    # **이 값은 담당자의 상태다.** 한 담당자가 자료를 세 건 받았으면 세 줄
    # 모두에 같은 표시가 붙는다(나가는 카톡은 한 통이라 그게 사실이다).
    # 세는 자리는 담당자를 겹치지 않게 모은다.
    state = meeting_ask_state(db, rows, today=today)
    for row in out:
        st = state.get(row["contact_id"]) if row["status"] == "delivered" else None
        row["meeting_asked"] = bool(st and st["asked"])
        row["meeting_asked_at"] = st["asked_at"] if st else ""
        row["meeting_ask_due"] = st["due"] if st else ""
        # IR 자료 검토 요청을 보냈는가(#79). 빨간 경보는 **지금 할 차례**가 된 줄이다
        # (11/14) — 전달 뒤 5일 지난 검토 요청, 검토 요청 뒤 4일 지난 미팅 요청.
        row["reviewed"] = bool(st and st["reviewed"])
        row["review_due"] = bool(st and st["review_due"])
        row["meeting_due"] = bool(st and st["meeting_due"])
        row["meeting_ask_overdue"] = row["review_due"] or row["meeting_due"]
        # 상태 칸에 서는 줄들(`IR 자료 검토 요청 완료 · 날짜` · `회의실 미팅 톡 요청
        # 보냄 완료 · 날짜` · `IR 자료 검토 요청 미완료 · 12일`)과 빛깔.
        row["ask_notes"] = delivered_notes(st)

    # 자료 **파일명**을 함께 준다 — 요청 화면에서 무엇을 보낼지 보이게.
    # (링크가 아니다: 파일은 각자 PC 의 자료 폴더에 있다 — 0056 참고)
    ids = [r["company_id"] for r in out if r["company_id"]]
    if ids:
        names = {
            c.id: (c.ir_file_name or "") for c in db.execute(
                select(IrCompany).where(IrCompany.id.in_(ids))
            ).scalars().all()
        }
        for row in out:
            row["ir_file"] = names.get(row["company_id"], "")
    if any(not r["company_id"] for r in out):
        sa = series_a_rows(db)
        for row in out:
            hit = None if row["company_id"] else sa.get(_key(row["company_name"]))
            if hit is not None:
                row["series_a"] = hit.name.strip()
                row["series_a_id"] = hit.id
                # Series A 탭 `IR 자료` 칸(0118) — 있으면 IR 기업처럼 [자료 보내기]에 실린다.
                row["ir_file"] = (hit.ir_file_name or "").strip()
    # 기업명 옆 `투자유치희망금액`(#118) — 저장하지 않고 IR 기업 현황(없으면 Series A)에서 읽는다.
    find = company_finder(db)
    for row in out:
        row["raise_target"] = raise_target(find(row["company_id"], row["company_name"]))
    return out


#: 담당을 넘긴 자국. 시트에는 `->` · `>` · `→` 가 섞여 쓰인다. **`>` 하나만
#: 갈라도 `->` 와 `=>` 가 함께 잘린다**(왼쪽 끝에 `-` 나 `=` 가 남을 뿐인데,
#: 왼쪽은 지난 담당이라 버린다). 새 모양이 들어와도 오른쪽 토막은 안 다친다.
HANDOVER = re.compile(r"[>＞→⇒»]")

#: 넘긴 **날짜**. 운영에 적혀 있는 것은 `7/21` 한 가지뿐이지만, 연도가 붙거나
#: 점·한글로 적힐 자리를 함께 받아 둔다. **가름표(`/` `.` `-` `월`)를 반드시
#: 요구한다** — 안 그러면 `2팀` 같은 이름의 앞 숫자를 날짜로 읽고 뜯어낸다.
DATE_PREFIX = re.compile(
    r"^\s*(?:"
    r"(?:\d{2,4}[./-])?\d{1,2}[./-]\d{1,2}"          # 7/21 · 07-21 · 2026.07.21
    r"|(?:\d{2,4}\s*년\s*)?\d{1,2}\s*월\s*\d{1,2}\s*일?"   # 7월 21일
    r")[.)\]]?\s*")

#: 글자가 한 자라도 있어야 이름이다. 날짜를 뗀 뒤 숫자·부호만 남으면 이름이 아니다.
LETTER = re.compile(r"[^\W\d_]")


def current_assignee(value: Optional[str]) -> str:
    """`담당자` 칸에 적힌 글 → **지금 맡고 있는 사람.**

    이 칸에는 넘긴 이력이 화살표로 쌓인다 — `김담당 > 7/22 이담당` 은 김담당이
    맡던 것을 7월 22일에 이담당에게 넘겼다는 뜻이고, **지금 맡은 사람은
    화살표 뒤**다. 그대로 캘린더 제목에 실으면 앞머리가 이력으로 길어지고,
    이미 손을 뗀 사람 이름이 먼저 읽힌다.

    ::

        김담당 > 7/22 이담당  →  이담당      마지막 화살표 뒤, 날짜는 뗀다
        7/21 이담당          →  이담당      화살표가 없어도 날짜는 뗀다
        박담당               →  박담당      건드릴 것이 없다
        김담당 > 운영팀으로 전환 →  (빈 값)    잘라 낸 것이 이름 같지 않다
        7/23 최담당 ->       →  (빈 값)    잘라 낸 자리가 비어 있다

    **잘라 낸 값에만 그럴듯한지 따진다.** 화살표가 없는 값은 사람이 통째로
    적어 둔 것이라 우리가 고쳐 읽을 것이 없다 — 두 토막이든 뭐든 적힌 대로
    간다. 반면 화살표 뒤는 **우리가 해석해 집어낸 자리**라 틀릴 수 있는 곳이고,
    미덥지 않으면(빈 값 · 날짜만 · 여러 토막) **비운다 — 지어내지 않는다.**
    빈 자리는 제목에서 통째로 빠질 뿐이지만, 잘못 집은 이름은 그 사람의
    일정으로 읽힌다.

    화면의 `담당자` 칸은 **적힌 그대로** 둔다(`companies.html`). 넘긴 이력은
    그 칸에서 관리하는 것이라 여기서 줄여 보일 것이 아니다.
    """
    text = re.sub(r"\s+", " ", value or "").strip()
    if not text:
        return ""
    handed = HANDOVER.search(text) is not None
    tail = DATE_PREFIX.sub("", HANDOVER.split(text)[-1].strip(), count=1).strip()
    if not handed:
        return tail
    if not tail or " " in tail or not LETTER.search(tail):
        return ""
    return tail


def _company_assignees(db: Session, ids: List[int]) -> Dict[int, str]:
    """기업 → **IR 기업 현황의 `담당자` 칸**에서 읽은 지금 담당자.

    캘린더 제목 앞머리의 가운데 자리가 이 값이다 — 로그인한 사람의 팀이 아니라
    **그 기업을 관리하는 쪽**이다.

    `owner_user_id` 가 아니다. 그쪽은 계정을 가리키는 칸이라 화면의 `담당자`
    머리글과 이름이 비슷하지만, 시트에서 넘어온 줄에는 채워지지 않는다 —
    **운영 344곳이 전부 비어 있다.** 그 칸을 읽으면 제목의 그 자리가 늘 빈다.

    넘긴 이력이 쌓인 값은 `current_assignee` 가 마지막 담당자만 집어낸다.
    """
    picked = {i for i in ids if i}
    if not picked:
        return {}
    return {
        c.id: current_assignee(c.assignee_name)
        for c in db.execute(
            select(IrCompany).where(IrCompany.id.in_(picked))
        ).scalars().all()
    }


def _firm_addresses(db: Session, contacts: Dict[int, VcContact]) -> Dict[str, str]:
    """주소가 빈 담당자를 위한 **같은 투자사의 주소** — 투자사 이름(앞뒤 공백 뺌) → 주소.

    미팅 장소의 기본은 투자사 주소다. 담당자 줄에 주소가 비어 있어도 같은 투자사의
    다른 줄에는 적혀 있는 일이 많다(11/30 운영: 앞으로 있을 대면 미팅 한 건이 그랬다).
    그 줄들에서 **가장 많이 적힌 주소**를 쓴다. 서로 다른 주소가 같은 수로 갈리면
    (사무실이 둘인 투자사) **고르지 않는다** — 엉뚱한 사무실로 가느니 빈 장소가 낫다.
    """
    firms = {(c.firm or "").strip() for c in contacts.values()
             if not (c.address or "").strip() and (c.firm or "").strip()}
    if not firms:
        return {}
    counts: Dict[str, Dict[str, int]] = {}
    for firm, address in db.execute(
        select(VcContact.firm, VcContact.address)
        .where(func.trim(VcContact.firm).in_(firms),
               func.coalesce(func.trim(VcContact.address), "") != "")
    ).all():
        text = " ".join((address or "").split())
        bucket = counts.setdefault((firm or "").strip(), {})
        bucket[text] = bucket.get(text, 0) + 1
    out: Dict[str, str] = {}
    for firm, bucket in counts.items():
        ranked = sorted(bucket.values(), reverse=True)
        if len(ranked) > 1 and ranked[0] == ranked[1]:
            continue
        out[firm] = max(bucket, key=bucket.get)
    return out


def _calendar_groups(db: Session, rows: List[Meeting],
                     contacts: Dict[int, VcContact], user: User
                     ) -> Dict[int, Tuple[str, int]]:
    """미팅 → (캘린더 주소, 그 주소가 담은 미팅 수).

    **같은 담당자 · 같은 날**을 한 일정으로 묶는다. 투자사 한 분을 만나러 가면
    그 자리에서 기업 둘셋을 잇달아 소개하는데, 건마다 따로 넣으면 같은 장소로
    하루에 칸이 셋 생기고 정작 몇 시부터 몇 시까지 비워야 하는지가 안 보인다.

    **상태도 묶음 열쇠에 넣는다.** 안 넣으면 같은 날 취소된 건이 예정된 건과
    한 일정에 섞여, 사람이 저장하는 순간 안 가는 미팅이 캘린더에 적힌다.
    **장소도 넣는다** — 투자사에서 한 건, 스타트업에서 한 건이면 갈 곳이 둘이다.
    """
    assignees = _company_assignees(db, [r.company_id for r in rows])
    firm_address = _firm_addresses(db, contacts)
    groups: Dict[tuple, List[Meeting]] = {}
    for row in rows:
        if not row.scheduled_at:
            continue
        where = (" ".join((row.place or "").split()) if row.at_startup else None)
        groups.setdefault((row.contact_id, row.scheduled_at[:10], row.status, where),
                          []).append(row)

    out: Dict[int, Tuple[str, int]] = {}
    for (contact_id, _when, _status, _where), members in groups.items():
        contact = contacts.get(contact_id)
        address = ((contact.address or "").strip()
                   or firm_address.get((contact.firm or "").strip(), "")) if contact else ""
        url = calendar_link.group_url(
            user_name=user.name or "",
            contact_name=contact.name if contact else "",
            contact_title=(contact.title or "") if contact else "",
            firm=(contact.firm or "") if contact else "",
            phone=(contact.phone or "") if contact else "",
            office_phone=(contact.office_phone or "") if contact else "",
            address=address,
            meetings=[{
                "date": m.scheduled_at,
                "time": m.scheduled_time or "",
                "company": m.company_name or "",
                "assignee": assignees.get(m.company_id or 0, ""),
                # 제목에 설 우리말 딱지. 안 골랐으면 빈 문자열이다 —
                # 제목에서 그 자리가 통째로 빠진다.
                "mode": MEETING_MODES.get(m.meet_mode or "", ""),
                # 찾아갈 자리가 있는가. **모르는 것은 화상이 아니다** —
                # 안 고른 건까지 화상으로 치면 주소가 조용히 사라진다.
                "remote": (m.meet_mode or "") in REMOTE_MODES,
                # 스타트업에서 만나면 장소가 사람이 적은 그 주소다(`calendar_link._location`).
                "at_startup": bool(m.at_startup),
                "place": m.place or "",
            } for m in members],
        )
        for m in members:
            out[m.id] = (url, len(members))
    return out


def meeting_rows(db: Session, user: User) -> List[dict]:
    rows = db.execute(
        select(Meeting).where(Meeting.user_id == user.id)
        # 같은 날 두 건이 잡히면 순서가 정해져 있어야 한다 — 날짜만으로
        # 정렬하면 새로고침할 때마다 위아래가 바뀔 수 있다.
        .order_by(Meeting.status != "scheduled", Meeting.scheduled_at.desc(),
                  Meeting.scheduled_time.desc())
    ).scalars().all()
    contacts = _contact_map(db, [r.contact_id for r in rows])
    calendars = _calendar_groups(db, rows, contacts, user)
    today = date.today()
    # **A7 이 이미 물은 미팅**(#31) — 사람 쪽 결과 문의 자리가 '물어보세요' 대신
    # '자동 문의함 M/D' 를 적는다. 무엇을 '물었다' 로 보는지는 A7 한 곳이다
    # (나간 한 통만 · 시험방은 안 셈 — `automations.meeting_review.asked_on`).
    from .automations import meeting_review as a7

    asked = a7.asked_on(db, [r.id for r in rows if r.status == "done"])
    find = company_finder(db)

    # 담당자별 **가장 나중 미팅 날짜**. 2차 미팅을 이미 잡았다면 1차에
    # "그 뒤 어떻게 되셨나요" 를 물을 이유가 없다 — 이미 이어졌다.
    latest: Dict[int, str] = {}
    for row in rows:
        when_iso = row.scheduled_at or ""
        if when_iso > latest.get(row.contact_id, ""):
            latest[row.contact_id] = when_iso

    # 담당자·기업별 **취소 안 된 2차 미팅 날짜들** — 1차 줄에 '→ 2차 미팅' 을 단다(#77).
    seconds: Dict[Tuple[int, str], List[str]] = {}
    for row in rows:
        if row.kind == "second" and row.status != "canceled":
            seconds.setdefault((row.contact_id, (row.company_name or "").strip()),
                               []).append(row.scheduled_at or "")

    out = []
    for row in rows:
        contact = contacts.get(row.contact_id)
        when = _as_date(row.scheduled_at)
        due = _as_date(row.followup_due)
        # 뒤에 잡힌 미팅이 있으면 이 건은 결과 문의 관점에서 끝난 것이다.
        superseded = (row.scheduled_at or "") < latest.get(row.contact_id, "")
        out.append({
            "id": row.id,
            "contact_id": row.contact_id,
            "name": contact.name if contact else "-",
            "title": (contact.title or "") if contact else "",
            "firm": (contact.firm or "") if contact else "",
            "company_name": row.company_name or "",
            "company_id": row.company_id,
            # 기업명 옆 `투자유치희망금액`(#118 — `request_rows` 와 같은 길).
            "raise_target": raise_target(find(row.company_id, row.company_name)),
            "scheduled_at": row.scheduled_at,
            # 몇 시 미팅인지. 안 적어 둔 건은 빈 문자열이다 — 화면이 날짜만
            # 보여주면 된다(없는 시각을 지어내면 그 시간에 간다).
            "scheduled_time": row.scheduled_time or "",
            "when_label": when_label(row.scheduled_at, row.scheduled_time),
            "days_left": (when - today).days if when else None,
            "kind": row.kind,
            "kind_label": MEETING_KINDS.get(row.kind, row.kind),
            # 대면인가 화상인가. 안 골랐으면 둘 다 빈 문자열이다 — 화면이
            # `안 정함` 으로 그리고, 캘린더 제목에서는 그 자리가 빠진다.
            "meet_mode": row.meet_mode or "",
            "meet_mode_label": MEETING_MODES.get(row.meet_mode or "", ""),
            # 어디서 만나나 — 기본은 투자사 쪽, 체크하면 스타트업 쪽(그 주소가 `place`).
            "at_startup": bool(row.at_startup),
            "place": row.place or "",
            "status": row.status,
            "status_label": MEETING_STATUS.get(row.status, row.status),
            "outcome": row.outcome or "",
            "outcome_label": OUTCOMES.get(row.outcome or "", ""),
            "followup_due": row.followup_due or "",
            "followup_done": bool(row.followup_done),
            # 무슨 얘기가 오갔는지. 결과 한 칸(진행/보류/거절)만으로는
            # **왜** 그런지가 남지 않는다.
            "note": row.note or "",
            "followup_note": row.followup_note or "",
            "followup_at": row.followup_at or "",
            # 구글 캘린더 '일정 추가' 주소. **규칙은 `calendar_link` 한 곳에만
            # 있다** — 화면마다 주소를 새로 조립하면 소요시간이나 시간대가
            # 한 곳에서만 고쳐져 갈린다.
            #
            # 같은 담당자·같은 날의 미팅은 **한 주소를 함께 쓴다**. 그래서 그
            # 묶음의 어느 줄에서 눌러도 같은 일정 하나가 뜬다 — 줄마다 다른
            # 일정이 나오면 하루에 칸이 여럿 생긴다.
            "gcal_url": calendars.get(row.id, ("", 0))[0],
            # 이 주소가 미팅 몇 건을 담고 있는가. 화면이 링크 옆에 적어 준다 —
            # 안 적으면 두 줄에서 두 번 눌러 같은 일정을 두 개 만든다.
            "gcal_count": calendars.get(row.id, ("", 0))[1],
            # 결과를 물어볼 필요가 남았는가.
            #   거절로 끝났다        → 물어볼 것이 없다
            #   다음 미팅을 잡았다    → 이미 이어졌다
            "needs_followup": (row.status == "done" and not row.followup_done
                               and (row.outcome or "") not in NO_FOLLOWUP_OUTCOMES
                               and not superseded),
            "superseded": superseded,
            # 같은 담당자·같은 기업의 2차 미팅이 이 1차 뒤로 잡혀 있다(#77).
            "next_second": row.kind == "first" and any(
                at >= (row.scheduled_at or "") for at in seconds.get(
                    (row.contact_id, (row.company_name or "").strip()), [])),
            # 결과를 물어볼 날이 지났는데 아직 안 물어봤다
            "followup_due_now": bool(
                row.status == "done" and not row.followup_done
                and (row.outcome or "") not in NO_FOLLOWUP_OUTCOMES
                and not superseded
                and due is not None and due <= today),
            # A7 이 그 투자사 방에 이미 물었다 — 사람은 묻지 말고 **들은 답만** 적는다.
            # `followup_done` 은 그대로다(답은 사람이 적는다).
            "auto_asked": row.id in asked,
            "auto_asked_on": asked.get(row.id, ""),
        })
    return out


def _as_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def last_batch_items(db: Session, contact_id: int) -> dict:
    """이 담당자가 **마지막으로 받은 회차**의 번호와 기업.

    투자사는 "4번, 6번 주세요" 라고 답한다. 그 번호가 어느 기업인지 사람이
    지난 카톡을 뒤져 맞추고 있었다. 회차에 번호가 그대로 남아 있으므로
    여기서 꺼내 보여준다.
    """
    from ..models import DealBatch, DealBatchCompany, SendItem, SendJob

    row = db.execute(
        select(SendJob.batch_id, DealBatch.title, DealBatch.sent_date)
        .join(SendItem, SendItem.job_id == SendJob.id)
        .join(DealBatch, DealBatch.id == SendJob.batch_id)
        .where(SendItem.contact_id == contact_id, SendItem.status == "sent",
               SendJob.kind == "deal_intro", SendJob.batch_id.isnot(None))
        .order_by(SendItem.id.desc()).limit(1)
    ).first()
    if row is None:
        return {"batch_id": None, "title": "", "sent_date": "", "items": []}

    batch_id, title, sent_date = row
    links = db.execute(
        select(DealBatchCompany, IrCompany)
        .join(IrCompany, IrCompany.id == DealBatchCompany.company_id)
        .where(DealBatchCompany.batch_id == batch_id)
        .order_by(DealBatchCompany.position)
    ).all()
    return {
        "batch_id": batch_id,
        "title": title or "지난 회차",
        "sent_date": sent_date or "",
        # `label` — 나간 문구가 이 기업을 짚은 **그 글자**다(`[기업2]`).
        # 화면이 `position` 을 받아 제 모양으로 적으면 문구의 모양을 바꿀 때
        # 이 딱지만 옛 모양으로 남는다.
        "items": [{"position": link.position,
                   "label": deal_numbers.label(link.position),
                   "company_id": company.id,
                   "name": company.name,
                   "has_file": bool((company.ir_file_name or "").strip())}
                  for link, company in links],
    }


def last_share_items(db: Session, contact_id: int) -> dict:
    """이 투자사 줄에 **이어진 딜 소싱 줄**이 마지막으로 받은 Series A 딜 공유의 번호와 기업.

    딜 소싱으로 나간 글은 받는 줄이 딜 소싱 명단이라 위 `last_batch_items` 에 안
    잡힌다. 잇기(`SourcingContact.vc_contact_id`)로만 찾는다 — 이름으로 짐작하지 않는다.
    번호는 그 글의 `[기업N]` 이다. 딜 소개 번호와 겹치므로 **번호로 적는 길
    (`resolve_request_names`)에는 섞지 않는다** — 화면은 눌러서 이름으로 적는다.
    """
    from ..models import DealBatch, SeriesAShare, SourcingContact
    from .series_a_share import KIND, LABEL

    linked = select(SourcingContact.id).where(SourcingContact.vc_contact_id == contact_id)
    row = db.execute(
        select(SendItem.id, DealBatch.sent_date)
        .join(SendJob, SendJob.id == SendItem.job_id)
        .join(DealBatch, DealBatch.id == SendJob.batch_id)
        .where(SendItem.sourcing_contact_id.in_(linked), SendItem.status == "sent",
               SendJob.topic == KIND)
        .order_by(SendItem.id.desc()).limit(1)
    ).first()
    out = {"title": f"딜 소싱({LABEL})", "sent_date": "", "items": []}
    if row is None:
        return out
    item_id, out["sent_date"] = row[0], row[1] or ""
    for position, name, own_file, ir_file in db.execute(
        select(SeriesAShare.position, SeriesACompany.name, SeriesACompany.ir_file_name,
               IrCompany.ir_file_name)
        .join(SeriesACompany, SeriesACompany.id == SeriesAShare.series_a_company_id)
        # IR 기업에 이어진 딜은 그쪽 자료가 나간다(`series_a_rows` 머리말).
        .outerjoin(IrCompany, IrCompany.id == SeriesACompany.ir_company_id)
        .where(SeriesAShare.send_item_id == item_id)
        .order_by(SeriesAShare.position)
    ).all():
        out["items"].append({"position": position,
                             "label": deal_numbers.label(position),
                             "name": name,
                             "has_file": bool((own_file or ir_file or "").strip())})
    return out


def resolve_request_names(db: Session, contact_id: int,
                          raw: str) -> tuple:
    """적어 넣은 것을 기업으로 푼다. **번호도 이름처럼 받는다.**

    투자사는 "기업2, 기업4 주세요" 라고 답한다. 지금까지는 그 번호를 기업명으로
    읽어서 `2` 라는 이름의 요청이 그대로 만들어졌다 — 어느 기업인지 아무도 모르는
    기록이 남고, 자료 전달 문구도 만들 수 없었다.

    번호로 읽는 모양은 `deal_numbers.parse_label` 이 정한다 — `2` · `기업2` ·
    `[기업2]`. 문구가 짚는 글자가 `[기업2]` 라 받아 적는 사람도 그 글자를
    그대로 치고, 옛 문구(`2) …`)를 받은 투자사는 여전히 "2번" 이라고 답한다.

    번호는 **그 담당자에게 마지막으로 보낸 회차**의 자리 번호로 읽는다.
    이름과 섞여 있어도 된다("[기업2], 샘플애그, 4").

    돌려주는 것: (풀린 목록, 못 찾은 번호 목록 — `[기업9]` 모양)
    """
    tokens = [t.strip() for t in raw.replace(",", "\n").splitlines() if t.strip()]
    if not tokens:
        return [], []

    asked = [(t, deal_numbers.parse_label(t)) for t in tokens]
    numbered = {}
    if any(no is not None for _t, no in asked):
        batch = last_batch_items(db, contact_id)
        numbered = {item["position"]: item for item in batch["items"]}

    resolved, unknown = [], []
    for token, no in asked:
        if no is not None:
            item = numbered.get(no)
            if item is None:
                # 없는 번호를 조용히 이름으로 남기면 '3' 이라는 기업이 생긴다.
                # 적어 넣은 글자가 아니라 **문구가 쓰는 모양**으로 되돌려 준다 —
                # `2` 라고 쳤어도 사람이 찾아볼 곳은 문구의 `[기업2]` 다.
                unknown.append(deal_numbers.label(no))
                continue
            resolved.append({"name": item["name"], "company_id": item["company_id"]})
            continue
        company = match_company(db, token)
        resolved.append({"name": token,
                         "company_id": company.id if company else None})

    # 같은 기업을 번호와 이름으로 둘 다 적었을 수 있다.
    seen, unique = set(), []
    for row in resolved:
        key = row["company_id"] or row["name"]
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
    return unique, unknown


def group_by_contact(requests: List[dict]) -> List[dict]:
    """담당자별로 묶는다. 한 사람이 여러 기업을 한꺼번에 요청하는 일이 잦아,
    한 번에 보내야 대화가 자연스럽다."""
    grouped: Dict[int, dict] = {}
    for row in requests:
        item = grouped.setdefault(row["contact_id"], {
            "contact_id": row["contact_id"], "name": row["name"],
            "title": row["title"], "firm": row["firm"],
            "rows": [], "company_ids": [], "missing": [], "no_file": [],
            "series_a": [], "series_a_ids": [],
        })
        item["rows"].append(row)
        if row["company_id"]:
            item["company_ids"].append(row["company_id"])
            if not row["ir_file"]:
                item["no_file"].append(row["company_name"])
        elif row.get("series_a") and row["ir_file"]:
            # Series A 탭에 IR 자료를 적은 기업 — IR 기업처럼 [자료 보내기]에 실린다(0118).
            if row["series_a_id"] not in item["series_a_ids"]:
                item["series_a_ids"].append(row["series_a_id"])
        elif row.get("series_a"):
            # IR 기업 현황에 등록하라고 하지 않는다 — 일부러 따로 둔 기업이다.
            # 자료가 없으면 직접 보내고 [IR 자료 전달 완료]를 누른다(`ir.html` 안내).
            item["series_a"].append(row["company_name"])
        else:
            item["missing"].append(row["company_name"])
    return sorted(grouped.values(), key=lambda g: -len(g["rows"]))


def today_items(db: Session, user: User, today: Optional[date] = None) -> dict:
    """지금 손대야 할 것만. 대시보드와 '오늘 할 일'이 같은 값을 쓴다."""
    today = today or date.today()
    requests = [r for r in request_rows(db, user, today) if r["status"] == "open"]
    meetings = meeting_rows(db, user)
    return {
        "open_requests": requests,
        "overdue_requests": [r for r in requests if r["overdue"]],
        "today_meetings": [m for m in meetings
                           if m["status"] == "scheduled"
                           and m["scheduled_at"] == today.isoformat()],
        "upcoming_meetings": [m for m in meetings
                              if m["status"] == "scheduled"
                              and m["scheduled_at"] > today.isoformat()],
        # 물을 때가 된 결과 문의 — **A7 이 이미 물은 것은 뺀다**(#31). 이 목록이
        # 화면(`/ir`)의 '물어볼 때' · 오늘 할 일의 `미팅 결과 문의` · 결과 문의
        # 알림(`automations/followup_notice`) · 대시보드 수가 함께 읽는 '사람이 물어볼 것' 이다.
        "due_followups": [m for m in meetings
                          if m["followup_due_now"] and not m["auto_asked"]],
        # A7 이 물었고 들은 답을 아직 안 적은 것 — '자동 문의함 M/D' + 답 적는 칸만.
        "asked_followups": [m for m in meetings
                            if m["followup_due_now"] and m["auto_asked"]],
    }


# --- 상태 바꾸기 ------------------------------------------------------------

def deliver(db: Session, request: IrRequest, when: Optional[date] = None) -> IrRequest:
    """요청을 `IR 자료 전달 완료` 로 닫고 **언제**를 적는다 — 날짜와 시각(`HH:MM`, 0137).

    시각은 적는 지금이 그 날짜일 때만 적는다. 지난 날짜를 넘겨받은 길은 그날 몇
    시였는지 모른다 — `00:00` 이나 지금 시각을 붙이면 업무 보고에서 진짜처럼 읽힌다.
    """
    now = clock.now()
    day = (when or date.today()).isoformat()
    request.status = "delivered"
    request.delivered_at = day
    request.delivered_time = now.strftime("%H:%M") if now.date().isoformat() == day else None
    db.flush()
    return request


def close_requests_for(db: Session, job, contact_id: int,
                       when: Optional[date] = None) -> int:
    """IR 자료를 보냈으면 그 요청을 '전달함'(`delivered` · 화면 말 `IR 자료 전달 완료`)으로 닫는다.

    보내고 나서 다시 화면으로 돌아와 버튼을 누르게 하면, 바쁠 때 그 한 번을
    빼먹는다. 그러면 이미 보낸 요청이 계속 '보낼 자료'에 남는다.

    회차에 담긴 기업과 이름이 맞는 열린 요청만 닫는다 — 같은 담당자의
    다른 기업 요청까지 함께 닫으면 안 보낸 것을 보냈다고 적는 셈이다.

    Series A 이상 딜 소싱 기업은 회차의 `series_a_names` 에 이름으로 실린다(0118 —
    `deal_batch_companies` 는 IR 기업만 담는다). 그 이름은 **기업 번호 없이 적힌 요청**
    (`company_id` 가 빈 줄 — Series A 기업을 고른 그 길)에만 맞춘다.

    **닫을 요청이 없던 기업은 전달 완료 요청 줄을 새로 만든다**(12/02 — `record_sent`,
    `RECORD_SENT_USERS` 계정의 잡만).
    카톡으로 요청받고 앱에 [IR 요청] 없이 바로 보내는 일이 잦아(김정훈 계정 9~11월
    45건), 그 건은 딜 진행 관리 · 미팅 요청 확인 · 업무 보고 어디에도 안 섰다.
    """
    from ..models import DealBatch, DealBatchCompany

    if job.batch_id is None:
        return 0
    sent_ids = {
        row.company_id for row in db.execute(
            select(DealBatchCompany).where(DealBatchCompany.batch_id == job.batch_id)
        ).scalars().all()
    }
    batch = db.get(DealBatch, job.batch_id)
    series = {_key(n): n for n in json.loads((batch and batch.series_a_names) or "[]")}
    series_keys = set(series)
    if not sent_ids and not series_keys:
        return 0
    sent_names = {
        c.id: c.name for c in db.execute(
            select(IrCompany).where(IrCompany.id.in_(sent_ids))
        ).scalars().all()
    }
    sent_keys = {_key(n) for n in sent_names.values()}

    closed = 0
    hit_ids, hit_series = set(), set()
    # 김정훈 계정(`RECORD_SENT_USERS`)은 **보내지 않음(dropped)** 줄도 닫는다 — 실제로 나갔으니
    # 전달이 사실이고, 그대로 두면 그 뒤 보낸 자료가 어디에도 안 남는다(12/02 리뷰).
    closable = ("open", "dropped") if job.user_id in RECORD_SENT_USERS else ("open",)
    for row in db.execute(
        select(IrRequest).where(IrRequest.contact_id == contact_id,
                                IrRequest.status.in_(closable))
    ).scalars().all():
        key = _key(row.company_name)
        matched = (row.company_id in sent_ids or key in sent_keys
                   or (not row.company_id and key in series_keys))
        if matched:
            deliver(db, row, when)
            closed += 1
            hit_ids |= {cid for cid, n in sent_names.items()
                        if cid == row.company_id or _key(n) == key}
            if not row.company_id and key in series_keys:
                hit_series.add(key)
    if job.user_id not in RECORD_SENT_USERS:
        return closed
    day = (when or date.today()).isoformat()
    for cid, name in sent_names.items():
        if cid not in hit_ids:
            record_sent(db, job.user_id, contact_id, cid, name, day)
    for key in series_keys - hit_series:
        record_sent(db, job.user_id, contact_id, None, series[key], day)
    return closed


#: 요청 줄 없이 나간 IR 자료로 만든 요청 줄의 비고(`record_sent`).
SENT_WITHOUT_REQUEST = "요청 기록 없이 발송"

#: `record_sent` 를 하는 계정(잡의 `user_id`) — 사용자 결정 12/02: "다른 사람은 제외하고
#: 김정훈 기준으로". 다른 팀원 계정의 딜 진행 관리 · 업무 보고 수는 그대로 둔다.
RECORD_SENT_USERS = frozenset({1})


def record_sent(db: Session, user_id: int, contact_id: int, company_id: Optional[int],
                company_name: str, day: str) -> Optional[IrRequest]:
    """요청 줄 없이 보낸 IR 자료 → 전달 완료 요청 줄 하나. 겹치면 안 만든다.

    요청일은 보낸 날이다 — 카톡으로 요청받은 날을 앱은 모른다. 같은 사람(투자사+이름 —
    팀원 명단에 따로 있는 줄 포함) · 같은 기업(번호 또는 이름 — 닫기와 같은 맞춤)의 줄 중
      · 그날 전달된 줄이 있으면(다시 보냄 · 메일과 카톡 둘 다)
      · 그날까지 받은 **요청받음** 줄이 다른 줄(팀원 명단)에 열려 있으면 — 겹친 줄을
        만들지 않고 그 팀원 화면에 '요청 받음' 으로 남은 줄을 사람이 고친다
    그대로 둔다.
    """
    from .ir_no_meeting import _person      # 그 모듈이 이 모듈을 읽는다 — 순환을 피한다

    contact = db.get(VcContact, contact_id)
    ids = [contact_id]
    if contact is not None and _person(contact)[0] != "#":
        me = _person(contact)
        bare = re.sub(r"\s+", "", contact.name or "")
        ids = list({contact_id} | {c.id for c in db.execute(
            select(VcContact).where(func.replace(VcContact.name, " ", "") == bare)
        ).scalars().all() if _person(c) == me})
    key = _key(company_name)
    for row in db.execute(select(IrRequest).where(IrRequest.contact_id.in_(ids))).scalars().all():
        if not ((company_id and row.company_id == company_id) or _key(row.company_name) == key):
            continue
        if row.status in SENT_STATUSES and (row.delivered_at or "")[:10] == day:
            return None
        if row.status == "open" and (row.requested_at or "")[:10] <= day:
            return None
    row = IrRequest(user_id=user_id, contact_id=contact_id, company_id=company_id,
                    company_name=company_name, requested_at=day, status="open",
                    note=SENT_WITHOUT_REQUEST)
    db.add(row)
    deliver(db, row, date.fromisoformat(day))
    return row


# 결과를 물어볼 필요가 없는 결말. **거절당한 곳에 "그 뒤 어떻게 되셨나요" 를
# 묻는 것은 실례다.** 이미 답을 받았으므로 물어볼 것이 남아 있지 않다.
# 보류는 뺀다 — 다시 살아날 수 있어 물어볼 값어치가 있다.
NO_FOLLOWUP_OUTCOMES = {"pass"}


def needs_followup(meeting: Meeting) -> bool:
    """이 미팅에 결과를 물어봐야 하는가."""
    return (meeting.status == "done"
            and not meeting.followup_done
            and (meeting.outcome or "") not in NO_FOLLOWUP_OUTCOMES)


def set_outcome(meeting: Meeting, value: Optional[str]) -> None:
    """미팅 결과만 고친다(#176 — 딜 진행 관리 › 미팅 후기의 `결과` 칸).

    결과 문의를 했다는 기록(`followup_done`)은 **건드리지 않는다** — 결과만 바로잡을
    길이 없어, 고치려면 [물어봤음] 을 눌러 문의까지 닫아야 했다. 보기 이름
    (`투자 보류`)도 코드(`hold`)도 받고, 비우면 `결과 미정` 이다. 그 밖의 말은 받지
    않는다(`ValueError`) — 같은 뜻이 여러 말로 갈리면 업무 보고의 결과 수가 갈린다.

    끝난 미팅에 물을 날이 없으면(거절로 마쳐 안 잡혔다) 완료 처리와 같은 규칙으로 잡는다
    — 안 잡으면 그 미팅은 결과 문의 목록에 영영 안 뜬다.
    """
    text = (value or "").strip()
    key = text if text in OUTCOMES else next(
        (k for k, label in OUTCOMES.items() if label == text), None)
    if text and key is None:
        raise ValueError("미팅 결과는 " + " · ".join(OUTCOME_CHOICES.values())
                         + " 중에서 고르거나 비워 주세요")
    meeting.outcome = key
    if (meeting.status == "done" and not meeting.followup_due
            and (key or "") not in NO_FOLLOWUP_OUTCOMES):
        done_on = _as_date(meeting.done_at) or date.today()
        meeting.followup_due = followup_date(done_on).isoformat()


def complete_meeting(db: Session, meeting: Meeting, outcome: str = "",
                     when: Optional[date] = None) -> Meeting:
    """미팅 완료. 결말에 따라 **열흘 뒤 결과를 물을 날**을 함께 잡는다.

    거절로 끝났으면 잡지 않는다 — 물어볼 것이 남아 있지 않다.
    """
    done_on = when or date.today()
    meeting.status = "done"
    meeting.done_at = done_on.isoformat()
    if outcome in OUTCOMES:
        meeting.outcome = outcome
    if (meeting.outcome or "") in NO_FOLLOWUP_OUTCOMES:
        meeting.followup_due = None
    else:
        meeting.followup_due = followup_date(done_on).isoformat()
    meeting.followup_done = 0
    db.flush()
    return meeting
