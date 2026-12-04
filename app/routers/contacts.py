"""내 투자사 — 담당자 CRUD · 활동 이력 · 방 연결 확인 (ROADMAP 2.2/2.5, FEATURE_SPEC §3).

표에 보이는 '최근 딜소개'와 '반응'은 **저장하지 않고 조회 시 집계**한다(DATA_MODEL §2.4).
수기로 관리하면 실제 발송 이력과 어긋나는 순간 신뢰를 잃기 때문이다. 126행 화면에서
N+1 쿼리가 나지 않도록 담당자 전체를 한 번에 모아 파이썬에서 묶는다.

RBAC: 조회·수정 모두 **자기 담당분**이다(``VcContact.user_id == 현재 사용자``).
관리자만 팀 전체를 보고 고친다 — 그 판정은 ``deps.may_manage_team_contacts`` 한
곳에 있고, 표(`contact_rows`)와 한 줄 고치기(`_owned`)가 같은 것을 읽는다.
두 쪽이 각자 판정하던 동안은 관리자 화면에 뜬 줄을 눌러도 404 가 났다.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .. import clock
from ..clock import stamp_text
from ..db import get_db
from ..deps import (can_open, doer, get_current_user, may_manage_team_contacts,
                    no_send_as_member, require_admin)
from ..models import (AutomationSend, ContactActivity, ContactCard, ContactColumn, DealFollowup,
                      IrCompany, IrRequest,
                      Meeting, SendItem, SendJob, SenderRoom, SendSequence,
                      SourcingContact, User, VcContact)
from ..services import (company_sync, contact_card, contact_columns, deal_stage, firm_type, investor_firms,
                        ir_readonly, last_activity, manual_send, meeting_kind, memo_intro,
                        room_joined,
                        room_name, series_a_share, series_stage, sheet_import, sheet_owner,
                        secret_box, sourcing_msg, sourcing_sync, vc_room_search)
from ..services.room_name import DEFAULT_SUFFIX, build_room_name
from .sourcing import requested_sort

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/contacts", tags=["contacts"])

# 반응(IR 요청·미팅) 집계 창 — FEATURE_SPEC §3 표 정의.
REACTION_WINDOW_DAYS = 90

ROOM_BADGES = {
    "verified": ("ok", "● 확인 완료"),
    "unverified": ("wait", "○ 확인 전"),
    "not_found": ("warn", "⚠ 연결 실패"),
    "ambiguous": ("warn", "⚠ 복수 매칭"),
}
# 상태 값·이름은 **발송 대상 판정과 같은 곳**에 있다(`sheet_owner`). 판정이
# 이 값 하나를 보고 발송에서 빼므로, 이름만 여기 따로 두면 말이 바뀌는 날
# 화면과 발송이 서로 다른 것을 가리킨다.
STATUS_LABELS = sheet_owner.STATUS_LABELS


def _room_cell(c: VcContact) -> Dict[str, str]:
    """표의 `카톡방` 칸에 서는 값 — 갈래 · 글자 · 색.

    **표를 그릴 때와 칸 하나를 고친 뒤의 응답이 같은 이것을 쓴다.** 참여여부를
    `X` 로 고치면 `확인됨` 이 풀리는데(`services/room_joined`), 응답에 이 칸이
    안 실려 오면 화면은 새로고침 전까지 옛 `확인됨` 을 그대로 보여 준다 — 두
    칸을 맞춘 것이 화면에서는 안 맞은 것처럼 보인다.

    갈래는 **발송 준비 관점**이다(`dashboard._room_state`). 대시보드가 그
    갈래로 세고 그 갈래로 링크를 걸므로, 표도 같은 갈래를 실어야 눌러 왔을 때
    수가 맞는다. **말을 여기 다시 적지 않는다.**
    """
    # services → routers 는 없는 방향이라 순환이 아니다(`contact_rows` 와 같다).
    from ..services import dashboard

    state = dashboard._room_state(c)
    label, css = dashboard.ROOM_LABELS[state]
    return {"send_state": state, "send_label": label, "send_class": css}


# ── 조회 모델 (SSR 표 + 상세 패널 공용) ─────────────────────────────────────

def _split_csv(value: Optional[str]) -> List[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def _activity_date(act: ContactActivity) -> Optional[str]:
    """활동의 대표 날짜. 날짜가 없으면 월의 1일로 근사한다(정렬·창 계산용)."""
    if act.happened_at:
        return act.happened_at
    if act.month:
        return f"{act.month}-01"
    return None


def _recency_bucket(last: Optional[str], today: date) -> str:
    if not last:
        return "없음"
    try:
        days = (today - date.fromisoformat(last[:10])).days
    except ValueError:
        return "없음"
    if days <= 7:
        return "7일 내"
    if days <= 30:
        return "30일 내"
    return "30일 초과"


# 시트에서 직접 넣지 않고 화면에서 추가한 담당자
MANUAL_SHEET = "직접 추가"


def _sheet_labels(value: Optional[str]) -> List[str]:
    """이 담당자가 어느 명단에서 왔는가.

    한 사람이 여러 명단에 겹쳐 있다(실제로 126명이 딜소개현황과 신규 명단에
    함께 들어 있다). 그래서 하나가 아니라 목록이다.
    """
    labels = [x.strip() for x in (value or "").split(",") if x.strip()]
    return labels or [MANUAL_SHEET]


# 명단별 탭은 `sheet_owner.sheet_rows()` 하나가 만든다.
#
# 여기에도 같은 것을 세는 `sheet_tabs()` 가 있었다. 아무도 부르지 않는데(화면은
# `sheet_rows` 를 쓴다) 남아 있어서, 명단에 조건이 하나 붙을 때마다 "여기도
# 고쳐야 하나" 를 매번 따져야 했다. 같은 것을 두 벌로 세는 코드가 곧 투자사
# 관리 현황 117명 · 대시보드 123명 같은 사고를 부른다 — 지운다.


def contact_rows(db: Session, user: User, team_wide: bool = False,
                 include_hidden: bool = False) -> List[dict]:
    """표 한 행 = 담당자 1명 + 집계값. (FEATURE_SPEC §3 7컬럼)

    `team_wide` 는 관리자 전용이다. 관리자는 직접 보내지 않지만 **누가 어떤
    투자사를 맡고 있는지** 알아야 팀이 굴러간다. 여기 뜨는 줄은 그대로 고칠 수도
    있다 — 누가 열리는지는 `_owned` 와 **같은 판정**(`may_manage_team_contacts`)
    을 읽는다. 발송 대상 고르기는 여전히 본인 담당분만이다 — 남의 담당에 실수로
    나가면 안 된다.

    `include_hidden` 은 **투자사 관리 현황 화면 하나만** 쓴다. 감춘 명단도 그
    탭에서는 그대로 보여야 하기 때문이다(감추기는 지우기가 아니다). 그 외에는
    기본값 그대로 두어야 한다 — 여기서 새는 순간 세는 곳마다 수가 갈린다.
    """
    # 누구를 세는지는 **여기서 정하지 않는다.** 딜 제안 관리가 같은 것을 두고
    # 자기 질의를 따로 들고 있어서 두 화면의 수가 갈렸다 — 이제 둘 다
    # `sheet_owner.managed()` 를 지난다(그쪽은 명단·연결 두 문을 더 얹는다).
    #
    # 방 상태 갈래도 마찬가지다. 대시보드가 `_room_state` 로 세고 그 갈래로
    # 링크를 거는데 표가 다른 갈래를 실으면, 눌러 온 화면의 줄 수가 안 맞는다
    # — 줄마다 `_room_cell` 이 그 갈래를 꺼낸다.

    contacts = sheet_owner.managed(db, user, team_wide=team_wide,
                                   include_hidden=include_hidden)
    if not contacts:
        return []
    ids = [c.id for c in contacts]
    # 명함이 붙은 줄 — 한 번에 구한다(이미지 바이트는 읽지 않는다).
    card_have = contact_card.card_ids(db, ids)

    # 발송 이력(성공 건)에서 담당자별 마지막 딜소개 시각.
    sent_map: Dict[int, str] = {}
    for contact_id, last_at in db.execute(
        select(SendItem.contact_id, func.max(SendItem.sent_at))
        .join(SendJob, SendJob.id == SendItem.job_id)
        .where(SendJob.kind == "deal_intro", SendItem.status == "sent",
               SendItem.contact_id.in_(ids))
        .group_by(SendItem.contact_id)
    ).all():
        if last_at:
            sent_map[contact_id] = last_at[:10]

    acts_map: Dict[int, List[ContactActivity]] = {cid: [] for cid in ids}
    for act in db.execute(
        select(ContactActivity).where(ContactActivity.contact_id.in_(ids))
    ).scalars().all():
        acts_map[act.contact_id].append(act)

    today = date.today()
    cutoff = (today - timedelta(days=REACTION_WINDOW_DAYS)).isoformat()

    owners = {
        u.id: u.name for u in db.execute(
            select(User).where(User.id.in_({c.user_id for c in contacts}))
        ).scalars().all()
    }

    # 진행 단계는 행마다 묻지 않고 한 번에 구한다 — 300명이면 질의가 1,200번 나간다.
    stages_by_contact = deal_stage.of_many(db, [c.id for c in contacts])
    # 마지막 일도 같은 이유로 한 번에. **단계와 다른 질문에 답하는 값**이다 —
    # 단계는 어디까지 갔나(사다리 꼭대기), 이쪽은 마지막으로 무엇을 했나.
    # 세는 자리는 `services/last_activity` 한 곳이고, 엑셀도 여기서 나온 줄을
    # 그대로 쓴다(`routers/data_io._contact_row`).
    last_acts = last_activity.of_many(db, [c.id for c in contacts])
    # `딜 소싱` · `참여 요청일` 두 칸 — **저장된 값이 아니라 이어진 소싱 줄들**
    # (갈래마다 한 줄)에서 읽는다(`services/sourcing_sync.py`). 딜 소싱 화면에서
    # 참여를 바꾸면 여기도 그대로다. 줄마다 묻지 않고 한 번에(두 칸이 질의 하나).
    sourcing_linked = sourcing_sync.linked_all(db, ids)
    # `챗GPT 조사 소유펀드` · `펀드 종류` · `소분류` — **회사 단위 값**이라 줄에 저장돼
    # 있지 않다. 회사명에서 열쇠를 지어 회사 표에서 읽는다(`services/investor_firms.py`).
    funds = investor_firms.funds_map(db)
    fund_types = investor_firms.funds_map(db, "fund_types")
    sub_sectors = investor_firms.funds_map(db, "sub_sectors")

    rows = []
    for c in contacts:
        acts = acts_map.get(c.id, [])
        deal_dates = [d for d in (_activity_date(a) for a in acts
                                  if a.kind == "deal_intro") if d]
        if c.id in sent_map:
            deal_dates.append(sent_map[c.id])
        last_deal = max(deal_dates) if deal_dates else None
        last_round = next(
            (a for a in acts
             if a.kind == "deal_intro" and _activity_date(a) == last_deal), None
        )
        last_deal_note = _round_label(last_round) if last_round else ""

        ir_recent = sum(1 for a in acts if a.kind == "ir_request"
                        and (_activity_date(a) or "") >= cutoff)
        # **미팅으로 세는 것은 실제로 만난 줄뿐**이다(`meeting_kind.MET`).
        # 예전에는 `미팅` 글자가 든 머리글에서 온 줄을 전부 셌다 — 미팅을
        # 청하기만 한 줄이 `미팅(누적)` 에 들어가, 만난 적 없는 담당자가
        # 엑셀에도 화면에도 미팅한 사람으로 나갔다(고객사가 짚은 자리).
        #
        # 세는 갈래를 여기 적지 않는 이유: 화면 표와 엑셀이 **이 함수 하나**를
        # 쓰고(`routers/data_io._contact_row`), 그 갈래를 아는 곳은
        # `services/meeting_kind` 한 곳이다.
        meet_recent = sum(1 for a in acts if a.kind in meeting_kind.MET
                          and (_activity_date(a) or "") >= cutoff)
        ir_total = sum(1 for a in acts if a.kind == "ir_request")
        meet_total = sum(1 for a in acts if a.kind in meeting_kind.MET)

        room_state = c.room_verified if c.kakao_room_name else "not_found"
        room_class, room_label = ROOM_BADGES.get(room_state, ROOM_BADGES["unverified"])
        if not c.kakao_room_name:
            room_class, room_label = "warn", "⚠ 미등록"
        # 표에 세우고 거르는 값은 **발송 준비 관점의 갈래**다
        # (`dashboard._room_state`). 위의 `room_label` 과 갈래가 다르다 —
        # 저쪽은 방 이름을 찾았는지만 보고, 이쪽은 채널이 카톡인지까지 본다
        # (메일 채널·채널 불가 투자사는 방이 없어도 '미등록' 이 아니다).
        # 칸 하나를 고친 뒤의 응답도 같은 것을 싣는다(`_room_cell`).
        room_cell = _room_cell(c)

        last_act = last_acts.get(c.id)

        rows.append({
            "id": c.id,
            "owner": owners.get(c.user_id, ""),
            "is_mine": c.user_id == user.id,
            "connect_stage": c.connect_stage,
            "sheets": _sheet_labels(c.source_sheet),
            "assignee": (c.assignee_name or "").strip(),
            "firm_type": c.firm_type or "unknown",
            "firm_type_label": firm_type.label(c.firm_type),
            "connect_label": sheet_import.CONNECT_LABELS.get(c.connect_stage, c.connect_stage),
            "department": c.department or "",
            "phone": c.phone or "",
            "email": c.email or "",
            "name": c.name,
            "has_card": c.id in card_have,
            "title": c.title or "",
            "firm": c.firm or "",
            "group_name": c.group_name or "",
            "channel_kakao": c.channel_kakao,
            "channel_email": c.channel_email,
            "channel_sms": c.channel_sms,
            # 대시보드의 '메일 채널 3' · '채널 불가 투자사 6' 에서 눌러 오는 자리다.
            # 세는 것만 보여주고 갈 곳이 없으면, 그 6명이 누구인지 알 수 없다.
            "channel_label": ("카톡" if c.channel_kakao else
                              "메일" if c.channel_email else
                              "문자" if c.channel_sms else "미지정"),
            "room_name": c.kakao_room_name or "",
            "room_verified": room_state,
            "room_class": room_class,
            "room_label": room_label,
            # 대시보드의 `방 미등록 6` · `채널 불가 투자사 6` 에서 눌러 오는 자리.
            "send_state": room_cell["send_state"],
            "send_label": room_cell["send_label"],
            "send_class": room_cell["send_class"],
            "invited_status": c.invited_status or "",
            "stages": _split_csv(c.stages),
            "sectors": _split_csv(c.sectors),
            "round_size": c.round_size or "",
            # 회사 단위 값(#1) — 같은 회사의 줄은 늘 같은 값이다. 열쇠도 싣는다:
            # 표에서 한 줄을 고치면 같은 열쇠의 다른 줄도 그 자리에서 바뀐다
            # (`static/js/contacts.js` 의 `syncFirmFunds`).
            "firm_key": investor_firms.firm_key(c.firm),
            "owned_funds": funds.get(investor_firms.firm_key(c.firm), ""),
            # `챗GPT 조사 소유펀드` 필터가 세는 펀드 이름들 — 템플릿이 `|` 로 이어 행에 싣는다.
            "owned_fund_list": investor_firms.split_funds(
                funds.get(investor_firms.firm_key(c.firm))),
            # 같은 길의 회사 단위 칸 둘 — 값과 필터 값(`FIRM_LISTS`).
            "fund_types": fund_types.get(investor_firms.firm_key(c.firm), ""),
            "fund_type_list": investor_firms.split_funds(
                fund_types.get(investor_firms.firm_key(c.firm))),
            "sub_sectors": sub_sectors.get(investor_firms.firm_key(c.firm), ""),
            "sub_sector_list": investor_firms.split_funds(
                sub_sectors.get(investor_firms.firm_key(c.firm))),
            # 시트에 있는데 그동안 화면·엑셀 어디에도 안 나오던 값들.
            "office_phone": c.office_phone or "",
            "office_fax": c.office_fax or "",
            "address": c.address or "",
            "card_registered_at": c.card_registered_at or "",
            "interest_level": c.interest_level or "",
            # 시트에만 있고 앱에는 칸이 없어 버려지던 둘.
            "sourcing_note": c.sourcing_note or "",
            "tips_note": c.tips_note or "",
            "kakao_joined": c.kakao_joined or "",
            # `딜 소싱`(갈래마다 딱지) · `참여 요청일`(읽기만 — #28) — `_sourcing_cells`.
            **_sourcing_cells(sourcing_linked.get(c.id, {})),
            # 이 명단에만 있는 칸들(스타트업 명단의 `사업분야 대분류` 등)과
            # 달마다 늘어나는 칸의 값. 화면은 배치가 정해 준 키로 꺼내 쓴다.
            "notes": contact_columns.load_notes(c.notes),
            # 이 줄만 감췄는가. 표에서 빼고, 발송 대상에서도 뺀다.
            "is_hidden": bool(c.is_hidden),
            # 투자사 대표님 — 이름 옆 [대표] 배지 · `투자사 대표` 칸(0139).
            "is_firm_ceo": bool(c.is_firm_ceo),
            "last_deal": last_deal,
            "last_deal_label": _date_label(last_deal, last_round),
            "last_deal_note": last_deal_note or "",
            "last_deal_full": (last_round.content if last_round else ""),
            "recency": _recency_bucket(last_deal, today),
            # ── 마지막 일 ──────────────────────────────────────────────
            # `last_deal` 계열과 **다른 값**이다. 저쪽은 딜소개만 보고,
            # 이쪽은 IR 요청·전달·미팅까지 함께 본다 — 칸 이름이 `마지막 일`
            # 이라 딜소개만 보면 IR 을 요청한 그 다음 날에도 지난달 딜소개를
            # 보여 주게 된다(화면이 낡은 값을 말하는 것, 지금 고치는 그 버그다).
            # 날짜 그대로. `last_deal` 과 같은 결이라 정렬·집계가 붙을 자리다.
            "last_act": (last_act.day if last_act else ""),
            # 화면 칸과 엑셀 한 칸이 **이 값 하나**를 쓴다 —
            # `09/16 (9월 3주차) 딜소개`. 회차명을 만드는 곳은
            # `cadence.batch_title` 하나다(주차는 1~7일이 1주차,
            # `sheet_import.week_of_month`).
            "last_act_text": (last_act.text if last_act else ""),
            # 말풍선. 마지막 일이 그 딜소개면 회차 내용까지 붙는다.
            "last_act_full": _last_act_full(last_act, last_deal, last_deal_note),
            "ir_recent": ir_recent,
            "meet_recent": meet_recent,
            "ir_total": ir_total,
            "meet_total": meet_total,
            # 대시보드의 "반응"과 같은 기준(전체 기간)이어야 눌러 왔을 때 수가 맞는다.
            "reaction_tags": _reaction_tags(ir_total, meet_total),
            "deal_stage": stages_by_contact.get(c.id, deal_stage.NONE),
            "deal_stage_label": deal_stage.label(stages_by_contact.get(c.id, deal_stage.NONE)),
            "deal_stage_cls": deal_stage.CLASSES[stages_by_contact.get(c.id, deal_stage.NONE)],
            "status": c.status,
            "status_label": STATUS_LABELS.get(c.status, c.status),
            "memo": c.memo or "",
            "channel_tags": _channel_tags(c),
            # 이 줄을 **마지막으로 고친 시각**. 앱이 적는 값이라 사람이 만질
            # 칸이 없다(`models.TimestampMixin.updated_at` 의 `onupdate`).
            # 스타트업 표의 `수정한 날짜` 칸이 읽는다
            # (`services/contact_columns.STARTUP_LAYOUT` — `source="stamp"`).
            #
            # 화면 꼴로 줄이는 자리는 **여기 한 곳**이다(`clock.stamp_text`).
            # 화면에서 잘라 쓰면 표와 PATCH 응답이 각자 자르게 되고, 그중
            # 하나만 고쳐지는 날 같은 값이 두 꼴로 보인다. IR 기업 현황의
            # 같은 칸이 먼저 그렇게 섰다(#200 · `routers/companies.py`).
            "updated_at": stamp_text(c.updated_at),
            # **한 번도 안 고친 줄**은 만든 시각이 그대로 `updated_at` 이다.
            # 아무 표시 없이 보이면 "이때 누가 고쳤구나" 로 읽히는데 사실은
            # 아무도 안 고친 줄이다. 화면이 옅게 적고 짚어서 말해 준다 —
            # 값을 비우지는 않는다(빈 칸은 '못 읽었다' 로도 읽힌다).
            "updated_never": stamp_text(c.updated_at) == stamp_text(c.created_at),
            # 이어 둔 IR 기업 — 스타트업 표의 읽기 전용 IR 칸이 이 번호로 값을 찾는다(#85).
            "ir_company_id": c.ir_company_id,
        })
    return rows


def _last_act_full(last_act, last_deal: Optional[str], note: str) -> str:
    """말풍선에 띄울 긴 말. 마지막 일이 **그 딜소개**면 회차 내용을 덧붙인다.

    회차 내용(`7개사 · …`)은 칸에 넣기에는 길고, 넣으면 IR·미팅 줄에는 붙일
    것이 없어 칸 폭만 비워 둔다. 대신 말풍선에서 한 번에 보여 준다.
    """
    if last_act is None:
        return ""
    if last_act.kind == last_activity.DEAL and last_act.day == last_deal and note:
        return f"{last_act.text} · {note}"
    return last_act.text


def _date_label(last_deal: Optional[str], round_: Optional[ContactActivity]) -> str:
    """`08.19(수)` — 요일까지 보여야 '셋째주 수요일' 운영 리듬과 대조된다."""
    if not last_deal:
        return "-"
    weekday = (round_.weekday if round_ else None) or sheet_import.weekday_of(last_deal)
    return f"{last_deal[5:7]}.{last_deal[8:10]}" + (f"({weekday})" if weekday else "")


def _round_label(act: ContactActivity) -> str:
    """`7개사 · 샘플애그, 샘플메디 …` — 몇 개사를 보냈는지가 먼저 보여야 한다."""
    names = act.companies
    count = act.company_count or len(names) or None
    head = f"{count}개사" if count else ""
    if names:
        shown = ", ".join(names[:3]) + (f" 외 {len(names) - 3}" if len(names) > 3 else "")
        return f"{head} · {shown}" if head else shown
    return head or act.content


def _reaction_tags(ir_count: int, meet_count: int) -> List[str]:
    """반응이 있었는가. **기간을 자르지 않는다**.

    예전엔 최근 N일만 봤는데, N+1일째가 되면 태그가 조용히 사라졌다.
    화면만 보고는 왜 없어졌는지 알 수 없고, 대시보드에서 눌러 온 목록과도
    수가 어긋난다. 반응은 한 번 오면 없어지는 것이 아니다.
    """
    tags = []
    if ir_count:
        tags.append("IR 있음")
    if meet_count:
        tags.append("미팅 있음")
    return tags or ["반응 없음"]


def _channel_tags(c: VcContact) -> List[str]:
    tags = []
    if c.channel_kakao:
        tags.append("카톡")
    if c.channel_email:
        tags.append("메일")
    if c.channel_sms:
        tags.append("문자")
    return tags


def _owned(db: Session, contact_id: int, user: User) -> VcContact:
    """이 사람이 손대도 되는 담당자 줄만 돌려준다.

    **표에 보이는 줄과 같은 판정이다** — 둘 다 `may_manage_team_contacts` 를
    읽는다(`contact_rows` 의 `team_wide`). 여기서만 따로 `user_id != user.id`
    를 보고 있었던 탓에, 관리자 화면에 팀 전체가 떠 있는데 그 줄을 눌러 고치면
    404 가 났다 — 보이는데 못 고치는 상태였다. 관리자에게 왜 여는지는
    `deps.may_manage_team_contacts` 에.
    """
    contact = db.get(VcContact, contact_id)
    if contact is None or not (contact.user_id == user.id
                               or may_manage_team_contacts(user)):
        # 남의 담당자는 '없는 것'으로 답한다(존재 여부도 흘리지 않는다).
        raise HTTPException(status_code=404, detail="심사역을 찾을 수 없습니다")
    return contact


# ── 스키마 ──────────────────────────────────────────────────────────────────

class ContactIn(BaseModel):
    # 표에서 칸 하나만 눌러 고치는 일이 잦다(메모·카톡방 이름). 그때 이름까지
    # 같이 보내라고 하면 칸 하나 고치는 데 이름이 필요해진다 — 만들 때만 필수다.
    name: Optional[str] = None
    title: Optional[str] = None
    firm: Optional[str] = None
    group_name: Optional[str] = None
    kakao_room_name: Optional[str] = None
    invited_status: Optional[str] = None
    channel_kakao: Optional[int] = None
    channel_email: Optional[int] = None
    channel_sms: Optional[int] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    stages: Optional[str] = None
    sectors: Optional[str] = None
    round_size: Optional[str] = None
    # `챗GPT 조사 소유펀드` · `펀드 종류` · `소분류` — **이 줄에 저장되지 않는다.**
    # 이 줄의 회사(`firm`)의 값을 고친다 — 같은 회사의 다른 사람 줄에도 같은 값이
    # 선다(`services/investor_firms.set_funds`). None 은 '안 바꿈' 이다.
    owned_funds: Optional[str] = None
    fund_types: Optional[str] = None
    sub_sectors: Optional[str] = None
    status: Optional[str] = None
    memo: Optional[str] = None
    # 시트에 있던 값들 — 화면에서도 보고 고칠 수 있어야 한다.
    assignee_name: Optional[str] = None
    department: Optional[str] = None
    office_phone: Optional[str] = None
    office_fax: Optional[str] = None
    address: Optional[str] = None
    card_registered_at: Optional[str] = None
    interest_level: Optional[str] = None
    kakao_joined: Optional[str] = None
    sourcing_note: Optional[str] = None
    tips_note: Optional[str] = None
    # 연결 단계(미착수 → 진행 중 → 연결 완료 / 참여 안 함 / 방 나감).
    #
    # 그동안 이 값은 **어디서도 못 고쳤다** — 임포트와 '방 이름 지우기' 만
    # 바꿨다. 그래서 카톡방을 나가신 분을 `방 나감` 으로 표시할 길이 없었다.
    # 값은 `sheet_import.CONNECT_LABELS` 의 **키**다(라벨이 아니다) — 라벨은
    # 화면 글자라 바뀌면 저장이 조용히 어긋난다.
    connect_stage: Optional[str] = None
    # 이 명단에만 있는 칸 + 달마다 늘어나는 칸. {"칸키": "내용"}
    #
    # 칸 하나마다 스키마·저장 목록·되읽기 응답·화면 네 곳에 이름을 적어 두던
    # 방식을 여기서 끊는다. 그렇게 두면 네 곳 중 하나만 빠져도 증상이 조용하다 —
    # PATCH 는 200 을 주는데 아무것도 안 들어가거나, 저장은 되는데 다시 열면
    # 빈칸이다(실제로 `kakao_joined` 가 그랬다). 묶음으로 받으면 칸이 늘어도
    # 네 곳을 다시 맞출 일이 없다.
    notes: Optional[Dict[str, str]] = None
    # 이 줄만 표에서 감출까(1) 다시 보일까(0).
    is_hidden: Optional[int] = None
    # 투자사 대표님인가 — 표의 `투자사 대표` 칸은 `O` · `X` 로 고른다(1 · 0 도 받는다).
    is_firm_ceo: Optional[int] = None

    @field_validator("is_firm_ceo", mode="before")
    @classmethod
    def _ox(cls, v):
        if v is None or isinstance(v, (bool, int)):
            return v
        s = str(v).strip().upper()
        if s in ("O", "1"):
            return 1
        if s in ("X", "0", ""):
            return 0
        raise ValueError("투자사 대표는 O 또는 X 로 고르세요")
    # `딜 소싱` 칸 — 고른 갈래를 `Series A, M&A` 처럼(빈 글자 = 모두 풂). **이 줄에
    # 저장되지 않는다** — 고른 갈래는 딜 소싱 줄을 잇거나 만들고, 푼 갈래는 그 줄을
    # `불참여` 로 둔다(`services/sourcing_sync.apply_branches`). 안 보내면(None) 그대로.
    sourcing_branches: Optional[str] = None
    # 예전 `Series A 딜 소싱` 칸 — `O` · `X` · 빈칸, 시리즈 A 갈래 하나만
    # (`sourcing_sync.set_mark`). 스크립트 · 옛 화면이 보내는 값이라 그대로 받는다.
    # 빈칸은 '바꾸지 않음' 이다(이어진 줄이 있으면 막는다 — 빠지는 것은 X).
    sourcing_join: Optional[str] = None
    # **새 줄을 어느 명단에 넣을까.** 만들 때만 읽는다(`create_contact`).
    #
    # 화면이 지금 보고 있는 탭을 그대로 보낸다. 안 보내면 그 줄은 `직접 추가`
    # 로 들어가는데, 명단별 탭은 `source_sheet` 로 갈리므로(`routers/pages.py`
    # 의 `list_page`) **방금 넣은 줄이 지금 보던 화면에 안 뜬다.** 투자사
    # 관리 현황에는 `전체` 탭이 있어 거기서는 보였지만, 그 탭이 없는 화면
    # (스타트업)에서는 어느 탭에도 안 뜬다 — 넣어 놓고도 안 들어간 줄 안다.
    #
    # 고칠 때(PATCH)는 읽지 않는다. 명단을 옮기는 일은 [이관] 하나다
    # (`sheet_owner.move_to`) — 옛 명단에서 뺄지 말지 같은 판단이 거기 있고,
    # 여기서 또 적으면 두 벌이 된다.
    sheet: Optional[str] = None


class VerifyRequest(BaseModel):
    contact_ids: Optional[List[int]] = None


# ── 방 연결 확인 (ROADMAP 2.5) ──────────────────────────────────────────────
# 라우트 순서 주의: "/verify-rooms" 가 "/{contact_id}"(int) 보다 먼저 등록돼야 한다.

@router.post("/verify-rooms", dependencies=[Depends(no_send_as_member)])
def verify_rooms(
    req: VerifyRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """[방 연결 확인] — 방 이름 대조 잡을 큐에 넣는다.

    카톡방 제목이 실제와 한 글자라도 다르면 발송이 통째로 skip 되므로, 실운영 전
    126명을 한 번에 대조해야 한다. 확인은 **발송과 같은 큐**를 타되 잡 종류로 갈린다
    (kind=verify_room) — 에이전트는 이 잡에서 방을 열지도, 문구를 보내지도 않는다.

    찾는 순서는 **적어 둔 카톡방 이름 → 이름+직급 → 이름**이다(11/12). 방 이름이
    적힌 줄은 그 이름 그대로 대조하고, 못 찾으면 같은 건이 이름으로 한 번 더 찾는다.
    방 이름이 **빈** 투자사 줄은 처음부터 이름으로 찾는다 — 예전에는 싣지도 않아서
    명단 전체가 방 이름이 없는 계정은 잡이 서지 않았다(`services/vc_room_search`).
    """
    query = select(VcContact).where(VcContact.user_id == user.id)
    if req.contact_ids:
        query = query.where(VcContact.id.in_(req.contact_ids))
    # 투자사로 세지 않는 명단·감춘 줄은 방을 확인할 이유가 없다. 확인해 두면
    # `연결 완료` 가 붙고, 그 순간 딜소개 발송 대상 목록에 함께 뜬다.
    #
    # **단, 좌측 [스타트업] 명단의 줄은 확인한다** — 거기에도 이제 각자 안내
    # 카톡을 보낸다(`services/startup_outreach.py`). 그 명단은 숨긴 명단이라
    # 확인해도 딜소개 대상·투자사 수에는 안 들어간다. 무엇을 넣는지는
    # `sheet_owner.room_checkable` 한 곳이 정한다.
    own = db.execute(query.order_by(VcContact.id)).scalars().all()
    contacts = sheet_owner.room_checkable(db, own)

    # 메일 채널로만 관리하는 담당자는 카톡방이 없는 게 정상이라 확인 대상이 아니다.
    def _is_kakao(c) -> bool:
        return bool((c.kakao_room_name or "").strip()) and not (
            c.channel_email == 1 and c.channel_kakao == 0
        )

    targets = [c for c in contacts if _is_kakao(c)]
    # 방 이름이 빈 **투자사** 줄은 이름+직급 → 이름으로 찾는다(`vc_room_search`).
    # 스타트업 줄은 회사명으로 찾는 길이 따로다([카톡방 찾기·확인]).
    hidden = sheet_owner.hidden_labels(db)
    search = [c for c in contacts if not (c.kakao_room_name or "").strip()
              and vc_room_search.searchable(c, hidden)]
    looked = {c.id for c in targets} | {c.id for c in search}
    skipped = [c.name for c in contacts if c.id not in looked]

    # 동명이인인데 방 이름으로 **구별되지 않으면** 확인할 수가 없다 — 방 이름이
    # 비었거나 같은 성함의 다른 줄과 방 이름까지 같은 줄이다(`room_name.
    # ambiguous_contacts`). 방 이름이 서로 다르면 각자 실는다 — 확인은 글자까지
    # 같은 제목만 세므로 남의 방이 걸릴 일이 없다(`agent_api._exact_verdict`).
    # 못 가르는 줄은 보내기 전에 여기서 막고 방 이름을 고치게 한다.
    #
    # 대상 몇 명만 고른 경우에도 **전체 명단**을 기준으로 견준다. 겹치는
    # 상대가 이번 대상에 없다고 이름이 구별되는 것은 아니다.
    everyone = db.execute(
        select(VcContact).where(VcContact.user_id == user.id)
    ).scalars().all()
    unclear = {c.id for c in room_name.ambiguous_contacts(everyone)}
    conflicts = [c.name for c in targets if c.id in unclear]
    for contact in targets:
        if contact.id in unclear:
            # 방 확인 값을 적는 자리는 한 곳이다(`services/room_joined`).
            room_joined.set_verdict(contact, room_joined.AMBIGUOUS)
    targets = [c for c in targets if c.id not in unclear]

    if not targets and not search:
        # 방 이름이 빈 줄도 이름으로 찾으므로(`vc_room_search.searchable`) 여기까지 오면
        # 메일 · 문자로만 받거나 · 이름이 비었거나 · 방을 나간 줄뿐이다.
        detail = ("확인할 심사역이 없습니다 — 카톡방 이름이 적혀 있거나, 이름이 있고 "
                  "메일 · 문자로만 받지 않는 투자사 심사역만 확인합니다")
        startup = sheet_owner.page_labels(db, contact_columns.PAGE_STARTUP)
        if conflicts:
            detail = (f"동명이인인데 카톡방 이름까지 같아 구별되지 않습니다: "
                      f"{', '.join(conflicts[:5])} — 방 이름을 서로 다르게(투자사명 "
                      "포함) 넣어주세요")
        elif req.contact_ids and not own:
            # 고른 줄이 전부 남의 줄(다른 팀원 탭) — "등록된 담당자가 없다" 는 틀린 말이다.
            detail = ("본인 줄만 확인할 수 있습니다 — 다른 팀원 탭의 줄은 관리자가 "
                      "'팀원 화면으로 보기'로 그 팀원 화면에서 확인하세요")
        elif any(sheet_owner.on_page(c, startup) for c in contacts):
            # 스타트업 줄은 대개 방 이름이 없다 — 대조할 이름부터 찾아야 한다.
            detail = ("카톡방 이름이 적힌 줄이 없습니다 — [카톡방 찾기·확인]으로 회사명으로 먼저 "
                      "찾고 [카톡방 매칭]에서 확정하세요")
        db.commit()
        raise HTTPException(status_code=400, detail=detail)

    job = SendJob(user_id=user.id, kind="verify_room", status="queued",
                  total=len(targets) + len(search), sent=0, failed=0)
    db.add(job)
    db.flush()
    # 대조할 건 다음에 찾을 건 — 찾을 건은 방 이름을 **비워** 싣는다. 빈 방 이름이
    # 「이름으로 찾는 건」이라는 표시다(`vc_room_search.is_search`). 모르는 값을
    # 지어 넣지 않는다(스타트업 · IR 기업 줄의 찾기 건과 같은 약속).
    for contact, room in ([(c, c.kakao_room_name) for c in targets]
                          + [(c, "") for c in search]):
        db.add(SendItem(
            job_id=job.id,
            contact_id=contact.id,
            room_name=room,
            # 확인 잡에는 보낼 문구가 없다. 빈 문자열이어야 혹시 구버전 에이전트가
            # 이 잡을 발송으로 오해해도 보낼 내용이 없어 실패로 끝난다(오발송 방지).
            message="",
            status="pending",
        ))
    db.commit()
    return {"job_id": job.id, "total": len(targets) + len(search), "skipped": skipped,
            # 이름으로 찾는 줄 — 방 이름이 빈 투자사 줄.
            "search": len(search),
            # 세는 것만 보여주면 왜 빠졌는지 모른다.
            "conflicts": conflicts}


# ── CRUD ────────────────────────────────────────────────────────────────────

def _back(db: Session, label: str) -> str:
    """이 명단을 만진 뒤 **돌아갈 화면 주소**.

    명단마다 사는 화면이 다르다(투자사 관리 현황 · 스타트업). 주소를
    `/contacts` 로 못 박아 두면 스타트업 화면에서 칸 이름을 고친 순간 남의
    화면으로 튀는데, 거기에는 그 탭이 없어서 **방금 고친 것이 사라진 것처럼**
    보인다. 어느 화면인지는 명단에 붙은 배치가 정한다(`sheet_owner.page_href`)
    — 참고 자료가 이미 같은 방식이다(아래 `_ref_back`).
    """
    return sheet_owner.page_href(db, (label or "").strip())


class AssignIn(BaseModel):
    contact_ids: List[int]
    label: str


@router.post("/assign")
def assign_to_my_sheet(body: AssignIn, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    """풀에서 고른 담당자를 내 명단으로 할당한다.

    풀에서 빼지 않는다 — 풀은 확보해 둔 전체 명단이고 거기서 뽑아 쓰는 것이다.
    내 명단이 아닌 곳으로는 할당할 수 없다(남의 명단을 불릴 수 없다).
    """
    label = body.label.strip()
    if label not in sheet_owner.my_labels(db, user):
        raise HTTPException(status_code=403, detail="내 명단으로만 할당할 수 있습니다")
    ids = set(body.contact_ids or [])
    rows = db.execute(
        select(VcContact).where(VcContact.id.in_(ids))
    ).scalars().all()
    # 가져올 수 있는 줄은 `_owned` 와 같은 판정(내 줄 · 관리자)에 더해 **풀에만
    # 오른 줄**이다 — 풀은 누구의 담당도 아니라 뽑아 쓰라고 둔 명단이다. 남의
    # 명단·남의 `직접 추가` 에 오른 줄은 안 된다. 하나라도 어긋나면 통째로,
    # 없는 줄과 같은 404 로 답한다(남의 줄이 있다는 것도 흘리지 않는다).
    pool = {x for x, uid in sheet_owner.owner_map(db).items()
            if uid is None and x != MANUAL_SHEET}
    if len(rows) != len(ids) or not all(
            c.user_id == user.id or may_manage_team_contacts(user)
            or set(sheet_owner.labels_of(c.source_sheet)) <= pool for c in rows):
        raise HTTPException(status_code=404, detail="심사역을 찾을 수 없습니다")
    # 투자사로 세지 않기로 한 명단에서는 꺼내 오지 않는다. 여기서 내 명단에
    # 더하는 순간 그 사람들이 투자사 수에 다시 들어오고 발송 대상에도 뜬다 —
    # 방금 빼 둔 것을 되돌리는 길이 열려 있는 셈이다. 화면에서 이미 단추를
    # 감췄지만, 화면만 감추면 id 를 직접 보내는 길이 남는다.
    #
    # 진짜로 옮겨야 하면 먼저 그 명단의 [숨김 해제] 를 누른다.
    blocked = len(rows) - len(sheet_owner.investors(db, rows))
    rows = sheet_owner.investors(db, rows)
    if blocked and not rows:
        raise HTTPException(
            status_code=400,
            detail="투자사로 세지 않는 명단입니다 — 먼저 숨김을 해제하세요")
    moved = sheet_owner.add_to_sheet(db, rows, label, user.id)
    db.commit()
    return {"moved": moved, "label": label}


class NoReactionIn(BaseModel):
    # 참이면 `반응 없음` 에서 뺀다, 거짓이면 되돌린다(판정대로 다시 선다).
    cleared: bool


@router.post("/{contact_id}/no-reaction")
def set_no_reaction_cleared(contact_id: int, body: NoReactionIn,
                            db: Session = Depends(get_db),
                            user: User = Depends(get_current_user)):
    """딜 제안 관리의 `반응 없음` 에서 이 분을 **손으로 빼거나 되돌린다**(11/11).

    전화 · 다른 길로 반응이 있었던 분은 앱에 기록이 없어 판정이 그대로 `반응 없음`
    이라고 한다. 뺀 시각을 줄에 적고(`VcContact.no_reaction_cleared_at`), 판정 쪽이
    그분을 목록에서 뺀다 — 무엇에서 빠지고 무엇에는 안 닿는지는
    `services/no_reaction` 머리말 한 곳에 있다.

    **누가 할 수 있나 — 이 줄을 고칠 수 있는 사람**(`_owned` — 맡은 사람과 관리자).
    표에서 칸을 고치는 길(`update_contact`)과 같은 판정이다. 남의 줄은 `없는 것` 으로
    답한다. ORM 으로 고치므로 남의 줄을 고친 일은 수정 로그에 저절로 남는다.

    이미 뺀 분을 또 빼면 처음 뺀 시각을 그대로 둔다 — 언제 뺐는지가 그 칸의 뜻이다.
    """
    contact = _owned(db, contact_id, user)
    if not body.cleared:
        contact.no_reaction_cleared_at = None
    elif not contact.no_reaction_cleared_at:
        contact.no_reaction_cleared_at = clock.now_iso()
    db.commit()
    return {"ok": True, "cleared": bool(contact.no_reaction_cleared_at)}


class TransferIn(BaseModel):
    label: str


@router.post("/{contact_id}/transfer")
def transfer_contact(contact_id: int, body: TransferIn,
                     db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    """줄 **하나**를 다른 담당자의 명단으로 넘긴다.

    명단을 통째로 옮기는 길(`/sheets/assign` · `scripts/import_new_list.py`)은
    이미 있었다. 없던 것은 **한 사람만** 넘기는 길이다 — 실제로 남의 명단에
    섞여 들어간 몇 곳을 손으로 만든 배정표(CSV)로 옮겨야 했고, 팀원 워크북에는
    `7/21 A -> 8/19 B` 처럼 사람 사이에 넘긴 이력이 적혀 있다. 그 일이 앱 안에서
    돼야 한다.

    **옮기는 규칙은 여기 적지 않는다.** `sheet_owner.move_to` 한 곳에 있고
    스크립트도 같은 것을 부른다 — 두 벌로 적으면 다음에 한쪽만 고쳐지고,
    고쳐지지 않은 쪽으로 옮긴 사람만 조용히 옛 담당자의 발송 대상에 남는다.

    ── 누가 넘길 수 있나 ────────────────────────────────────────────────────

    **관리자, 그리고 지금 그 줄을 맡고 있는 사람.** 판정은 `_owned` 하나이고,
    그것은 표에 보이는 줄을 고르는 판정과 같은 것을 읽는다
    (`deps.may_manage_team_contacts`) — 보이는 줄은 넘길 수 있고, 안 보이는
    줄은 넘길 수 없다. 여기서만 따로 역할을 보면 **보이는데 못 넘기거나 안
    보이는데 넘어가는** 상태가 생긴다(이 저장소가 이미 겪은 404 사고다).

    내 줄을 남에게 **주는** 것은 열고, 남의 줄을 내가 **가져오는** 것은 막는다.
    앞쪽이 요청받은 그 일이고(워크북에 적힌 이력이 전부 그 방향이다), 뒤쪽은
    남의 대시보드와 발송 대상을 본인 모르게 바꾸는 일이다. 가져와야 하면
    관리자가 한다 — 관리자는 이미 명단 담당을 통째로 옮긴다.

    투자컨설턴트는 이 주소가 허용 목록(`deps.CONSULTANT_PATHS`)에 없어 미들웨어
    에서 끊긴다. 새 주소의 기본값이 **막힘**이라 여기 따로 적지 않는다.
    """
    contact = _owned(db, contact_id, user)
    label = (body.label or "").strip()
    target = _transfer_target(db, label)
    if _crosses_page(db, contact, label):
        raise HTTPException(
            status_code=400,
            detail="다른 화면의 명단으로는 넘길 수 없습니다")

    moved = sheet_owner.move_to(db, contact, label, target["owner_id"])
    db.commit()
    # **무엇이 어떻게 바뀌었는지 돌려준다.** 되돌리려면 어디서 왔는지 알아야
    # 한다 — 옛 명단 이름이 응답에 없으면 잘못 넘겼을 때 되돌릴 근거가 없다.
    return {"ok": True, "moved": moved, "label": label,
            "owner": target["owner"]}


def _transfer_target(db: Session, label: str) -> dict:
    """넘길 수 있는 곳인가. **담당이 정해진 명단만** 받는다.

    풀로 넘기면 넘긴 줄의 담당을 정할 수가 없다. 화면이 이미 그런 곳을 안
    보여 주지만, 화면만 감추면 이름을 직접 보내는 길이 남는다
    (`assign_to_my_sheet` 이 같은 이유로 막는다).

    감춘 명단은 **막지 않는다.** 스타트업 화면의 명단은 원래 전부 감춰져 있어
    (투자사가 아니라서) 막으면 그 화면에서는 이관 자체가 안 된다. 대신 고르는
    칸이 `(투자사로 안 셈)` 이라고 적는다 — 이유는 `sheet_owner.transfer_targets`.
    """
    target = {t["label"]: t for t in sheet_owner.transfer_targets(db)}.get(label)
    if target is None:
        raise HTTPException(
            status_code=400,
            detail="담당이 정해진 명단으로만 넘길 수 있습니다")
    return target


def _crosses_page(db: Session, contact: VcContact, label: str) -> bool:
    """그 명단으로 넘기면 줄이 **다른 화면으로 사라지는가.**

    투자사 줄을 스타트업 명단으로 넘기면 넘긴 사람은 어디로 갔는지 찾을 수가
    없다. 이관은 *누가 맡는지*를 바꾸는 일이지 화면을 옮기는 일이 아니다.
    """
    here = {sheet_owner.page_of(db, x)
            for x in sheet_owner.labels_of(contact.source_sheet)}
    return sheet_owner.page_of(db, label) not in here


class BulkTransferIn(BaseModel):
    contact_ids: List[int]
    label: str


@router.post("/bulk-transfer")
def bulk_transfer_contacts(body: BulkTransferIn, db: Session = Depends(get_db),
                           user: User = Depends(get_current_user)):
    """고른 줄 **여러 개**를 한 담당자의 명단으로 넘긴다(투자사 관리 현황 체크 칸).

    줄 하나 넘기기(`transfer_contact`)와 **같은 판정 · 같은 함수**
    (`_owned` · `_transfer_target` · `_crosses_page` · `sheet_owner.move_to`)를
    한 요청 안에서 줄마다 되풀이한다. 화면이 줄마다 따로 부르지 않는 까닭:
    수정 로그가 한 요청(`edit_log.begin`) 안에서 같은 주소로 묶여 남고, 저장도
    한 번이라 중간에 끊겨 반만 넘어가는 일이 없다.

    남의 줄이 하나라도 섞이면 **통째로 404** — 한 줄도 안 옮긴다
    (`bulk_delete_contacts` · `assign_to_my_sheet` 와 같다). 넘길 곳이 틀려도 400.
    줄마다 건너뛰는 것은 둘이다 — 이미 그 명단 · 그 담당인 줄, 다른 화면의
    명단으로 가는 줄. 건너뛴 줄은 이유와 함께 돌려준다(말하지 않으면 다 넘어간
    줄 안다).
    """
    ids = list(dict.fromkeys(int(i) for i in (body.contact_ids or [])))
    if not ids:
        raise HTTPException(status_code=400, detail="넘길 줄을 고르지 않았습니다")
    rows = [_owned(db, cid, user) for cid in ids]
    label = (body.label or "").strip()
    target = _transfer_target(db, label)

    moved, skipped = [], []
    for contact in rows:
        if (contact.user_id == target["owner_id"]
                and label in sheet_owner.labels_of(contact.source_sheet)):
            why = "이미 그 명단에 있습니다"
        elif _crosses_page(db, contact, label):
            why = "다른 화면의 명단으로는 넘길 수 없습니다"
        else:
            moved.append({"id": contact.id, "name": contact.name or "",
                          "moved": sheet_owner.move_to(db, contact, label,
                                                       target["owner_id"])})
            continue
        skipped.append({"id": contact.id, "name": contact.name or "", "why": why})
    db.commit()
    return {"ok": True, "label": label, "owner": target["owner"],
            "moved": moved, "skipped": skipped}


@router.post("/sheets/assign", include_in_schema=False)
def assign_sheet(
    label: str = Form(""),
    user_id: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """명단의 담당 팀원을 정한다. 팀 전체 배분이 바뀌므로 관리자만."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="명단 담당은 관리자만 바꿀 수 있습니다")
    target = int(user_id) if user_id.strip().isdigit() else None
    if target is not None and db.get(User, target) is None:
        raise HTTPException(status_code=404, detail="팀원을 찾을 수 없습니다")
    sheet_owner.assign(db, label.strip(), target)
    db.commit()
    from fastapi.responses import RedirectResponse
    return RedirectResponse(f"{_back(db, label.strip())}?sheet={quote(label.strip())}", status_code=303)


