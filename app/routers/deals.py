"""딜소개 보내기 — preview + send-list creation (ROADMAP task 1.5, FEATURE_SPEC §5 ①~⑥)."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

from typing import List, Optional, Sequence

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from .. import clock
from ..db import get_db
from ..deps import get_current_user, no_send_as_member, now_iso
from ..models import (
    SEND_KINDS,
    STARTUP_MSG_KIND,
    STARTUP_SEND_KIND,
    DealBatch,
    DealBatchCompany,
    IrCompany,
    MessageTemplate,
    SeriesACompany,
    SendItem,
    SendJob,
    SourcingContact,
    User,
    VcContact,
)
from ..services import mail_attach, mail_sender, mailer, matcher
from ..services import message_composer as mc
from ..services import (deal_history, deal_numbers, deal_queue, group_name, ir_attach,
                        ir_kakao, ir_monthly, ir_outreach, manual_send, pipeline,
                        scheduled_send,
                        sender_rooms, series_a_share,
                        sheet_owner, sourcing_link, sourcing_msg,
                        sourcing_receipts, sourcing_sync,
                        startup_outreach, startup_send, template_pick,
                        twin_send)
from ..services.message_composer import MAX_COMPANIES_PER_SEND

router = APIRouter(prefix="/api/deals", tags=["deals"])


# --- helpers ---------------------------------------------------------------

def _to_company_view(c: IrCompany) -> mc.CompanyView:
    return mc.CompanyView(
        name=c.name,
        sector_major=c.sector_major,
        sector_minor=c.sector_minor,
        one_liner=c.one_liner,
        revenue_recent=c.revenue_recent,
        funding_total=c.funding_total,
        raise_target=c.raise_target,
        pre_value=c.pre_value,
        competitiveness=c.competitiveness,
        summary=c.summary,
    )


def _to_contact_view(c) -> mc.ContactView:
    """VcContact 든 SourcingContact 든 문구가 필요로 하는 것은 셋뿐이다."""
    return mc.ContactView(name=c.name, title=c.title, firm=c.firm)


def _template_body(db: Session, user_id: int, kind: str, fallback: str) -> str:
    """이 사람이 이 종류에 쓸 문구. 없으면 코드에 적힌 폴백.

    고르는 규칙은 `template_pick.pick()` 한 곳에 있다 — 딜소개와 딜 소싱이
    서로 다른 규칙으로 고르면 같은 사람이 화면마다 다른 문구를 받는다.

    폴백은 팀 기본이 여럿인데 아직 아무것도 고르지 않았을 때도 쓰인다.
    코드에 적힌 한 문장이라 누구에게나 같다 — 문구가 비어 나가는 것보다는
    같은 문장이 나가는 편이 낫고, 그동안 문구 화면에는 "골라 주세요" 가 뜬다.
    """
    t = template_pick.pick(db, user_id, kind)
    return t.body if t else fallback


def _has_history(db: Session, contact_id: int) -> bool:
    return db.query(
        exists().where(SendItem.contact_id == contact_id, SendItem.status == "sent",
                       SendItem.job_id.in_(
                           select(SendJob.id).where(SendJob.kind.in_(SEND_KINDS))))
    ).scalar()


def _template_body_by_id(db: Session, user: User, template_id: Optional[int],
                         kind: Optional[str] = None) -> Optional[str]:
    """발송 화면에서 고른 문구. 남의 개인 문구는 쓸 수 없다.

    `kind` 를 주면 **그 종류의 문구만** 받는다. 딜 소싱 제안은 한 탭에서 문구
    종류를 둘 중에 고르는데(처음 안내 · 월간 리마인드), 옛 고르개에 남은 처음
    안내 번호가 리마인드 회차에 실려 오면 이미 참여한 분께 참여 방법이 나간다.
    """
    if not template_id:
        return None
    t = db.get(MessageTemplate, template_id)
    if t is None:
        return None
    if t.user_id is not None and t.user_id != user.id:
        return None
    if kind and t.kind != kind:
        return None
    return t.body


# 보내는 방식. 화면의 탭과 1:1로 맞춘다.
MODE_DEAL = "deal"          # 인사말 + 안내문 + 기업 목록
MODE_ASK = "ask"            # 선호 분야 묻기
MODE_REMIND = "remind"      # 리마인드
MODE_MEETING = "meeting"    # 미팅 요청
MODE_IR = "ir"              # IR 자료 전달
MODE_REVIEW = "review"      # 미팅 후기 — 미팅 열흘 뒤 결과 문의
# IR 자료 검토 요청 — 자료를 보낸 뒤 "검토해 보셨는지"(#79). 문구만 나가고, 회차에
# `topic` 으로 표시가 남아 `/ir` 「전달한 자료」 상태가 읽는다(`pipeline.IR_REVIEW_KIND`).
MODE_IR_REVIEW = "ir_review"
# 딜 소싱 제안 — 받는 사람이 다른 명단(딜 소싱)에 있고, 부탁하는 것도 다르다.
# 우리 딜을 보여 주는 게 아니라 **당신이 뺀 딜을 달라**고 청한다.
MODE_SOURCING = "sourcing"
# 스타트업 월간 발송 — 받는 사람이 **투자사가 아니라 스타트업 대표**다.
#
# 앞의 것들과 다른 점이 셋이다.
#   · 받는 줄이 `ir_companies` 다(사람 표가 아니라 기업 표).
#   · 문구를 여기서 짓지 않는다 — `services/ir_kakao.py` 하나가 짓는다.
#     그래서 `FOLLOW_UP_MODES` 에도 `MODE_TEMPLATE_KIND` 에도 줄이 없다
#     (머리말 문구틀은 `ir_kakao.KIND` 가 안다).
#   · **정해진 한 계정만** 쓸 수 있다(`services/startup_send.may_send`).
MODE_STARTUP = "startup"
# 스타트업 안내 카톡 — 각자 맡은 스타트업(좌측 [스타트업] 명단의 **내 줄**)에
# 고른 문구 하나(투자유치 문의 · 견적서 안내 · 무료 투자유치 제안)를 보낸다.
#
# 월간 발송(`MODE_STARTUP`)과 다른 점:
#   · 받는 줄이 명단의 줄(`VcContact`)이다 — 기업 표가 아니다.
#   · 딜소개처럼 **각자** 자기 줄에 보낸다(정해진 한 계정이 아니다).
#   · 문구는 화면이 고른 문구틀(`req.topic`)과 사람이 고친 본문(`req.body`)을
#     `services/startup_outreach.render` 가 줄마다 채운다.
MODE_STARTUP_MSG = "startup_msg"
# 같은 안내 카톡을 **IR 기업 현황 › IR 기업현황 탭**에서 기업 줄(`IrCompany`)로 보낸다
# (11/11 · `services/ir_outreach.py`). 받는 방은 그 기업의 대표 카톡방이고, 그 제목이
# 스타트업 월간 발송 계정 카톡의 것이라 **회차는 그 계정 것**으로 선다(묶음은 세운 사람).
MODE_STARTUP_MSG_IR = "startup_msg_ir"

#: IR 자료 검토 요청(#79)의 폴백 — 문구 관리에 팀 문구가 없을 때.
IR_REVIEW_FALLBACK = ("지난번 전달드린 IR 자료는 검토해 보셨을지요?\n"
                      "궁금하신 점이나 추가로 필요하신 자료 있으시면 말씀 부탁드립니다.")

# 딜소개 말고는 전부 **기업 목록 없이 문구만** 나간다.
# 이미 목록을 받은 사람에게 같은 목록을 다시 밀어 넣는 것은 후속이 아니라 재발송이다.
#
#   방식 → (문구 종류, 템플릿이 없을 때 쓸 문구, 단계)
FOLLOW_UP_MODES = {
    MODE_ASK: ("ask_preference",
               "선호하는 기업분야 말씀해주시면 맞추어 딜 공유해드리겠습니다.",
               mc.STAGE_REMIND),
    MODE_REMIND: ("closing_remind",
                  "지난번 공유드린 기업들 검토 중 궁금하신 점 있으시면 말씀 부탁드립니다.",
                  mc.STAGE_REMIND),
    MODE_MEETING: ("closing_meeting",
                   "다음주 또는 다다음주 20~30분 정도 간단히 미팅 가능하실지요?",
                   mc.STAGE_MEETING),
    # IR 자료 전달은 기업을 고르지만 **목록을 다시 나열하지 않는다**.
    # 이미 목록을 본 사람이 "그 중 몇 번을 달라"고 답한 상황이라,
    # 번호와 이름만 짚어 주면 된다.
    # 인사는 인사말이 맡는다 — 여기에 또 넣으면 인사가 두 번 나간다.
    #
    # **{자료링크} 를 뺐다.** 구글 드라이브 링크를 문구에 실어 보내는 방식은
    # 폐기했다 — 자료는 이제 사람이 PC 카톡에서 파일로 직접 첨부한다.
    MODE_IR: ("ir_delivery",
              "{기업목록} IR deck 먼저 전달드리겠습니다.",
              mc.STAGE_REMIND),
    # 리마인드와 같은 단계(2)다 — 원래 요청이 "전달한 자료 → 리마인드". 문구는 팀이
    # 문구 관리에서 쓴다. 폴백은 `scripts/bootstrap.TEAM_TEMPLATES` 와 글자까지 같다.
    MODE_IR_REVIEW: (pipeline.IR_REVIEW_KIND, IR_REVIEW_FALLBACK, mc.STAGE_REMIND),
    # 미팅 뒤 열흘쯤 지나 결과를 묻는다. 원본 시트에도 "결과확인전화가 없으면
    # 계약을 잊어버리는 경우가 발생할 수 있습니다" 라고 적혀 있었다.
    MODE_REVIEW: ("meeting_review",
                  "지난번 미팅은 어떻게 보셨는지요? 검토 진행 상황이 궁금합니다.",
                  mc.STAGE_MEETING),
    # 문구는 갈래마다 다르다(호칭·개수·범위). 여기 폴백은 쓰이지 않는다 —
    # `sourcing_msg.body_for()` 가 갈래를 보고 고른다.
    MODE_SOURCING: (sourcing_msg.KIND, "", mc.STAGE_REMIND),
}
#: 선호 분야 묻기 회차의 표시(`SendJob.topic`, #101). 단계가 리마인드와 같아 이 표시가
#: 없으면 둘이 갈리지 않는다 — 리마인드 구역의 `선호 투자분야가 빈 분` 묶음이 이것으로
#: 최근에 물은 분을 뺀다(`followups.no_sector_rows`). 10/30 전 묻기에는 표시가 없다.
ASK_TOPIC = FOLLOW_UP_MODES[MODE_ASK][0]
#: IR 자료 전달에서 **파일명이 없어 이번에 못 보낸 기업**을 글 끝에 알리는 한 줄(#53).
#: `{기업목록}` 에는 못 보낸 기업이 번호와 함께 들어간다(`deal_numbers.company_list`).
IR_LATER_KIND = "ir_delivery_later"
IR_LATER_FALLBACK = "{기업목록} 자료는 준비되는 대로 추후 보내 드리겠습니다."
#: 리마인드를 받는 분의 **선호 투자분야(`VcContact.sectors`)가 비었으면** 글 끝에
#: 빈 줄 하나 두고 붙는 되묻는 말(10/28). 관리자가 문구 화면에서 고친다 — 글자까지
#: `scripts/bootstrap.TEAM_TEMPLATES` 의 같은 종류와 같아야 한다.
REMIND_NO_SECTOR_KIND = "closing_remind_no_sector"
REMIND_NO_SECTOR_FALLBACK = "선호하는 기업분야 말씀주시면\n맞추어\n딜 공유 드리겠습니다."
#: 딜 소개가 나간 **뒤에 같은 방에 따로 보내는 한 통**(선택). 팀 기본 문구도 폴백도
#: 없다 — 이 종류의 문구가 없는 계정은 지금까지와 글자 하나 다르지 않다.
AFTER_DAY1_KIND = "after_day1"
#: 투자사에 가는 **모든 글 맨 아래** 서명(12/08) — 딜 소개 · 리마인드 · 미팅 요청 ·
#: 자료 전달 · 딜 소싱 · 자동화 글이 다 이 함수(`_compose_for_contact`)를 지난다
#: (A3 채널방 글은 `channel_top.message` 가 따로 붙인다).
#: 폴백 없음 — 문구가 없으면 지금까지와 글자 하나 다르지 않다.
SIGNATURE_KIND = "signature"
#: 선호 분야를 물은 분께 **다시 묻지 않는 날 수**(#101) — 사람 단위로 중복 발송을 막는다.
ASK_AGAIN_DAYS = 30
#: 이날부터 리마인드 끝에 위 되묻는 말이 붙었다 — 그 전 리마인드는 묻지 않았다.
REMIND_ASKS_SINCE = "2026-10-28"


def asked_lately(db: Session, contact_ids, today: date, *, reminds: bool) -> set:
    """최근 `ASK_AGAIN_DAYS` 일 안에 선호 분야를 물은 분(#101).

    묻기 회차(`ASK_TOPIC`)에 든 분, `reminds` 면 `REMIND_ASKS_SINCE` 뒤 리마인드
    회차(`deal_intro` · 단계 2 · 표시 없음)에 든 분까지. 대기·보내는 중도 든다 —
    세워 둔 회차가 곧 나간다. 실패·취소는 안 나간 것이라 안 든다.
    표시 없이 나간 옛 묻기는 10/28 뒤 것만 리마인드로 잡힌다(같은 모양이다).
    """
    since = (today - timedelta(days=ASK_AGAIN_DAYS)).isoformat()
    when = func.coalesce(SendItem.sent_at, SendItem.created_at)
    which = SendJob.topic == ASK_TOPIC
    if reminds:
        which = or_(which, and_(SendJob.kind == "deal_intro", SendJob.topic.is_(None),
                                SendItem.stage == mc.STAGE_REMIND,
                                when >= REMIND_ASKS_SINCE))
    return set(db.execute(
        select(SendItem.contact_id)
        .join(SendJob, SendJob.id == SendItem.job_id)
        .where(SendItem.contact_id.in_(list(contact_ids)),
               SendItem.status.in_(("pending", "sending", "sent")),
               when >= since, which)
    ).scalars())
#: 고른 기업 모두 파일명이 없을 때 — 발송 목록을 안 만들고 요청도 닫지 않는다.
IR_NOTHING_NOTE = "보낼 자료가 하나도 없습니다 — 요청은 그대로 남습니다"
#: 발송 화면의 **탭 → 문구 종류**. 한 곳에서 정해 두고 문구 관리 화면이
#: 이것을 읽어 "어느 탭에서 쓰는 문구인지" 를 적는다 — 안 그러면 문구가
#: 열다섯 종류인데 어느 것을 고쳐야 그 탭이 바뀌는지 알 수 없다.
MODE_TEMPLATE_KIND = {
    MODE_DEAL: "closing_day1",
    MODE_IR: "ir_delivery",
    MODE_IR_REVIEW: pipeline.IR_REVIEW_KIND,
    MODE_REMIND: "closing_remind",
    MODE_MEETING: "closing_meeting",
    MODE_REVIEW: "meeting_review",
    MODE_ASK: "ask_preference",
    MODE_SOURCING: sourcing_msg.KIND,
}

MODE_TITLES = {
    MODE_ASK: "선호 분야 묻기",
    MODE_REMIND: "리마인드",
    MODE_MEETING: "미팅 요청",
    MODE_IR: "IR 자료 전달",
    MODE_IR_REVIEW: "IR 자료 검토 요청",
    MODE_REVIEW: "미팅 후기",
    MODE_SOURCING: "딜 소싱 제안",
    MODE_STARTUP: "스타트업 월간 발송",
    MODE_STARTUP_MSG: startup_outreach.LABEL,
    MODE_STARTUP_MSG_IR: startup_outreach.LABEL,
}
MODE_TITLES[MODE_DEAL] = "딜 소개"

#: 한 탭 안에서 [보낼 문구]로 고르는 **또 하나의 문구 종류**와 그 이름.
#:
#: 지금은 딜 소싱 제안의 **월간 리마인드** 하나다 — 받는 사람(딜 소싱 명단)도
#: 보내는 길(미리보기 · 발송 목록 · 예약 · 발송 상한)도 처음 안내와 같고 글만
#: 다르다. 그래서 탭을 새로 내지 않고 그 탭 안에서 고른다. 잡 종류도
#: `sourcing_intro` 그대로다(발송 프로그램이 아는 종류) — 무슨 글이었는지는
#: `SendJob.topic` 이 담는다.
#:
#: 이 이름은 회차명(`09/09 (딜 소싱 리마인드)`)과 문구 화면의 구간 이름에 쓰인다.
#:
#: **Series A 딜 공유**도 같은 탭 안의 셋째 글이다 — 받는 사람은 시리즈 A 갈래
#: 심사역뿐이고, 글에 `Series A 이상 딜 소싱` 탭의 기업이 덩어리째 들어간다
#: (`services/series_a_share.py`). 보내는 길은 위 둘과 같다.
TOPIC_TITLES = {sourcing_msg.REMIND_KIND: "딜 소싱 리마인드",
                sourcing_msg.SHARE_KIND: series_a_share.LABEL}
#: 월간 리마인드에서 **이 달 딜 받음** 인 분을 가리키는 말 — 미리보기 경고와
#: 발송 목록에서 뺀 이유가 같은 글자를 쓴다.
RECEIVED_NOTE = "이번 달 딜 받음"
#: 딜 소싱에 **불참여** 인 분 — 미리보기 경고와 발송을 막는 말이 같은 글자다.
#: `불참여` 는 딜 소싱 화면의 `참여` 칸이나 투자사 관리 현황의 `딜 소싱`
#: 칸(체크를 푼 갈래)에서 선다(`services/sourcing_sync.py`).
OUT_NOTE = "딜 소싱 불참여"
#: 딜 소싱에 **아직 동의하지 않은** 분 — `참여 의사를 물어보는 중` 이나 사람이 적은
#: 문구(`sourcing_sync.takes_part` 는 정확히 `참여` 만 받는다). 불참여와 사정이 달라
#: 따로 말한다 — 동의하시면 딜 소싱 화면에서 `참여` 로 바꾸면 된다. `{value}` 는 적힌 값.
PENDING_NOTE = "딜 소싱 참여 확인 전({value}) — 동의하시면 딜 소싱 화면에서 '참여' 로 바꾼 뒤 보내세요"
#: 참여 안내(처음)에서 빠지는 **사람이 적은 문구** — 뜻을 몰라 안 보낸다(`sourcing_sync.can_get_invite`).
CUSTOM_NOTE = ("딜 소싱 참여 칸이 직접 적은 문구({value}) — 검토 가능 심사역 참여 안내는 "
               "제안 대기중 · 물어보는 중인 분께만 나갑니다")
#: 참여 안내(처음)에서 빠지는 **이미 참여 중인** 분 — 청할 일이 없다.
JOINED_NOTE = ("이미 딜 소싱 참여 중 — 검토 가능 심사역 참여 안내는 제안 대기중 · "
               "물어보는 중인 분께만 나갑니다")


def _not_taking_part(contact, topic: str = "") -> str:
    """이 글을 **받지 않는** 까닭(`OUT_NOTE` · `PENDING_NOTE` · `CUSTOM_NOTE` ·
    `JOINED_NOTE`). 받으면 빈 글자.

    참여 안내(처음)는 `can_get_invite`(제안 대기중 · 물어보는 중만), 월간
    리마인드 · Series A 딜 공유는 `takes_part`(정확히 `참여`)다."""
    invite = topic == sourcing_msg.KIND
    if (sourcing_sync.can_get_invite if invite else sourcing_sync.takes_part)(contact):
        return ""
    if sourcing_sync.is_left(contact):
        return OUT_NOTE
    if invite and sourcing_sync.takes_part(contact):
        return JOINED_NOTE
    note = CUSTOM_NOTE if invite else PENDING_NOTE
    return note.format(value=sourcing_sync.participation_of(contact))


#: 딜 소싱 줄에 **보낼 방이 없다** — 미리보기 경고와 발송 목록에서 뺀 이유.
#: 어느 갈래도 투자사 방을 이어받지 않으므로(`sourcing_link.linked_rooms`)
#: 자기 방 이름이 없으면 여기 걸린다 — 딜 소싱 화면의 [방 후보 찾기]로 채운다.
NO_ROOM_NOTE = "딜 소싱 카톡방 없음 — 딜 소싱 화면의 [카톡방 후보 찾기]로 보내는 분 카톡에서 찾아 확정하세요"
#: 딜 소개에 **따로 딜을 받는 갈래**(`group_name.SEPARATE`)가 섞였다 — 막지 않고
#: 말만 한다. 그 칩만 골라 따로 보내는 길이 이 화면이기 때문이다. `{n}` 은 인원.
SEPARATE_NOTE = f"{group_name.SEPARATE} {{n}}명이 들어 있습니다 — 이분들은 별도 딜 소개 대상입니다"
#: 딜 소개에 아직 기업을 안 고른 것 — 사람마다의 경고(`○○○: 선택된 기업이 없습니다.`)
#: 로 세우면 경고 칸에 오류문이 본문처럼 섰다. 고르기 전의 **빈 상태**라 미리보기 위에
#: 한 줄로만 적는다(`deals.js` 의 `renderPreview`). 발송은 원래대로 서버가 막는다
#: (`build_send_list` — 기업 1~10개).
NO_COMPANIES_NOTE = "선택된 기업이 없습니다 — ① 에서 기업을 골라 주세요."
#: 미팅 후기 탭 — **자동화(A7)가 이미 물은** 분(#31). 막지 않고 말만 한다.
AUTO_ASKED_NOTE = ("자동 문의함 {day} — 미팅 후 검토결과 문의 자동화가 이미 물었습니다. "
                   "같은 글을 또 보내기 전에 답이 왔는지 보세요")
#: 문구 화면(`/templates`)이 그 탭 아래에 구간을 하나 더 세울 때 읽는다.
MODE_TOPIC_KINDS = {MODE_SOURCING: ((sourcing_msg.REMIND_KIND, sourcing_msg.REMIND_LABEL),
                                    (sourcing_msg.SHARE_KIND, series_a_share.LABEL))}


def _sourcing_topic(mode: str, raw: Optional[str]) -> str:
    """딜 소싱 제안의 [보낼 문구] — `sourcing_intro` · `sourcing_remind` · `sourcing_deal_share`.

    다른 방식은 빈 글자다(그쪽의 `topic` 은 스타트업 안내 카톡이 쓰는 다른 값).
    모르는 값은 **처음 안내로 짐작하지 않고 멈춘다**(`sourcing_msg.topic_of`).
    """
    if mode != MODE_SOURCING:
        return ""
    topic = sourcing_msg.topic_of(raw)
    if topic is None:
        raise HTTPException(status_code=400,
                            detail="보낼 문구를 고르세요 — 검토 가능 심사역 참여 안내 · "
                                   f"{sourcing_msg.REMIND_LABEL} · "
                                   f"{series_a_share.LABEL}")
    return topic


def _load_series_a(db: Session, ids: List[int]) -> list:
    """Series A 딜 공유에 실을 기업 — 고른 차례 그대로, 없는 번호는 404."""
    try:
        return series_a_share.load(db, ids)
    except series_a_share.MissingCompany as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None


def _check_series_a_count(ids: List[int]) -> None:
    if not (1 <= len(set(ids)) <= MAX_COMPANIES_PER_SEND):
        raise HTTPException(
            status_code=400,
            detail=f"Series A 이상 딜 소싱 기업을 1~{MAX_COMPANIES_PER_SEND}개 선택하세요")


def _check_per_person(n: int) -> None:
    """사람당 보낼 기업 수 — 1~10. 화면 고르개를 좁혀 두어도 주소로는 무엇이든 온다."""
    lo, hi = series_a_share.PER_PERSON_MIN, series_a_share.PER_PERSON_MAX
    if not (lo <= n <= hi):
        raise HTTPException(status_code=400,
                            detail=f"사람당 보낼 기업 수는 {lo}~{hi}개로 정하세요")


# IR 자료 전달은 기업을 고른다(무엇을 보내는지 알아야 한다).
# 나머지 후속 문구는 기업과 무관하다.
MODES_WITH_COMPANIES = {MODE_DEAL, MODE_IR}


def opening_is_included(mode: str) -> bool:
    """이 방식이 인사말을 붙이는가.

    인사말은 **기본으로 붙인다.** 빼는 것은 선호 분야를 되물을 때뿐이다 —
    그건 이미 대화가 오간 방에 한 줄만 덧붙이는 것이라 다시 인사하면
    어색하다. 화면 기본값과 같아야 한다(deals.js) — 다르면 미리보기와
    실제로 나가는 것이 달라진다.

    문구 화면도 이 판단을 그대로 쓴다. 두 곳에서 따로 정하면 "합쳐 보여 준
    문구"와 "실제로 나가는 문구"가 인사말 한 덩어리만큼 어긋난다.
    """
    return mode != MODE_ASK


def _compose_for_contact(
    db: Session, user: User, contact: VcContact, companies: List[IrCompany],
    opening_template_id: Optional[int] = None,
    closing_template_id: Optional[int] = None,
    mode: str = MODE_DEAL,
    include_opening: Optional[bool] = None,
    closing_override: Optional[str] = None,
    topic: str = "",
    series_a: Optional[list] = None,
    series_a_empty: str = "",
    later: Sequence[IrCompany] = (),
) -> mc.ComposeResult:
    # 인사말 기본값은 방식마다 다르다. 후속 문구는 이미 대화가 오간 방에 한 줄
    # 덧붙이는 것이라 인사를 다시 붙이지 않는 편이 자연스럽다. 화면에서 켜고 끌 수 있다.
    if include_opening is None:
        include_opening = opening_is_included(mode)

    # 소싱 명단에는 딜소개 이력이 없다(다른 표다) — 늘 '처음 인사' 다.
    has_hist = False if mode == MODE_SOURCING else _has_history(db, contact.id)
    opening_kind = mc.pick_opening_kind(has_hist)
    # 폴백도 실제 운영 스크립트 형식과 동일하게 유지(템플릿 미시드 상황 대비).
    opening_body = _template_body(
        db, user.id, opening_kind,
        "안녕하세요, {담당자명} {직함}\n우리브이씨 ASSET입니다.",
    )
    follow_up = FOLLOW_UP_MODES.get(mode)
    remind = mode == MODE_SOURCING and topic == sourcing_msg.REMIND_KIND
    share = mode == MODE_SOURCING and topic == sourcing_msg.SHARE_KIND
    if share:
        # Series A 딜 공유 — 같은 틀(인사말 + 본문)에 본문이 공유 문구다. 고르는
        # 차례도 같다(갈래 문구 > 갈래 없는 문구 > 뼈대). 기업 덩어리는 글을 다
        # 지은 뒤에 끼운다(아래 `series_a_share.fill`).
        closing_body = series_a_share.body_for(db, user, getattr(contact, "bucket", ""))
    elif remind:
        # 월간 리마인드 — 같은 틀(인사말 + 본문, 빈 직함은 갈래 호칭)에 본문만
        # 리마인드 문구다. 고르는 차례도 처음 안내와 같다(갈래 문구 > 갈래 없는
        # 문구 > 뼈대), `{월}` 은 이 달로 채워 온다.
        closing_body = sourcing_msg.remind_body_for(db, user, getattr(contact, "bucket", ""))
    elif mode == MODE_SOURCING:
        # 갈래(bucket)가 문구를 정한다 — '대표님/5개사' 를 개인 참여 심사역께
        # 보내면 문구 자체가 어긋난다.
        closing_body = sourcing_msg.body_for(db, user, getattr(contact, "bucket", ""))
    elif follow_up:
        kind, fallback, _stage = follow_up
        closing_body = _template_body(db, user.id, kind, fallback)
    else:
        closing_body = _template_body(
            db, user.id, "closing_day1",
            "핵심 딜 {개수}개사 간단히 공유드립니다.\n관심 가시는 기업 있으시면 IR Deck 공유드리겠습니다.",
        )
    # 화면에서 고른 문구가 있으면 그것을 우선한다.
    opening_body = _template_body_by_id(db, user, opening_template_id) or opening_body
    # 딜 소싱은 고른 문구가 **지금 고른 종류**(처음 안내 / 리마인드)일 때만 받는다.
    closing_body = _template_body_by_id(
        db, user, closing_template_id,
        kind=(topic or sourcing_msg.KIND) if mode == MODE_SOURCING else None,
    ) or closing_body
    if remind:
        # 화면에서 고른 저장 문구에도 `{월}` 이 있을 수 있다 — 같은 손으로 채운다.
        closing_body = sourcing_msg.fill_month(closing_body)
    if share:
        # `{기업 목록}` 자리를 표시로(없으면 첫 문단 뒤). 고른 저장 문구도 같은 손.
        closing_body = series_a_share.slot(closing_body)
        # `{개수}` 는 **이 분께 나가는 기업 수**다. 딜 소싱은 후속 문구 단계라
        # composer 가 0 으로 채운다(`compose_message` 의 `count`) — 그 전에 채운다.
        count = str(len(series_a or []))
        opening_body = opening_body.replace("{개수}", count)
        closing_body = closing_body.replace("{개수}", count)
    # 자동화가 **같은 틀에 다른 안내문**을 끼울 때(미팅 요청 두 번째 —
    # `meeting_ask_message`). 인사말 · 단계 · 조립 규칙은 그대로 탄다.
    if closing_override:
        closing_body = closing_override
    if later:
        # 자료 전달에서 파일명이 없어 이번에 빠진 기업 — 같은 글 끝에 한 줄(#53).
        # `{기업목록}` 을 먼저 채운다 — 아래 조립은 그 자리를 **보낸** 기업으로 채운다.
        closing_body = closing_body.rstrip() + "\n" + _template_body(
            db, user.id, IR_LATER_KIND, IR_LATER_FALLBACK).replace(
            "{기업목록}", deal_numbers.company_list(db, contact.id, later))
    # 리마인드 — 받는 **그 분의** 선호 투자분야가 비었을 때만 되묻는 말을 붙인다.
    # 한 분 = 한 통이라(같은 방이어도 발송 건이 따로다) 그 분 칸만 본다. 가상의
    # 받는 사람(`_SampleRecipient`, 기본 문구)에게는 붙이지 않는다.
    # 최근 선호 분야 묻기를 받은 분께는 붙이지 않는다 — 같은 말을 두 번 묻게 된다(#101).
    if (mode == MODE_REMIND and isinstance(contact, VcContact)
            and not (contact.sectors or "").strip()
            and not asked_lately(db, [contact.id], clock.today(), reminds=False)):
        closing_body = closing_body.rstrip() + "\n\n" + _template_body(
            db, user.id, REMIND_NO_SECTOR_KIND, REMIND_NO_SECTOR_FALLBACK).strip()

    who = _to_contact_view(contact)
    if mode == MODE_SOURCING and not (who.title or "").strip():
        # 직함이 빈 줄이 있다. 그대로 두면 '안녕하세요, 홍길동' 으로 나간다.
        who.title = sourcing_msg.honorific(getattr(contact, "bucket", ""))

    result = mc.compose_message(
        opening_body,
        closing_body,
        who,
        [] if follow_up else [_to_company_view(c) for c in companies],
        # STAGE_DAY1 이 아니면 기업 목록을 붙이지 않는다(composer 규칙).
        stage=follow_up[2] if follow_up else mc.STAGE_DAY1,
        include_opening=include_opening,
        # 자료 전달의 "[기업2] …" — 번호를 새로 매기지 않고 **딜 소개에서
        # 붙인 번호**를 되읽는다(`deal_numbers`). 모양도 딜 소개와 같다.
        company_list=(deal_numbers.company_list(db, contact.id, companies)
                      if mode == MODE_IR else None),
        # `file_links` · `link_blocks` 를 넘기지 않는다 — 자료 전달은 이제
        # **한 통**이다. 링크가 빠졌으니 먼저 던질 것도 없다.
        # 딜 소개에만 붙는다 — 리마인드 · 자료 전달 · 딜 소싱은 그대로 한 통이다.
        after_body=(_template_body(db, user.id, AFTER_DAY1_KIND, "")
                    if mode == MODE_DEAL else ""),
        footer=_template_body(db, user.id, SIGNATURE_KIND, ""),
    )
    if share:
        # 기업 덩어리는 **치환을 안 지나게** 다 지은 뒤에 끼운다(존칭 다듬기가
        # 상세 내용의 띄어쓰기를 건드리지 않게). 고른 기업이 없으면(기본 문구)
        # 자리 안내가 선다. 실제 받는 분인데 보낼 기업이 하나도 안 남았으면
        # (본인 공유 · 이미 받음) 그 까닭이 선다(`series_a_empty`).
        result = series_a_share.fill(
            result, series_a_share.blocks(series_a or []) or series_a_empty)
    return result


#: IR 자료 전달 메일의 제목 — 적은 제목도 회차명도 없을 때만.
IR_MAIL_SUBJECT = "IR 자료 전달드립니다"


def _mail_subject(req, contact, companies: List[IrCompany],
                  count: Optional[int] = None) -> str:
    """메일 한 통의 제목 — **적은 제목 → 회차명 → "딜 소개"** 그대로다
    (IR 자료 전달은 맨 끝이 `IR_MAIL_SUBJECT`).

    ## 비었을 때의 차례는 손대지 않는다

    제목을 안 적으면 예전과 똑같이 회차명이 나가고, 회차명도 없으면
    `"딜 소개"` 다. 화면의 제목 문구 고르개는 **칸을 채울 뿐**이라
    (`deals.js` 의 `applySubject`), 골라도 서버에는 여느 제목과 똑같이
    글자 하나로 들어온다 — 그래서 여기에 갈래가 늘지 않는다.

    ## 적은 제목만 치환을 지난다

    제목 문구는 문구 화면(`/templates` 의 `mail_subject`)에서 만드는데,
    그 화면은 `{담당자명}`·`{직함}`·`{투자사}`·`{개수}` 를 쓸 수 있다고
    적어 두고 있다. 제목만 그것을 안 지나면 **`{담당자명}` 이 글자 그대로
    투자사 메일함에 꽂힌다** — 이 저장소가 이미 겪은 고장이라
    (`services/ir_kakao.py` 의 같은 자리), 문구가 쓰는 그 손을 그대로 쓴다.
    새 치환 자리는 만들지 않는다(`{회차}`·`{날짜}` 같은 것은 문구에도 없다).

    회차명으로 떨어진 제목은 **치환을 안 지난다.** 회차명은 문구가 아니라
    사람이 그 회차에 붙인 이름이고, 이미 그 이름 그대로 나가고 있는 메일이
    있다 — 여기에 손질을 끼우면 그 제목이 달라진다.

    `{개수}` 가 세는 수는 본문과 같아야 한다. 본문은 딜 소개일 때만 기업을
    세고 후속 문구는 0 이다(`message_composer.compose_message` 의 `count`).
    제목만 다른 수를 말하면 열어 보기 전에 이미 어긋난다. Series A 딜 공유는
    후속 문구 단계지만 기업이 실린다 — 그 분 글에 든 기업 수를 `count` 로 받는다.
    """
    typed = (req.subject or "").strip()
    if not typed:
        return req.title or (IR_MAIL_SUBJECT if req.mode == MODE_IR else "딜 소개")
    if count is None:
        count = 0 if req.mode in FOLLOW_UP_MODES else len(companies)
    return mc.render_template(typed, _to_contact_view(contact),
                              company_count=count)


# 자료 전달이 짚는 번호(`[기업2] …`)를 만들던 자리가 여기였다
# (`deal_positions` · `build_company_list`). **`services/deal_numbers.py` 로
# 옮겼다** — 번호를 정하는 곳과 되읽는 곳이 떨어져 있어서 서로 다른 번호를
# 냈다. 딜 소개는 고른 차례로 `[기업1] [기업2] [기업3]` 을 붙이는데, 자료
# 전달은 "마지막으로 나간 회차" 를 봐서 자료를 한 번 보내고 나면 1 부터 다시
# 셌고 리마인드를 한 통 보내면 번호가 사라졌다. 이제 양쪽이 그 한 모듈을 함께
# 쓴다.


# 자료 전달 문구에 **구글 드라이브 링크를 실어 보내던 자리**가 여기였다
# (`build_file_links` · `build_link_blocks`). 링크를 한 통씩 먼저 던지고
# 설명을 마지막에 붙였는데, 그 방식 자체를 폐기했다 — 자료는 이제 사람이
# PC 카톡에서 **파일로 직접 첨부**한다.
#
# **자료 칸은 그대로 쓴다.** 나가는 문구에서만 뗀 것이지, 어느 자료를 보낼지는
# 여전히 그 칸으로 안다 — 다만 담기는 값이 링크에서 **파일명**으로 바뀌었다
# (`ir_companies.ir_file_name`, 0056).
#
# 그 파일명이 이제 **발송 건에 함께 실린다**(`SendItem.files_json`) — 자동
# 첨부를 켠 계정에 한해서다(`services/ir_attach.py`). 켜지 않은 계정은 지금까지
# 그대로: 문구만 나가고 사람이 PC 카톡에서 파일을 붙인다.


def _room_of(contact, linked: dict, mine: Optional[dict] = None) -> str:
    """이 사람에게 실제로 보낼 방. 자기 것이 먼저, 없으면 이어진 것.

    `mine` 은 딜 소싱 분께 보낼 때만 — **보내는 계정 카톡에서 확인된 제목**
    (`sender_rooms.sourcing_rooms_for`)이 있으면 그것이 명단의 방 이름보다 먼저다.
    """
    picked = (mine or {}).get(getattr(contact, "id", 0))
    if picked:
        return picked
    own = (getattr(contact, "kakao_room_name", "") or "").strip()
    return own or (linked.get(getattr(contact, "id", 0)) or {}).get("room", "")


# ── 시험방은 **`/setup` 의 시험 단추만** 쓴다  ★ ─────────────────────────────
#
# 예전에는 `config.TEST_ROOM` 이 비어 있지 않으면 **여기를 지나는 모든 발송**의
# 방 이름을 그 한 방으로 바꿔 치웠다(`_apply_test_room`). 딜 소개도 IR 전달도
# 리마인드도 소싱도 스타트업 월간도 전부. 그 장치의 전제는 "운영에는 시험방이
# 없다" 였는데, 전제가 깨지는 순간 **딜 소개가 투자사 대신 시험방으로 갔다** —
# 아무도 못 받았다는 것을 며칠 뒤에나 안다.
#
# 이제 가르는 것은 **잡 종류**다(`models.TEST_SEND_KIND`). 시험 발송은 만드는
# 자리 자체가 다르고(`routers/setup.py: _queue_test_job`) 거기서만 방 이름이
# 시험방으로 굳는다. 이 함수가 만드는 잡은 종류가 무엇이든 `TEST_SEND_KIND` 가
# 아니므로, **여기서는 시험방을 아예 읽지 않는다.**
#
# 그래서 이 자리에 `config.TEST_ROOM` 이 다시 등장하면 안 된다. 되살아나는 것을
# 막는 것은 `tests/test_test_room_scope.py` 다 — 갈래마다 한 줄씩 못박아 둔다.
#
# **리허설은 어떻게 하나.** 담당자 줄의 방 이름 자체를 시험방으로 두면 된다
# (`scripts/rehearsal.py` 가 그렇게 만든다). 방을 바꿔 치우는 장치가 아니라
# 받는 사람이 나인 것이고, 그 편이 화면에 보이는 것과 나가는 것이 같다.


def _load_companies(db: Session, company_ids: List[int]) -> List[IrCompany]:
    companies = []
    for cid in company_ids:
        c = db.get(IrCompany, cid)
        if c is None:
            raise HTTPException(status_code=404, detail=f"기업 {cid} 없음")
        # 내용이 부족해도 막지 않는다. 화면에서 '내용 부족'으로 표시해 두고
        # 사람이 알고 고른 것이라면 그 판단을 존중한다(막으면 이유도 모른 채 못 보낸다).
        # 대신 미리보기 경고에 남긴다.
        companies.append(c)
    return companies


def blocked_note(company) -> str:
    """딜소개 불가 기업을 고른 까닭으로 멈출 때의 말 — 만들 때와 나가는 순간(`jobs`)이 같다."""
    return f"'{company.name}' 은(는) 딜소개 불가 기업입니다"


def refuse_blocked(companies) -> None:
    """고른 IR 기업 중 **딜소개 불가**(계약여부 · 기업명 꼬리표 — `companies.deal_blocked`)가
    있으면 400.

    발송 화면은 그 기업을 아예 안 보여 준다(`pages.deals_page`). 여기 닿는 것은 오래 열어
    둔 탭 · 세운 뒤에 막힌 예약 줄(`deal_queue` 의 [시작]) · 손으로 만든 요청이다. 조용히
    빼면 몇 곳이 실려 나가는지 아무도 모른다 — 통째로 멈춘다.
    """
    from .companies import deal_blocked   # 순환 import 를 피해 늦게 부른다

    hit = next((c for c in companies if isinstance(c, IrCompany) and deal_blocked(c)), None)
    if hit is not None:
        raise HTTPException(status_code=400,
                            detail=f"{blocked_note(hit)} — 빼고 다시 고르세요")


# ── IR 자료 전달에 **Series A 이상 딜 소싱** 기업도 싣는다 (0118) ──────────────
#
# 딜 진행 관리에서 그 기업의 IR 요청을 적고(#365) 그 탭에 IR 자료 파일 이름을 적으면
# (`SeriesACompany.ir_file_name`) [자료 보내기]가 IR 기업처럼 그 파일을 붙여 보낸다.
# 고른 번호는 `series_a_ids` 로 따로 온다(다른 표다 — Series A 딜 공유와 같은 칸).
# IR 기업 뒤에 이어 실어 **같은 길**을 지난다: 파일 나누기(`ir_attach.split_by_file`) ·
# 문구 · 첨부 차례 · 활동 이력. 다른 것은 둘 — 번호가 없고(`deal_numbers` 가 IR 기업만
# 찾는다), 회차에는 `deal_batch_companies` 대신 이름으로 남는다(`series_a_names`).

def _picked_count(req) -> int:
    """고른 기업 수 — IR 자료 전달은 Series A 기업까지 센다(한도는 같다)."""
    return len(req.company_ids) + (len(req.series_a_ids) if req.mode == MODE_IR else 0)


def _picked_companies(db: Session, req) -> list:
    """보낼 기업 — 기업을 고르는 방식만, IR 자료 전달은 IR 기업 뒤에 Series A 기업.

    `딜소개 불가` 기업이 섞이면 말하고 멈춘다(`refuse_blocked`). 미리보기와 발송 목록
    만들기가 둘 다 이 함수를 지난다.
    """
    if req.mode not in MODES_WITH_COMPANIES:
        return []
    companies = _load_companies(db, req.company_ids)
    refuse_blocked(companies)
    if req.mode == MODE_IR and req.series_a_ids:
        companies += _series_a_for_ir(db, req.series_a_ids)
    return companies


def _series_a_for_ir(db: Session, ids: List[int]) -> list:
    """IR 자료 전달에 실을 Series A 기업 — 고른 차례, 같은 기업(이름)은 한 번만.

    IR 기업 현황에도 있는 기업은 **받지 않는다**(말하고 멈춘다) — 그 이름의 요청은
    IR 줄로 이어져 있고(`pipeline.match_company`) 자료도 IR 쪽 것이 나가야 한다.
    여기로 실으면 IR 쪽 자료 대신 이 줄의 것이 붙거나 번호 없이 나간다.
    """
    ir = {deal_history._key(n) for n in db.execute(select(IrCompany.name)).scalars()}
    rows, seen = [], set()
    for row in _load_series_a(db, ids):
        key = deal_history._key(row.name)
        if key in ir:
            raise HTTPException(
                status_code=400,
                detail=f"'{row.name}' 은(는) IR 기업 현황에도 있는 기업입니다 — "
                       "IR 기업 목록에서 고르세요")
        if key not in seen:
            seen.add(key)
            rows.append(row)
    return rows


class _SampleRecipient:
    """담당자를 고르기 전에 보여 줄 **가상의 받는 사람**.

    문구를 확인하려고 아무나 한 명 체크했다가 그대로 발송을 누르는 일이
    있었다. 고르지 않아도 기본 문구가 보이면 그럴 이유가 없다.

    이름을 `○○○` 로 두는 것은 일부러다 — 진짜 이름이 보이면 그 사람에게
    나갈 문구로 읽힌다.
    """

    id = 0
    name = "○○○"
    title = "심사역"
    firm = "○○벤처스"
    kakao_room_name = ""
    room_verified = "unverified"

    def __init__(self, bucket: str = ""):
        self.bucket = bucket


def _sample_bucket(db: Session) -> str:
    """소싱 기본 문구는 갈래마다 다르다 — 첫 갈래를 보여 준다."""
    row = db.execute(
        select(SourcingContact).order_by(SourcingContact.position,
                                         SourcingContact.id)
    ).scalars().first()
    return row.bucket if row else ""


def sample_message(db: Session, user: User, mode: str, bucket: str = "",
                   topic: str = "") -> str:
    """받는 사람을 고르기 전, 이 방식으로 나갈 문구 전문(인사말 + 본문).

    문구 화면이 조각(인사말 / 안내문)만 보여 줘서 **정작 무엇이 나가는지**
    알 수 없었다. 합치는 규칙을 화면 쪽에 다시 적으면 두 벌이 되고, 두 벌은
    반드시 어긋난다 — 그래서 발송 화면의 기본 미리보기가 지나는 길을
    그대로 지난다.

    인사말은 **첫 연락 기준**이다. 가상의 받는 사람에게는 발송 이력이 없어
    `pick_opening_kind` 가 늘 '첫 연락'을 고른다. 화면에도 그렇게 적는다.
    """
    who = _SampleRecipient(bucket if mode == MODE_SOURCING else "")
    return _compose_for_contact(db, user, who, [], mode=mode, topic=topic).text


def review_message(db: Session, user: User, contact) -> str:
    """미팅을 마친 **그 투자사 담당자**에게 나갈 미팅 후기 문구 전문.

    ## 왜 여기인가 — 짓는 자리를 두 벌로 두지 않는다

    미팅 후기 문구(`meeting_review`)는 이미 이 파일이 짓는다. 발송 화면의
    **미팅 후기** 탭이 그것이고, `FOLLOW_UP_MODES[MODE_REVIEW]` 가 문구 종류와
    폴백과 단계를 정해 둔 그대로 나간다. 그래서 밖에서 이 문구가 필요할 때
    새로 짓지 않고 **이 한 줄을 부른다** — 조립 규칙을 다시 적으면 두 벌이 되고,
    두 벌은 반드시 어긋난다(문구 화면이 `sample_message` 를 부르는 것과 같은
    자리, 같은 이유).

    스타트업 기업 리마인드는 그 값을 치른 자리다 — #133 이 `services/startup_msg.py`
    를 새로 냈는데, 같은 뜻의 문구를 짓는 자리가 이미 있었다(`services/ir_kakao.py`).
    한동안 두 벌이었고, 나중에 하나로 모으면서 그 파일을 지웠다. 여기는 있으니
    만들지 않는다.

    ## 무엇이 들어오나

    받는 사람은 **투자사 담당자**(`VcContact`)다. 스타트업이 아니다 — 미팅을
    한 쪽에게 "그 뒤 어떻게 되셨는지" 를 묻는 문구다.

    미팅 자체는 **문구에 들어가지 않는다.** 이 함수가 받는 것이 미팅이 아니라
    담당자인 까닭이 그것이다 — 문구가 쓰는 값은 이름·직함·투자사 셋뿐이고
    (`_to_contact_view`), 언제 만났는지·무엇을 이야기했는지는 어느 자리에도
    안 꽂힌다. 미팅은 **누구에게 물을지**를 가리키는 데까지만 쓰인다.

    ## 인사말이 붙는다

    `opening_is_included(MODE_REVIEW)` 가 참이라 인사말 + 본문 두 덩이가 나간다.
    발송 화면과 같은 판단을 지나므로 여기서 따로 정하지 않는다 — 정하면 화면이
    보여 준 것과 실제로 나가는 것이 인사말 한 덩어리만큼 어긋난다.
    """
    return _compose_for_contact(db, user, contact, [], mode=MODE_REVIEW).text


#: 미팅 요청 **두 번째**의 안내문 종류 — 첫 번째(`closing_meeting`)에 답이 없을
#: 때 사흘 뒤 조금 다른 말로 다시 묻는다(`services/automations/meeting_request.py`).
#: 같은 글을 두 번 보내면 받는 쪽에서는 잘못 간 것으로 읽는다.
MEETING_ASK_AGAIN_KIND = "closing_meeting_again"
MEETING_ASK_AGAIN_FALLBACK = (
    "지난번 미팅 일정 관련하여 다시 한번 여쭙습니다.\n"
    "이번주 또는 다음주 중 20~30분 정도 편하신 시간 말씀 주시면 맞추어 뵙겠습니다.")


def meeting_ask_message(db: Session, user: User, contact, again: bool = False) -> str:
    """IR 자료를 받은 담당자에게 나갈 **미팅 요청** 문구 전문.

    첫 번째는 발송 화면의 미팅 요청 탭과 **같은 길**이다(`MODE_MEETING` —
    `closing_meeting`). 두 번째는 같은 틀(인사말 + 안내문, 단계 3)에 안내문만
    `closing_meeting_again` 으로 바꾼다 — 조립 규칙을 다시 적지 않는다.
    """
    if not again:
        return _compose_for_contact(db, user, contact, [], mode=MODE_MEETING).text
    body = _template_body(db, user.id, MEETING_ASK_AGAIN_KIND,
                          MEETING_ASK_AGAIN_FALLBACK)
    return _compose_for_contact(db, user, contact, [], mode=MODE_MEETING,
                                closing_override=body).text


#: 미팅 후 검토결과 문의의 **두 번째** 본문 종류 — 미팅을 마친 지 한 달(기본 30일)
#: 뒤 투자 결정을 묻는다(`services/automations/meeting_review.py`). 첫 번째(미팅
#: 후기 `meeting_review`)는 그 미팅의 결과를 묻고, 이것은 그 뒤의 결정을 묻는다 —
#: 같은 글을 한 달 뒤 또 보내면 받는 쪽에서는 잘못 간 것으로 읽는다.
#:
#: 글자까지 `scripts/bootstrap.TEAM_TEMPLATES` 의 같은 종류와 같아야 한다(문구틀을
#: 지운 사람과 새로 깐 서버가 같은 글을 받게).
MEETING_DECISION_KIND = "meeting_review_decision"
MEETING_DECISION_FALLBACK = (
    "지난번 미팅하셨던 {미팅 기업} 관련하여 다시 연락드립니다.\n"
    "미팅 후 한 달가량 지났는데, 혹시 투자 검토 결과가 나오셨는지 여쭙고 싶습니다.\n"
    "검토에 필요한 추가 자료가 있으시거나 한 번 더 미팅이 필요하시면 편하게 말씀 "
    "부탁드립니다. 바로 준비하겠습니다.")
#: 투자 결정 문의에서 **그 미팅의 기업 이름**이 들어갈 자리 `{미팅 기업}`. 띄어쓰기를
#: 빼고 적은 `{미팅기업}` 도 같은 자리로 읽는다 — 못 읽은 자리는 글자 그대로 투자사
#: 방에 나간다.
_MEETING_COMPANY_RE = re.compile(r"\{미팅\s*기업\}")
#: 미팅에 기업 이름이 비었을 때 그 자리에 들어갈 말 — 문장이 그대로 읽히게.
MEETING_COMPANY_BLANK = "기업"


def fill_meeting_company(text: str, company_name: Optional[str]) -> str:
    """`{미팅 기업}` 을 그 미팅의 기업 이름으로(비었으면 `기업`) 채운다."""
    name = (company_name or "").strip() or MEETING_COMPANY_BLANK
    return _MEETING_COMPANY_RE.sub(lambda _m: name, text)


def meeting_decision_message(db: Session, user: User, contact, meeting) -> str:
    """미팅을 마친 지 한 달 뒤 그 투자사 담당자에게 나갈 **투자 결정 문의** 전문.

    미팅 후기와 **같은 틀**이다(`MODE_REVIEW` — 인사말 + 본문, 단계 3). 본문만
    `meeting_review_decision` 으로 바꾼다 — 미팅 요청 두 번째(`meeting_ask_message`)
    와 같은 방식이라 조립 규칙을 다시 적지 않는다.

    미팅 후기(`review_message`)와 달리 **미팅이 문구에 들어간다** — 한 달이 지나면
    어느 기업 이야기인지 짚어야 해서 `{미팅 기업}` 에 그 미팅의 기업 이름이 들어간다.
    다 지은 **뒤에** 채운다: 인사말에 적혀 있어도 그 자리가 글자 그대로 나가지 않고,
    기업 이름이 존칭 다듬기(`_fix_honorific`)를 지나지 않는다.
    """
    body = _template_body(db, user.id, MEETING_DECISION_KIND,
                          MEETING_DECISION_FALLBACK)
    text = _compose_for_contact(db, user, contact, [], mode=MODE_REVIEW,
                                closing_override=body).text
    return fill_meeting_company(text, getattr(meeting, "company_name", None))


def _load_recipients(db: Session, user: User, mode: str, ids: List[int]) -> List:
    """이 방식이 보내는 대상. 화면에서 고른 순서를 지킨다.

    딜 소싱만 다른 표(`sourcing_contacts`)에서 온다. 소싱 명단은 스타트업
    관리처럼 **팀 공용**이라 담당자로 거르지 않는다 — 명단 자체가 하나다.
    """
    if mode == MODE_STARTUP_MSG:
        # **내 스타트업 줄**만. 고르는 규칙은 `startup_outreach.my_rows` 한
        # 곳이다 — 화면이 세우는 줄과 여기서 받는 줄이 같은 함수를 지난다.
        return startup_outreach.load(db, user, ids)
    if mode == MODE_STARTUP_MSG_IR:
        # IR 기업 현황의 기업 — 팀 공용 표라 담당으로 거르지 않는다(보낼 수 있는지는
        # 아래 `ir_outreach.refusal` 이 본다).
        return ir_outreach.load(db, ids)
    if mode == MODE_STARTUP:
        # 받는 줄이 **기업**이다. 고를 수 있는 기업을 정하는 자리는
        # `ir_monthly.contracted` 하나다 — 문서·보고·카톡 세 화면이 이미 그
        # 함수를 지난다. 여기서 조건을 다시 적으면 화면에는 안 뜨는 기업에게
        # 발송만 나가는 날이 온다.
        rows = [c for c in ir_monthly.contracted(db) if c.id in set(ids)]
    elif mode == MODE_SOURCING:
        # `참여` 가 아닌 분(불참여 · 물어보는 중 · 문구)도 여기서는 싣는다 — 빼
        # 버리면 발송이 `담당자 N 없음` 으로 막혀 **왜** 인지 모른다. 미리보기는
        # 경고로, 발송은 이름을 대고 뺀다(`_not_taking_part` — `create_send_list`).
        rows = db.execute(
            select(SourcingContact).where(SourcingContact.id.in_(ids))
        ).scalars().all()
    else:
        # 목록에 안 뜨는 사람은 **보내지도 않는다.** 화면에서 걸러 두었어도
        # 여기서 한 번 더 본다 — 오래된 탭에 남아 있던 체크박스나 손으로 만든
        # 요청으로도 id 는 들어올 수 있고, 그때는 되돌릴 수가 없다.
        rows = sheet_owner.investors(db, db.execute(
            select(VcContact).where(VcContact.id.in_(ids),
                                    VcContact.user_id == user.id)
        ).scalars().all())
    by_id = {r.id: r for r in rows}
    return [by_id[i] for i in ids if i in by_id]


# --- schemas ---------------------------------------------------------------

class PreviewRequest(BaseModel):
    company_ids: List[int] = []
    contact_ids: List[int]
    # 발송 화면에서 고른 문구. 없으면 기존대로 활성 템플릿을 쓴다.
    opening_template_id: Optional[int] = None
    closing_template_id: Optional[int] = None
    # "deal" = 기업 목록까지 · 그 밖에는 문구만 (ask / remind / meeting)
    mode: str = MODE_DEAL
    # 인사말을 붙일지. None 이면 방식별 기본값(딜소개 O · 문구만 X)을 쓴다.
    include_opening: Optional[bool] = None
    # 딜 소싱에서 **화면이 고른 갈래**. 갈래마다 문구가 다른데(`sourcing_msg`),
    # 아직 아무도 안 골랐을 때는 어느 갈래를 보여 줄지 화면만 안다 —
    # 이 값이 없으면 늘 첫 갈래가 떠서, M&A 를 눌러도 시리즈 A 문구가 보였다.
    # 사람을 고른 뒤에는 그 사람의 갈래가 이기므로 여기서만 쓰인다.
    bucket: str = ""
    # 딜 소싱 제안의 [보낼 문구] — 비면 처음 안내, `sourcing_remind` 면 월간
    # 리마인드, `sourcing_deal_share` 면 Series A 딜 공유(`sourcing_msg.TOPICS`).
    # 다른 방식은 읽지 않는다.
    topic: str = ""
    # ── Series A 딜 공유에서만 쓴다 ──
    # 고른 `Series A 이상 딜 소싱` 기업(`series_a_companies.id`) — **고른 차례가 곧
    # 문구의 번호**다(`[기업1]`). `company_ids`(IR 기업 현황)와 다른 표라 따로 받는다.
    # IR 자료 전달도 이 칸으로 Series A 기업을 받는다(0118 — `_picked_companies`).
    series_a_ids: List[int] = []
    # 이미 받은 기업도 **다시 보낼지**. 기본은 그 분 문구에서 뺀다(다 받은 분은
    # 목록에서 빠진다) — 화면의 [이미 이 기업들을 받은 분 제외]를 끈 것이 참이다.
    # **본인이 공유한 기업은 이 값과 상관없이 늘 뺀다**(`series_a_share.is_own`).
    include_shared: bool = False
    # 사람당 보낼 기업 수(1~10, 기본 2). 사람마다 본인 공유 · 이미 받은 기업을
    # 빼고 **고른 차례 앞에서부터** 이만큼 간다(`series_a_share.plan`).
    per_person: int = series_a_share.PER_PERSON_DEFAULT
    # 카톡이면 카톡방을 나간 분(`방 나감`)이 빠진다고 미리 말한다 — 메일은 안 뺀다.
    channel: str = "kakao"


class MessageOverride(BaseModel):
    """미리보기에서 사람이 직접 고친 문구."""
    contact_id: int
    message: str


class SendRequest(BaseModel):
    company_ids: List[int] = []
    contact_ids: List[int]
    title: Optional[str] = None
    mode: str = MODE_DEAL
    # kakao = 각자 PC의 발송 프로그램 · email = 서버가 SMTP 로 직접
    channel: str = "kakao"
    subject: Optional[str] = None
    include_opening: Optional[bool] = None
    opening_template_id: Optional[int] = None
    closing_template_id: Optional[int] = None
    # 담당자별 수정본. 없는 담당자는 서버가 다시 조합한다.
    overrides: List[MessageOverride] = []
    # **만들어만 두고 아직 내보내지 않는다.** 참이면 회차가 `draft` 로 서서
    # 발송 프로그램이 집어가지 않는다(`agent_api.poll` 은 `queued` 만 고른다).
    # 사람이 진행 화면에서 [발송 시작] 을 눌러야 `queued` 가 된다.
    #
    # 어느 달치인가 — `2026-09`. **스타트업 월간 발송에서만 쓴다.**
    #
    # 다른 방식은 달을 모른다(딜소개는 오늘 고른 기업이 전부다). 이 발송만
    # 글의 내용이 달로 정해진다 — `7월 말까지 … 요청한투자사 리스트` 의 그
    # 달이다. 화면이 고른 달을 그대로 실어 보내지 않으면, 화면에서 8월을 보고
    # 눌렀는데 9월치가 나가는 일이 생긴다.
    month: str = ""
    # 발송 화면에서는 오지 않는 값이다(기본 거짓 — 지금까지 그대로 바로 나간다).
    # 쓰는 곳은 대기 목록을 **미리 세워 두는** 자리다(스타트업 월간 발송의
    # [대기 목록 만들기] · 예약). 만들고 나서 상태를 고치는 방법도 있지만,
    # 만드는 것과 고치는 것 사이에 발송기가 폴링하면 **사람이 누르기 전에
    # 나간다.** 세울 때 정해야 그 틈이 없다.
    draft: bool = False
    # **언제 내보낼까** — 비어 있으면 지금까지와 같다(만들면서 바로 나간다).
    # 값이 있으면 회차가 `draft` 로 서서 그 시각을 기다린다
    # (`services/scheduled_send.py`). 화면의 `datetime-local` 값 그대로다.
    #
    # 여기서 함께 받는 이유: 목록을 만들고 나서 시각을 다는 두 걸음으로 나누면,
    # 그 사이에 회차가 `queued` 로 서 있는 순간이 생기거나(발송기가 집어간다)
    # 시각이 안 되는 값이었을 때 **아무도 안 볼 회차**만 남는다. 만들 때
    # 정해야 그 틈이 없다(`draft` 가 같은 이유로 여기 있다).
    scheduled_at: str = ""
    # ── 스타트업 안내 카톡에서만 쓴다(`MODE_STARTUP_MSG`) ──
    # 어느 문구인가 — `startup_outreach.TOPICS` 의 `key`. 회차에 그대로 남아
    # "이 문구를 언제 받았나" 가 이것을 읽는다(`SendJob.topic`).
    topic: str = ""
    # `이 문구를 N일 안에 받은 곳 빼기` 의 N — IR 기업현황 탭의 안내 카톡에서 그 판정
    # (`ir_outreach.rows`)을 **이 함수 안에서** 다시 한다(대기 중인 회차는 N 과 상관없이 막는다).
    days: int = startup_outreach.DEFAULT_DAYS
    # 사람이 화면에서 고친 **문구틀**(채움말 `{대표명}` 등이 든 채). 비어 있으면
    # 그 사람이 고른 문구틀 그대로다. 줄마다 채우는 것은 서버다
    # (`startup_outreach.render`) — 화면이 채운 글을 받으면 미리보기와 나가는
    # 글을 채우는 규칙이 두 벌이 된다.
    body: str = ""
    # ── 딜 소싱 제안에서만 쓴다(`MODE_SOURCING`) ──
    # `topic` 이 `sourcing_remind`(월간 리마인드)일 때 **이 달 `딜 받음`** 인
    # 분(`sourcing_receipts`)을 **함께 보낼지**. 기본은 뺀다 — 이미 이 달 딜을
    # 보내 주신 분께 "이번 달 딜 부탁드립니다" 가 가면 안 읽은 사람으로 보인다.
    # 화면의 [이번 달 딜 받음 포함] 이 이 값이다.
    include_received: bool = False
    # `topic` 이 `sourcing_deal_share`(Series A 딜 공유)일 때 — 위 미리보기 요청의
    # 같은 이름 칸과 같다(고른 기업 · 이미 받은 기업도 다시 보낼지 · 사람당 몇 개).
    series_a_ids: List[int] = []
    include_shared: bool = False
    per_person: int = series_a_share.PER_PERSON_DEFAULT


def _override_map(req: SendRequest, contact_ids: set) -> dict:
    """수정본을 {contact_id: message} 로 정리한다.

    발송 대상이 아닌 담당자의 수정본은 무시한다(화면에서 대상을 뺐는데
    수정본만 남아 엉뚱한 사람에게 나가는 일을 막는다).
    빈 문구는 사고이므로 조용히 넘기지 않고 막는다.
    """
    out = {}
    for ov in req.overrides:
        if ov.contact_id not in contact_ids:
            continue
        text = ov.message.strip()
        if not text:
            raise HTTPException(status_code=400,
                                detail="수정한 문구가 비어 있습니다 — 내용을 확인하세요")
        if len(text) > mc.MESSAGE_WARN_CHARS * 2:
            raise HTTPException(status_code=400, detail="수정한 문구가 너무 깁니다")
        out[ov.contact_id] = text
    return out


# --- endpoints -------------------------------------------------------------

@router.post("/preview")
def preview(
    req: PreviewRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Per-contact composed message previews (FEATURE_SPEC §5 ⑤)."""
    # 아무도 안 골랐으면 **기본 문구**를 보여 준다. 문구를 확인하려고
    # 아무나 한 명 체크했다가 그대로 발송을 누르는 일이 있었다.
    sample = not req.contact_ids
    # 스타트업 월간 발송은 **여기서 미리 보지 않는다.** 그 글을 짓는 자리는
    # `ir_kakao` 하나이고, 보여 주는 화면도 따로 있다(`/deals/startup-ir`).
    # 이 길로 들여보내면 `_compose_for_contact` 가 기업 id 를 투자사 담당자 id 로
    # 알고 딜소개 문구를 지어 내놓는다 — 실제로 나갈 글과 아무 상관이 없는
    # 미리보기라, 그것을 보고 [발송] 을 누르는 쪽이 훨씬 위험하다.
    if req.mode == MODE_STARTUP:
        if not startup_send.may_send(db, user):
            raise HTTPException(status_code=404, detail="없는 자리입니다")
        raise HTTPException(status_code=400,
                            detail=f"{startup_send.LABEL} 화면에서 보세요")
    # 안내 카톡도 같은 까닭으로 여기서 안 짓는다 — 짓는 자리는
    # `startup_outreach.render` 하나이고, 보는 화면은 `/startup/msg` 다.
    if req.mode in (MODE_STARTUP_MSG, MODE_STARTUP_MSG_IR):
        raise HTTPException(status_code=400,
                            detail=f"{startup_outreach.LABEL} 화면에서 보세요")
    if (not sample and req.mode in MODES_WITH_COMPANIES
            and not (1 <= _picked_count(req) <= MAX_COMPANIES_PER_SEND)):
        raise HTTPException(
            status_code=400,
            detail=f"기업은 1~{MAX_COMPANIES_PER_SEND}개 선택하세요",
        )
    companies = _picked_companies(db, req)
    previews = []
    # 기업을 안 고른 빈 상태였는지 — 사람마다가 아니라 한 줄로 적는다(`NO_COMPANIES_NOTE`).
    no_companies = False
    sourcing = req.mode == MODE_SOURCING
    # 딜 소싱 제안의 [보낼 문구] — 처음 안내 / 월간 리마인드 / Series A 딜 공유.
    topic = _sourcing_topic(req.mode, req.topic)
    remind = topic == sourcing_msg.REMIND_KIND
    # Series A 딜 공유 — 고른 기업이 1~10개여야 사람마다 글이 선다(딜 소개와
    # 같은 한도). 아무도 안 골랐을 때의 기본 문구는 기업 없이도 보인다.
    share = topic == sourcing_msg.SHARE_KIND
    if share:
        _check_per_person(req.per_person)
    if share and not sample:
        _check_series_a_count(req.series_a_ids)
    series_rows = _load_series_a(db, req.series_a_ids) if share else []
    # 리마인드인데 **이 달 딜 받음** 인 분을 일부러 넣었으면 미리보기에서 한 번
    # 더 말한다 — 화면은 기본으로 빼 두므로, 여기 걸리는 분은 사람이 켜서 넣은 것이다.
    received = (sourcing_receipts.received_ids(db, sourcing_receipts.month_of())
                if remind and not sample else set())
    # 자료를 **발송기가 붙이는가**. 미리보기와 발송 목록 만들기가 같은 판단을
    # 읽어야 한다 — 화면은 "손으로 붙이세요" 인데 파일이 함께 나가면(또는 그
    # 반대면) 사람은 자료를 두 번 보내거나 한 번도 안 보낸다.
    attach_on = req.mode == MODE_IR and ir_attach.auto_attach_enabled(db, user)
    # 자료 전달은 파일명이 있는 기업만 보내고 나머지는 글 끝에 추후 안내(#53) —
    # 발송 목록 만들기와 같은 판단이다. 하나도 없으면 발송이 막히므로 나누지
    # 않고 예전 글을 보여 준다(경고가 막힌다고 말한다).
    ready, later = (ir_attach.split_by_file(companies) if req.mode == MODE_IR
                    else (companies, []))
    if not ready:
        ready, later = companies, []
    # 화면이 고른 갈래를 먼저 쓴다. 없을 때만 첫 갈래로 돌아간다.
    # Series A 딜 공유는 받는 갈래가 하나뿐이라 그 갈래 문구다.
    sample_bucket = (series_a_share.BUCKET if share
                     else (req.bucket or "").strip() or _sample_bucket(db))
    recipients = ([_SampleRecipient(sample_bucket if sourcing else "")]
                  if sample else _load_recipients(db, user, req.mode, req.contact_ids))
    # 투자사 관리 현황에서 연결해 둔 방이 있으면 미리보기에도 그 방이 떠야 한다 —
    # 화면에는 '방 미등록' 인데 실제로는 나가면, 어디로 갈지 모른 채 누르게 된다.
    linked = sourcing_link.linked_rooms(db, recipients) if sourcing else {}
    mine = (sender_rooms.sourcing_rooms_for(db, user.id, recipients)
            if sourcing else {})
    # 다른 팀원 몫의 같은 분께 이번 주 같은 기업이 이미 나갔으면 **발송 목록에서
    # 빠진다**(`services/twin_send`). 빠질 분을 미리보기에서 먼저 알린다.
    twin_block = (twin_send.blocked(db, recipients, [c.id for c in companies])
                  if req.mode == MODE_DEAL and not sample else {})
    # 미팅 후기 — **자동화(A7)가 이미 물은** 분(#31). 같은 투자사에 같은 글이 두 번
    # 가지 않게 미리보기에서 말한다. 막지는 않는다 — 답이 없어 사람이 한 번 더
    # 물을 수도 있다. 무엇을 '물었다' 로 보는지는 A7 한 곳이다.
    auto_asked = {}
    if req.mode == MODE_REVIEW and not sample:
        from ..services.automations import meeting_review as a7

        auto_asked = a7.asked_contacts(db, [c.id for c in recipients])
    # Series A 딜 공유 — 고른 분들이 **이미 받은** 기업(대기 · 보내는 중 · 보냄).
    shared = (series_a_share.companies_by_contact(
                  db, contact_ids=[c.id for c in recipients],
                  company_ids=[r.id for r in series_rows])
              if share and not sample else {})
    for contact in recipients:
        # 이 분께 실을 기업 · 이 분만의 경고 — 발송 목록 만들기와 **같은 함수**
        # (`series_a_share.plan`)다: 본인이 공유한 기업(늘) · 이미 받은 기업(제외를
        # 켰을 때)을 빼고 고른 차례 앞에서부터 사람당 N개.
        # 기본 문구(아무도 안 골랐을 때)는 사람이 없으니 앞에서부터 N개만 보인다.
        per_series, share_warns, share_view = series_rows, [], None
        if share and sample:
            per_series = series_rows[:req.per_person]
        elif share:
            if not series_a_share.is_share_bucket(getattr(contact, "bucket", "")):
                share_warns.append(series_a_share.NOT_BUCKET_NOTE)
            share_plan = series_a_share.plan(contact, series_rows, shared,
                                             req.per_person, req.include_shared)
            per_series = share_plan.send
            share_warns.extend(series_a_share.plan_notes(share_plan, req.per_person))
            share_view = series_a_share.plan_view(share_plan)
        result = _compose_for_contact(db, user, contact, ready,
                                      req.opening_template_id, req.closing_template_id,
                                      mode=req.mode,
                                      include_opening=req.include_opening,
                                      topic=topic, series_a=per_series,
                                      series_a_empty=(series_a_share.NOTHING_SLOT
                                                      if share and not sample else ""),
                                      later=later)
        compose_warns = [w for w in result.warnings if w != mc.NO_COMPANIES]
        no_companies = no_companies or len(compose_warns) != len(result.warnings)
        room = _room_of(contact, linked, mine)
        room_ok = bool(room) and contact.room_verified in ("verified", "unverified")
        if sample:
            room_ok = True          # 가상의 사람에게 방을 물을 것이 없다
        # 투자분야/단계/라운드 규모 적합도 — 성향과 어긋나는 딜은 발송 전 경고(DRAFT_REFERENCE).
        # 소싱 제안은 기업을 붙이지 않아 companies 가 비고, 그러면 견줄 것이
        # 없어 빈 결과가 나온다.
        fit = matcher.evaluate_contact(contact, companies)
        # 문구만 모드면 companies 가 비어 있다. 자료 전달은 보지 않는다(아래) — Series A
        # 기업에는 소개 가능 판정 자체가 없다.
        thin = ([] if req.mode == MODE_IR
                else [c.name for c in companies if not c.introducible])
        thin_warnings = (
            [f"내용이 부족한 기업이 포함됐습니다: {', '.join(thin)} — "
             f"IR 기업 현황에서 한줄소개·숫자를 채우면 문구가 좋아집니다"]
            if thin and req.mode != MODE_IR else []
        )
        # 파일명이 비어 있으면 **붙일 것을 못 찾는다.** 발송기가 붙이든 사람이
        # 붙이든 마찬가지다. 발송 목록을 만들기 **전에** 알려야 한다 — 그 기업은
        # 빼고 보내고 추후 안내만 나가며, 하나도 없으면 목록을 만드는 자리가
        # 막는다(`create_send_list`).
        if req.mode == MODE_IR and companies and not ir_attach.file_names(companies):
            thin_warnings.append(IR_NOTHING_NOTE)
        elif later:
            thin_warnings.append(
                f"IR 자료 파일명이 없는 기업: {', '.join(c.name for c in later)} — "
                "이번엔 빼고 추후 발송 안내만 나갑니다")
        previews.append({
            "contact_id": contact.id,
            "name": contact.name,
            "title": contact.title,
            "firm": contact.firm,
            "room_name": room,
            # 이 방이 어디서 왔는지 — 소싱에서 직접 적은 것인지, 투자사 명단에서
            # 이어 온 것인지.
            "room_from": ("투자사 명단"
                          if room and not (contact.kakao_room_name or "").strip()
                          else ""),
            "room_verified": contact.room_verified,
            "room_warning": (None if (sample or room) else
                             NO_ROOM_NOTE if sourcing else "카톡방 이름 미등록"),
            "message": result.text,
            # 몇 통으로 나가는지 화면에서 보여야 한다. 자료 전달은 링크 방식을
            # 폐기한 뒤로 한 통이라 여기가 비지만, 나눠 보내는 길 자체는 남는다.
            # 메일은 한 통이다 — 발송 목록 만들기(`parts_json`)와 같은 판단.
            "parts": [] if req.channel == "email" else list(result.parts),
            "char_count": result.char_count,
            "too_long": result.too_long,
            "warnings": (compose_warns + fit.warnings + thin_warnings
                         + ([twin_block[contact.id]] if contact.id in twin_block
                            else [])
                         + ([RECEIVED_NOTE] if contact.id in received else [])
                         + ([AUTO_ASKED_NOTE.format(day=auto_asked[contact.id])]
                            if contact.id in auto_asked else [])
                         + share_warns
                         + ([_not_taking_part(contact, topic)] if sourcing and not sample
                            and _not_taking_part(contact, topic) else [])),
            # 소싱 대상은 다른 표에 있다 — 같은 번호의 투자사 담당자 이력을
            # 제 것으로 읽으면 안 된다.
            "has_history": False if (sourcing or sample) else _has_history(db, contact.id),
            # 이 문구는 아직 아무에게도 가지 않는다.
            "sample": sample,
            # Series A 딜 공유 — 이 분께 **나가는 기업**과 **뺀 기업(까닭)**. 화면이
            # 미리보기 위에 두 줄로 그린다(`deals.js` 의 `sharePlanHtml`). 다른 글은 없다.
            "series_a": share_view,
            # IR 자료 전달에 딸려 갈 자료. **번호와 파일 이름**이 함께 간다.
            #
            # **번호**(#112) — 자료를 붙이는 차례다. 그 번호는 담당자마다 다르고
            # (딜 소개에서 붙은 번호를 되읽는다 — `deal_numbers`) 화면이 고른
            # 차례를 세면 목록은 `1`, 문구는 `[기업2] …` 가 되어 어느 쪽이
            # 맞는지 알 수 없다. 그래서 **문구를 만든 그 함수**가 목록의 번호도
            # 함께 낸다(`numbered_companies`). 딜 소개에 없던 기업은 `no` 가
            # `null` 이다 — 지어내지 않는다. 문구도 그 기업만 이름으로 나간다.
            #
            # **적히는 글자(`label`)도 서버가 짓는다** — `[기업2]` 라는 모양을
            # 화면이 따로 적으면 문구의 모양을 바꿀 때 목록만 옛 모양으로
            # 남는다(`2번`). 번호가 없으면 빈 글자다 — 화면이 그때만 다르게
            # 적는다("번호 없음").
            #
            # **파일 이름**(0056) — 링크가 아니다. 자동 첨부를 켰으면 발송기가
            # 이 이름으로 파일을 찾아 붙이고, 켜지 않았으면 사람이 이 이름을
            # 보고 PC 카톡에서 붙인다. 어느 쪽이든 **번호 차례대로** 간다.
            # **`later`** — 이번엔 빠지고 글 끝에 추후 발송 안내만 나가는 기업(#53).
            "attachments": ([{"company_id": c.id, "name": c.name,
                              "file": c.ir_file_name or "", "no": no,
                              "label": deal_numbers.label(no) if no else "",
                              "later": c in later}
                             for no, c in deal_numbers.numbered_companies(
                                 db, contact.id, companies)]
                            if req.mode == MODE_IR else []),
            "fit": {
                "fit_count": fit.fit_count,
                "mismatch_count": fit.mismatch_count,
                "companies": [
                    {"company_id": f.company_id, "name": f.company_name,
                     "verdict": f.verdict, "reasons": f.reasons}
                    for f in fit.fits
                ],
            },
        })
    # 사람마다가 아니라 **한 줄로** 센다 — 여럿이면 같은 말이 사람 수만큼 선다.
    separate = (sum(1 for c in recipients
                    if sheet_owner.group_of(c) == group_name.SEPARATE)
                if req.mode == MODE_DEAL and not sample else 0)
    # 자료를 발송기가 붙이는지 **화면도 알아야 한다** — [보낼 자료] 목록의
    # 말이 달라지고(붙여 보냅니다 / 손으로 붙이세요), 안내창도 그 판단을 따른다.
    # 카톡방을 나간 분 — 발송 목록을 만들 때 빠진다(`create_send_list`). 몇
    # 명이 누구인지 먼저 말한다. 판정 범위도 그쪽과 같다(투자사 명단 · 카톡).
    left = ([c.name for c in recipients if sheet_owner.left_room(c)]
            if not sample and req.mode != MODE_SOURCING and req.channel != "email"
            else [])
    warnings = [SEPARATE_NOTE.format(n=separate)] if separate else []
    if req.mode == MODE_IR and req.channel == "email" and not attach_on:
        # 메일에는 손으로 붙일 길이 없다 — 발송 목록 만들기가 같은 말로 막는다.
        warnings.append(mail_attach.NO_ATTACH)
    if left:
        warnings.append(f"{sheet_owner.left_room_label()} {len(left)}명 제외 — "
                        f"{sheet_owner.LEFT_ROOM_WHY}: {', '.join(left)}")
    return {"previews": previews, "auto_attach": attach_on, "warnings": warnings,
            "left_room": len(left),
            "empty_note": NO_COMPANIES_NOTE if no_companies else ""}


@router.post("/send", dependencies=[Depends(no_send_as_member)])
def create_send_list(
    req: SendRequest,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """[발송 목록 만들기] — 딜 제안 관리 화면이 부르는 **공용 주소**.

    IR 기업현황 탭의 안내 카톡(`MODE_STARTUP_MSG_IR`)은 이 주소로 **받지 않는다** —
    그 회차는 보내는 계정 PC 로 서서, 이 주소로 바로 찌르면 `queued` 로 곧장 나가거나
    같은 기업에 두 번 설 수 있었다(#522 리뷰). 그 탭은 `routers/ir_outreach.make_draft`
    → `build_send_list` 로만 세운다(판정은 그 함수 안 한 곳이다). 없는 자리처럼 404.
    """
    if req.mode == MODE_STARTUP_MSG_IR:
        raise HTTPException(status_code=404, detail="없는 자리입니다")
    return build_send_list(req, background, db=db, user=user)


def build_send_list(req: SendRequest, background: BackgroundTasks,
                    db: Session, user: User):
    """Create deal_batch + send_job(queued) + send_items(pending) with message snapshots.

    FEATURE_SPEC §5 ⑥: 발송 목록 생성 → send_job(queued). The mock/real agent
    then claims it via the queue API.

    다른 화면(스타트업 월간 · 안내 카톡 · 예약 큐)은 `create_send_list` 를 함수로
    부르고, IR 기업현황 탭의 안내 카톡만 이 함수를 바로 부른다(위 설명).
    """
    if req.mode in MODES_WITH_COMPANIES and not (1 <= _picked_count(req) <= MAX_COMPANIES_PER_SEND):
        raise HTTPException(
            status_code=400,
            detail=f"기업은 1~{MAX_COMPANIES_PER_SEND}개 선택하세요",
        )
    if not req.contact_ids:
        raise HTTPException(status_code=400, detail="대상 심사역을 1명 이상 선택하세요")

    # ── 스타트업 월간 발송은 **정해진 한 계정만** ──────────────────────────
    #
    # 화면을 안 보여 주는 것만으로는 부족하다 — 주소로 이 함수까지 곧장 찌를 수
    # 있고, 그 한 번이 스타트업 대표 카톡방을 여는 요청이다. 막는 판정은 메뉴를
    # 그리는 자리와 **같은 함수**를 읽는다(`startup_send.may_send`).
    #
    # 없는 것처럼 답한다(404). 403 은 "그런 자리가 있는데 너는 안 된다" 라
    # 이 계정으로 쓸 수 없는 기능의 존재를 알려 준다.
    if req.mode == MODE_STARTUP:
        if not startup_send.may_send(db, user):
            raise HTTPException(status_code=404, detail="없는 자리입니다")
        # 달을 짐작하지 않는다. 못 읽는 값이면 **이번 달로 대신 보내지 않는다** —
        # 글에 `7월 말까지` 라고 적혀 나가는 자리라, 짐작이 틀리면 그 거짓말이
        # 그대로 대표에게 간다.
        if not ir_monthly.is_month(req.month):
            raise HTTPException(status_code=400,
                                detail="어느 달치인지가 없습니다 — 달을 고르세요")
        # 메일로는 나가지 않는다. 받는 곳이 **카톡방**이고, 앱이 대표 메일
        # 주소를 이 발송의 상대로 확인해 준 적이 없다(`ir_kakao.contact_of`).
        if req.channel == "email":
            raise HTTPException(status_code=400,
                                detail="스타트업 월간 발송은 카톡으로만 나갑니다")

    # ── 스타트업 안내 카톡 — 문구가 무엇인지 **먼저** 정한다 ────────────────
    #
    # 모르는 문구(`topic`)면 다른 문구로 짐작해 보내지 않는다. 회차에 남는
    # 표시가 틀리면 "이 문구를 언제 받았나" 가 통째로 틀린다.
    msg_body = ""
    # IR 기업현황 탭의 안내 카톡은 **보내는 계정 PC** 에서 나간다 — 그 계정이 없으면
    # 회차를 세울 자리가 없다(아무것도 만들기 전에 말하고 멈춘다).
    job_owner = user
    if req.mode == MODE_STARTUP_MSG_IR:
        job_owner = ir_outreach.sender(db)
        if job_owner is None:
            raise HTTPException(status_code=400, detail=ir_outreach.NO_SENDER)
    msg_outreach = req.mode in (MODE_STARTUP_MSG, MODE_STARTUP_MSG_IR)
    if msg_outreach:
        topic = startup_outreach.topic_of(req.topic)
        if topic is None:
            raise HTTPException(status_code=400, detail="보낼 문구를 고르세요")
        if req.channel == "email":
            raise HTTPException(status_code=400,
                                detail=f"{startup_outreach.LABEL}은 카톡으로만 나갑니다")
        msg_body = ((req.body or "").strip()
                    or startup_outreach.template_body(db, user, topic))
        if not msg_body.strip():
            raise HTTPException(status_code=400,
                                detail="문구가 비어 있습니다 — 내용을 확인하세요")
        if len(msg_body) > startup_outreach.MAX_CHARS:
            raise HTTPException(status_code=400, detail="문구가 너무 깁니다")

    # 딜 소싱 제안의 [보낼 문구]. 모르는 값이면 **여기서 멈춘다** — 아무것도
    # 만들기 전이다.
    sourcing_topic = _sourcing_topic(req.mode, req.topic)
    # Series A 딜 공유 — 고른 기업도 아무것도 만들기 **전에** 본다(수 · 없는 번호).
    share = sourcing_topic == sourcing_msg.SHARE_KIND
    if share:
        _check_series_a_count(req.series_a_ids)
        _check_per_person(req.per_person)
    series_rows = _load_series_a(db, req.series_a_ids) if share else []

    by_email = req.channel == "email"
    if by_email and not mailer.is_configured():
        raise HTTPException(
            status_code=400,
            detail="메일 서버 설정이 없습니다 — 팀 현황에서 설정을 확인하세요")

    companies = _picked_companies(db, req)

    # ── 자료를 발송기가 붙이는가 ────────────────────────────────────────────
    #
    # 켠 계정만 이 길을 탄다(`services/ir_attach.py` 에 왜 그 칸으로 가르는지
    # 적어 두었다). 켜지 않은 계정은 지금까지 그대로 — 문구만 나가고 사람이
    # PC 카톡에서 파일을 붙인다.
    #
    # **메일에도 붙인다**(0.11.17). 파일은 각자 PC 에 있고 메일은 서버가 보내므로,
    # 그 건은 발송 PC 가 파일을 올릴 때까지 대기했다가 나간다
    # (`services/mail_attach.py`). 메일에는 사람이 손으로 붙일 길이 없다 — 켜지
    # 않은 계정의 메일 자료 전달은 **목록을 만들지 않는다**(자료 없이 "전달드립니다"
    # 만 나가는 것이 제일 나쁘다).
    # 실을지 말지만 여기서 가린다. **무엇을 어떤 차례로** 실을지는 담당자마다
    # 다르므로(번호가 담당자마다 다르다) 아래 담당자 고리에서 정한다.
    attach_on = req.mode == MODE_IR and ir_attach.auto_attach_enabled(db, user)
    if req.mode == MODE_IR and by_email and not attach_on:
        raise HTTPException(status_code=400, detail=mail_attach.NO_ATTACH)

    # ── 자료 전달은 **파일명이 있는 기업만** 보낸다 (#53) ─────────────────────
    #
    # 없는 기업은 같은 글 끝에 "추후 보내 드리겠습니다" 한 줄로 알리고(`later`),
    # 회차(`DealBatchCompany`)와 활동 이력에는 **보낸 기업만** 적는다 — 그래서
    # 보낸 뒤 `pipeline.close_requests_for` 가 보낸 기업 요청만 닫고 못 보낸
    # 요청은 '요청 받음' 으로 남는다. 발송기가 붙이든 사람이 붙이든 같은 규칙이다.
    #
    # 하나도 없으면 **목록을 만들지 않는다** — 자료 없이 "보내드렸습니다" 만
    # 나가는 것이 제일 나쁘다. 말하고 멈춘다.
    later: list = []
    if req.mode == MODE_IR:
        companies, later = ir_attach.split_by_file(companies)
        if not companies:
            raise HTTPException(status_code=400, detail=IR_NOTHING_NOTE)

    # Resolve + validate target contacts (must be owned, must have a room name).
    sourcing = req.mode == MODE_SOURCING
    contacts = _load_recipients(db, user, req.mode, req.contact_ids)
    # 소싱 대상이 투자사 관리 현황에도 있고 거기서 방을 연결해 뒀다면 그 방을
    # 쓴다 — 같은 사람의 같은 방이라, 다시 적게 하면 오타로 발송이 빠진다.
    linked = sourcing_link.linked_rooms(db, contacts) if sourcing else {}
    # 보내는 계정 카톡에서 확인된 딜 소싱 방 제목(`services/sender_rooms.py`).
    mine = sender_rooms.sourcing_rooms_for(db, user.id, contacts) if sourcing else {}
    missing = set(req.contact_ids) - {c.id for c in contacts}
    if missing:
        raise HTTPException(status_code=404,
                            detail=f"담당자 {sorted(missing)[0]} 없음")
    # ── 딜 소싱: **이 글을 안 받는 분** · **방 없음** 은 빼고 보낸다(세 글 모두) ──
    #
    # 안 받는 분 — 월간 리마인드 · Series A 딜 공유는 `참여` 가 아닌 분 전부
    # (`sourcing_sync.takes_part`), 참여 안내(처음)는 참여 · 불참여 · 사람이 적은 문구
    # (`can_get_invite` — 제안 대기중 · 물어보는 중만 받는다). 화면도 같은 판정으로
    # 카드를 막는다(`deals.js` 의 `data-out` · `data-invite-only`). 메일 채널도 같다.
    # 방 없음 — 어느 갈래도 투자사 딜소개 방을 이어받지 않는다
    # (`sourcing_link.linked_rooms`). 그 방으로 보내는 대신 **빼고 이유를 말한다.**
    # **카톡으로 보낼 때만**이다 — 메일은 방이 아니라 주소로 나간다(주소가
    # 없으면 아래 `mail_sender.address_problem` 이 막는다). 불참여 · 갈래는
    # 채널과 상관없이 뺀다(PR #284 리뷰).
    #
    # 멈추지 않고 빼는 까닭: 한 회차에 스무 명을 고르는데 방이 아직 없는 한두
    # 명 때문에 통째로 막히면 나머지도 못 나간다. 조용히 빼지 않는다 — 뺀 분과
    # 이유를 응답에 싣고 화면이 띄운다(아래 `skipped_twins` 와 같은 자리).
    skipped_sourcing = []
    if sourcing:
        for contact in contacts:
            why = _not_taking_part(contact, sourcing_topic)
            if why:
                why += " — 뺐습니다"
            elif share and not series_a_share.is_share_bucket(contact.bucket):
                # Series A 딜 공유는 시리즈 A 갈래 심사역께만 — 다른 갈래의 분은
                # 이 글을 받을 자리가 아니다(화면도 그 카드를 고를 수 없게 한다).
                why = series_a_share.NOT_BUCKET_NOTE
            elif not by_email and not _room_of(contact, linked, mine):
                why = NO_ROOM_NOTE
            else:
                continue
            skipped_sourcing.append({"contact_id": contact.id, "name": contact.name,
                                     "reason": why})
        gone = {s["contact_id"] for s in skipped_sourcing}
        contacts = [c for c in contacts if c.id not in gone]
        if not contacts:
            raise HTTPException(
                status_code=400,
                detail=(f"'{skipped_sourcing[0]['name']}' "
                        f"{skipped_sourcing[0]['reason']} — 고른 분 모두 보낼 수 "
                        "없습니다"))
    # ── 월간 리마인드는 **이 달 딜 받음** 인 분을 뺀다 ───────────────────────
    #
    # 화면이 이미 빼 두지만(기본값) 여기서 한 번 더 본다 — 화면을 연 뒤에 메일
    # 확인이 `딜 받음` 을 세웠거나(`sourcing_mail`) 다른 사람이 눌렀을 수 있다.
    # 조용히 빼지 않고 **뺀 분과 이유를 돌려준다**(다른 팀원 몫을 빼는 아래
    # `skipped_twins` 와 같은 자리로 — 화면이 같은 알림을 띄운다).
    # 사람이 [이번 달 딜 받음 포함] 을 켰으면(`include_received`) 그대로 둔다.
    skipped_received = []
    if sourcing_topic == sourcing_msg.REMIND_KIND and not req.include_received:
        got = sourcing_receipts.received_ids(db, sourcing_receipts.month_of())
        skipped_received = [{"contact_id": c.id, "name": c.name,
                             "reason": RECEIVED_NOTE + " — 리마인드에서 뺐습니다"}
                            for c in contacts if c.id in got]
        contacts = [c for c in contacts if c.id not in got]
        if not contacts:
            raise HTTPException(
                status_code=400,
                detail=(f"'{skipped_received[0]['name']}' {RECEIVED_NOTE} — 고른 분이 "
                        "모두 이번 달 딜을 보내 주셨습니다(그래도 보내려면 "
                        "[이번 달 딜 받음 포함]을 켜세요)"))
    # ── Series A 딜 공유 — **사람마다 앞에서부터 N개** ──────────────────────
    #
    # 고른 차례에서 ① 그 분이 **공유해 준** 기업(늘 — `series_a_share.is_own`)
    # ② **이미 받은** 기업(화면의 [이미 이 기업들을 받은 분 제외]를 켰을 때 —
    # 끄면 `include_shared`)을 빼고 앞에서부터 `per_person` 개(기본 2)가 간다.
    # 모자라면 남은 만큼, 하나도 안 남은 분은 목록에서 빠진다(조용히 빼지 않는다 —
    # 뺀 분과 이유를 돌려준다). 미리보기와 **같은 함수**(`series_a_share.plan`)다.
    # 받았는지는 발송 건의 상태로 센다(대기 · 보내는 중 · 보냄 — `series_a_share`).
    share_plan: dict = {}
    skipped_shared = []
    if share:
        got = series_a_share.companies_by_contact(
            db, contact_ids=[c.id for c in contacts],
            company_ids=[r.id for r in series_rows])
        for contact in contacts:
            picked = series_a_share.plan(contact, series_rows, got, req.per_person,
                                         req.include_shared).send
            if picked:
                share_plan[contact.id] = picked
            else:
                skipped_shared.append({"contact_id": contact.id, "name": contact.name,
                                       "reason": series_a_share.NOTHING_LEFT_NOTE})
        contacts = [c for c in contacts if c.id in share_plan]
        if not contacts:
            raise HTTPException(
                status_code=400,
                detail=(f"'{skipped_shared[0]['name']}' "
                        f"{series_a_share.NOTHING_LEFT_NOTE} — 고른 분 모두 보낼 기업이 "
                        "없습니다(다른 기업을 더 고르거나, 이미 받은 기업도 보내려면 "
                        "[이미 이 기업들을 받은 분 제외]를 끄세요)"))
    # 안내 카톡은 **확인된 방**에만, `딜소개 불가`·`검토중단` 은 빼고 나간다.
    # 화면이 고를 수 없게 한 것과 **같은 함수**를 지난다(`startup_outreach.
    # refusal`) — 오래된 탭의 체크나 손으로 만든 요청도 여기서 걸린다.
    # 조용히 빼지 않고 말하고 멈춘다(아래 방 이름 확인과 같은 방식).
    #
    # IR 기업현황 탭은 **미리보기와 같은 판정 전부**를 여기서 다시 한다
    # (`ir_outreach.rows` — 막는 규칙 + 이 문구를 N일 안에 받음 + 아직 안 나간 회차).
    # 판정하는 자리가 이 한 곳이라, 탭 라우터는 따로 거르지 않는다.
    if req.mode == MODE_STARTUP_MSG_IR:
        view = ir_outreach.rows(db, contacts, topic, startup_outreach.clamp_days(req.days))
        for row in view["rows"]:
            if not row["sendable"]:
                raise HTTPException(
                    status_code=400,
                    detail=f"'{row['firm']}' {row['reason']} — 발송 대상에서 제외하세요")
    elif msg_outreach:
        for contact in contacts:
            why = startup_outreach.refusal(contact)
            if why:
                raise HTTPException(
                    status_code=400,
                    detail=(f"'{startup_outreach.who(contact)}' {why} — "
                            "발송 대상에서 제외하세요"))
    # ── 카톡방을 **나간** 분은 카톡 목록에서 뺀다 ───────────────────────────
    #
    # 방 이름이 그대로 남아 있어서 아래 방 이름 검사로는 안 걸린다 — 10/22
    # 리마인드 107명에 그런 분 2명이 섞였다. 멈추지 않고 빼는 까닭은 소싱의 방
    # 없음과 같다(한두 명 때문에 나머지가 못 나가면 안 된다). 뺀 분과 이유는
    # `skipped` 로 돌려준다. **메일은 빼지 않는다** — 방을 나간 것이 메일을
    # 거절한 것은 아니다(`sheet_owner.left_room`).
    skipped_left = []
    # 기업 줄(월간 · IR 기업현황 탭 안내 카톡)에는 연결 단계도 멈춤 칸도 없다 —
    # 멈춤에 해당하는 것은 위 `ir_outreach.refusal` 이 이미 봤다.
    company_rows = req.mode in (MODE_STARTUP, MODE_STARTUP_MSG_IR)
    if req.mode != MODE_SOURCING and not company_rows and not by_email:
        why = f"{sheet_owner.left_room_label()} — {sheet_owner.LEFT_ROOM_WHY}"
        skipped_left = [{"contact_id": c.id, "name": c.name,
                         "reason": why + " — 뺐습니다"}
                        for c in contacts if sheet_owner.left_room(c)]
        contacts = [c for c in contacts if not sheet_owner.left_room(c)]
        if not contacts:
            raise HTTPException(
                status_code=400,
                detail=(f"'{skipped_left[0]['name']}' {why}"
                        " — 고른 분 모두 보낼 수 없습니다"))
    # 화면에서 뺀 사람은 **보내지도 않는다.** 오래된 탭에 남아 있던 체크나 손으로
    # 만든 요청으로도 id 는 들어올 수 있고, 나간 뒤에는 되돌릴 수가 없다.
    #
    # 연결 단계까지 여기서 막지는 않는다 — 그쪽은 **보낼 방이 없다**는 뜻이고,
    # 방이 없는 것은 바로 아래에서 이미 막는다(방 이름이 남는 `방 나감` 만 위에서
    # 뺀다). 멈춰 둔 것은 다르다: 방이
    # 멀쩡히 있어도 **사람이 보내지 말라고 정해 둔 것**이라, 여기서 막지 않으면
    # 화면에서 뺀 사람에게 그대로 나간다.
    #
    # 조용히 빼지 않고 **말하고 멈춘다.** 골라 둔 사람이 소리 없이 사라지면
    # 몇 명에게 나갔는지 아무도 모른다(빈 문구를 막는 것과 같은 이유).
    # 멈춤 표시는 **투자사 명단의 칸**이다(`sheet_owner`). 소싱 명단에도
    # 스타트업 기업 줄에도 그 칸이 없다 — 없는 칸을 물으면 늘 거짓이라
    # 아무것도 막지 못하면서 판정만 하나 늘어난다.
    if req.mode != MODE_SOURCING and not company_rows:
        held = [c for c in contacts if sheet_owner.is_paused(c)]
        if held:
            raise HTTPException(
                status_code=400,
                detail=(f"'{held[0].name}' "
                        f"{sheet_owner.STATUS_LABELS[sheet_owner.STATUS_PAUSED]}"
                        " — 발송 대상에서 제외하세요"))
        # 문자로만 받는 분도 같다 — 팀원이 휴대폰으로 직접 보낸다(`sheet_owner.sms_only`).
        texting = [c for c in contacts if sheet_owner.sms_only(c)]
        if texting:
            raise HTTPException(
                status_code=400,
                detail=(f"'{texting[0].name}' {sheet_owner.SMS_LABEL}"
                        " — 문자로 직접 보내는 분이라 발송 대상에서 제외하세요"))
    for contact in contacts:
        if by_email:
            # 주소가 없으면 보낼 방법이 없다. 목록을 만들기 **전에** 막는다 —
            # 만들고 나서 실패로 남기면 보냈다고 착각하기 쉽다.
            problem = mail_sender.address_problem(contact)
            if problem:
                raise HTTPException(
                    status_code=400,
                    detail=f"'{contact.name}' {problem} — 발송 대상에서 제외하세요")
        elif not _room_of(contact, linked, mine):
            raise HTTPException(
                status_code=400,
                detail=f"'{contact.name}' 카톡방 이름 미등록 — 발송 대상에서 제외하세요",
            )

    # ── 다른 팀원 몫의 같은 분 ─────────────────────────────────────────────
    #
    # 같은 분이 두 팀원 명단에 한 줄씩 있으면(업로드의 `따로 만들기`) 각자의
    # 회차에 같은 분이 들어가 같은 기업 소개가 두 번 나간다. 이번 주 다른 팀원
    # 몫으로 같은 기업이 이미 나갔거나 나갈 예정이면 **이 목록에서 뺀다** —
    # 멈추지 않는 까닭과 무엇을 같은 분으로 보는지는 `services/twin_send`.
    # 뺀 분과 이유는 응답에 실어 화면이 띄운다(조용히 빼지 않는다).
    skipped_twins = []
    if req.mode == MODE_DEAL:
        twin_block = twin_send.blocked(db, contacts, [c.id for c in companies])
        if twin_block:
            skipped_twins = [{"contact_id": c.id, "name": c.name,
                              "reason": twin_block[c.id]}
                             for c in contacts if c.id in twin_block]
            contacts = [c for c in contacts if c.id not in twin_block]
            if not contacts:
                raise HTTPException(
                    status_code=400,
                    detail=f"'{skipped_twins[0]['name']}' "
                           f"{skipped_twins[0]['reason']}")

    # ── 언제 내보낼까 ──────────────────────────────────────────────────────
    #
    # **아무것도 만들기 전에 본다.** 시각이 안 되는 값인데 회차부터 세우면,
    # 사람은 오류만 보고 화면을 떠나고 아무도 안 볼 `draft` 회차가 남는다.
    # 되는 값인지 가리는 자리는 한 곳이다(`scheduled_send.check`) — 화면이
    # 고르개를 좁혀 두어도 주소로 폼을 흉내 내면 무엇이든 들어온다.
    scheduled = None
    if (req.scheduled_at or "").strip():
        try:
            scheduled = scheduled_send.check(scheduled_send.parse(req.scheduled_at))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    # 예약을 걸었으면 **세워만 둔다** — `draft` 와 같은 뜻이다.
    # IR 기업현황 탭의 안내 카톡은 **언제나** 세워만 둔다 — 남의 PC(보내는 계정)에서
    # 나가는 회차라, 세운 사람이 진행 화면에서 한 번 더 보고 눌러야 한다.
    standing = req.draft or scheduled is not None or req.mode == MODE_STARTUP_MSG_IR

    # Batch + companies
    batch = DealBatch(
        user_id=user.id,
        title=(req.title or TOPIC_TITLES.get(sourcing_topic)
               or MODE_TITLES.get(req.mode, "딜소개 회차")),
        sent_date=now_iso()[:10],
        cycle_type="adhoc",
        # 자료 전달에 실린 Series A 기업(보낼 파일이 있는 것만) — 보낸 뒤 그 요청을
        # 이 이름으로 닫는다(`pipeline.close_requests_for`). 아래 기업 칸은 IR 기업만 담는다.
        series_a_names=(json.dumps([c.name for c in companies
                                    if isinstance(c, SeriesACompany)], ensure_ascii=False)
                        if any(isinstance(c, SeriesACompany) for c in companies) else None),
    )
    db.add(batch)
    db.flush()
    # 회차에 남기는 번호 = 문구에 붙는 번호. 같은 자리에서 가져온다 —
    # 자료 전달이 나중에 이 번호를 되읽어 "[기업2] …" 라고 짚는다.
    for pos, company in deal_numbers.numbered(
            [c for c in companies if isinstance(c, IrCompany)]):
        db.add(DealBatchCompany(batch_id=batch.id, company_id=company.id, position=pos))

    # Job (queued) + items (pending, snapshotted message + room name)
    job = SendJob(
        # 보통은 세운 사람 — IR 기업현황 탭의 안내 카톡만 **보내는 계정**이다(위 `job_owner`).
        # 묶음(`batch`)은 세운 사람 것이라 그 사람이 진행 화면에서 다룬다
        # (`ir_outreach.made_by`).
        user_id=job_owner.id,
        # IR 자료 전달은 딜소개와 다른 일이다. 종류를 남겨야 후속을 멈추고
        # 요청을 '전달함'으로 닫을 수 있다.
        # 스타트업 월간 발송은 **`SEND_KINDS` 밖의 종류**다 — 받는 쪽이
        # 투자사가 아니라 스타트업 대표라, 딜소개 실적에 섞이면 안 된다
        # (까닭은 `models.STARTUP_SEND_KIND`).
        kind=(STARTUP_SEND_KIND if req.mode == MODE_STARTUP
              else STARTUP_MSG_KIND if msg_outreach
              else "ir_delivery" if req.mode == MODE_IR
              else "sourcing_intro" if sourcing else "deal_intro"),
        batch_id=batch.id,
        # `draft` 면 발송기가 집어가지 않는다 — 사람이 누를 때까지, 또는
        # **정해 둔 시각까지** 기다린다.
        status=("draft" if standing else "queued"),
        total=len(contacts), sent=0, failed=0,
        # 예약을 걸었으면 그 시각이 회차에 붙는다. 푸는 것은
        # `services/scheduled_send.py` 이고, 푸는 길은 [발송 시작] 과 같다.
        scheduled_at=(scheduled.isoformat(timespec="seconds") if scheduled
                      else None),
        # 안내 카톡은 **무슨 문구였는지** 남긴다(`SendJob.topic`).
        # 딜 소싱 월간 리마인드도 남긴다 — 잡 종류는 처음 안내와 같은
        # `sourcing_intro` 라(발송 프로그램이 아는 종류), 무슨 글이었는지는 이
        # 칸으로만 갈린다. 처음 안내는 지금까지처럼 비워 둔다.
        # Series A 딜 공유도 같은 자리에 남는다(`sourcing_deal_share`).
        # IR 자료 검토 요청(#79)도 남긴다 — `/ir` 「전달한 자료」 상태가 이 표시로
        # `IR 자료 검토 요청 완료` 를 세운다(`pipeline.meeting_ask_state`).
        topic=(req.topic.strip() if msg_outreach
               else pipeline.IR_REVIEW_KIND if req.mode == MODE_IR_REVIEW
               else ASK_TOPIC if req.mode == MODE_ASK
               else sourcing_topic
               if sourcing_topic in (sourcing_msg.REMIND_KIND,
                                     sourcing_msg.SHARE_KIND) else None),
    )
    db.add(job)
    db.flush()

    # IR 기업현황 탭은 고친 글을 기업마다 받지 않는다 — 미리보기와 나가는 글이
    # 같은 함수(`startup_outreach.render`)를 지나야 한다.
    overrides = ({} if req.mode == MODE_STARTUP_MSG_IR
                 else _override_map(req, {c.id for c in contacts}))

    for contact in contacts:
        # **번호순으로 늘어선 이 담당자의 기업들.** 화면의 [보낼 자료] 목록과
        # 나가는 문구가 이 차례이므로(`deal_numbers.numbered_companies`),
        # 발송기가 붙이는 파일도 같은 차례여야 한다 — 화면은 `[기업1] · [기업3]`
        # 인데 파일이 고른 차례로 나가면 사람이 본 것과 받는 것이 갈린다.
        #
        # 번호는 담당자마다 다르므로 **담당자마다 다시 잡는다.**
        ir_order = ([c for _no, c in deal_numbers.numbered_companies(
            db, contact.id, companies)] if req.mode == MODE_IR else companies)
        attach_files = ir_attach.file_names(ir_order) if attach_on else []
        # Series A 딜 공유 — 이 분 글에 실리는 기업(아래에서 기록한다).
        shared_now = share_plan.get(contact.id) if share else None
        if contact.id in overrides:
            # 사람이 고친 문구가 최우선. 고친 것은 통째로 한 통이다 —
            # 어디서 끊을지는 고친 사람만 안다.
            text, parts = overrides[contact.id], []
            # 고친 글은 그때 고른 기업으로 지은 것이다 — 지금 고른 것과 다를 수
            # 있다. 기록은 **나간 글에 실제로 든 기업**을 따른다(`companies_in`).
            if share:
                shared_now = series_a_share.companies_in(text, series_rows)
        elif req.mode == MODE_STARTUP:
            # ── 글을 짓는 자리는 `ir_kakao` **하나다** ★ ──────────────────
            #
            # 스타트업 화면(`/startup/ir-kakao/{id}`)도 `/setup` 의 시험 자리도
            # 같은 함수를 지난다. 여기서 한 줄이라도 이어 붙이면 사람이 화면에서
            # 보고 고른 글과 대표가 받는 글이 갈리고, 그 차이는 나간 뒤에야
            # 드러난다. 가리기(`ir_mask`)와 세기(`ir_monthly`)도 그 함수 안에서
            # 지난다 — 여기에 이름이 지나가는 자리 자체가 없다.
            #
            # `user` 는 머리말 문구틀을 고르는 데 쓴다(고른 것 > 내 것 > 팀 것).
            composed = ir_kakao.for_company(db, user, contact.id, req.month)
            if composed is None:
                # **조용히 건너뛰지 않는다.** 빈 목록을 보내면 대표는 우리가
                # 아무것도 안 한 줄로 읽고, 소리 없이 빠지면 몇 곳에 나갔는지
                # 아무도 모른다 — 방 이름이 없을 때와 같은 자리에서 같은
                # 방식으로 막는다: 말하고 멈춘다.
                raise HTTPException(
                    status_code=400,
                    detail=(f"'{contact.name}' {req.month} 말까지 요청한 투자사가 "
                            "없습니다 — 발송 대상에서 제외하세요"))
            text, parts = composed.text, list(composed.parts)
        elif msg_outreach:
            # 채우는 자리는 `startup_outreach.render` **하나다** — 화면의
            # 미리보기가 같은 함수를 지난다. 한 통이다(나눠 보낼 것이 없다).
            text, parts = startup_outreach.render(msg_body, contact, user), []
        else:
            composed = _compose_for_contact(db, user, contact, companies,
                                            req.opening_template_id,
                                            req.closing_template_id,
                                            mode=req.mode,
                                            include_opening=req.include_opening,
                                            topic=sourcing_topic,
                                            series_a=share_plan.get(contact.id),
                                            later=later)
            text, parts = composed.text, list(composed.parts)
        if by_email:
            # **제목에 `[테스트]` 를 붙이지 않는다.** 붙이던 까닭은 카톡이 전부
            # 시험방으로 모이는 동안 메일만 진짜로 나가서, 그 차이를 제목으로나마
            # 알리자는 것이었다. 이제 카톡도 제 갈 곳으로 가므로 그 차이 자체가
            # 없다 — 남겨 두면 **투자사 메일함에 `[테스트]` 가 꽂힌다.**
            target = mailer.primary_email(contact.email)    # 첫 주소(정)에만 — 10/23
            message = text
            subject = _mail_subject(req, contact, companies,
                                    count=(len(shared_now) if share else None))
        else:
            # 담당자의 방 그대로. 시험방은 이 길을 지나지 않는다(위 머리말).
            target = _room_of(contact, linked, mine)
            message = text
            subject = None

        startup = company_rows
        item = SendItem(
            job_id=job.id,
            # 받는 줄이 세 표에 나뉜다 — **셋 중 하나만** 채운다.
            # 투자사 담당자 / 딜 소싱 명단 / 스타트업 기업.
            contact_id=None if (sourcing or startup) else contact.id,
            sourcing_contact_id=contact.id if sourcing else None,
            ir_company_id=contact.id if startup else None,
            stage=(FOLLOW_UP_MODES[req.mode][2] if req.mode in FOLLOW_UP_MODES
                   else mc.STAGE_DAY1),
            channel="email" if by_email else "kakao",
            room_name=target,
            subject=subject,
            message=message,
            # 메일은 한 통이다 — 나눠 보낼 곳이 없다.
            parts_json=(json.dumps(parts, ensure_ascii=False)
                        if parts and not by_email else None),
            # 함께 붙여 보낼 자료. **고른 차례 그대로** — 발송기가 이 차례로
            # 파일을 먼저 보내고 문구를 마지막에 보낸다.
            files_json=(json.dumps(attach_files, ensure_ascii=False)
                        if attach_files else None),
            status="pending",
        )
        db.add(item)
        # ── Series A 딜 공유는 **누구에게 어느 기업이 실렸나**를 적는다 ────────
        #
        # 발송 건마다 한 줄씩(`series_a_share.record`). 받았는지는 이 건의 상태가
        # 정하므로(대기 · 보내는 중 · 보냄) 회차를 [중단]하면 저절로 안 센다.
        # 사람이 문구를 고쳐 보냈으면(`overrides`) 그 글에 든 기업만 적는다(위).
        if share and shared_now:
            db.flush()
            series_a_share.record(db, item, contact.id, shared_now, user)
        # ── 자료 전달은 **담당자 이력에도 한 줄** ────────────────────────
        #
        # 자료 전달은 나중에 "이 사람에게 언제 어느 기업 자료를 보냈나" 로
        # 되짚는 일이라 담당자 이력에 남아야 한다. 예전에는 IR 진행 관리의
        # [자료 보내기] 를 **누른 순간** 그 화면이 적었는데, 그러면 (ㄱ) 보내지
        # 않고 닫아도 남고 (ㄴ) 딜 제안 관리에서 바로 보내면 아무 줄도 안 남았다.
        #
        # 두 화면이 함께 지나는 곳은 여기 하나뿐이라 여기서 적는다 — 어디서
        # 보내도 같은 줄이 남고, 안 보낸 것은 안 남는다. 두 번 눌러도 한 줄인
        # 것은 그대로다(`record_delivery` 가 같은 날·같은 묶음을 막는다).
        #
        # 기업 차례는 **나간 차례 그대로**(번호순)이고, `attach_files` 가 곧
        # 발송기가 파일을 실었는가다 — 그 판단을 여기서 다시 하지 않는다.
        if req.mode == MODE_IR:
            ir_attach.record_delivery(db, contact.id,
                                      [c.name for c in ir_order],
                                      by_sender=bool(attach_files))

    db.commit()

    if by_email and attach_on:
        # 건 번호는 다시 쓰일 수 있다(지워진 줄의 번호). 그 번호에 옛 파일이 남아
        # 있으면 **남의 자료가 이 메일에 붙는다** — 새 건은 늘 빈 자리에서 시작한다.
        for item in job.items:
            mail_attach.drop(item.id)

    if by_email and not standing:
        # 요청 안에서 다 보내면 110명일 때 몇 분이 걸려 요청이 끊긴다.
        # 목록만 만들고 뒤에서 한 건씩 보낸다 — 진행 화면이 카톡과 똑같이 폴링한다.
        #
        # `draft` 면 **보내지 않는다.** 카톡은 발송기가 `queued` 만 집어가서
        # 저절로 기다리지만, 메일은 서버가 바로 보내므로 여기서 막지 않으면
        # 사람이 누르기 전에 나간다.
        background.add_task(mail_sender.send_job, job.id)

    return {"job_id": job.id, "batch_id": batch.id, "total": len(contacts),
            "status": job.status, "channel": req.channel,
            # 예약을 걸었으면 **언제 몇 명에게 나가는지** 한 줄로 돌려준다.
            # 문장을 서버가 만든다 — 화면이 따로 지으면 두 벌이 된다.
            "scheduled": scheduled_send.describe(job),
            # 다른 팀원 몫으로 이미 나가 **이번 목록에서 뺀 분**과 그 이유.
            # 딜 소싱 월간 리마인드에서 이 달 `딜 받음` 이라 뺀 분도 같은 자리다.
            # Series A 딜 공유에서 고른 기업을 이미 다 받아 뺀 분도 같은 자리다.
            # 카톡방을 나가 카톡 목록에서 뺀 분(`방 나감`)도 같은 자리다.
            "skipped": (skipped_left + skipped_twins + skipped_received
                        + skipped_sourcing + skipped_shared)}


# ── 예약 큐 ─────────────────────────────────────────────────────────────────
#
# 그룹마다 붙일 기업이 달라진다고 해서 만든 자리다. 줄 하나가 **그룹 + 기업
# 묶음 + 문구**이고, 사람이 [시작] 을 눌러야 발송 목록이 생긴다.
#
# **여기서 발송 경로를 새로 만들지 않는다.** [시작] 은 위 `create_send_list`
# 를 그대로 부른다 — 방 이름 확인·`검토중단` 막이·테스트 방 치환·문구 스냅숏
# 이 전부 그 함수 안에 있다. 여기에 한 벌 더 적으면 그중 하나가 빠진 채로
# 실투자사 카톡방에 나간다.

class QueueAddRequest(BaseModel):
    """예약 한 줄. **받는 사람이 없다** — 그룹 이름만 담는다.

    대상을 굳혀 두면 예약해 둔 사이에 카톡방을 나갔거나 `검토중단` 이 된 분께
    그대로 나간다. [시작] 이 그때의 명단을 다시 계산한다.
    """

    # 빈 문자열이 `(그룹 없음)` 이다 — 그룹을 안 정해 둔 분들에게 보내는 줄.
    group_name: str = ""
    company_ids: List[int] = []
    title: Optional[str] = None
    opening_template_id: Optional[int] = None
    closing_template_id: Optional[int] = None


class QueueStartRequest(BaseModel):
    """[시작]. `shown` 은 **화면에 적혀 있던 수**다.

    서버가 지금 세어 본 수와 다르면 그냥 보내지 않고 그 차이를 말해 준다
    (`deal_queue.difference_note`). 조용히 다른 수로 나가면, 몇 명에게 나갔는지
    아무도 모르는 채로 되돌릴 수 없는 일이 끝나 있다.
    """

    shown: Optional[int] = None
    # 차이를 읽고 사람이 그래도 진행하겠다고 한 뒤의 두 번째 요청.
    confirmed: bool = False


def _queue_item(db: Session, item_id: int, user: User):
    """내 예약 줄만. 남의 줄은 **없는 것으로 답한다** — 번호만 바꿔 가며
    남이 무엇을 예약해 두었는지 알아낼 수 있으면 안 된다."""
    from ..models import DealQueueItem

    item = db.get(DealQueueItem, item_id)
    if item is None or item.user_id != user.id:
        raise HTTPException(status_code=404, detail="예약을 찾을 수 없습니다")
    return item


@router.post("/queue", dependencies=[Depends(no_send_as_member)])
def add_queue_item(
    req: QueueAddRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """예약을 한 줄 세운다. **아무것도 보내지 않는다.**"""
    from ..models import DealQueueCompany, DealQueueItem

    if not (1 <= len(req.company_ids) <= MAX_COMPANIES_PER_SEND):
        raise HTTPException(
            status_code=400,
            detail=f"기업은 1~{MAX_COMPANIES_PER_SEND}개 선택하세요")
    # 없는 기업 · 딜소개 불가 기업을 예약해 두면 [시작] 을 누르는 순간에야 죽는다 — 지금 막는다.
    refuse_blocked(_load_companies(db, req.company_ids))

    item = DealQueueItem(
        user_id=user.id,
        # 앞뒤 공백을 여기서 턴다. `group_of` 가 돌려주는 값과 글자가 달라지면
        # 대상을 고를 때 아무도 안 걸린다.
        group_name=(req.group_name or "").strip(),
        title=(req.title or "").strip() or MODE_TITLES[MODE_DEAL],
        opening_template_id=req.opening_template_id,
        closing_template_id=req.closing_template_id,
        status=deal_queue.STATUS_WAITING,
    )
    db.add(item)
    db.flush()
    for pos, cid in enumerate(req.company_ids, start=1):
        db.add(DealQueueCompany(item_id=item.id, company_id=cid, position=pos))
    db.commit()
    # 지금 몇 명인지 함께 돌려준다 — 줄이 생기자마자 대상 수가 보여야
    # 그룹을 잘못 고른 것을 바로 안다.
    return {"item_id": item.id,
            "target_count": len(deal_queue.targets(db, user, item.group_name))}


@router.post("/queue/{item_id}/start", dependencies=[Depends(no_send_as_member)])
def start_queue_item(
    item_id: int,
    req: QueueStartRequest,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """예약을 발송 목록으로 만든다 — **대상은 지금 다시 센다.**

    화면에 적혀 있던 수(`shown`)와 지금 수가 다르면 먼저 그 차이를 돌려준다.
    사람이 읽고 `confirmed` 로 다시 부르면 그때 보낸다.
    """
    item = _queue_item(db, item_id, user)
    if item.status != deal_queue.STATUS_WAITING:
        # 두 번 눌러 두 번 나가는 일을 막는다. 창을 두 개 열어 두면 실제로 그렇다.
        raise HTTPException(
            status_code=400,
            detail=f"이미 {deal_queue.STATUS_LABELS.get(item.status, item.status)} 인 예약입니다")

    people = deal_queue.targets(db, user, item.group_name)
    if not people:
        raise HTTPException(
            status_code=400,
            detail=(f"[{deal_queue.group_label(item.group_name)}] 지금 보낼 수 있는 "
                    "분이 없습니다 — 투자사 관리 현황에서 연결·상태를 확인하세요"))
    if req.shown is not None and req.shown != len(people) and not req.confirmed:
        # **조용히 다른 수로 보내지 않는다.** 200 으로 돌려주는 것은 실패가
        # 아니기 때문이다 — 화면은 이 말을 확인창에 그대로 띄우고, 사람이
        # 예라고 하면 `confirmed` 로 한 번 더 부른다.
        return {"ok": False, "needs_confirm": True,
                "shown": req.shown, "now": len(people),
                "message": deal_queue.difference_note(
                    req.shown, len(people), item.group_name)}

    result = create_send_list(
        SendRequest(
            company_ids=deal_queue.company_ids(item),
            contact_ids=[c.id for c in people],
            title=item.title,
            mode=MODE_DEAL,
            channel="kakao",
            opening_template_id=item.opening_template_id,
            closing_template_id=item.closing_template_id,
        ),
        background, db, user,
    )
    item.status = deal_queue.STATUS_STARTED
    item.job_id = result["job_id"]
    item.started_at = now_iso()
    db.commit()
    return {"ok": True, "job_id": result["job_id"], "total": result["total"],
            "status": item.status, "skipped": result.get("skipped", [])}


@router.post("/queue/{item_id}/cancel")
def cancel_queue_item(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """예약을 접는다. **지우지 않는다** — 무엇을 세워 뒀다가 접었는지가
    화면에 남아야, 안 나간 이유를 나중에 찾을 수 있다."""
    item = _queue_item(db, item_id, user)
    if item.status != deal_queue.STATUS_WAITING:
        raise HTTPException(
            status_code=400,
            detail=f"이미 {deal_queue.STATUS_LABELS.get(item.status, item.status)} 인 예약입니다")
    item.status = deal_queue.STATUS_CANCELED
    db.commit()
    return {"ok": True, "status": item.status}


# ─────────────────────────────────────────────────────────────────────────────
# 손으로 보낸 것 적기
#
# 왜 이 화면인가
# --------------
# 여기는 이미 **기업을 고르고 사람을 고르는** 자리다. 손으로 보낸 것을 적는
# 일도 고르는 것이 똑같다 — `이번 주 딜소개는 8개 기업`, 대상 80명. 따로 화면을
# 세우면 고르는 목록이 두 벌이 되고, 둘 중 한쪽만 `발송 대상` 규칙을 따라가는
# 날이 온다(`sheet_owner.recipients` · 멈춰 둔 사람 빼기 · 방 연결).
#
# 무엇을 지키나 — `bulk-delete` 의 결 그대로
# ------------------------------------------
#   · 확인 없이 부르면 **세기만** 한다(`confirm=False`). 한 줄도 안 쓴다.
#   · **부분 적용을 안 한다.** 남의 담당자가 섞이면 `_owned` 가 그 자리에서
#     404 를 내고, 그때까지 아무 것도 안 적혔다.
#   · 권한 판정을 여기서 새로 짓지 않는다 — 한 줄 고치기와 **같은 `_owned`** 다.
#
# 엑셀 되올리기로 적는 길은 만들지 않는다(`routers/data_io.py` 에 까닭이 있다 —
# 내보낸 표를 되올려 활동 635건이 뻥튀기된 적이 있다).
# ─────────────────────────────────────────────────────────────────────────────


class ManualSendIn(BaseModel):
    contact_ids: List[int] = []
    #: `deal_intro` · `ir_delivery` · `meeting_ask`(`manual_send.KIND_LABELS`).
    kind: str = manual_send.DEAL_INTRO
    #: 보낸 날 `YYYY-MM-DD`. **비어 있으면 오늘이 아니라 400 이다** —
    #: 오늘로 짐작하면 리마인드가 서는 쪽으로 기울고, 그건 되돌리기 번거롭다.
    day: str = ""
    #: 그 판에 실은 기업. **판 하나에 한 번만 고른다** — 80명에게 같은 8개사를
    #: 보낸 것이 보통이라 줄마다 고르게 하면 80번 고르는 일이 된다.
    company_ids: List[int] = []
    #: 이름 없이 **개수만** 적힌 판(`핵심 딜 8개사`). 시트에 그렇게만 적힌
    #: 경우가 실제로 있어서 길을 열어 둔다.
    company_count: Optional[int] = None
    #: **확인 없이는 한 줄도 안 적는다.** 화면은 이 값 없이 한 번 불러
    #: 무엇이 몇 줄인지 보여 주고, 사람이 [확인] 을 누른 뒤에야 참으로 보낸다.
    confirm: bool = False


def _manual_targets(db: Session, user: User, ids: List[int]) -> List[VcContact]:
    """적을 담당자 줄. **남의 줄이 섞이면 한 줄도 안 적는다.**

    판정은 투자사 관리 현황의 한 줄 고치기와 **같은 `_owned`** 다 — 여기서 새로
    지으면 화면에 뜬 줄을 눌러도 서버가 막는, 이 저장소가 반복해 당한 어긋남이
    또 난다(팀원은 자기 담당분만, 관리자는 팀 전체).
    """
    from .contacts import _owned

    clean = list(dict.fromkeys(int(i) for i in (ids or [])))
    if not clean:
        raise HTTPException(status_code=400, detail="적을 심사역을 고르지 않았습니다")
    if len(clean) > manual_send.MAX_ROWS:
        raise HTTPException(
            status_code=400,
            detail=f"한 번에 {manual_send.MAX_ROWS}줄까지 적을 수 있습니다")
    # **한 줄이라도 남의 것이면 여기서 끝난다** — 아직 아무 것도 안 적혔다.
    return [_owned(db, cid, user) for cid in clean]


def _manual_names(db: Session, kind: str, company_ids: List[int]) -> List[str]:
    """고른 기업의 **이름**. 없는 번호가 섞이면 말하고 멈춘다.

    이력에 남는 것은 번호가 아니라 이름이다(`ContactActivity.company_names`).
    `llm_brief.sent_history` 와 `deal_history.last_sent_map` 이 그 이름으로
    **이미 보낸 기업**을 만든다 — 기업 없이 줄만 적으면 다음 회차에 LLM 이 같은
    기업을 또 추천한다.
    """
    if kind not in manual_send.KINDS_WITH_COMPANIES or not company_ids:
        return []
    # 차례를 지키고 없는 번호를 가려 주는 자리가 이미 있다.
    companies = _load_companies(db, company_ids)
    return [c.name for c in companies]


@router.get("/manual-sends")
def manual_send_batches(db: Session = Depends(get_db),
                        user: User = Depends(get_current_user)):
    """내가 되돌릴 수 있는 판들. **되돌린 것까지** 보여 준다.

    되돌린 판이 목록에서 사라지면 사람은 자기가 되돌렸는지 애초에 안 적었는지를
    알 수 없다(`manual_send.batches`).

    보이는 범위는 **손대도 되는 범위와 같다** — 내 담당자(관리자는 팀 전체)의
    줄만 본다. 되돌릴 수 없는 판이 목록에 떠 있으면 눌러 보고서야 안 된다는 것을
    알게 된다.
    """
    from ..deps import may_manage_team_contacts

    stmt = select(VcContact.id)
    if not may_manage_team_contacts(user):
        stmt = stmt.where(VcContact.user_id == user.id)
    ids = list(db.execute(stmt).scalars().all())
    return {"batches": manual_send.batches(db, ids),
            "remind_note": manual_send.REMIND_NOTE}


@router.post("/manual-sends", dependencies=[Depends(no_send_as_member)])
def create_manual_send(body: ManualSendIn, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    """손으로 보낸 것을 **한 판으로** 적는다.

    `confirm` 없이 부르면 아무 것도 적지 않고 무엇이 몇 줄인지만 돌려준다.
    """
    if body.kind not in manual_send.KIND_LABELS:
        raise HTTPException(status_code=400, detail="적을 수 없는 갈래입니다")
    if not manual_send.is_day(body.day):
        raise HTTPException(status_code=400,
                            detail="보낸 날짜를 골라 주세요 (YYYY-MM-DD)")
    # **앞날로는 못 적는다.** 아직 안 한 일을 적는 길이 열려 있으면 보고가
    # 미래를 세고, 오늘 것만 리마인드를 세우는 규칙도 뜻을 잃는다.
    if body.day > clock.today().isoformat():
        raise HTTPException(status_code=400,
                            detail="앞날로는 적을 수 없습니다 — 이미 보낸 것만 적습니다")

    contacts = _manual_targets(db, user, body.contact_ids)
    names = _manual_names(db, body.kind, body.company_ids)

    plan = manual_send.plan(db, contacts, body.kind, body.day,
                            company_names=names,
                            company_count=body.company_count)
    if not body.confirm:
        return {"ok": False, "confirmed": False, "added": 0, "plan": plan}

    result = manual_send.record(db, contacts, body.kind, body.day,
                                company_names=names,
                                company_count=body.company_count)
    db.commit()
    return {"ok": True, "confirmed": True, "added": result.added,
            "plan": plan, **result.as_dict()}


class ManualUndoIn(BaseModel):
    confirm: bool = False
    #: **그 판 안의 이 담당자 줄만** 되돌린다. 비우면 묶음째다.
    #:
    #: 80명을 적은 판에서 한 사람만 잘못 넣은 일이 흔하다 — 묶음째 되돌리고
    #: 79명을 다시 적게 하면 안 된다. 담당자 상세의 활동 이력도 이 값을 실어
    #: 같은 길로 한 줄을 되돌린다(`static/js/contacts.js`). 길이 하나라 권한
    #: 판정도 하나다.
    contact_id: Optional[int] = None


@router.post("/manual-sends/{batch_key}/undo", dependencies=[Depends(no_send_as_member)])
def undo_manual_send(batch_key: str, body: ManualUndoIn,
                     db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    """잘못 적은 판을 **묶음째**(또는 그 안의 한 사람만) 되돌린다.

    줄은 지우지 않고 숨긴다 — 숨긴 줄은 읽는 자리 어디에서도 안
    읽힌다(`models._hide_undone_activities`). 그 줄이 세운 리마인드도 함께
    거둔다(`manual_send.undo` — 다른 길이 세운 시퀀스는 안 건드린다).

    권한은 적을 때와 **같은 `_owned`** 다 — 남의 담당자 줄이 한 줄이라도
    섞여 있으면 한 줄도 안 숨긴다. 관리자가 팀원을 대신 적어 준 판을 그
    팀원이 되돌리지 못하는 것은 맞다: 되돌리는 것도 적는 것과 같은 무게다.
    한 사람 되돌리기도 같다 — 그 사람이 내 담당이 아니면 404 다.
    """
    rows = manual_send.rows_of(db, batch_key, contact_id=body.contact_id)
    if not rows:
        raise HTTPException(
            status_code=404,
            detail=("그 판에 그 심사역 줄이 없습니다" if body.contact_id is not None
                    else "그 판을 찾을 수 없습니다"))
    # 한 줄이라도 남의 것이면 여기서 끝난다 — 아직 아무 것도 안 숨겼다.
    _manual_targets(db, user, [row.contact_id for row in rows])

    plan = manual_send.undo_plan(db, rows)
    if not body.confirm:
        return {"ok": False, "confirmed": False, "undone": 0, "plan": plan}

    done = manual_send.undo(db, rows)
    db.commit()
    return {"ok": True, "confirmed": True, "undone": done.rows,
            "sequences": done.sequences, "note": done.note(), "plan": plan}