@router.post("/sheets/hide", include_in_schema=False)
def toggle_sheet_hidden(
    label: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """명단 하나를 투자사 집계·발송 대상에서 빼거나 되돌린다.

    **지우는 것이 아니다.** 그 명단 탭에서는 그대로 보이고, 투자사로만 세지
    않는다 — 스타트업 리마인드 명단처럼 같은 표에 얹혀 있을 뿐 투자사가 아닌
    줄이 투자사 수를 부풀리고 발송 대상 목록에까지 뜨던 것을 막는다.

    **관리자만.** 명단을 감추면 그 명단을 담당하는 다른 팀원의 대시보드 숫자와
    발송 대상 목록까지 함께 바뀐다. 팀 전체에 영향이 가는 조작은 팀 현황의
    권한 토글과 같은 자리에 둔다.

    되돌리는 길은 화면에 남아 있다 — 탭은 감춰도 그대로 서 있고 같은 단추가
    `숨김 해제` 로 바뀐다. 감춰 놓고 켜는 단추까지 감추면 DB 를 직접 고쳐야 한다.
    """
    from fastapi.responses import RedirectResponse

    if user.role != "admin":
        raise HTTPException(status_code=403, detail="명단 숨김은 관리자만 바꿀 수 있습니다")
    name = (label or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="명단을 찾을 수 없습니다")
    row = sheet_owner.ensure(db, name)
    row.is_hidden = 0 if row.is_hidden else 1
    db.commit()
    return RedirectResponse(f"{_back(db, name)}?sheet={quote(name)}", status_code=303)


@router.post("/sheets/deal-list", include_in_schema=False)
def toggle_sheet_deal_list(
    label: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """이 명단으로 **딜 소개를 보낼지** 켜고 끈다.

    발송 대상의 모집단이 이 값으로 정해진다(`sheet_owner.is_deal_list`).
    **명단 이름을 코드에 적지 않으려고** 값으로 둔 것이다 — 지금 이름은
    `전체 딜소개현황(125명)` 처럼 괄호 안 인원이 붙어 있어서, 이름으로 맞추면
    사람이 한 명 늘 때 조용히 깨진다.

    **관리자만.** 켜고 끄는 순간 그 명단을 맡은 팀원의 발송 대상이 통째로
    바뀐다 — 실제 카톡방으로 나가는 일이라 되돌릴 수 없다. 명단 숨김과 같은
    자리·같은 권한에 둔다.

    감춘 명단은 켤 수 없다. 투자사로 세지 않기로 한 명단에 딜 소개를 보내면
    투자사에게 보낼 문구가 스타트업에게 나간다 — 두 값이 서로 어긋나면 어느
    쪽을 믿을지 알 수 없으므로 여기서 막는다.
    """
    from fastapi.responses import RedirectResponse

    if user.role != "admin":
        raise HTTPException(status_code=403,
                            detail="딜소개 명단 표시는 관리자만 바꿀 수 있습니다")
    name = (label or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="명단을 찾을 수 없습니다")
    row = sheet_owner.ensure(db, name)
    if row.is_hidden:
        raise HTTPException(
            status_code=400,
            detail="투자사로 세지 않는 명단에는 딜 소개를 보낼 수 없습니다")
    # **지금 화면에 보이는 값의 반대**로 적는다. 지금 값이 기본값(할당 여부)에서
    # 온 것이어도 사람이 누른 순간 그 뜻이 정해지므로 0/1 을 명시해 둔다 —
    # `None` 으로 되돌리면 나중에 담당이 바뀔 때 표시가 저절로 뒤집힌다.
    row.is_deal_list = 0 if sheet_owner.is_deal_list(row) else 1
    db.commit()
    return RedirectResponse(f"{_back(db, name)}?sheet={quote(name)}", status_code=303)


# ── 달마다 늘어나는 칸 ──────────────────────────────────────────────────────
#
# `7월 리마인드 문자 (7/28)` 은 한 달 뒤면 `8월 …` 이 옆에 붙는다. 시트를 다시
# 올리지 않고도 화면에서 칸을 세울 수 있어야 한다 — 투자컨설턴트 현황의
# 열 추가·이름 바꾸기·삭제와 **같은 방식·같은 어휘**다.
#
# **칸을 세우고·고치고·숨기고·지우는 것은 관리자만**(`require_admin`). 팀 전체의
# 표 모양이 바뀌는 일이라 새 컬럼 관리(`routers/custom_columns.py`)와 같은 권한에
# 둔다. 칸 안의 **값**은 그대로 팀원이 고친다(`PATCH /api/contacts/{id}` 의 notes).

def _sheet_or_400(db: Session, label: str) -> str:
    """이미 쓰고 있는 명단 이름만 받는다.

    아무 값이나 받으면 오타 하나로 **없던 탭이 생긴다** — 탭은 줄에 적힌 시트
    이름을 그대로 올리기 때문이다.
    """
    from ..models import SheetOwner

    name = (label or "").strip()
    known = {row.label for row in db.execute(select(SheetOwner)).scalars().all()}
    known |= {lbl for c in db.execute(select(VcContact.source_sheet)).scalars()
              for lbl in sheet_owner.labels_of(c)}
    if name not in known:
        raise HTTPException(status_code=400, detail="없는 명단입니다")
    return name


@router.post("/columns", include_in_schema=False)
def add_column(label: str = Form(""), sheet: str = Form(""),
               db: Session = Depends(get_db),
               user: User = Depends(require_admin)):
    """달이 바뀌면 칸을 하나 늘린다. 새 칸이 **맨 앞**에 오도록 한다.

    지금 챙겨야 할 달이 먼저 보여야 한다. (시트가 늘 그 순서인 것은 아니다 —
    `services/monthly_columns.py` 참고. 새로 세우는 자리를 정하는 것뿐이다.)
    """
    from fastapi.responses import RedirectResponse

    name = _sheet_or_400(db, sheet)
    text = (label or "").strip()
    if not text:
        return RedirectResponse(f"{_back(db, name)}?sheet={quote(name)}&msg=열+이름을+입력하세요",
                                status_code=303)
    for col in contact_columns.month_columns(db, name):
        col.position += 1
    db.add(ContactColumn(sheet=name, label=text[:80], position=0))
    db.commit()
    return RedirectResponse(
        f"{_back(db, name)}?sheet={quote(name)}&msg={quote(text)}+열을+추가했습니다",
        status_code=303)


@router.post("/columns/{column_id}/rename", include_in_schema=False)
def rename_column(column_id: int, label: str = Form(""),
                  db: Session = Depends(get_db),
                  user: User = Depends(require_admin)):
    col = db.get(ContactColumn, column_id)
    if col is None:
        raise HTTPException(status_code=404, detail="열을 찾을 수 없습니다")
    from fastapi.responses import RedirectResponse

    if (label or "").strip():
        col.label = label.strip()[:80]
        db.commit()
    return RedirectResponse(f"{_back(db, col.sheet)}?sheet={quote(col.sheet)}", status_code=303)


@router.post("/columns/{column_id}/hide", include_in_schema=False)
def toggle_column_hidden(column_id: int, db: Session = Depends(get_db),
                         user: User = Depends(require_admin)):
    """칸 하나를 **표에서 빼거나 되돌린다. 지우는 것이 아니다.**

    명단마다 시트에서 그대로 딸려 온 옛 칸이 있다. 팀이 쓰는 한 가지 모양으로
    맞추면서 그 칸들은 더 안 쓰는데, [칸 삭제] 를 누르면 **적혀 있던 내용도
    함께 사라진다**(아래 `delete_column`). 지난 기록은 남겨 두고 표에서만
    빼는 자리가 필요하다.

    `SheetOwner.is_hidden`(명단 숨김)과 **같은 방식**이다 — 누를 때마다 뒤집히고,
    지금 상태가 단추 글자에 적혀 있고, 되돌리는 단추가 화면에 그대로 남는다.
    감춰 놓고 켜는 단추까지 감추면 DB 를 직접 고쳐야 한다.

    숨긴 칸은 **달마다 늘어나는 칸의 본이 되지 않는다**
    (`services/monthly_columns.py`). 안 쓰기로 한 옛 칸을 본떠 새 달 칸을
    만들면 뺀 모양이 매달 다시 생긴다.
    """
    from fastapi.responses import RedirectResponse

    col = db.get(ContactColumn, column_id)
    if col is None:
        raise HTTPException(status_code=404, detail="열을 찾을 수 없습니다")
    col.is_hidden = 0 if col.is_hidden else 1
    db.commit()
    return RedirectResponse(f"{_back(db, col.sheet)}?sheet={quote(col.sheet)}",
                            status_code=303)


@router.post("/columns/{column_id}/delete", include_in_schema=False)
def delete_column(column_id: int, db: Session = Depends(get_db),
                  user: User = Depends(require_admin)):
    """칸을 지우면 **그 달의 기록도 함께 사라진다** — 화면에서 한 번 더 묻는다.

    남은 값을 그냥 두면 어느 칸의 것인지 모르는 값이 JSON 에 쌓인다.
    """
    from fastapi.responses import RedirectResponse

    col = db.get(ContactColumn, column_id)
    if col is None:
        raise HTTPException(status_code=404, detail="열을 찾을 수 없습니다")
    sheet, key = col.sheet, contact_columns.note_key(col.id)
    for contact in db.execute(select(VcContact)).scalars().all():
        values = contact_columns.load_notes(contact.notes)
        if key in values:
            values.pop(key)
            contact.notes = contact_columns.dump_notes(values)
    db.delete(col)
    db.commit()
    return RedirectResponse(f"{_back(db, sheet)}?sheet={quote(sheet)}", status_code=303)


class MemoIntroIn(BaseModel):
    sheet: str = ""
    #: **확인 없이는 한 줄도 안 적는다** — `/api/deals/manual-sends` 와 같은 결.
    confirm: bool = False


@router.post("/memo-intro")
def memo_intro_apply(body: MemoIntroIn, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    """탭의 딜소개 · IR 요청 메모를 활동 이력으로 옮긴다(#52 — `services/memo_intro.py`).

    `confirm` 없이 부르면 무엇을 적고 거두는지만 돌려준다.

    권한은 **탭 주인과 관리자**(`sheet_owner.may_add_row` — 그 탭에 줄을 넣을 수
    있는 사람과 같은 판정)이고, 손대는 줄마다 한 줄 고치기와 같은 `_owned` 를
    지난다 — 남의 줄이 하나라도 섞이면 404 로 끝나고 아무 것도 안 적힌다.
    """
    name = _sheet_or_400(db, body.sheet)
    if not sheet_owner.may_add_row(db, user, name):
        raise HTTPException(status_code=403,
                            detail="이 탭의 담당 팀원과 관리자만 반영할 수 있습니다")
    plan = memo_intro.plan(db, name)
    for contact_id in plan["contact_ids"]:
        _owned(db, contact_id, user)
    view = memo_intro.view(plan)
    if not body.confirm:
        return {"ok": False, "confirmed": False, "plan": view}
    done = memo_intro.apply(db, plan)
    db.commit()
    return {"ok": True, "confirmed": True, "plan": view, **done}


@router.get("")
def list_contacts(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"contacts": contact_rows(db, user)}


@router.post("")
def create_contact(
    body: ContactIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """줄 하나를 새로 넣는다 — **두 화면이 같이 쓰는 길**이다.

    투자사 관리 현황의 [담당자 추가] 와 스타트업의 [기업 추가] 가 여기로 온다.
    새로 짜지 않은 이유는 이 저장소가 반복해 당한 사고 때문이다 — 같은 일을
    두 벌로 적으면 그중 하나만 고쳐지는 날 두 화면이 갈린다(투자사 수가 화면
    마다 다르던 일, 좌측 메뉴 목록과 라우터 목록이 갈린 일).

    화면마다 **다른 것 셋**은 전부 값에서 나온다.

      · **어느 명단에 들어가나** — 화면이 보낸 `sheet`(지금 보고 있는 탭).
      · **무엇이 반드시 있어야 하나** — 그 명단의 배치가 정한다
        (`Layout.required`). 투자사는 `이름`, 스타트업은 `기업명` 이다.
      · **담당은 누구인가** — 그 명단의 주인이다(`sheet_owner.owner_for`).

    권한도 여기서 다시 본다. 화면이 단추를 감추는 것과 **같은 판정**을 읽으므로
    (`sheet_owner.may_add_row`), 주소를 직접 두드려도 남의 명단에는 못 넣는다.
    """
    sheet = (body.sheet or "").strip()
    # 화면의 단추와 **같은 판정**이다. 여기서만 따로 적으면 한쪽만 고쳐지는 날
    # 눌러도 아무 일이 없는 단추가 되거나, 안 보이는데 주소로는 되는 길이 된다.
    if not sheet_owner.may_add_row(db, user, sheet):
        raise HTTPException(status_code=403, detail="이 명단에는 줄을 넣을 수 없습니다")
    # 명단이 정한 표가 **무엇이 반드시 있어야 하는지**까지 정한다. 명단을 안
    # 고른 자리(투자사 `전체`)는 지금까지 그대로 투자사 명함 표다.
    layout = contact_columns.layout_of(
        sheet_owner.layout_of(db, sheet) if sheet else contact_columns.DEFAULT)
    required = (getattr(body, layout.required, None) or "").strip()
    if not required:
        raise HTTPException(status_code=400,
                            detail=f"{layout.required_label}을 입력하세요")
    contact = VcContact(user_id=sheet_owner.owner_for(db, sheet, user),
                        name=(body.name or "").strip(),
                        status=body.status or "active")
    if sheet:
        # **지금 보고 있는 탭에 들어간다.** 안 적으면 `직접 추가` 로 밀려나
        # 그 화면 어느 탭에도 안 뜬다(`labels_of` 의 기본값).
        contact.source_sheet = sheet
    _assign(contact, body)
    # 카톡방 이름은 **투자사 관리 현황에 사는 명단에서만** 짓는다.
    #
    # 짓는 규칙이 `이름·직함·투자사` 로 된 투자사 방 제목이라(room_name.py),
    # 기업이 주인공인 명단에 그대로 쓰면 기업명이 심사역 자리에 박힌 방 이름이
    # 생긴다. 게다가 방 이름이 서면 연결 상태가 `연결 완료` 로 따라 서서
    # (`_assign`), 아무도 연결한 적 없는 줄이 발송 대상에 뜬다.
    if (layout.page == contact_columns.PAGE_CONTACTS
            and not contact.kakao_room_name and contact.firm):
        # 이름·직함·투자사만으로 실제 방 제목 규칙을 재현할 수 있다(room_name.py).
        contact.kakao_room_name = build_room_name(contact.name, contact.title,
                                                  contact.firm, suffix=DEFAULT_SUFFIX)
    db.add(contact)
    # 추가 창에서 `딜 소싱` 갈래를 골랐으면 — 고치는 길과 같은 함수다.
    # 잇는 줄이 이 줄 번호를 가리켜야 하므로 먼저 번호를 받는다.
    db.flush()
    sourcing = _sourcing_mark(db, contact, body, user)
    _firm_values(db, contact, body, user)
    db.commit()
    out = {"id": contact.id, "kakao_room_name": contact.kakao_room_name}
    if sourcing.get("message"):
        out["sourcing_msg"] = sourcing["message"]
    return out


@router.get("/{contact_id}/card")
def get_contact_card(contact_id: int, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    """줄에 붙은 명함 이미지. 권한은 한 줄 고치기와 같은 `_owned`(남의 줄은 404)."""
    _owned(db, contact_id, user)
    card = contact_card.get_card(db, contact_id)
    if card is None or card.mime not in ("image/png", "image/jpeg"):
        raise HTTPException(status_code=404, detail="명함이 없습니다")
    try:
        plain = secret_box.open_bytes(card.data)
    except (secret_box.CannotOpen, secret_box.NoSecret):
        # 원본 · 열쇠는 남기지 않는다 — 줄 번호만.
        log.warning("명함을 풀 수 없음 contact_id=%s", contact_id)
        raise HTTPException(status_code=404, detail="명함이 없습니다") from None
    # 캐시는 `main._no_store` 가 모든 응답에 no-store 로 막는다(로그인 이미지라 그쪽이 맞다).
    return Response(content=plain, media_type=card.mime, headers={
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "inline",
    })


@router.put("/{contact_id}/card")
def put_contact_card(contact_id: int, file: UploadFile = File(...),
                     db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    """명함 이미지를 올리거나 바꾼다(상세 창 `명함` 탭). 권한은 보기와 같은 `_owned`.

    형식(PNG·JPEG)·크기 검사와 잠그기는 `contact_card.set_card` 한 곳이 한다.
    여기서는 한도보다 **한 바이트만 더** 읽는다 — 넘친 것은 그쪽이 "너무 큽니다"로
    거절하고, 아주 큰 파일을 통째로 메모리에 올리지 않는다.
    """
    _owned(db, contact_id, user)
    data = file.file.read(contact_card.MAX_BYTES + 1)
    try:
        # 올린 사람은 **실제로 누른 사람** — 팀원 화면 보기 중이면 관리자(`doer`).
        contact_card.set_card(db, contact_id, data, user_id=doer(user).id)
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e)) from None
    db.commit()
    return {"ok": True, "has_card": True}


@router.delete("/{contact_id}/card")
def delete_contact_card(contact_id: int, db: Session = Depends(get_db),
                        user: User = Depends(get_current_user)):
    """명함 이미지를 지운다. 권한은 `_owned`. 없으면 404."""
    _owned(db, contact_id, user)
    if not contact_card.delete_card(db, contact_id):
        raise HTTPException(status_code=404, detail="명함이 없습니다")
    db.commit()
    return {"ok": True, "has_card": False}


@router.get("/{contact_id}")
def get_contact(
    contact_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    contact = _owned(db, contact_id, user)
    acts = db.execute(
        select(ContactActivity).where(ContactActivity.contact_id == contact.id)
    ).scalars().all()
    acts.sort(key=lambda a: (_activity_date(a) or "", a.id), reverse=True)

    # 딜 소싱 발송은 받는 줄이 딜 소싱 명단이라 `contact_id` 가 비어 있다 — 이 투자사
    # 줄에 **이어진** 소싱 줄(`SourcingContact.vc_contact_id`, 갈래마다 한 줄)로 찾는다.
    # 이름으로 짐작하지 않는다 — 잇기가 없으면 남의 이력이 붙을 수 있다.
    linked = select(SourcingContact.id).where(SourcingContact.vc_contact_id == contact.id)
    sends = db.execute(
        select(SendItem, SendJob)
        .join(SendJob, SendJob.id == SendItem.job_id)
        .where((SendItem.contact_id == contact.id)
               | SendItem.sourcing_contact_id.in_(linked),
               SendJob.kind != "verify_room")
        # 한도를 두지 않는다 — 20건에서 잘라 옛 딜소개가 이력에서 빠졌다(#92).
        # 시트 기록(`acts`)처럼 한 사람 몫이라 많아야 한 해 수십 건이다.
        .order_by(SendItem.id.desc())
    ).all()
    # Series A 딜 공유는 사람마다 실린 기업이 달라 회차가 아니라 **건마다** 적혀 있다.
    shared = series_a_share.names_by_item(
        db, [i.id for i, _j in sends if i.sourcing_contact_id])
    # 보낸 팀원 이름 — 담당이 넘어간 줄은 지금 담당과 보낸 사람이 다르다.
    senders = dict(db.execute(
        select(User.id, User.name).where(User.id.in_({j.user_id for _i, j in sends}))
    ).all())

    known = _known_company_names(db)
    # 발송 이력에도 **그 회차에 보낸 기업**을 붙인다. 없으면 카톡방 이름만 남아
    # 담당자 이름이 기업 자리에 찍힌다 — 시트에서 옮겨 온 줄과 모양이 달라진다.
    batch_names = _batch_company_names(db, {j.batch_id for _i, j in sends if j.batch_id})
    return {
        "contact": {
            "id": contact.id,
            "name": contact.name,
            # 상세 창 `명함` 탭이 보기·바꾸기를 고른다. 바이트는 읽지 않는다.
            "has_card": contact.id in contact_card.card_ids(db, [contact.id]),
            "title": contact.title or "",
            "firm": contact.firm or "",
            "group_name": contact.group_name or "",
            "kakao_room_name": contact.kakao_room_name or "",
            "room_verified": contact.room_verified,
            "invited_status": contact.invited_status or "",
            "channel_kakao": contact.channel_kakao,
            "channel_email": contact.channel_email,
            "channel_sms": contact.channel_sms,
            "email": contact.email or "",
            "phone": contact.phone or "",
            "stages": contact.stages or "",
            "sectors": contact.sectors or "",
            "round_size": contact.round_size or "",
            # 회사 단위 값(#1). 이 줄에 저장된 것이 아니라 회사 표에서 읽는다.
            "owned_funds": investor_firms.funds_of(db, contact.firm),
            "fund_types": investor_firms.funds_of(db, contact.firm, "fund_types"),
            "sub_sectors": investor_firms.funds_of(db, contact.firm, "sub_sectors"),
            # 시트에 있는데 그동안 화면 어디에도 안 보이던 값들.
            "office_phone": contact.office_phone or "",
            "office_fax": contact.office_fax or "",
            "address": contact.address or "",
            "card_registered_at": contact.card_registered_at or "",
            "interest_level": contact.interest_level or "",
            # 저장은 되는데 **다시 열면 비어 있었다** — 여기서 안 돌려주면
            # 창이 채울 값이 없어, 고쳐 놓고도 안 들어간 줄 안다.
            "kakao_joined": contact.kakao_joined or "",
            # 수정창의 `투자사 대표` — 표 칸과 같은 글자(`O` · 빈칸)로 돌려준다.
            "is_firm_ceo": contact.is_firm_ceo and "O" or "",
            # 저장된 칸이 아니라 이어진 딜 소싱 줄에서 읽는다(`sourcing_sync`).
            "sourcing_join": sourcing_sync.marks_for(db, [contact.id]).get(contact.id, ""),
            # 수정창의 `딜 소싱` 체크 상자 — 고른 갈래(`sourcing_sync.cells`).
            "sourcing_branches": sourcing_sync.cells(
                sourcing_sync.linked_all(db, [contact.id]).get(contact.id, {}))["branches"],
            "sourcing_note": contact.sourcing_note or "",
            "tips_note": contact.tips_note or "",
            "assignee_name": contact.assignee_name or "",
            "department": contact.department or "",
            # 스키마·저장 목록·화면까지 다 맞춰 놓고 **여기만 빠뜨리면** 저장은
            # 되는데 다시 열었을 때 빈칸이다 — 고쳐 놓고도 안 들어간 줄 안다.
            "connect_stage": contact.connect_stage,
            "status": contact.status,
            "memo": contact.memo or "",
            # 이 명단에만 있는 칸들. **여기서 안 돌려주면 창이 채울 값이 없어**
            # 고쳐 놓고도 안 들어간 줄 안다(저장은 됐는데 다시 열면 빈칸).
            "notes": contact_columns.load_notes(contact.notes),
            "is_hidden": 1 if contact.is_hidden else 0,
        },
        # **이 줄이 IR 기업 현황의 어느 기업인가**(`services/ir_link.py`).
        # 수정창이 `IR 기업: ○○ (연결됨)` / `연결 안 됨 → 연결하기` 로 세운다 —
        # 그 칸은 스타트업 화면에만 있다(`ListPage.ir_link_href`).
        "ir_link": _ir_link_badge(db, contact),
        # 한 줄기로 모은다: 시트에서 옮겨 온 월별 기록 + 발송 이력 +
        # **이 도구에서 만든 IR 요청·미팅**.
        #
        # 마지막 것이 빠져 있었다 — 미팅을 잡고 완료 처리까지 해도 그 담당자의
        # 활동 이력에는 아무것도 안 남아, 화면에서 한 일이 기록에 없는 것처럼
        # 보였다.
        # **최신순으로 섞어 준다.** 출처별로 뭉쳐 두면 8월 미팅이 6월 기록
        # 아래에 묻혀서, 무슨 일이 언제 있었는지 읽을 수가 없다.
        "timeline": sorted(
            [_activity_view(a, known) for a in acts]
            + [_send_view(item, job,
                          shared.get(item.id) or batch_names.get(job.batch_id, []), known,
                          senders.get(job.user_id) or "")
               for item, job in sends]
            + _pipeline_views(db, contact.id),
            key=lambda row: row.get("date") or "",
            reverse=True,
        ),
    }


def _ir_link_badge(db: Session, contact: VcContact) -> dict:
    # 함수 안에서 불러온다 — `ir_link` 가 `startup_handoff` 를 거쳐 이 파일이
    # 쓰는 서비스들을 다시 부른다(머리에 두면 불러오는 차례가 꼬일 수 있다).
    from ..services import ir_link

    return ir_link.badge_for(db, contact)


def _pipeline_views(db: Session, contact_id: int) -> List[dict]:
    """이 도구에서 만든 IR 요청·미팅을 활동 이력 줄로.

    시트에서 옮겨 온 줄과 **같은 모양**이어야 한 줄기로 읽힌다.
    """
    from ..models import IrRequest, Meeting
    from ..services.pipeline import MEETING_KINDS, OUTCOMES, REQUEST_STATUS

    out: List[dict] = []

    for row in db.execute(
        select(IrRequest).where(IrRequest.contact_id == contact_id)
    ).scalars().all():
        date_ = (row.requested_at or "")[:10]
        # 상태 말이 `IR 자료 요청 받음` · `IR 자료 전달 완료` 로 길어졌다(10/17
        # 회의). 그 말이 이미 `IR 자료` 로 시작하면 앞머리를 또 붙이지 않는다 —
        # `IR 자료 요청 · IR 자료 요청 받음` 은 같은 말을 두 번 하는 줄이다.
        state = REQUEST_STATUS.get(row.status, row.status)
        out.append({
            "date": date_, "month": None, "kind": "ir_request",
            "content": state if state.startswith("IR 자료") else f"IR 자료 요청 · {state}",
            "source": "system",
            "companies": [{"name": row.company_name or "", "known": bool(row.company_id)}]
                         if row.company_name else [],
            "company_count": 1 if row.company_name else None,
            "weekday": sheet_import.weekday_of(date_) if date_ else None,
            "week": sheet_import.week_of_month(date_) if date_ else None,
        })

    for row in db.execute(
        select(Meeting).where(Meeting.contact_id == contact_id)
    ).scalars().all():
        date_ = (row.scheduled_at or "")[:10]
        label = MEETING_KINDS.get(row.kind, row.kind)
        if row.status == "done":
            label += f" 완료 · {OUTCOMES.get(row.outcome or '', '결과 미정')}"
        elif row.status == "canceled":
            label += " 취소"
        else:
            label += " 예정"
        out.append({
            "date": date_, "month": None, "kind": "meeting",
            "content": label, "source": "system",
            "companies": [{"name": row.company_name, "known": False}]
                         if row.company_name else [],
            "company_count": None,
            "weekday": sheet_import.weekday_of(date_) if date_ else None,
            "week": sheet_import.week_of_month(date_) if date_ else None,
        })

    return out


def _activity_view(act: ContactActivity, known: Dict[str, str]) -> dict:
    """활동 1건 → 화면용. 회차마다 '몇째 주 · 무슨 요일 · 몇 개사 · 어떤 기업'이 보여야 한다.

    기업명은 시트 원문 그대로 두고, 딜 기업 DB에 있는 이름만 표시(matched)만 남긴다
    (DB에 없는 기업이 훨씬 많아 매칭 실패를 오류로 다루지 않는다).
    """
    date = _activity_date(act)
    companies = act.companies
    return {
        "date": date,
        "month": act.month or (date[:7] if date else None),
        "kind": act.kind,
        "content": act.content,
        "source": act.source,
        "weekday": act.weekday or (sheet_import.weekday_of(date) if date else None),
        "week": sheet_import.week_of_month(date) if date else None,
        "company_count": act.company_count or (len(companies) or None),
        "companies": [
            {"name": name, "known": sheet_import.normalize_company_name(name) in known}
            for name in companies
        ],
        "raw_text": act.raw_text,
        # 손으로 적은 줄이면 **이 자리에서 그 한 줄을 되돌린다.** 사람은 잘못
        # 적은 것을 담당자 이력을 보다가 알아챈다 — 딜 제안 관리의 묶음 목록으로
        # 건너가 80줄 묶음을 찾아 통째로 되돌리게 하면 안 된다. 되돌리는 길은
        # 묶음 되돌리기와 같은 것이다(`/api/deals/manual-sends/{batch_key}/undo`
        # 에 `contact_id`) — 그래서 묶음 표시를 함께 싣는다. 세울지 말지는
        # `manual_send.undoable` 한 곳이 정한다.
        "batch_key": act.batch_key or "",
        "undoable": manual_send.undoable(act),
    }


def _known_company_names(db: Session) -> Dict[str, str]:
    """딜 기업 DB의 기업명(법인 표기 제거) → 원래 이름."""
    rows = db.execute(select(IrCompany.name)).scalars().all()
    return {sheet_import.normalize_company_name(n): n for n in rows if n}


def _batch_company_names(db: Session, batch_ids: set) -> Dict[int, List[str]]:
    """회차별 기업 이름을 **번호 순서대로**. 한 번에 모아 온다.

    IR 자료 전달에 함께 실린 Series A 이상 딜 소싱 기업(0118 — 회차의 `series_a_names`)은
    뒤에 붙는다 — 그 기업만 보낸 회차가 기업 없이 서지 않게.
    """
    import json

    from ..models import DealBatch, DealBatchCompany

    ids = [b for b in batch_ids if b]
    if not ids:
        return {}
    rows = db.execute(
        select(DealBatchCompany.batch_id, IrCompany.name)
        .join(IrCompany, IrCompany.id == DealBatchCompany.company_id)
        .where(DealBatchCompany.batch_id.in_(ids))
        .order_by(DealBatchCompany.batch_id, DealBatchCompany.position)
    ).all()
    out: Dict[int, List[str]] = {}
    for batch_id, name in rows:
        out.setdefault(batch_id, []).append(name)
    for batch_id, extra in db.execute(
        select(DealBatch.id, DealBatch.series_a_names)
        .where(DealBatch.id.in_(ids), DealBatch.series_a_names.isnot(None))
    ).all():
        out.setdefault(batch_id, []).extend(json.loads(extra or "[]"))
    return out


def _send_view(item: SendItem, job: SendJob, names: List[str],
               known: Dict[str, str], sender: str = "") -> dict:
    """발송 1건 → 화면용. **시트에서 옮겨 온 줄과 같은 모양**이어야 한다.

    예전에는 `딜소개 발송 성공 · {카톡방 이름}` 이라 기업 자리에 담당자 이름이
    찍혔다. 이력을 훑는 목적은 '언제 어떤 기업을 보냈나' 인데 그게 안 보였다.

    `state` — 안 나간 건(실패 · 취소 · 대기)의 이름. 기업 칩만 그리면 성공한
    딜소개와 똑같이 보여서(#92) 화면이 이 값으로 표시를 단다. 나간 건은 빈 글자.
    """
    date = (item.sent_at or item.created_at or "")[:10]
    return {
        "date": date,
        "month": None,
        "kind": _history_kind(job),
        "content": _send_summary(item, job),
        "state": "" if item.status == "sent" else _SEND_STATES.get(item.status, item.status),
        "sender": sender,
        "source": "system",
        "companies": [
            {"name": name,
             "known": sheet_import.normalize_company_name(name) in known}
            for name in names
        ],
        "company_count": len(names) or None,
        "weekday": sheet_import.weekday_of(date) if date else None,
        "week": sheet_import.week_of_month(date) if date else None,
    }


_SEND_STATES = {"failed": "실패", "pending": "대기", "canceled": "취소"}
#: 이력 줄의 갈래 이름. 딜 소싱은 `topic` 으로 가른다(비면 참여 안내). 화면의 같은 이름은
#: `static/js/contacts.js` 의 `KIND_KO`.
_SEND_LABELS = {"deal_intro": "딜소개", "ir_delivery": "IR 전달",
                sourcing_msg.KIND: "딜 소싱(검토 가능 심사역 참여 안내)",
                sourcing_msg.REMIND_KIND: f"딜 소싱({sourcing_msg.REMIND_LABEL})",
                sourcing_msg.SHARE_KIND: f"딜 소싱({series_a_share.LABEL})"}


def _history_kind(job: SendJob) -> str:
    """이력 줄의 갈래 — 딜 소싱은 잡 종류 하나에 글이 셋이라 `topic` 으로 가른다."""
    return (job.topic or job.kind) if job.kind == sourcing_msg.KIND else job.kind


def _send_summary(item: SendItem, job: SendJob) -> str:
    """실패했을 때만 뜻이 있는 줄. 성공한 건은 기업 목록이 본문이다.

    스타트업 안내 카톡은 실을 기업 목록이 없다 — **무슨 문구였는지**가 본문이다
    (`안내 카톡 · 견적서 공유 안내`). 이름은 그 문구를 고르는 자리와 같은 곳에서
    가져온다(`startup_outreach.history_label`).
    """
    from ..services import startup_outreach

    if job.kind == startup_outreach.KIND:
        label = startup_outreach.history_label(job.topic)
    else:
        kind = _history_kind(job)
        label = _SEND_LABELS.get(kind, kind)
    if item.status == "sent":
        return label
    state = _SEND_STATES.get(item.status, item.status)
    detail = f" — {item.error}" if item.status == "failed" and item.error else ""
    return f"{label} {state}{detail}"


@router.patch("/{contact_id}")
def update_contact(
    contact_id: int,
    body: ContactIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    contact = _owned(db, contact_id, user)
    was = room_joined.before(contact)
    linked_before = contact.ir_company_id
    if (body.name or "").strip():
        contact.name = body.name.strip()
    note = _assign(contact, body)
    # 방 이름이 바뀌면 이전 확인 결과는 더 이상 근거가 아니고, 참여여부를
    # `X` 로 바꾸거나 `방 나감` 으로 고르면 `확인됨` 이 풀린다 — 규칙은
    # `services/room_joined` 한 곳에 있다.
    room_joined.after_edit(contact, was)
    # `딜 소싱` — 이 줄을 고칠 수 있는 사람(`_owned`)이 곧 그 칸을
    # 고칠 수 있는 사람이다. 위의 칸들을 먼저 적은 뒤에 부른다: 새 소싱 줄을
    # 만들 때 방금 고친 이름 · 번호로 만들어야 한다.
    sourcing = _sourcing_mark(db, contact, body, user)
    # 회사 단위 값 — 위에서 회사명을 먼저 고친 뒤에 적는다(바뀐 회사의 값이다).
    _firm_values(db, contact, body, user)
    db.commit()
    linked = sourcing_sync.linked_all(db, [contact.id]).get(contact.id, {})
    # `connect_note` 는 **서버가 저 혼자 바꾼 것**을 화면이 사람에게 전할 자리다.
    # 없으면 응답에 넣지 않는다 — 늘 있는 값이면 화면이 읽지 않게 된다.
    #
    # **서로 따라 움직이는 두 칸을 함께 싣는다** — `카톡방`(`send_*`)과
    # `카톡방 참여여부`. 표에서 칸 하나를 고치면 화면은 다시 받지 않고 그 칸만
    # 고쳐 그리므로(`inline_edit.js`), 서버가 따라 바꾼 옆 칸은 응답이 알려 줘야
    # 그 자리에서 바뀐다(`static/js/contacts.js` 의 `inline-saved`).
    out = {"ok": True, "room_verified": contact.room_verified,
           "connect_stage": contact.connect_stage,
           "kakao_joined": contact.kakao_joined or "",
           # `투자사 대표` 칸 · 이름 옆 배지를 저장된 값으로 다시 그린다(`X` → 빈칸).
           "is_firm_ceo": "O" if contact.is_firm_ceo else "",
           **_room_cell(contact),
           # **고친 시각을 응답에 싣는다.** 스타트업 표의 `수정한 날짜` 칸이
           # 이것으로 그 자리에서 바뀐다 — 새로고침해야 보이면, 방금 고친 것이
           # 실제로 저장됐는지를 그 칸으로 알 수 없다(그 칸의 쓸모가 곧
           # 그것이다). `db.commit()` **뒤**에 읽는다: commit 이 속성을
           # 만료시키므로 여기서 읽으면 DB 에 적힌 새 값이 온다.
           "updated_at": stamp_text(contact.updated_at),
           # `딜 소싱` 칸은 **서버가 읽은 값**으로 다시 그린다(갈래마다 딱지) — 화면이
           # 고른 글자를 그대로 두면 필터와 칸이 다른 말을 한다(`contacts.js`).
           # 갈래에 새 줄이 생기거나 이어지면 `참여 요청일` 도 함께 바뀐다.
           **_sourcing_cells(linked),
           # 이어진 IR 기업의 읽기 전용 칸(#85) — 기업명을 고쳐 새로 이어지면(또는 풀리면)
           # 그 자리에서 다시 그린다(`contacts.js`). 안 이었으면 빈 묶음이다.
           "ir_values": ir_readonly.values(db, [contact.ir_company_id]).get(
               contact.ir_company_id, {})}
    for field, list_key in FIRM_LISTS.items():
        if getattr(body, field) is None:
            continue
        # 같은 회사의 다른 줄을 화면이 그 자리에서 고쳐 그리게 열쇠와 값을 싣는다.
        out["firm_key"] = investor_firms.firm_key(contact.firm)
        out[field] = investor_firms.funds_of(db, contact.firm, field)
        # 같은 회사 줄들의 필터 값(`data-f-fund` …)도 서버가 나눈 그대로 다시 적는다.
        out[list_key] = investor_firms.split_funds(out[field])
    if note:
        out["connect_note"] = note
    if body.notes and "company_kind" in body.notes:
        # 맞춰 넣은 `투자라운드`(#162) — 친 글자(`시리즈A`)가 아니라 저장한 값으로 다시 그린다.
        out["company_kind"] = contact_columns.load_notes(contact.notes).get("company_kind", "")
    if sourcing.get("message"):
        out["sourcing_msg"] = sourcing["message"]
    # 기업명을 고쳐 IR 기업에 **새로 이어졌다**(`company_sync` 자동 연결 · i126) — 이어진
    # 순간 채워진 칸을 실어 화면이 그 자리에서 적는다(투자컨설턴트 `update_company` 와 같은 꼴).
    # 열쇠는 표의 `data-field` 다(`note:` 를 뗀 notes 열쇠 · 모델 칸 이름).
    if contact.ir_company_id and contact.ir_company_id != linked_before:
        out["linked"] = {
            "ir_name": db.get(IrCompany, contact.ir_company_id).name or "",
            "fields": {w.removeprefix("note:"): company_sync._raw(company_sync._get(contact, w))
                       for f in company_sync.FIELDS
                       if (w := company_sync.slot(contact, f, {}))},
        }
    return out


#: 회사 단위 칸 → 행 · 응답에 싣는 나눈 값(필터 값)의 이름. 화면이 같은 이름으로 읽는다
#: (`contacts.html` 의 `data-f-*` · `contacts.js` 의 `FIRM_FIELDS`).
FIRM_LISTS = {"owned_funds": "owned_fund_list", "fund_types": "fund_type_list",
              "sub_sectors": "sub_sector_list"}


def _firm_values(db: Session, contact: VcContact, body: ContactIn,
                 user: User) -> None:
    """회사 단위 칸(`investor_firms.FIELDS`)을 고친 요청이면 **이 줄의 회사** 값을 고친다(#1).

    이 줄을 고칠 수 있는 사람(`_owned`)이 그 칸을 고칠 수 있다 — 팀원이 값을
    적는 칸이다. 다만 값은 회사 단위라 같은 회사의 남의 줄에도 같이 보인다. 그
    일은 수정 로그에 `공용` 으로 남는다(`edit_log.WATCHED["investor_firms"]`).
    회사명이 빈 줄은 적을 자리가 없어 400 이다 — 조용히 버리면 저장된 줄 안다.
    `소분류` 가 목록 밖이거나 5개를 넘어도, `펀드 종류` 가 정해 둔 말 밖이어도 400 이다
    (커밋 전이라 아무것도 안 바뀐다).
    """
    for field, label in investor_firms.FIELDS.items():
        value = getattr(body, field)
        if value is None:
            continue
        if not investor_firms.firm_key(contact.firm):
            if value.strip():
                raise HTTPException(status_code=400,
                                    detail=f"투자사명이 없어 {label}를 적을 수 없습니다")
            continue
        try:
            if field == "sub_sectors":
                value = investor_firms.clean_sub_sectors(
                    value, investor_firms.sub_sector_names(db))
            elif field == "fund_types":
                value = investor_firms.clean_fund_types(value)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        investor_firms.set_funds(db, contact.firm, value, doer(user).id, field)


def _sourcing_cells(found: dict) -> dict:
    """`딜 소싱` · `참여 요청일` 칸 — 이어진 소싱 줄들(`{갈래: 줄}`)에서 읽는다.

    딱지 · 고른 갈래 · 필터 값은 `sourcing_sync.cells` 한 곳이 짓는다. `참여 요청일`
    은 이어진 줄 중 **가장 최근** 날짜다(갈래마다의 날짜는 딱지의 풍선말).
    `sourcing_join` 은 시리즈 A 갈래의 O/X — 예전 칸 값을 읽는 API · 스크립트용.
    """
    view = sourcing_sync.cells(found)
    latest = max(found.values(), key=requested_sort, default=None)
    return {"sourcing_chips": view["chips"], "sourcing_branches": view["branches"],
            "sourcing_filter": view["filter"], "sourcing_join": view["join"],
            "sourcing_requested_at": sourcing_sync.requested_of(latest),
            "sourcing_requested_sort": requested_sort(latest)}


def _sourcing_mark(db: Session, contact: VcContact, body: ContactIn,
                   user: User) -> dict:
    """`딜 소싱` 칸(또는 예전 `Series A 딜 소싱`)을 고친 요청이면 딜 소싱 줄을
    잇거나 만들고 · 푼 갈래는 `불참여` 로 둔다.

    못 하는 까닭(`SyncError`)은 **400 으로 그대로 말한다** — 조용히 넘기면
    화면은 체크가 선 줄 아는데 딜 소싱에는 아무도 안 들어간다. 한 갈래라도
    막히면 통째로 되돌린다.
    """
    try:
        if body.sourcing_branches is not None:
            # 고르는 창은 **고른 갈래 전부**를 보낸다 — 안 적힌 갈래는 푼 것이다.
            wanted = {bucket: False for _label, bucket in sourcing_sync.BRANCHES}
            wanted.update(sourcing_sync.parse_branches(body.sourcing_branches))
            return sourcing_sync.apply_branches(db, contact, wanted, user)
        if body.sourcing_join is not None:
            return sourcing_sync.set_mark(db, contact, body.sourcing_join, user)
    except sourcing_sync.SyncError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {}


# ── 담당자 줄 지우기 — 한 줄 · 여러 줄 ─────────────────────────────────────
#
# **지우는 길이 둘이다.** 수정창의 [삭제] 로 한 줄씩 지우는 길과, 감춘 줄을
# 체크해 한꺼번에 지우는 길. 걸음(확인 · 고르는 자리)은 서로 다르지만
# **지워도 되는지를 가리는 판정은 하나여야 한다** — 아래 `CASCADING_LINKS` ·
# `BLOCKING_LINKS` · `_blocking_reasons` 가 그 한 자리다. 둘로 갈라 적으면
# 표가 하나 늘었을 때 한쪽만 고쳐지고, 그러면 같은 줄이 한 길에서는 지워지고
# 다른 길에서는 막힌다. 이 저장소가 반복해 당한 사고가 그것이다.
#
# 여러 줄 지우기는 왜 필요했나
# ----------------------------
# 현황 시트를 새로 올리면 **새 시트에 없는 줄**이 남는다. 지우지 않고
# `VcContact.is_hidden` 으로 감춘다 — 시트가 잘못 올라간 날 되돌릴 수 있어야
# 하기 때문이다(`models.VcContact.is_hidden`). 한 번은 그렇게 80줄이 감겼다.
#
# 그런데 감춘 뒤에 **정리하는 길이 없었다.** 한 줄씩 [수정] 창을 열어 지우는
# 길뿐이라 80번을 눌러야 했고, 그래서 감춘 줄은 계속 쌓이기만 했다.
#
# 여러 줄 지우기는 무엇에 닿나 — **감춘 줄만**
# --------------------------------------------
# 그 길은 보이는 줄에 닿지 않는다. 감추기가 곧 '지워도 되는지 한 번 더 보는
# 자리' 이고, 그 두 걸음이 그 기능의 안전장치 전부다. 화면에서도 [감춘 줄
# 보기] 안에서만 체크상자가 서지만, **화면만 감추면 번호를 직접 보내는 길이
# 남는다** — 그래서 서버가 다시 본다(딜 소싱 풀 할당이 같은 이유로 두 겹이다).
# 한 줄 지우기에는 이 제한이 없다 — 수정창을 열어 한 줄을 보고 누르는 길이라
# '한 번 더 본다' 를 사람이 이미 한 셈이다.
#
# 누가 지울 수 있나
# -----------------
# **한 줄 고치기와 같은 판정**(`_owned` → `deps.may_manage_team_contacts`)이다.
# 여기서 새로 지으면 화면에 뜬 줄을 눌러도 서버가 404 를 내는, 이 저장소가
# 반복해서 당한 그 어긋남이 또 난다. 팀원은 자기 담당분만, 관리자는 팀 전체다.
#
# 딸린 것은 어떻게 하나
# ---------------------
# 담당자 줄에는 다섯 가지가 걸릴 수 있다.
#
#   · 활동 이력(`ContactActivity`) — **함께 지운다.** 시트의 월별 칸을 줄로
#     편 것이라 그 담당자 줄 밖에서는 뜻이 없다. 두 길 다 그렇게 한다.
#   · 발송 기록(`SendItem`) · 후속 흐름(`SendSequence`) · IR 요청
#     (`IrRequest`) · 미팅(`Meeting`) — **걸려 있으면 지우지 않는다.**
#
# 뒤의 넷을 함께 지우지 않는 이유는 그것이 **팀의 이력**이기 때문이다. 주간·
# 월간 보고가 그 줄들을 세어 실적을 낸다(`services/report.py`) — 담당자 한 줄을
# 정리하려다 지난달 보고 숫자가 조용히 바뀌면, 나중에 어느 쪽이 맞는지 알 수
# 없다. 그렇다고 가리키는 줄만 남기고 지우면 고아 자료가 된다.
#
# 그래서 **막고, 무엇이 몇 건 걸렸는지 세어서 보여 준다.** 막혔다는 말만 하고
# 이유를 감추면 사람은 왜 안 되는지 알 길이 없다 — 실제로 한 줄 지우기가 오래
# 그랬다. 눌러도 아무 일이 없거나 500 이 났고, 화면은 그냥 새로 그려져서
# **지워진 줄 알았다가 그대로 있는 것을 나중에 발견하는** 상태였다.
#
# 막힌 줄에게 남는 길은 **감추기**다. 감추면 표에서 빠지고 발송 대상에서도
# 빠지므로(`contact_rows` · 발송 대상 고르기) 실무에서는 지운 것과 같고,
# 이력은 보고 쪽에 그대로 남는다. 막을 때 그 다음 걸음을 한 줄로 같이 말한다 —
# 안 그러면 사람이 막다른 길에 선다.
# 실제로 정리하려는 80줄은 시트에서 사라진 줄이라 대개 아무 것도 안 걸려 있다.

#: **함께 지우는** 것. `(응답 키, 표, 사람이 읽을 이름)`.
CASCADING_LINKS = (
    ("activities", ContactActivity, "활동 이력"),
    # 보내는 계정 카톡에서의 이 담당자 방 제목(`services/sender_rooms.py`).
    # 담당자 줄이 없어지면 가리킬 곳이 없는 확인 기록이다 — 함께 지운다.
    ("sender_rooms", SenderRoom, "보내는 계정 카톡방 제목"),
    # 리마인드 뒤 `답 없음 · 전화 요청` 표시와 메모(`models.DealFollowup`).
    # 그 사람에 대한 할 일 표시라 담당자 줄이 없어지면 가리킬 곳이 없다 — 함께
    # 지운다. (표시가 설 수 있는 사람은 리마인드가 나간 사람이라 대개 발송
    # 기록이 먼저 지우기를 막는다.)
    ("call_flags", DealFollowup, "전화 요청 표시"),
    # 줄에 붙인 명함 이미지(`services/contact_card.py`) — 줄과 함께 사라진다.
    ("cards", ContactCard, "명함 이미지"),
)

#: 걸려 있으면 **못 지우는** 것들. 같은 모양이다.
BLOCKING_LINKS = (
    ("sends", SendItem, "발송 기록"),
    ("sequences", SendSequence, "후속 발송"),
    ("ir_requests", IrRequest, "IR 요청"),
    ("meetings", Meeting, "미팅"),
)

#: 걸려 있어도 막지도 함께 지우지도 않고 **연결만 끊는** 것.
#:
#: 딜 소싱의 시리즈 A 갈래 줄(`SourcingContact.vc_contact_id`)이다. 그 줄은
#: 투자사 관리 현황과 **따로 사는 사람 명단**이라 투자사 줄이 사라져도 딜 소싱
#: 제안 · 리마인드 · `딜 받음` 이력은 그대로 남아야 하고, 그렇다고 투자사 줄
#: 정리를 막을 까닭도 없다. 끊는 것은 세션 flush 한 자리가 한다
#: (`sourcing_sync.detach` — 한 줄 · 여러 줄 · 탭 지우기가 모두 `db.delete()`
#: 를 지나므로 길마다 적을 것이 없다).
DETACHING_LINKS = (
    ("sourcing", SourcingContact, "딜 소싱 연결"),
)

# 두 목록을 **표 하나도 빠짐없이** 채우는지는 검사가 본다
# (`tests/test_contacts_bulk_delete.py`) — 담당자 줄을 가리키는 표가 새로
# 생기면 거기서 걸린다. 어느 쪽인지 정하지 않은 표가 있으면 그 표는 조용히
# 고아가 되거나, 반대로 아무도 모르게 함께 사라진다.


def _linked_counts(db: Session, ids: List[int], links) -> Dict[str, Dict[int, int]]:
    """`{갈래: {담당자 번호: 몇 건}}`. 줄마다 세지 않고 갈래마다 한 번에 센다."""
    out: Dict[str, Dict[int, int]] = {}
    for key, model, _label in links:
        rows = db.execute(
            select(model.contact_id, func.count(model.id))
            .where(model.contact_id.in_(ids))
            .group_by(model.contact_id)).all()
        out[key] = {int(cid): int(n) for cid, n in rows if cid is not None}
    return out


#: 막는 것이 걸린 줄 하나에 대한 사유. `[(사람이 읽을 이름, 몇 건), …]`.
BlockingWhy = List[Tuple[str, int]]


def _blocking_reasons(db: Session, ids: List[int],
                      linked: Optional[Dict[str, Dict[int, int]]] = None,
                      ) -> Dict[int, BlockingWhy]:
    """**지워도 되는지 가리는 한 자리.** 걸린 줄만 `{번호: [(이름, 건수)]}`.

    한 줄 지우기(`delete_contact`)와 여러 줄 지우기(`bulk_delete_contacts`)가
    **둘 다 이 함수를 읽는다.** 같은 판단을 두 곳에 적으면 반드시 한쪽이
    낡는다 — 표가 하나 늘었을 때 한 길에서는 막히고 다른 길에서는 그대로
    지워지면, 고아 자료가 어느 길로 생겼는지조차 알 수 없다.
    (`tests/test_contact_delete_reason.py` 가 두 길이 이 함수를 지나는지 본다)

    `linked` 는 이미 세어 둔 것이 있으면 다시 세지 않으려고 받는다 — 여러 줄
    지우기는 화면에 보여 줄 합계를 내느라 어차피 한 번 센다.
    """
    linked = _linked_counts(db, ids, BLOCKING_LINKS) if linked is None else linked
    out: Dict[int, BlockingWhy] = {}
    for cid in ids:
        why = [(label, linked[key][cid])
               for key, _model, label in BLOCKING_LINKS if linked[key].get(cid)]
        if why:
            out[cid] = why
    return out


def _blocking_sentence(why: BlockingWhy) -> str:
    """`발송 기록 12건 · 미팅 1건` — **무엇이 몇 건인지** 말한다.

    갈래 이름만 늘어놓으면(`발송 기록 · 미팅`) 사람은 그 줄에 무엇이 얼마나
    걸렸는지 모른 채 "그냥 안 되는구나" 로 끝낸다. 건수가 있어야 한 건짜리
    미팅 하나 때문인지, 손댈 수 없는 이력 뭉치인지 판단이 선다.
    """
    return " · ".join(f"{label} {n}건" for label, n in why)


#: 막았을 때 **다음에 뭘 하면 되는지** 한 줄. 막기만 하고 길을 안 알려 주면
#: 사람이 막다른 길에 선다 — 감추면 실무에서는 지운 것과 같아진다.
BLOCKED_NEXT_STEP = ("이력이 사라지면 지난 주간·월간 보고의 수가 바뀝니다. "
                     "대신 [이 줄 감추기] 를 누르면 표에서 빠지고 딜 소개 발송 "
                     "대상에서도 빠집니다.")


@router.delete("/{contact_id}")
def delete_contact(
    contact_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """담당자 줄 **하나**를 지운다 — 수정창의 [삭제].

    걸린 이력이 있으면 **409 로 막고 무엇이 몇 건인지 말한다.** 예전에는
    활동 이력만 지우고 `db.delete()` 를 던졌는데, 나머지 넷이 걸려 있으면
    외래키에 막혀 500 이 나거나 조용히 실패했다 — 화면은 그냥 새로 그려져서
    **왜 안 지워지는지 알 길이 없었다.**

    무엇이 함께 사라지고 무엇이 막는지는 여러 줄 지우기와 **같은 자리**에서
    가린다(`_blocking_reasons`). 권한도 한 줄 고치기와 같은 `_owned` 다.
    """
    contact = _owned(db, contact_id, user)

    why = _blocking_reasons(db, [contact.id]).get(contact.id)
    if why:
        # 상태 번호는 여러 줄 지우기와 **같은 409** 다. 같은 이유로 막는데
        # 번호가 다르면 화면이 길마다 다르게 받아야 한다.
        raise HTTPException(
            status_code=409,
            detail=(f"{_blocking_sentence(why)}이 걸려 있어 지울 수 없습니다. "
                    + BLOCKED_NEXT_STEP))

    # 함께 지우기로 한 것부터 치운다(지금은 활동 이력 하나). 갈래를 여기서
    # 손으로 적지 않는다 — 목록이 늘면 두 길이 저절로 따라간다.
    for _key, model, _label in CASCADING_LINKS:
        db.query(model).filter(
            model.contact_id == contact.id).delete(synchronize_session=False)

    # `db.delete()` 로 지운다 — flush 를 지나야 수정 로그에 남는다
    # (`services/edit_log.py`, `ACTION_DELETE` 는 자기 담당분이라도 남긴다).
    db.delete(contact)
    db.commit()
    return {"ok": True}


class BulkDeleteIn(BaseModel):
    contact_ids: List[int] = []
    #: **확인 없이는 한 줄도 안 지운다.** 화면은 이 값 없이 한 번 불러 무엇이
    #: 사라지는지 세어 보여 주고, 사람이 [확인] 을 누른 뒤에야 참으로 보낸다.
    #: 확인을 화면에만 두면(`confirm()` 창) 번호를 직접 보내는 길로 80줄이
    #: 아무 말 없이 사라진다 — 되돌릴 수 없는 일이라 서버가 다시 묻는다.
    confirm: bool = False


@router.post("/bulk-delete")
def bulk_delete_contacts(body: BulkDeleteIn, db: Session = Depends(get_db),
                         user: User = Depends(get_current_user)):
    """감춘 줄 여러 개를 **정말로 지운다**(감추기가 아니다).

    `confirm` 없이 부르면 **아무 것도 지우지 않고** 무엇이 사라지는지만 세어
    돌려준다. 화면은 그 수를 사람에게 보여 주고 나서 다시 부른다.

    지운 것은 **줄마다 한 줄씩** 수정 로그에 남는다(`services/edit_log.py`).
    한 건으로 뭉치지 않는 것은 #157 의 판단 그대로다 — 되돌릴 것을 고르려면
    "몇 시에 누가 몇 줄" 이 아니라 **어느 줄이 사라졌는지**가 필요하다.
    자기 담당분을 지워도 남는다(`edit_log.SCOPE_MINE`).
    """
    ids = list(dict.fromkeys(int(i) for i in (body.contact_ids or [])))
    if not ids:
        raise HTTPException(status_code=400, detail="지울 줄을 고르지 않았습니다")

    # 권한 — 한 줄 고치기와 **같은 판정**이다. 남의 담당은 여기서 404 로 끝나고
    # 한 줄도 지워지지 않는다(부분 삭제는 없다).
    rows = [_owned(db, cid, user) for cid in ids]

    if any(not r.is_hidden for r in rows):
        raise HTTPException(
            status_code=400,
            detail="감춘 줄만 지울 수 있습니다 — 먼저 그 줄을 감춰 주세요")

    linked = _linked_counts(db, ids, BLOCKING_LINKS)
    cascading = _linked_counts(db, ids, CASCADING_LINKS)

    # **한 줄 지우기와 같은 자리에서 가린다**(`_blocking_reasons`). 화면에
    # 보여 줄 때는 갈래 이름만 쓴다 — 줄이 80개면 건수까지 다 적을 자리가 없고,
    # 한 줄 지우기는 줄이 하나라 건수까지 말한다.
    reasons = _blocking_reasons(db, ids, linked)
    blocked = [{"id": row.id, "name": row.name or "",
                "why": [label for label, _n in reasons[row.id]]}
               for row in rows if row.id in reasons]

    plan = {
        "total": len(rows),
        "blocked": blocked,
        "deletable": len(rows) - len(blocked),
    }
    # 함께 사라지는 것도, 막는 것도 **세어서 보여 준다** — 몇 건이 걸려
    # 못 지우는지 모르면 체크만 풀고 왜 그런지는 영영 알 수 없고,
    # 무엇이 딸려 나가는지 모르면 누르고 나서 알게 된다.
    for key, _model, _label in CASCADING_LINKS:
        plan[key] = sum(cascading[key].values())
    for key, _model, _label in BLOCKING_LINKS:
        plan[key] = sum(linked[key].values())

    if not body.confirm:
        return {"ok": False, "confirmed": False, "deleted": 0, "plan": plan}

    if blocked:
        # 통째로 거절한다. 걸린 줄만 빼고 나머지를 지우면, 사람이 고른 것과
        # 실제로 사라진 것이 달라진다 — 되돌릴 수 없는 일에서 가장 나쁜 어긋남이다.
        raise HTTPException(
            status_code=409,
            detail=(f"발송 기록·IR 요청·미팅이 걸린 줄 {len(blocked)}개가 "
                    "들어 있어 한 줄도 지우지 않았습니다. 그 줄의 체크를 "
                    "풀고 다시 눌러 주세요."))

    # 딸린 것 중 **함께 지우기로 한 것**부터 치운다(지금은 활동 이력 하나).
    # 로그는 안 남는다 — 그 표는 일부러 안 보는 표다(`edit_log.UNWATCHED`).
    for _key, model, _label in CASCADING_LINKS:
        db.query(model).filter(
            model.contact_id.in_(ids)).delete(synchronize_session=False)

    # **줄마다 지운다.** 한꺼번에 지우면 flush 를 지나지 않아 수정 로그가
    # 통째로 빈다(`edit_log` 머리글의 '한계' 참고). 80줄을 지웠는데 로그가
    # 비는 것이 이 기능의 가장 큰 구멍이다.
    for row in rows:
        db.delete(row)
    db.commit()
    return {"ok": True, "confirmed": True, "deleted": len(rows), "plan": plan}


# ── 명단(탭) 지우기 — 관리자 ────────────────────────────────────────────────
#
# 탭 하나를 지우면서 **그 탭에만 있는 투자사도 함께 지운다.** 다른 탭에도 있는
# 사람은 남기고 이 탭 표시만 뺀다. 무엇을 치우는지는 `sheet_owner` 의
# 「명단(탭) 지우기」 설명에 있다.
#
# 걸음은 [선택 삭제] 와 같다(`bulk_delete_contacts` · `js/tab_delete.js`).
#   ① `confirm` 없이 불러 **세어 본다** — 아무 것도 지우지 않는다.
#   ② 사람이 수를 보고 [확인] 을 누르면 `confirm: true` 로 다시 부른다.
# 확인을 화면에만 두면 주소를 직접 부르는 길로 탭 하나가 사람째 사라진다.
#
# 이력이 걸린 사람도 **함께 지운다** — 한 줄 지우기와 다른 점
# ------------------------------------------------------------
# 한 줄 · 여러 줄 지우기는 발송 기록 · 후속 발송 · IR 요청 · 미팅이 걸리면
# 막는다(`_blocking_reasons`). 탭 지우기도 처음엔 같은 판정을 썼는데, 사용자가
# 정했다 — "이미 이력도 전부 고려를 하고 삭제를 하는 것이기 때문에 그대로
# 삭제하면 됨". 탭을 통째로 지우는 사람은 그 탭의 이력까지 정리하려는 것이다.
#
# 그래서 이 길만 `TAB_PURGE_LINKS`(위 두 목록을 합친 것)를 **전부 함께 지운다.**
# 가리키는 줄만 남기면 고아 자료가 되므로 남김없이 지운다. 대신 세 겹을 두었다.
#   · 미리 세어 보여 준다 — 사람 · 활동 이력 · 발송 기록 · IR 요청 · 미팅이 몇
#     건이고, 지난 보고 · 대시보드 숫자가 줄어든다는 말까지.
#   · **지금 나가는 중인 회차**에 그 사람이 있으면 막는다(`_tab_live_jobs`).
#     발송기가 들고 있는 건을 서버에서 지우면 결과를 돌려줄 곳이 사라진다.
#   · 지우기 **직전에 DB 를 통째로 뜬다**(`_snapshot_before_tab_delete`).
#     뜨지 못하면 지우지 않는다. 잘못 지웠으면 [되돌리기] 화면에 그 지점이 선다.
#
# **관리자만.** 그 탭을 맡은 팀원의 명단 · 대시보드 · 발송 대상이 통째로
# 바뀐다 — 명단 담당 지정 · 숨김과 같은 권한이다(`assign_sheet`).

#: 탭 지우기가 **함께 지우는** 것 — 담당자 줄을 가리키는 표 전부.
#: 두 목록을 합친 것이라 표가 늘어 한쪽에 들어가면 여기도 저절로 따라온다.
#: 발송 기록을 맨 앞에 둔다 — 지운 뒤 회차 수를 다시 셀 때 그것만 본다.
TAB_PURGE_LINKS = (
    tuple(link for link in BLOCKING_LINKS if link[0] == "sends")
    + tuple(link for link in CASCADING_LINKS + BLOCKING_LINKS
            if link[0] != "sends"))

#: 아직 발송기가 들고 있을 수 있는 회차 상태. `queued` 는 곧 집어 가고,
#: `running`·`paused` 는 이미 집어 갔다(`agent_api.poll` · 일시정지).
TAB_LIVE_JOB_STATUSES = ("queued", "running", "paused")


class SheetDeleteIn(BaseModel):
    label: str = ""
    #: 확인 없이는 아무 것도 안 지운다(위 ①②).
    confirm: bool = False


def _tab_live_jobs(db: Session, ids: List[int]) -> List[dict]:
    """지울 사람이 실린 **지금 나가는 중인** 회차. 있으면 탭 지우기를 막는다.

    회차가 끝났거나(`done` …) 아직 안 내보낸 것(`draft` — 예약 대기 포함)은
    괜찮다. 발송기가 손에 쥔 적이 없으니 건을 지워도 헷갈릴 쪽이 없다.
    회차 상태가 어떻든 건 하나가 `sending` 이면 그것도 막는다 — 발송기가 그
    건의 결과를 돌려줄 참이다.
    """
    if not ids:
        return []
    rows = db.execute(
        select(SendJob.id, SendJob.kind, SendJob.status,
               func.count(SendItem.id))
        .join(SendItem, SendItem.job_id == SendJob.id)
        .where(SendItem.contact_id.in_(ids),
               (SendJob.status.in_(TAB_LIVE_JOB_STATUSES))
               | (SendItem.status == "sending"))
        .group_by(SendJob.id, SendJob.kind, SendJob.status)
        .order_by(SendJob.id)).all()
    return [{"job_id": int(jid), "kind": kind or "", "status": status or "",
             "items": int(n)} for jid, kind, status, n in rows]


def _tab_slug(label: str) -> str:
    """파일 이름에 넣을 탭 이름 — 글자 · 숫자 · 한글만 남기고 나머지는 `-`."""
    import re

    slug = re.sub(r"[^0-9A-Za-z가-힣]+", "-", label or "").strip("-")
    return slug[:40] or "tab"


def _snapshot_before_tab_delete(label: str) -> str:
    """지우기 **직전에** DB 를 통째로 뜬다. 만든 파일 이름을 돌려준다.

    일일 백업 · 되돌리기 직전 백업과 같은 방법 · 같은 자리다
    (`services/backup.snapshot` — sqlite 백업 API, 데이터 폴더). 그래서
    관리자의 [되돌리기] 화면에 그대로 한 지점으로 선다.

    실패하면 `BackupError` 등을 그대로 던진다 — 부르는 쪽이 지우기를 멈춘다.
    """
    from ..services import backup

    stamp = clock.now().strftime("%Y%m%d-%H%M%S")
    dst = backup.backup_dir() / (
        f"{backup.BEFORE_TAB_DELETE_PREFIX}{_tab_slug(label)}-{stamp}.db")
    with backup._LOCK:
        backup.snapshot(dst)
    return dst.name


def _recount_jobs(db: Session, job_ids: List[int]) -> int:
    """건을 지운 회차의 수를 남은 건으로 다시 센다. 비어 버린 `draft` 는 취소.

    회차 줄은 지우지 않는다 — 그룹 예약 · 자동 발송 기록이 회차 번호를
    가리키고(`DealQueueItem.job_id` · `AutoSendRun.job_id`), 다른 사람 건이
    섞인 회차는 그대로 살아 있어야 한다. 수는 발송기 결과를 받을 때와 같은
    방식(건에서 다시 센다 — `agent_api`)으로 맞춘다.

    아직 안 내보낸(`draft`) 회차가 텅 비면 `canceled` 로 둔다. 그대로 두면
    예약 시각에 빈 회차가 풀려 발송기 큐에 선다. 돌려주는 값은 취소한 회차 수.
    """
    canceled = 0
    for job_id in sorted(set(job_ids)):
        job = db.get(SendJob, job_id)
        if job is None:
            continue
        counted = dict(db.execute(
            select(SendItem.status, func.count(SendItem.id))
            .where(SendItem.job_id == job_id)
            .group_by(SendItem.status)).all())
        job.total = sum(counted.values())
        job.sent = int(counted.get("sent", 0))
        job.failed = int(counted.get("failed", 0))
        if job.total == 0 and job.status == "draft":
            job.status = "canceled"
            job.finished_at = clock.now_iso()
            canceled += 1
    return canceled


@router.post("/sheets/delete", include_in_schema=False)
def delete_list_sheet(body: SheetDeleteIn, db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    """명단(탭) 하나와 **그 탭에만 있는 투자사**를 이력째 지운다(관리자).

    `confirm` 없이 부르면 세기만 한다 — `plan` 에 이 탭에만 있는 사람 수 ·
    다른 탭에도 있어 남는 사람 수 · 함께 사라지는 활동 이력 · 발송 기록 ·
    후속 발송 · IR 요청 · 미팅 수, 그리고 막는 회차(`live_jobs`).
    """
    from ..deps import admin_only
    from ..models import SheetOwner
    from ..services import edit_log

    admin_only(user)
    label = _sheet_or_400(db, body.label)
    if label == sheet_owner.MANUAL_SHEET:
        # 명단이 아니라 **명단이 없는 줄**을 모아 보여 주는 자리다
        # (`labels_of`). 지울 이름이 줄에 적혀 있지 않아 지워도 다시 선다.
        raise HTTPException(status_code=400,
                            detail=f"'{label}' 은 명단이 아니라 지울 수 없습니다")

    only, shared = sheet_owner.tab_members(db, label)
    ids = [c.id for c in only]
    linked = _linked_counts(db, ids, TAB_PURGE_LINKS)
    live = _tab_live_jobs(db, ids)
    plan = {
        "label": label,
        "only": len(only),
        "shared": len(shared),
        "live_jobs": live,
        # 예전 화면이 읽던 자리 — 이제 이력은 막지 않으므로 늘 비어 있다.
        "blocked": [],
    }
    for key, _model, _label in TAB_PURGE_LINKS:
        plan[key] = sum(linked[key].values())

    if not body.confirm:
        return {"ok": False, "confirmed": False, "plan": plan}

    if live:
        jobs = ", ".join(f"#{j['job_id']}({j['status']} · {j['items']}건)"
                         for j in live)
        raise HTTPException(
            status_code=409,
            detail=(f"지울 투자사가 지금 나가는 중인 발송 회차 {jobs} 에 실려 "
                    "있어 탭을 지우지 않았습니다. 발송이 끝나거나 그 회차를 "
                    "취소한 뒤 다시 눌러 주세요."))

    # ★ 지우기 직전 백업. 못 뜨면 지우지 않는다 — 되돌릴 곳 없이 이력째
    # 지우는 일은 하지 않는다.
    try:
        snap = _snapshot_before_tab_delete(label)
    except Exception as exc:  # noqa: BLE001 — 어떤 실패든 지우기를 멈춘다
        raise HTTPException(
            status_code=500,
            detail=f"지우기 전 백업을 만들지 못해 탭을 지우지 않았습니다: {exc}")

    # 지운 뒤에는 배치도 주인도 없어 알 수 없다 — **먼저** 읽어 둔다.
    back = _back(db, label)
    row = db.execute(select(SheetOwner).where(SheetOwner.label == label)) \
        .scalars().first()
    row_id, owner_id = (row.id, row.user_id) if row is not None else (0, None)
    touched_jobs = [int(j) for j in db.execute(
        select(SendItem.job_id).where(SendItem.contact_id.in_(ids))
        .distinct()).scalars().all()] if ids else []

    # 딸린 것부터 치우고(외래키가 켜져 있어 순서가 틀리면 막힌다) 사람은 줄마다
    # `db.delete()` 로 지운다(flush 를 지나야 줄마다 수정 로그에 남는다).
    if ids:
        # 2단계 자동화의 '보냈다' 줄(`automation_sends.item_id`)이 지울 발송 건을
        # 가리킨다 — **줄은 남기고 건만 떼어 낸다.** 줄을 지우면 그 대상이
        # 보낸 적 없는 것으로 보여 다시 실릴 수 있고(같은 투자사가 다른 명단에도
        # 있으면 그 방으로), 떼어 낸 줄은 중복 막기가 '보낸 것' 으로 센다
        # (`automation_dedup.ledger` · `automation_runner.sent_refs`).
        db.execute(
            update(AutomationSend)
            .where(AutomationSend.item_id.in_(
                select(SendItem.id).where(SendItem.contact_id.in_(ids))))
            .values(item_id=None))
        for _key, model, _label in TAB_PURGE_LINKS:
            db.query(model).filter(
                model.contact_id.in_(ids)).delete(synchronize_session=False)
    canceled = _recount_jobs(db, touched_jobs)
    for contact in only:
        db.delete(contact)
    columns = sheet_owner.drop_label(db, label, shared)

    ctx = edit_log.actor() or {}
    edit_log.log_tab_delete(
        db, actor_user_id=user.id, label=label, sheet_row_id=row_id,
        owner_user_id=owner_id, path=ctx.get("path", ""),
        method=ctx.get("method", ""), href=back, snapshot=snap,
        counts={"tab_deleted_contacts": len(only),
                "tab_kept_contacts": len(shared),
                "tab_deleted_activities": plan.get("activities", 0),
                "tab_deleted_sends": plan.get("sends", 0),
                "tab_deleted_sequences": plan.get("sequences", 0),
                "tab_deleted_ir_requests": plan.get("ir_requests", 0),
                "tab_deleted_meetings": plan.get("meetings", 0),
                "tab_canceled_jobs": canceled,
                "tab_deleted_columns": columns})
    db.commit()
    return {"ok": True, "confirmed": True, "plan": plan,
            "deleted": len(only), "kept": len(shared), "back": back,
            "snapshot": snap, "canceled_jobs": canceled}


def _assign(contact: VcContact, body: ContactIn) -> str:
    """None 은 '변경 없음'. 빈 문자열은 '지움'으로 취급한다(부분 수정 PATCH 의미).

    돌려주는 것은 **화면이 사람에게 보여 줄 한 줄**이다(없으면 빈 문자열).
    서버가 값을 저 혼자 바꿨으면 그렇게 됐다고 말해야 한다 — 아래 참고.
    """
    note = ""
    for field in ("title", "firm", "group_name", "kakao_room_name", "invited_status",
                  "email", "phone", "stages", "sectors", "round_size", "memo", "status",
                  # 시트에 있던 값들 — 화면에서도 고칠 수 있어야 한다.
                  "assignee_name", "department", "office_phone", "office_fax",
                  "address", "card_registered_at", "interest_level",
                  # 스키마(ContactIn)에만 있고 여기 빠져 있어서, 화면에서 고쳐도
                  # 조용히 안 들어갔다 — 요청은 200 으로 끝나는데 값은 그대로다.
                  "kakao_joined", "sourcing_note", "tips_note",
                  # 투자사 대표님 — 스키마가 `O`/`X` 를 1/0 으로 바꿔 온다(`ContactIn._ox`).
                  "is_firm_ceo"):
        value = getattr(body, field)
        if value is not None:
            setattr(contact, field, value.strip() if isinstance(value, str) else value)
    if body.channel_kakao is not None:
        contact.channel_kakao = 1 if body.channel_kakao else 0
    if body.channel_email is not None:
        contact.channel_email = 1 if body.channel_email else 0
    if body.channel_sms is not None:
        contact.channel_sms = 1 if body.channel_sms else 0
    if body.is_hidden is not None:
        contact.is_hidden = 1 if body.is_hidden else 0
    if body.notes is not None:
        # **통째로 덮지 않고 합친다.** 표에서 칸 하나를 고치면 그 칸 하나만
        # 올라온다 — 덮어 버리면 나머지 달의 기록이 그때 사라진다.
        # (`ConsultingCompany` 도 같은 이유로 합친다)
        merged = contact_columns.load_notes(contact.notes)
        merged.update({k: (v or "").strip() for k, v in body.notes.items()})
        if "company_kind" in body.notes:
            # `투자라운드` — 일곱 단계로 맞춰 넣는다(#162 · IR 기업 현황과 같은 손).
            merged["company_kind"] = series_stage.clean(merged["company_kind"])
        contact.notes = contact_columns.dump_notes(merged)

    # ── 연결 단계 ──────────────────────────────────────────────────────────
    #
    # **사람이 고른 값이 언제나 이긴다.** 수정 창에서 고른 단계는 그대로 들어간다.
    # 빈 문자열은 '안 골랐다' 는 뜻이다(담당자 추가 창은 값 없이 열린다) —
    # 여기서만은 빈 값을 '지움' 으로 읽지 않는다. 지울 수 있는 값이 아니다.
    if (body.connect_stage or "").strip():
        stage = body.connect_stage.strip()
        if stage not in sheet_import.CONNECT_LABELS:
            # 모르는 값을 조용히 버리면 화면은 저장된 줄 알고 닫힌다 —
            # 이 저장소가 반복해 당한 부류라 여기서 소리를 낸다.
            raise HTTPException(
                status_code=400,
                detail=f"모르는 연결 상태입니다: {stage}")
        contact.connect_stage = stage

    # 방 이름과 연결 단계가 어긋나면 안 된다. 방 이름을 지웠는데 '연결 완료'로
    # 남으면 발송 대상 목록에는 뜨는데 보낼 방이 없다.
    #
    # **다만 말없이 바꾸지 않는다.** 예전에는 방 이름을 지우기만 하면 코드가
    # 알아서 `진행 중` 으로 되돌렸다. 그래서 카톡방을 나가신 분의 방 이름을
    # 지웠더니 대시보드에 `지금 연결 중 1명` 으로 계속 떴다 — 아무도 연결하고
    # 있지 않은데 화면은 그렇게 말했고, 왜 그렇게 됐는지 어디에도 안 나왔다.
    #
    # 그래서 규칙을 둘로 나눈다.
    #   ① 사람이 단계를 함께 골랐으면 **손대지 않는다.** 수정 창은 늘 고른
    #      값을 함께 보내므로, 화면에서 지우는 길은 언제나 이쪽이다.
    #   ② 단계 없이 방 이름만 지운 요청(스크립트·다른 화면)은 예전처럼
    #      `진행 중` 으로 두되 **그렇게 했다고 응답이 말한다.** 어느 쪽으로
    #      갈지(방 나감인지 다시 연결 중인지)는 코드가 알 수 없어서,
    #      돌이키기 쉬운 쪽(아직 할 일이 남은 쪽)에 둔다.
    if body.kakao_room_name is not None and not (body.connect_stage or "").strip():
        if (contact.kakao_room_name or "").strip():
            contact.connect_stage = sheet_import.STAGE_CONNECTED
        elif contact.connect_stage == sheet_import.STAGE_CONNECTED:
            # 연결됐던 사람이니 미착수로 되돌리지는 않는다.
            contact.connect_stage = sheet_import.STAGE_IN_PROGRESS
            note = ("카톡방 이름을 지워 연결 상태를 "
                    f"'{sheet_import.CONNECT_LABELS[sheet_import.STAGE_IN_PROGRESS]}'"
                    " 으로 바꿨습니다. 방을 나가신 분이면 "
                    f"'{sheet_import.CONNECT_LABELS[sheet_import.STAGE_LEFT_ROOM]}'"
                    " 으로 고쳐 주세요.")
    return note


# --- 참고 시트 --------------------------------------------------------------
#
# 이 라우터는 `/api/contacts` 밑이라 화면 폼이 쓰기엔 주소가 어색하다.
# 참고 시트는 따로 붙인다.

ref_router = APIRouter(tags=["ref-sheets"])


@router.post("/sheets/rename", include_in_schema=False)
def rename_list_sheet(old: str = Form(""), new: str = Form(""),
                      db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    """명단(시트) 탭 이름 바꾸기.

    참고 탭은 이름을 바꿀 수 있는데 명단 탭은 못 바꿨다. 원본 시트에서 이름을
    다듬으면 앱만 옛 이름으로 남는다.

    **옮기는 일은 `sheet_owner.rename` 한 곳이 한다.** 이름은 설정 줄뿐 아니라
    사람·달 칸·달 표시에도 문자열로 박혀 있어서, 여기서 따로 적으면 스크립트로
    바꾼 명단과 화면으로 바꾼 명단이 서로 다르게 갈라진다(거기 설명 참고).

    권한은 **탭 주인과 관리자**다 — 그 탭에 줄을 넣을 수 있는 사람과 같은 판정
    (`sheet_owner.may_add_row`). 남의 탭·풀 탭 이름은 못 바꾼다.
    """
    from fastapi.responses import RedirectResponse

    # 자르는 규칙은 **저장하는 쪽**이 가진 것을 그대로 쓴다. 여기서 안 자르면
    # 긴 이름을 넣었을 때 저장된 이름과 되돌아갈 주소가 갈려 없는 탭이 열린다.
    before, after = (old or "").strip(), sheet_owner.normalize_label(new)
    # 이름 없는 탭은 누를 자리가 없어진다.
    if not before or not after or before == after:
        return RedirectResponse(f"{_back(db, before)}?sheet={quote(before)}", status_code=303)
    if not sheet_owner.may_add_row(db, user, before):
        raise HTTPException(status_code=403,
                            detail="이 탭의 담당 팀원과 관리자만 이름을 바꿀 수 있습니다")

    try:
        sheet_owner.rename(db, before, after)
    except sheet_owner.RenameError as exc:
        # **왜 안 됐는지 화면이 말해야 한다.** 조용히 옛 이름으로 돌아가면
        # 누르는 사람은 저장이 된 줄 알고 창을 닫는다.
        db.rollback()
        return RedirectResponse(
            f"{_back(db, before)}?sheet={quote(before)}&msg={quote(str(exc))}",
            status_code=303)
    db.commit()
    return RedirectResponse(f"{_back(db, after)}?sheet={quote(after)}", status_code=303)


class RefCellIn(BaseModel):
    """표 참고 자료의 칸 하나."""
    row: int
    col: int
    value: str = ""


class RefColumnIn(BaseModel):
    """표 참고 자료의 머리글 하나. 줄 번호가 없다 — `columns` 는 줄이 없다."""
    col: int
    value: str = ""


def _editable_ref(db: Session, sheet_id: int, user: User):
    """고칠 수 있는 참고 자료만 돌려준다.

    이 주소들은 **여러 화면이 같이 쓴다** — 투자사 관리 현황과 투자컨설턴트
    현황이 같은 `/ref-sheets/…` 를 부른다. 화면 접근만 막아 두면 번호만 바꿔
    남의 화면 자료를 지우거나 이름을 바꿀 수 있다.

    `page` 값이 곧 그 자료가 붙은 화면 주소라(`contacts` · `consulting`)
    화면 판정을 그대로 쓴다 — 역할별 규칙을 여기 또 적으면 둘이 어긋난다.
    """
    from ..models import RefSheet

    row = db.get(RefSheet, sheet_id)
    if row is None:
        raise HTTPException(status_code=404, detail="참고 시트를 찾을 수 없습니다")
    if not can_open(user, f"/{row.page or 'contacts'}"):
        raise HTTPException(status_code=403, detail="이 자료를 고칠 권한이 없습니다")
    _consulting_ref_access(row.page, user)
    return row


def _consulting_ref_access(page: str, user: User) -> None:
    """투자현황 화면의 자료면 **그 화면을 볼 수 있는 계정**이어야 한다.

    `can_open` 은 투자컨설턴트인지만 보므로, 투자현황 권한은 여기서 따로 본다.
    판정은 화면이 쓰는 것(`consulting.require_access`)을 그대로 읽는다 —
    만들기·고치기·지우기가 모두 이 함수를 지난다.
    """
    if page == "consulting":
        from .consulting import require_access   # consulting → contacts 를 읽어 순환

        require_access(user)


def _ref_back(row, sheet: str = "") -> str:
    """고치고 나서 돌아갈 화면.

    자료가 붙은 화면으로 돌아가야 한다 — `/contacts` 로 못 박아 두면
    투자컨설턴트 현황에서 스크립트를 고쳤을 때 남의 화면으로 튄다.
    """
    back = f"/{row.page or 'contacts'}?ref={row.id}"
    if sheet:
        back += f"&sheet={quote(sheet)}"
    return back


# 새로 만드는 빈 표의 크기. 표는 **몇 칸짜리인지 정해야 그릴 수 있고**, 줄이
# 하나도 없으면 칸 고치기가 없는 칸이라며 되돌려 보내(`/cell` 의 400) 만들자마자
# 손댈 수 없는 표가 된다. 위끝은 실수로 5000칸짜리를 만들지 않을 만큼만 둔다.
REF_NEW_COLS, REF_NEW_ROWS = 3, 5
REF_MAX_COLS, REF_MAX_ROWS = 12, 60


def _ref_size(raw: str, default: int, top: int) -> int:
    """폼에서 온 칸·줄 수. 숫자가 아니거나 비어 있으면 기본값이다.

    `int = Form(...)` 로 두면 칸을 비운 채 누른 것만으로 422 화면이 뜬다 —
    만들려던 사람은 무엇이 잘못됐는지 모른 채 앱 밖으로 튕긴다.
    """
    try:
        n = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(1, min(top, n))


def _blank_content(kind: str, cols: int, rows: int) -> str:
    """빈 자료의 내용. 모양은 **이미 도는 두 가지** 그대로다(`RefSheet.kind`).

    표의 머리글은 `칸 1 … 칸 N` 로 채운다. 비워 두면 머리행이 빈 줄로 서서
    표가 그리다 만 것처럼 보이고, 칸이 몇 개인지도 화면에 안 남는다.

    줄은 **한 줄씩 새로 만든다** — `[[""] * cols] * rows` 로 두면 모든 줄이
    같은 리스트 하나를 가리켜 칸 하나를 고치면 그 열이 통째로 바뀐다.
    """
    import json

    if kind == "table":
        data = {"columns": [f"열 {i + 1}" for i in range(cols)],
                "rows": [["" for _ in range(cols)] for _ in range(rows)]}
    else:
        data = {"body": ""}
    return json.dumps(data, ensure_ascii=False)


@ref_router.post("/ref-sheets/new", include_in_schema=False)
def new_ref_sheet(page: str = Form(""), title: str = Form(""),
                  kind: str = Form("table"), cols: str = Form(""),
                  rows: str = Form(""), sheet: str = Form(""),
                  db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    """빈 참고 자료 하나 만들기.

    지금까지 참고 자료는 **구글 시트에서 가져와야만** 생겼다. 이름을 바꾸고,
    칸을 고치고, 지우는 길은 전부 화면에 있는데 첫 자료를 세울 자리만 없어서,
    쓰다가 자료 하나가 더 필요해지면 스크립트를 돌릴 사람을 찾아야 했다.

    **모양은 새로 만들지 않는다.** 표(`table`)와 글(`text`) 둘 다 이미 도는
    길이라, 여기서는 그 둘 중 하나로 **빈 것**을 앉히기만 한다 — 만들고 나면
    가져온 자료와 똑같이 칸을 눌러 고치고 이름을 바꾸고 지운다.

    **누가 만들 수 있는가는 여기서 새로 정하지 않는다.** 지우기·이름 바꾸기가
    `_editable_ref` 를 지나 `can_open(user, "/<화면>")` 하나를 읽는데, 만들기만
    다른 규칙을 들면 "지울 수는 있는데 만들 수는 없는 화면" 이 생긴다. 고칠
    자료가 아직 없어서 `_editable_ref` 를 못 쓸 뿐, 보는 것은 같은 판정이다.
    """
    from fastapi.responses import RedirectResponse

    from ..models import RefSheet
    from ..services import ref_panel

    page = (page or "").strip()
    # 어느 화면에 붙일지가 폼에서 온다 — 목록에 없는 값이면 어느 화면에도 안 뜨는
    # 자료가 된다. 만든 사람 눈에는 그냥 사라진 것으로 보이므로 여기서 끊는다.
    if page not in ref_panel.PAGES:
        raise HTTPException(status_code=404, detail="없는 화면입니다")
    if not can_open(user, f"/{page}"):
        raise HTTPException(status_code=403, detail="이 화면에 자료를 만들 권한이 없습니다")
    _consulting_ref_access(page, user)

    def back(msg: str) -> RedirectResponse:
        """만들지 못했으면 **왜 못 만들었는지 적어** 돌려보낸다.

        그냥 되돌아가면 눌렀는데 아무 일도 안 일어난 것으로 보여, 같은 이름을
        몇 번이고 다시 넣게 된다.
        """
        url = f"/{page}?msg={quote(msg)}"
        if sheet:
            url += f"&sheet={quote(sheet)}"
        return RedirectResponse(url, status_code=303)

    name = (title or "").strip()[:80]
    # 이름 없는 탭은 누를 자리가 없어진다 — 이름 바꾸기가 빈 이름을 물리는 것과
    # 같은 이유다(거기서는 쓰던 이름이 남지만, 여기는 남을 이름이 없다).
    if not name:
        return back("참고자료 이름을 적어 주세요")
    if kind not in ("table", "text"):
        return back("표와 글 중에서 골라 주세요")
    # 이 화면의 탭 목록. 한 번만 꺼내 **이름 겹침과 붙일 자리**를 같이 본다.
    siblings = ref_panel.sheets(db, page)
    # 같은 이름이 둘이면 탭 줄에서 갈리지 않는다(둘 다 `📄 같은이름`). 열어 봐야
    # 아는 자료가 되므로 만들기 전에 물린다. **살아 있는 것만** 견준다 — 지운
    # 자료는 탭에 안 서서 헷갈릴 자리가 없다.
    if any(s.title == name for s in siblings):
        return back("이미 쓰고 있는 탭 이름입니다")

    row = RefSheet(
        page=page, title=name, kind=kind, is_active=1,
        content_json=_blank_content(
            kind,
            _ref_size(cols, REF_NEW_COLS, REF_MAX_COLS),
            _ref_size(rows, REF_NEW_ROWS, REF_MAX_ROWS)),
        # 탭 줄 **맨 뒤**에 붙는다. 0 으로 두면 가져온 자료 사이에 끼어들어,
        # 방금 만든 것을 눈으로 찾아야 한다.
        position=max((s.position or 0) for s in siblings) + 1 if siblings else 0,
    )
    db.add(row)
    db.commit()
    # 만들어 놓고 어디 있는지 찾게 하지 않는다 — 그 탭을 연 채로 돌려보낸다.
    return RedirectResponse(_ref_back(row, sheet), status_code=303)


@ref_router.patch("/api/ref-sheets/{sheet_id}/cell", include_in_schema=False)
def edit_ref_cell(sheet_id: int, body: RefCellIn, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    """표 참고 자료의 칸 고치기.

    보기만 되던 자료다. 스크립트·성격 정리는 쓰면서 다듬는 것이라, 고치려고
    구글 시트를 따로 열어야 하면 화면 안으로 들여온 뜻이 없다.
    """
    import json

    row = _editable_ref(db, sheet_id, user)
    if row.kind != "table":
        raise HTTPException(status_code=404, detail="표 참고 자료가 아닙니다")
    data = json.loads(row.content_json or "{}")
    rows = data.get("rows") or []
    if not (0 <= body.row < len(rows)) or not (0 <= body.col < len(rows[body.row])):
        raise HTTPException(status_code=400, detail="없는 칸입니다")
    rows[body.row][body.col] = body.value.strip()
    data["rows"] = rows
    row.content_json = json.dumps(data, ensure_ascii=False)
    db.commit()
    return {"ok": True}


@ref_router.patch("/api/ref-sheets/{sheet_id}/column", include_in_schema=False)
def edit_ref_column(sheet_id: int, body: RefColumnIn, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    """표 참고 자료의 **머리글** 고치기.

    표를 화면에서 세울 수 있게 되면서 머리글이 `칸 1 · 칸 2 …` 로 선다
    (`_blank_content`). 표는 세울 수 있는데 그 칸을 뭐라 부르는지 정할 길이
    없으면 이름 없는 표가 그대로 굳는다. 화면에서는 **칸과 똑같이 눌러서**
    고친다(`js/ref_edit.js` — 같은 손잡이·같은 입력칸이다).

    **`/cell` 을 늘리지 않고 따로 둔다.** 자료에서 `columns` 는 `rows` 와 다른
    자리이기도 하지만, 무엇보다 **빈 값 규칙이 서로 반대다** — 빈 칸은 그냥 빈
    칸이고(표를 세우면 칸이 전부 비어 있다) 지우는 길이기도 한데, 빈 머리글은
    표를 그리다 만 것으로 보인다. 한 손잡이에 두 규칙을 묶으면 `row` 를 빠뜨린
    요청이 칸 대신 머리글을 덮고, `없는 칸입니다` 라는 대답이 머리글에는 맞지도
    않는다. 줄글(`/body`)과 칸(`/cell`)이 이미 **자료의 어느 부분을 고치는가**로
    갈려 있어, 세 번째 부분인 머리글도 그 결을 따른다.

    **누가 고칠 수 있는가는 여기서 새로 정하지 않는다** — 칸 고치기·이름
    바꾸기·지우기와 같은 `_editable_ref` 하나를 지난다. 그래서 가져온 표든
    화면에서 만든 표든 구분이 없다: 자료(`rows`)는 그대로 두고 부르는 이름만
    바꾸는 것이라, 탭 이름 바꾸기(`/rename`)가 이미 하는 일과 같다.

    **같은 이름이 두 칸에 와도 막지 않는다.** 탭 이름은 그 글자 하나로 탭을
    가리켜서 겹치면 갈리지 않지만(`/ref-sheets/new` 가 물리는 이유), 머리글은
    자리가 가리킨다 — `1월`·`1월`, `비고`·`비고` 로 겹쳐 쓰는 표가 실제로 있고,
    가져온 표가 이미 그렇게 생겼으면 막는 순간 **그 표는 못 고치는 표**가 된다.
    """
    import json

    row = _editable_ref(db, sheet_id, user)
    if row.kind != "table":
        raise HTTPException(status_code=404, detail="표 참고 자료가 아닙니다")
    data = json.loads(row.content_json or "{}")
    columns = data.get("columns") or []
    if not (0 <= body.col < len(columns)):
        raise HTTPException(status_code=400, detail="없는 머리글입니다")
    # 빈 머리글은 머리행이 빈 줄로 서서 표가 그리다 만 것처럼 보이고, 칸이 몇
    # 개인지도 화면에 안 남는다(빈 표에 `칸 1 … 칸 N` 을 채워 두는 것과 같은
    # 이유 — `_blank_content`). **조용히 옛 이름으로 되돌리지 않는다**: 화면이
    # 이 대답을 보고 되돌리면서 왜 안 됐는지 말한다.
    name = body.value.strip()
    if not name:
        raise HTTPException(status_code=400, detail="머리글 이름을 적어 주세요")
    columns[body.col] = name
    data["columns"] = columns
    row.content_json = json.dumps(data, ensure_ascii=False)
    db.commit()
    return {"ok": True}


@ref_router.post("/ref-sheets/{sheet_id}/body", include_in_schema=False)
def edit_ref_body(sheet_id: int, body: str = Form(""), sheet: str = Form(""),
                  db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    """줄글 참고 자료 고치기.

    줄글은 칸으로 나뉘어 있지 않아 통째로 고친다 — 표로 쪼개면 내용이 칸에
    잘려 사라진다.
    """
    import json

    from fastapi.responses import RedirectResponse

    row = _editable_ref(db, sheet_id, user)
    data = json.loads(row.content_json or "{}")
    data["body"] = body.replace("\r\n", "\n")
    row.content_json = json.dumps(data, ensure_ascii=False)
    db.commit()
    return RedirectResponse(_ref_back(row, sheet), status_code=303)


@ref_router.post("/ref-sheets/{sheet_id}/rename", include_in_schema=False)
def rename_ref_sheet(sheet_id: int, title: str = Form(""), sheet: str = Form(""),
                     db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    """참고 탭 이름 바꾸기.

    이름이 원본 시트의 탭 이름 그대로라 길고(`40개사 스타트업 매월 1회
    리마인드 카톡 가이드`) 무엇을 여는 탭인지 한눈에 안 들어온다. 자료는
    그대로 두고 부르는 이름만 바꾼다.
    """
    from fastapi.responses import RedirectResponse

    row = _editable_ref(db, sheet_id, user)
    # 이름 없는 탭은 누를 자리가 없어진다 — 비우려 하면 그냥 두던 이름을 쓴다.
    name = (title or "").strip()
    if name:
        row.title = name[:80]
        db.commit()
    return RedirectResponse(_ref_back(row, sheet), status_code=303)


@ref_router.post("/ref-sheets/{sheet_id}/delete", include_in_schema=False)
def delete_ref_sheet(sheet_id: int, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    """참고 탭 지우기.

    다 옮겨 놓고 쓰면서 추리는 것이 순서라, 안 쓰는 탭이 남아 있으면 자리만
    차지한다. **지우지 않고 감춘다** — 원본 시트를 다시 받아 오지 않아도
    되돌릴 수 있어야 한다.
    """
    from fastapi.responses import RedirectResponse

    row = _editable_ref(db, sheet_id, user)
    row.is_active = 0
    db.commit()
    # 지운 탭은 다시 열 수 없으니 `?ref=` 없이 그 화면만 연다.
    return RedirectResponse(f"/{row.page or 'contacts'}", status_code=303)
