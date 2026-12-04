"""SQLAlchemy models — Sprint 1 subset (ROADMAP task 1.2).

Tables: users, vc_contacts, ir_companies, message_templates,
deal_batches (+ deal_batch_companies), send_jobs, send_items, agent_devices.

Fields follow DATA_MODEL §2. Forward-compatible nullable columns (e.g.
send_items.sequence_id / stage) are included without FKs to tables that
arrive in later sprints (send_sequences → Sprint 3), so schemas don't drift.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Optional

from sqlalchemy import (ForeignKey, Index, Integer, LargeBinary, String, Text,
                        UniqueConstraint, event)
from sqlalchemy.orm import (Mapped, Session as OrmSession, mapped_column,
                            relationship, validates, with_loader_criteria)

from .clock import now_iso as _now_iso
from .db import Base
# 금액 글자에서 숫자를 뽑는 **하나뿐인 규칙**. 여기서 다시 해석하지 않는다.
# (`amount` 는 표준 라이브러리만 쓰므로 모델이 불러도 서로 물리지 않는다.)
from .services import amount, series_stage


class TimestampMixin:
    created_at: Mapped[str] = mapped_column(String, default=_now_iso)
    updated_at: Mapped[str] = mapped_column(String, default=_now_iso, onupdate=_now_iso)


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone: Mapped[Optional[str]] = mapped_column(String, unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String)
    # user       — 딜소개를 하는 사람 (기본)
    # admin      — 팀 전체를 본다
    # consultant — **투자컨설턴트 현황만** 본다. 딜소개를 하지 않는 사람이라
    #              발송·투자사 명단을 보여줄 이유가 없다(볼 수 있으면 실수로
    #              건드린다). 계정 자체가 그 화면 전용이다.
    role: Mapped[str] = mapped_column(String, default="user")
    weekly_goal_sends: Mapped[int] = mapped_column(Integer, default=30)
    is_active: Mapped[int] = mapped_column(Integer, default=1)
    # 로그인 ID 는 phone(숫자만). 비밀번호는 해시만 저장한다.
    password_hash: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 관리자가 계정을 만들거나 초기화하면 첫 로그인 때 변경을 요구한다.
    must_change_password: Mapped[int] = mapped_column(Integer, default=0)
    last_login_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 일부 화면은 팀 전체가 아니라 정해진 사람만 본다(투자현황 등).
    # 사람 이름을 코드에 박으면 사람이 바뀔 때마다 배포해야 하므로 계정 속성으로 둔다.
    # 관리자는 이 값과 무관하게 볼 수 있다.
    can_view_consulting: Mapped[int] = mapped_column(Integer, default=0)
    # IR 자료를 **발송기가 붙여 보내게** 할 수 있는 계정인가(0059).
    #
    # 예전에는 문이 하나였다 — `/setup` 에서 자료 폴더를 넣으면 그것으로 켜졌고,
    # 그래서 **누구든 스스로 켤 수 있었다.** 지금 이 기능은 정해진 사람만 쓴다.
    # 옆의 `can_view_consulting` 과 **같은 자리, 같은 모양**이다: 관리자가 팀
    # 현황에서 계정마다 켜고 끄고, 역할은 새 계정의 기본값만 정한다
    # (`deps.auto_attach_default_for` — 지금은 어느 역할도 켜지 않는다).
    #
    # 이 칸이 꺼져 있으면 `agent_devices.ir_root` 를 **읽지 않는다.** 지우지는
    # 않는다 — 다시 켜면 넣어 둔 폴더가 그대로 되돌아와야 한다.
    can_auto_attach_ir: Mapped[int] = mapped_column(Integer, default=0)
    # IR 기업현황 **엑셀 내려받기**를 쓸 수 있는 일반 팀원인가(0132). 내려받기는
    # 관리자 전용(11/01)이고, 관리자가 팀 현황에서 켜 준 계정만 예외로 연다 —
    # 옆 두 칸과 같은 모양이다. 판정은 `deps.may_export_companies` 하나다.
    can_export_companies: Mapped[int] = mapped_column(Integer, default=0,
                                                      server_default="0")
    # **이 계정으로 하루에 몇 통까지 보내나**(0086). 문구가 받는 사람에게 가는
    # 잡 전부를 합친 수다 — 발송기가 잡을 집어갈 때 서버가 그날 나간 수를 세어
    # 남은 만큼만 내준다(`services/send_guard.py`). 발송기의 `job_cap` 은 **잡
    # 하나**의 상한이라 하루 총량을 막지 못한다.
    #
    # 옆의 두 칸처럼 관리자가 팀 현황에서 계정마다 정한다. 기본값은
    # `send_guard.DEFAULT_DAILY_CAP` 과 같은 수다.
    daily_send_cap: Mapped[int] = mapped_column(Integer, default=200,
                                                server_default="200")
    # **이 계정의 잡을 대신 집어가는 발송기의 주인**(0113). 비면 본인 발송기.
    #
    # 한 PC 의 한 카톡을 두 계정의 발송기가 함께 몰면 서로 부딪친다. 그 계정
    # 것까지 한 발송기가 차례로 보내게 한다 — 잡 · 이력 · 하루 상한은 그대로
    # 이 계정 것이다(`deps.agent_user_id` · `deps.agent_serves`). 옆칸들처럼
    # 관리자가 팀 현황에서 정한다(`routers/dashboard.set_send_via`).
    send_via_user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # **이 팀원에게 알릴 카톡방 제목**(0120 · #9). 계약 Day7 우편 발송 자동화가 계약
    # 담당 팀원에게 보내는 방이다 — 자동 발송 계정(업무용 PC) 카톡 기준 제목이고,
    # 관리자가 팀 현황 › 자동화 판에서 넣는다. 비면 그 팀원 몫은 안 나가고 판에
    # 까닭이 선다(`services/automations/contract_day7.why_not`).
    kakao_room_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class Session(TimestampMixin, Base):
    """로그인 세션. 쿠키에는 토큰만 담고 서버가 소유자를 판단한다."""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 쿠키 토큰의 **sha256 값**(0123). 토큰 자체는 DB 에 없다 — `services/auth._token_key`.
    token: Mapped[str] = mapped_column(String, unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[str] = mapped_column(String)
    user_agent: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class MessageTemplate(TimestampMixin, Base):
    __tablename__ = "message_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # NULL user_id = team default template (seeded). User-owned overrides take priority.
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    # opening_first | opening_re | closing_day1 | closing_remind | closing_meeting | ir_delivery
    kind: Mapped[str] = mapped_column(String)
    # 같은 종류(kind)의 템플릿을 여러 개 두고 골라 쓰기 위한 이름.
    # 예: opening_first 에 '기본 인사', '연말 인사' 를 각각 만들어 회차마다 선택.
    name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    body: Mapped[str] = mapped_column(Text)
    is_active: Mapped[int] = mapped_column(Integer, default=1)


class TemplateChoice(TimestampMixin, Base):
    """이 사람이 이 자리에 쓰기로 **고른** 팀 문구.

    한 종류(kind)에 팀 기본 문구를 여러 개 둘 수 있다. 고른 사람이 없으면
    코드가 그중 아무거나 집게 되는데, 그러면 **같은 회차에 사람마다 다른
    문구가 나가고** 무엇이 나갔는지 나중에 알 수도 없다. 그래서 "누가 무엇을
    골랐는가" 를 값으로 남긴다.

    고치는 것과 고르는 것은 다른 권한이다 — 팀 기본은 관리자만 고치지만
    고르는 것은 각자 한다(관리자도 제 선택을 가진다).
    """

    __tablename__ = "template_choices"
    # 한 자리에 두 개를 고를 수는 없다. 그 '자리'가 (사람, 종류, 갈래)다.
    __table_args__ = (
        UniqueConstraint("user_id", "kind", "variant", name="uq_template_choice_slot"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String)
    # 같은 종류 안에서 **서로 겨루는 무리**를 가르는 칸. 보통은 빈 문자열이다
    # — 그 종류의 문구가 전부 한 자리를 놓고 겨룬다. 딜 소싱만 갈래(문구
    # `name`)마다 자리가 갈린다: 호칭·개수·범위가 갈래마다 달라 이름이
    # 다르면 아예 다른 문구다.
    #
    # NULL 이 아니라 빈 문자열을 쓴다 — NULL 끼리는 서로 다른 값으로 쳐서
    # 위의 유일 제약이 걸리지 않고, 한 자리에 선택이 여러 개 쌓인다.
    variant: Mapped[str] = mapped_column(String, default="", server_default="")
    # 고른 문구가 지워지면 선택도 함께 사라져야 한다 — 없는 문구를 가리킨 채
    # 남으면 "골라 뒀는데 다른 것이 나간다" 가 된다.
    template_id: Mapped[int] = mapped_column(
        ForeignKey("message_templates.id", ondelete="CASCADE"))


class TemplateApplyBackup(TimestampMixin, Base):
    """[모든 팀원에게 적용] 을 되돌릴 버퍼 — 한 줄이 '한 번 누른 것'이다(0103).

    관리자가 팀 문구 하나를 팀 전체에 적용하면 **사람이 손으로 정해 둔 것 둘**을
    덮는다 — 사람마다 골라 둔 것(`TemplateChoice`)과, 그 자리의 개인 문구(꺼진다).
    잘못 눌렀을 때 되돌릴 길이 없으면 누를 수 없는 단추가 된다. 그래서 덮기
    **전에** 이 줄을 먼저 적는다(`services/template_apply.py`).

    `OneLinerBackup` 과 같은 결이지만 줄 모양이 다르다. 그쪽은 기업마다 한 줄인
    묶음이고, 이쪽은 **누른 한 번이 한 줄**이다 — 덮은 것(사람마다의 선택 · 끈
    문구 번호)은 그 한 번에만 뜻이 있는 묶음이라 JSON 으로 한 칸에 담는다.
    표를 하나 더 두면 한 묶음을 맞춰 읽는 일만 는다.

    되돌린 줄은 지우지 않고 `restored_at` 을 적는다. 지우면 "언제 누가 팀 전체에
    적용했고 되돌렸나" 를 물을 데가 없다 — 선택 표(`template_choices`)는 수정
    로그가 보지 않는 표라(`edit_log.UNWATCHED`) 그 자취가 여기에만 남는다.
    """

    __tablename__ = "template_apply_backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 누가 눌렀나. 언제는 `created_at` 이다.
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    # 어느 자리인가 — `TemplateChoice` 의 (종류, 갈래)와 같은 열쇠다.
    kind: Mapped[str] = mapped_column(String)
    variant: Mapped[str] = mapped_column(String, default="", server_default="")
    # 적용한 팀 문구. **외래키를 걸지 않는다** — 걸면 그 문구를 지우는 길
    # (`templates_crud.delete_template`)이 이 버퍼 때문에 막힌다. 지워졌으면
    # 되돌릴 때 선택들이 이미 거둬져 있어(`template_pick.forget_template`)
    # 선택은 건너뛰고 끈 개인 문구만 되살린다.
    template_id: Mapped[int] = mapped_column(Integer)
    # 덮기 전의 선택 — `[{"user_id": 3, "template_id": 12 | null}]`. **null 이면
    # 그때 고른 것이 없었다**는 뜻이다(되돌릴 때 선택을 지운다). 이미 이 문구를
    # 고른 사람은 바뀐 것이 없어 적지 않는다.
    previous_json: Mapped[str] = mapped_column(Text, default="[]")
    # 끈 개인 문구 — `[{"id": 40, "sig": "…"}]`. `sig` 는 끌 때의 이름·본문
    # 지문이다. 되돌릴 때 **그 뒤에 주인이 고쳤는가**를 이것과 맞춰 보고, 다르면
    # 그 문구는 건드리지 않는다(`OneLinerBackup.applied` 와 같은 방식).
    turned_off_json: Mapped[str] = mapped_column(Text, default="[]")
    # 되돌린 때. 비어 있으면 아직 되돌리지 않았다 — 한 번 되돌린 것을 또
    # 되돌리지 못하게 막는 칸이다.
    restored_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class VcContact(TimestampMixin, Base):
    __tablename__ = "vc_contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    group_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    name: Mapped[str] = mapped_column(String)
    title: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    firm: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    round_size: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 시트 A '초대완료여부' (카톡방 초대 상태) — SHEET_FINDINGS §2/§4.
    # 시트마다 표기가 제각각(완료 / O / 초대완료)이라 정규화하지 않고 원문을 보존한다.
    invited_status: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 명단 시트들에만 있는 칸들. 표기가 자유로워(O/X/△/문장) 원문을 그대로 둔다.
    interest_level: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # 관심도(월말 기준)
    # **이 줄이 카톡방에 들어와 있는가.** 여기서 하나 더 하는 일이 있다 —
    # 이 값이 `connect_stage` 를 거쳐 **지금 보낼 수 있는가**를 정한다
    # (`services/sheet_import.py` · `services/sheet_owner.can_send_to`).
    #
    # 같은 물음을 적는 자리가 셋이다. IR 기업에 이어진 스타트업 줄은 10/22 부터
    # 투자컨설턴트 메타 · IR 과 따라 고친다(`services/company_sync.py`) — 자세한
    # 것은 `ConsultingCompany.kakao_joined` 의 주석 **한 곳**에 있다.
    kakao_joined: Mapped[Optional[str]] = mapped_column(String, nullable=True)     # 카톡방 참여여부
    # 시트에 있는데 앱에 칸이 없어 통째로 버려지던 값들.
    # "명함 받은 날" 은 언제부터 아는 사이인지를 말해 준다 — 오래 알던 분께
    # 처음 연락하는 문구를 보내면 어색하다.
    office_fax: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    card_registered_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 시트에만 있고 앱에는 칸이 없어 버려지던 둘. 표기가 자유 문장이라
    # ("전화완료 / 부재중 7명") 원문을 그대로 둔다.
    sourcing_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    tips_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    office_phone: Mapped[Optional[str]] = mapped_column(String, nullable=True)     # 유선전화
    address: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 어느 명단 시트에서 온 정보인지(여러 시트에 나뉜 같은 사람을 병합하므로 추적이 필요).
    source_sheet: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    channel_kakao: Mapped[int] = mapped_column(Integer, default=0)
    channel_email: Mapped[int] = mapped_column(Integer, default=0)
    # 팀원이 휴대폰 문자로 **직접** 보내는 투자사라는 표시. 앱은 문자를 안 보낸다(11/01 폐지) —
    # 카톡·메일이 다 꺼지고 이것만 켜지면 자동 발송에서 빠진다(`sheet_owner.sms_only`).
    channel_sms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    email: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # Kakao chat-room name — agent search key, must match exactly.
    kakao_room_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # unverified | verified | ambiguous | not_found
    room_verified: Mapped[str] = mapped_column(String, default="unverified")
    # **카톡에서 회사명으로 찾아 나온 방 제목들**(JSON) — 좌측 [스타트업] 명단
    # 줄에만 찬다. 모양·읽고 쓰는 함수는 `IrCompany.room_candidates` 와 같다
    # (`services/room_match.save_candidates` · `candidates`).
    #
    # 스타트업 명단 줄의 카톡방은 **이름 규칙으로 지을 수 없다**(`대표 대표님회사 ,
    # 팀원` 꼴인데 띄어쓰기가 제각각이다 — `room_match` 머리말). 그래서 [방 후보
    # 찾기] 가 회사명으로 카톡을 뒤져 제목들을 여기 담고, 사람이 [방 매칭]
    # 화면에서 골라 확정한다(`services/startup_room_pick.py`).
    #
    # ## 여기 든 값은 **아직 방 이름이 아니다**  ★
    #
    # 후보가 하나뿐이어도 위 `kakao_room_name` 에 저절로 들어가지 않는다 — 회사명이
    # 든 방이 꼭 그 대표와의 방인 것은 아니다. 투자사 줄은 이 칸을 쓰지 않는다
    # (그쪽은 적어 둔 방 이름을 글자까지 대조할 뿐 바꾸지 않는다 —
    # `routers/agent_api._exact_verdict`). 딜 소싱 명단만 다르다 — 하나뿐이면
    # 확정한다(2026-11-10, `SourcingContact.room_candidates`). 여기는 그대로다.
    room_candidates: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    stages: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # CSV: Seed,SeriesA
    sectors: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # CSV: AI,헬스케어
    # `sectors` 의 **원래 글** — 분야를 기준 목록 말로 다시 매기기 전에 한 번만
    # 적었다(선호분야 재분류 #30, 10/18 반영 — 기능은 10/19 에 뺐다 ·
    # `services/taxonomy.backup_once`).
    # NULL 이면 아직 손댄 적이 없다는 뜻이고, 한 번 적힌 뒤로는 다시 돌려도
    # 덮지 않는다 — 두 번째 판의 '원래 값' 은 이미 첫 판이 고친 값이다.
    sectors_raw: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String, default="active")  # active | no_response | paused
    department: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # 부서
    # 카톡방까지 연결됐는가. 발송 대상이 되기 전 단계를 여기서 관리한다.
    # connected(연결 완료) | in_progress(진행 중) | declined(참여 안 함) | not_started(미착수)
    connect_stage: Mapped[str] = mapped_column(String, default="not_started")
    # 시트의 '담당자' 원문. 그 이름의 계정이 아직 없어도 **버리지 않는다** —
    # 버리면 누구 담당인지가 사라져 임포트한 사람에게 전부 붙어 버린다.
    assignee_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 어떤 돈인가 (vc | ac | angel | cvc | pe | securities | bank | public | other)
    firm_type: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    memo: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 이 명단에만 있는 칸들. {"칸키": "내용"} — 키는 `ContactColumn.id` 이거나
    # 배치(app/services/contact_columns.py)가 정한 고정 키다.
    #
    # 명단마다 시트 모양이 다르다. 스타트업 명단에는 `사업분야 대분류`·`계약여부`
    # 처럼 투자사 명함에는 없는 칸이 있고, `7월 리마인드 문자` 는 **달마다 하나씩
    # 늘어난다**. 이걸 전부 테이블 컬럼으로 두면 명단이 하나 들어올 때마다,
    # 달이 바뀔 때마다 마이그레이션을 해야 한다 — 그러면서 306행 전체가 그
    # 명단에서만 쓰는 빈 칸을 지고 다닌다.
    #
    # ConsultingCompany.notes 와 같은 방식이다(같은 문제를 이미 그렇게 풀었다).
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 이 줄만 표에서 감출까. **지우는 것이 아니다.**
    #
    # 원본 구글 시트가 17~32번 줄을 숨긴 채로 돌아다녔다. 그래서 시트 이름은
    # `…(16)` 인데 실제 줄은 서른둘이었고, 열여섯 줄만 보고 "없는 기업" 이라고
    # 판단한 일이 실제로 있었다. 시트가 하던 일이니 앱에도 있어야 하지만,
    # **되돌릴 길이 화면에 보여야 한다** — 그 함정을 그대로 옮기면 안 된다.
    #
    # 감춘 줄은 발송 대상에서도 빠진다. 안 보이는 사람에게 문구가 나가면 안 된다.
    is_hidden: Mapped[int] = mapped_column(Integer, default=0)
    # 투자사 대표님인가(1) — 표의 이름 옆 [대표] 배지 · `투자사 대표` 칸(0139). 사람이
    # 고른다(직함 글자로 가르지 않는다 — `부대표` · 겸직을 바로잡을 길이 없다).
    is_firm_ceo: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # **이 줄이 IR 기업 현황의 어느 기업인가** — 좌측 [스타트업] 명단 줄에만
    # 찬다(그 배치는 `firm` 이 기업명이다). 비어 있으면 `아직 안 이었다` 다.
    #
    # **사람이 잇는다.** 이름으로 후보를 세워 주기만 하고 저절로 넣지 않는다
    # (`/ir-link` · `services/ir_link.py` 머리말). 같은 이름의 IR 기업이 둘인
    # 경우가 실제로 있고, 이름이 같다고 같은 기업인 것도 아니다.
    #
    # 한 IR 기업에 여러 줄이 이어질 수 있다(두 팀원의 명단에 같은 기업이 선다).
    # 투자컨설턴트 쪽 같은 칸은 `ConsultingCompany.ir_company_id`.
    #
    # **10/22 부터 값이 오간다**(`services/company_sync.py`) — 대표자명 · 연락처 ·
    # 이메일 · 견적서 첨부 여부 · 카톡 연결 여부를 이어진 줄끼리 따라 고친다. 새 줄은
    # 이름이 정확히 하나 맞으면 저절로 잇는다(`ir_link_auto` = 1 — 결정 2).
    ir_company_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("ir_companies.id"), nullable=True)
    # 이름으로 **저절로**(또는 일괄 연결로) 이어졌는가 — 화면의 `자동 연결` 표시(0117).
    ir_link_auto: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 딜 제안 관리의 `반응 없음` 에서 **사람이 손으로 뺀 시각**(0136). 비어 있으면
    # 앱이 판정한 그대로다. 전화 · 다른 길로 반응이 있었던 분을 빼는 자리이고,
    # `반응 없음` 목록(딱지 · [반응 없는 담당자만] · 대시보드 수)에서만 빠진다 —
    # 다른 곳의 반응으로는 치지 않는다(`services/no_reaction` 머리말).
    no_reaction_cleared_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class ContactCard(Base):
    """투자사 명단 줄에 붙인 명함 이미지 — 줄마다 한 장.

    `VcContact` 쪽에 relationship 을 달지 않는다. 명단을 그릴 때 이미지 바이트가
    줄마다 읽히면 안 되기 때문이다 — 있는지만 볼 때는 `services/contact_card.card_ids`.
    """

    __tablename__ = "contact_cards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contact_id: Mapped[int] = mapped_column(
        ForeignKey("vc_contacts.id"), unique=True, index=True)
    mime: Mapped[str] = mapped_column(String)  # image/png | image/jpeg
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[str] = mapped_column(String, default=_now_iso)
    created_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"), nullable=True)


class ContactActivity(TimestampMixin, Base):
    """담당자 활동 이력 (DATA_MODEL §2.6).

    시트 A는 월이 갈수록 **3열 세트(딜소개/IR요청/미팅)가 오른쪽으로 무한히 늘어난다**
    (SHEET_FINDINGS §2). 서비스에서는 그 셀들을 이 테이블의 **행**으로 정규화한다.
    시트 대비 개선의 핵심 지점이라 임포트의 1급 산출물이다.
    """

    __tablename__ = "contact_activities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("vc_contacts.id"))
    month: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # 2026-08
    # deal_intro | ir_request | meeting | memo | ir_delivery
    #
    # `ir_delivery` 는 시트에서 옮겨 온 것이 아니라 **이 도구에서 누른 것**이다 —
    # IR 관리의 [자료 보내기]. 자료 파일은 앱이 보내지 않고 사람이 PC 카톡에서
    # 첨부하므로, 여기 적어 두지 않으면 손으로 한 일이 아무 데도 안 남는다.
    kind: Mapped[str] = mapped_column(String)
    content: Mapped[str] = mapped_column(Text)
    happened_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # 2026-08-13
    # 시트에 적힌 요일(월~일). 날짜에서 계산할 수도 있지만, 연도 추정이 틀리면
    # 계산값이 어긋나므로 **사용자가 쓴 값**을 그대로 보존해 표시에 쓴다.
    weekday: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 회차에 포함된 기업명 원문 JSON 배열. ir_companies 에 없는 기업이 훨씬 많아
    # 매칭 여부와 무관하게 원문을 남긴다.
    company_names: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # '핵심 딜 8개사'처럼 개수만 적힌 회차 대응(기업 목록 없음).
    company_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # 파싱 전 원문 조각 — 파싱이 틀렸을 때 무엇을 잘못 읽었는지 추적하는 근거.
    raw_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 이 줄이 **어디서 왔나**. `import`(시트) · `system`(앱이 적음) ·
    #: `manual`(사람이 화면에서 손으로 적음 — `services/manual_send.py`).
    #:
    #: 갈래를 새로 만들지 않고 이 칸으로 가른다. `kind` 로 거르는 자리가
    #: 아홉 곳인데 거기 새 값을 넣으면 그 아홉 곳이 새 값을 몰라 안 읽는다
    #: (#162 가 `meeting_ask` 하나만 만들어 딜 소개가 남은 것이 그 모양이다).
    #: 글자 칸이라 옛 줄을 한 줄도 옮기지 않는다.
    source: Mapped[str] = mapped_column(String, default="import")

    #: 한 번에 적은 **묶음**의 표시. 사람이 80명을 한 번에 적으면 그 80줄이
    #: 같은 값을 갖는다. 앱·시트가 만든 줄은 비어 있다.
    #:
    #: 없으면 잘못 적은 한 판을 **묶음째** 되돌릴 수가 없다 — 줄마다 지우면
    #: 80번을 눌러야 하고, 그 사이에 몇 줄을 빠뜨렸는지 알 길이 없다.
    batch_key: Mapped[Optional[str]] = mapped_column(String, nullable=True,
                                                     index=True)

    #: 되돌린 시각. **비어 있으면 보이는 줄이다.**
    #:
    #: 지우지 않는다 — `VcContact.is_hidden` 과 같은 뜻이다(잘못 올라간 날
    #: 되돌릴 수 있어야 한다). 다만 이 표는 지우면 무엇이 있었는지 물을 자리가
    #: 없다: 보고·단계·이력이 전부 이 줄을 읽는다.
    #:
    #: **거르는 자리는 아래 `_hide_undone_activities` 한 곳이다.** 읽는 곳이
    #: 열네 군데라 각자 걸러 두면 한 곳이 빠지고, 한 곳이라도 계속 읽으면
    #: 되돌린 뜻이 없다.
    undone_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    #: 이 줄을 적으면서 **후속 시퀀스에 한 일** — JSON
    #: `{"id": 시퀀스 번호, "before": 그 전 모습 | null, "after": 그 뒤 모습}`.
    #: 손으로 적은 줄(`services/manual_send.record`)만 채우고, 시퀀스를 안
    #: 건드렸으면 비어 있다. `before` 가 `null` 이면 이 줄이 시퀀스를 **새로
    #: 세웠다**는 뜻이다.
    #:
    #: 왜 칸이 필요한가: 적을 때 `cadence.advance` 가 이미 서 있던 시퀀스의
    #: 딜소개일·단계·다음 예정일을 **덮어쓴다.** 덮어쓴 뒤에는 그 전 값이 어디에도
    #: 없어서, 되돌릴 때 기존 칸만으로는 "이 줄이 세운 것인가 · 그 전에는
    #: 어땠나" 를 가를 수 없다(시각 칸은 초까지라 같은 초에 적힌 두 줄을 못
    #: 가른다). 되돌려도 리마인드가 그대로 남아 **받은 적 없는 사람에게
    #: "지난번 공유드린…"** 이 나가던 것이 이 칸을 만든 까닭이다.
    #:
    #: 읽고 쓰는 자리는 `services/manual_send.py` 하나다.
    sequence_trace: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    contact: Mapped["VcContact"] = relationship()

    @property
    def companies(self) -> list:
        """company_names(JSON) → 리스트. 값이 깨져 있어도 화면을 죽이지 않는다."""
        import json

        if not self.company_names:
            return []
        try:
            data = json.loads(self.company_names)
        except (ValueError, TypeError):
            return []
        return [str(x) for x in data] if isinstance(data, list) else []


# ─────────────────────────────────────────────────────────────────────────────
# 되돌린 활동 줄은 **어디에서도 안 읽힌다** — 거르는 자리 한 곳
# ─────────────────────────────────────────────────────────────────────────────
#
# ## 왜 한 곳인가
#
# `ContactActivity` 를 읽는 자리가 열네 군데다(진행 단계 · 기업별 최근 발송 ·
# IR 월간 · 대시보드 반응 · LLM `sent_before` · 투자사 목록의 `마지막 딜소개` ·
# 이력 타임라인 · 미팅 요청 판정 · 리마인드 멈추기 · 중복 판정 셋 …).
# 자리마다 `undone_at is NULL` 을 적어 두면 **한 곳이 반드시 빠진다** — 이
# 저장소가 `SEND_KINDS` 에서 이미 그렇게 데였고(네 곳이 빠져 있었다), 거기서는
# 잘못 세는 것으로 끝났지만 여기서는 **되돌린 줄이 계속 읽힌다**. 되돌렸는데
# 보고 숫자가 그대로면 되돌린 뜻이 없다.
#
# ## 왜 상수가 아니라 세션 이벤트인가
#
# `SEND_KINDS` 처럼 값 하나를 두고 모두가 읽게 하는 방식도 생각했지만, 그건
# **읽는 쪽이 부르는 것을 잊지 않아야** 성립한다. 앞으로 생기는 열다섯 번째
# 조회에는 아무도 안 붙인다(수정 로그가 `Depends` 를 버린 것과 같은 이유 —
# `services/edit_log.py` 머리글). 세션 이벤트는 **지나갈 수밖에 없는 자리**다:
# ORM 으로 나가는 모든 조회가 여기를 거치고, 새 조회도 저절로 걸린다.
#
# `with_loader_criteria` 는 줄 단위 조회뿐 아니라 **칸만 고르는 조회와 셈
# (`select(ContactActivity.kind, func.count())`)에도 걸린다** — 이 표를 읽는
# 자리 대부분이 그 모양이라 그게 중요했다(`tests/test_manual_send.py` 가 네
# 모양을 다 확인한다).
#
# ## 지우기·고치기에는 안 걸린다
#
# `is_select` 일 때만 건다. 담당자 줄을 지울 때 딸린 활동을 함께 지우는 길
# (`routers/contacts.py: CASCADING_LINKS`)은 되돌린 줄까지 치워야 하고,
# 되돌리는 것 자체도 `undone_at` 을 적는 쓰기다.

#: 사람이 손으로 적은 줄. `source` 의 세 번째 값이다(`import` · `system`).
SOURCE_MANUAL = "manual"

_UNDONE_OFF = "dealflow_include_undone_activities"


def _hide_undone_activities(state) -> None:
    """되돌린 활동 줄을 모든 ORM 조회에서 뺀다."""
    if not state.is_select:
        return
    if state.session.info.get(_UNDONE_OFF):
        return
    state.statement = state.statement.options(
        with_loader_criteria(ContactActivity,
                             lambda cls: cls.undone_at.is_(None),
                             include_aliases=True))


@contextmanager
def including_undone(db):
    """이 블록 안에서만 **되돌린 줄까지** 보인다.

    되돌린 묶음을 화면에 `되돌림` 으로 세워 주는 자리(`services/manual_send.py`
    의 묶음 목록)가 이것을 쓴다. 되돌린 판이 목록에서 통째로 사라지면 사람은
    자기가 되돌렸는지 애초에 안 적었는지를 알 수 없다.

    **읽기 전용으로 쓴다.** 되돌린 줄을 다시 세거나 보고에 태우는 데 쓰면 위
    한 곳에서 거르는 뜻이 사라진다.
    """
    info = db.info
    before = info.get(_UNDONE_OFF)
    info[_UNDONE_OFF] = True
    try:
        yield db
    finally:
        if before is None:
            info.pop(_UNDONE_OFF, None)
        else:
            info[_UNDONE_OFF] = before


# **불러 두기만 해도 걸린다.** `install()` 을 따로 두면 그것을 안 부르는 길
# (검사 · 백업 · 가져오기 스크립트)에서만 되돌린 줄이 새어 나온다 — 이 표를
# 쓰려면 이 모듈을 불러야 하므로, 여기서 거는 것이 가장 빠뜨릴 수 없는 자리다.
event.listen(OrmSession, "do_orm_execute", _hide_undone_activities)


def _sync_sourcing_links(session, flush_context, instances) -> None:
    """딜 소싱 ↔ 투자사 관리 현황 — 이어진 두 줄의 같은 칸을 **함께** 고친다.

    무엇을 하는지는 `services/sourcing_sync.before_flush` 에 있다. 여기서 거는
    까닭은 바로 위 `_hide_undone_activities` 와 같다 — 이 모듈을 부르지 않고는
    두 표를 쓸 수 없으니, 검사 · 가져오기 스크립트 · 화면 어느 길로 고쳐도
    빠뜨릴 수 없다. 함수 안에서 불러 오는 것은 서비스가 이 모듈을 불러 쓰기
    때문이다(맨 위에서 부르면 서로를 기다린다).
    """
    from .services import sourcing_sync

    sourcing_sync.before_flush(session)


# **수정 로그(`edit_log`)보다 먼저** 걸린다 — 그쪽은 `create_app()` 에서 걸린다.
# 여기서 따라 고친 칸이 그 로그의 `before_flush` 에 함께 읽혀야 남의 줄을
# 따라 고친 것까지 로그에 남는다.
event.listen(OrmSession, "before_flush", _sync_sourcing_links)


def _sync_company_links(session, flush_context, instances) -> None:
    """IR 기업 현황 ↔ 투자컨설턴트 ↔ 스타트업 명단 — 이어진 줄의 같은 기업 칸을 함께.

    무엇을 하는지는 `services/company_sync.before_flush`. 거는 자리와 까닭은 바로
    위 `_sync_sourcing_links` 와 같다(수정 로그보다 먼저).
    """
    from .services import company_sync

    company_sync.before_flush(session)


event.listen(OrmSession, "before_flush", _sync_company_links)


def _follow_pitch(session, flush_context, instances) -> None:
    """재료 칸이 바뀐 줄의 딜 소개 문구를 따라 고치고, 빈 IR 문구는 채운다(과제 168 · 170 ·
    11/09 — `services/one_liner.follow`).

    바로 위 `_sync_company_links` **뒤에** 건다 — 이어진 줄에서 따라 고친 매출 · 금액까지
    여기서 읽혀야 한다. 수정 로그보다 먼저라 고친 문구도 그 로그에 남는다.
    """
    from .services import one_liner

    one_liner.follow(session)


event.listen(OrmSession, "before_flush", _follow_pitch)


def _link_new_company_names(session, flush_context) -> None:
    """IR 기업이 새로 생기거나 이름이 바뀌면 그 이름의 Series A 줄을 잇는다 — 번호가
    정해진 뒤라 flush 끝에서(`services/company_sync.after_flush`)."""
    from .services import company_sync

    company_sync.after_flush(session)


event.listen(OrmSession, "after_flush_postexec", _link_new_company_names)


def _stamp_contract_done(session, flush_context, instances) -> None:
    """IR 기업 계약여부가 계약 완료로 **바뀐 날**을 적는다(#9 — `IrCompany.contract_done_at`).

    무엇을 하는지는 `services/automations/contract_day7.before_flush`. 바로 위
    `_sync_company_links` **뒤에** 건다 — 투자컨설턴트 · 스타트업 줄에서 IR 로 따라
    고친 계약여부까지 여기서 읽혀야 한다. 그래서 여기서 저절로 적은 계약년월은 따라 고치기를
    못 지났다 — 이어진 줄에 마저 적는다(#206 · `company_sync.follow_late`).

    같은 까닭으로 여기서 — 계약 완료로 적힌 줄의 빈 `견적서 첨부 여부` 에 `O`(i255 ·
    `services/contract_quote`). 그 `O` 도 이어진 줄의 빈칸에 마저 적는다.
    """
    from .services import company_sync, contract_quote
    from .services.automations import contract_day7

    stamped = contract_day7.before_flush(session)
    if stamped:
        company_sync.follow_late(session, stamped, "contract_ym")
    quoted = contract_quote.before_flush(session)
    if quoted:
        company_sync.follow_late(session, quoted, "quote_attached")


event.listen(OrmSession, "before_flush", _stamp_contract_done)


def _forget_series_a_sharers(session, flush_context, instances) -> None:
    """지워지는 딜 소싱 줄을 **확정한 공유 심사역**으로 가리키던 칸을 비운다.

    `SeriesACompany.shared_by_contact_id` 는 딜 소싱 줄을 번호로 가리킨다. 비우지
    않고 지우면 테스트 DB(외래키가 선다)에서는 막히고, 운영 DB(ALTER 로 붙여
    외래키가 없다)에서는 없는 번호가 남는다 — SQLite 는 맨 끝 번호를 다시 쓰므로
    나중에 넣은 다른 분이 그 딜의 '본인' 이 될 수 있다. 위와 같은 까닭으로
    여기서 건다(어느 길로 지워도 빠뜨릴 수 없다).
    """
    from .services import series_a_share

    gone = [o.id for o in session.deleted
            if isinstance(o, SourcingContact) and o.id]
    if gone:
        series_a_share.forget_sharers(session, gone)


event.listen(OrmSession, "before_flush", _forget_series_a_sharers)


def _clear_no_response(session, flush_context, instances) -> None:
    """반응(IR 요청 · 미팅 · 자료 전달 · 답 옴)이 새로 적히는 분의 `상태` 가 `반응없음` 이면
    `활발` 로 푼다 — 무엇을 하는지는 `services/no_reaction.before_flush`. 위 걸이들과 같은
    까닭으로 여기서 건다(어느 길로 적어도 빠뜨릴 수 없다 · 수정 로그보다 먼저라 남의 줄을
    푼 것도 그 로그에 남는다).
    """
    from .services import no_reaction

    no_reaction.before_flush(session)


event.listen(OrmSession, "before_flush", _clear_no_response)


class IrCompany(TimestampMixin, Base):
    __tablename__ = "ir_companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    sector_major: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    sector_minor: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 대분류·소분류의 **원래 값** — 분야 기준 목록으로 정리하기 전에 한 번만
    # 적는다(`services/ir_sector_cleanup.py` · `services/taxonomy.backup_once`).
    # NULL = 아직 손댄 적 없음, `""` = 손대기 전에 비어 있었음. 다시 돌려도
    # 덮지 않는다.
    sector_major_raw: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    sector_minor_raw: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    series: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    @validates("series")
    def _series_stage(self, _key, value):
        """`투자라운드` 는 일곱 단계로 맞춰 넣는다(#162 — 못 읽는 값은 그대로)."""
        return series_stage.clean(value)
    # IR 기업 현황의 **`딜 소개 문구`**(예전 이름 `딜 소개 문구 회사개요`).
    # 딜소개에 그대로 실려 나가는 회사 개요 한 줄이다.
    #
    # ★ 투자컨설턴트 화면의 **`딜 소개문구`**(`ConsultingCompany.deal_pitch`)와
    #   **다른 칸이다.** 띄어쓰기 하나(`딜 소개 문구` / `딜 소개문구`)만 다른
    #   이름이 된 것은 사용자가 이 칸 이름에서 `회사개요` 를 빼 달라고 해서다.
    #   갈라 보는 기준은 이렇다.
    #
    #     · 여기(`IrCompany.one_liner`)  — IR 기업 현황 표. 344곳짜리 기업 DB 의
    #       한 줄이고, 투자사에게 나가는 딜소개 문구에 **그대로 실린다.**
    #       스타트업DB 칸들로 자동 조합할 수 있다(`services/one_liner.py`) —
    #       재료를 고치면 비었거나 조합값 그대로인 칸만 따라 바뀌고(과제 168 · 170),
    #       **사람이 쓴 문구는 안 덮는다**(`one_liner.follow`).
    #     · 저기(`ConsultingCompany.deal_pitch`) — 투자컨설턴트 `관리 스타트업`
    #       탭. 컨설팅 계약을 맺은 기업을 어떻게 소개할지 담당자가 **메모처럼**
    #       쓰는 자유 문장이고, 딜소개 발송에는 쓰이지 않는다.
    #
    #   둘은 표도 다르고(`ir_companies` / `consulting_companies`) 줄도 서로
    #   이어져 있지 않다. 한쪽을 고쳐도 다른 쪽은 그대로다 — 합치려 들지 마라.
    one_liner: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    owner_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    # 보낼 IR 자료의 **파일 이름**. 경로가 아니라 이름 하나다.
    #
    # 원래는 구글 드라이브 링크를 담던 칸(`ir_drive_url`)이었다. 링크를 문구에
    # 실어 보내는 방식은 폐기했고(0053), 자료는 이제 발송기가 파일로 붙여
    # 보낸다(0055·0056) — **칸에 들어오는 값의 성질 자체가 바뀌었다.** 이름이
    # 내용과 어긋난 채로 두면 다음 사람이 URL 을 넣는다.
    #
    # 실제 파일 자리는 **각 PC 가 조립한다**: `agent_devices.ir_root` + 이 이름
    # (`agent/sender/base.py: resolve_ir_file`). 폴더는 PC 마다 다르고 이름은
    # 팀이 함께 쓴다 — 그래서 이 칸에는 폴더가 들어오면 안 되고, 발송기가
    # 경로 구분자·`..`·URL 을 전부 거부한다(`check_ir_file_name`).
    ir_file_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 무료 IR 미팅을 **언제 주기로 했는가 / 언제 줬는가**. 옆의 `계약여부` 에
    # `무료IR 미팅제공예정`·`무료 IR 미팅제공완료함` 두 상태가 생기면서, "그래서
    # 그게 언제냐" 를 적을 자리가 필요해졌다(사용자 요청).
    #
    # **글자다 — 달력에서 고르는 값이 아니다.** `contract_month`(홍보메일삭제)·
    # `received_at`(수신일)이 이미 같은 결이고, 그 칸들에 실제로 들어 있는 값이
    # `삭제 완료` · `8/13 삭제` 처럼 날짜가 아닌 메모다. 날짜 칸으로 못
    # 박으면 `9월 중` · `미정` 같은 실제로 쓰는 말을 적을 데가 없어지고, 사람은
    # 그것을 메모 칸에 적어 버려 이 칸이 빈 채로 남는다.
    #
    # 아직 안 정한 곳이 대부분이라 기본값을 두지 않는다 — 빈칸이 곧 `미정`이다.
    meeting_offered_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # `active_history` — 옛 값을 늘 읽어 둔다. 계약 완료로 **바뀐** 날을 적는 자리
    # (`contract_done_at`)가 옛 값과 견준다 — 모르는 채로 견주면 옛 계약이 오늘 계약이 된다.
    contract_status: Mapped[str] = mapped_column(String, default="no",
                                                 active_history=True)  # yes | no | pending
    # 계약여부가 **계약 완료(무료/유료)로 바뀐 날**(0120 · #9, `YYYY-MM-DD`). 바뀌는 길이
    # 어디든(IR 화면 · 투자컨설턴트/스타트업 따라 고치기 · 시트 올리기) flush 한 자리가
    # 적고, 계약 완료가 아니게 되면 비운다(`services/automations/contract_day7.before_flush`).
    # 계약 Day7 우편 발송 자동화가 이 날에서 7 · 14 · 21 · 28일을 센다.
    #
    # **채워 넣지(backfill) 않는다** — 이 칸이 생기기 전에 맺은 계약은 비어 있어 그
    # 자동화에 안 걸린다(사용자 결정: 기존 계약 기업에는 보내지 않는다). 처음부터 계약
    # 완료로 만든 새 줄도 안 적는다 — 시트 · 엑셀로 들어오는 옛 계약과 가를 수 없다.
    contract_done_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 계약년월(0129 · #122) — `YYYY-MM` 글자. 화면은 `미팅제공일자` 와 `계약여부` 사이에 선다.
    # 사람이 고치고(`companies.checked_ym`), 계약여부가 계약 완료로 **바뀌는 순간** 비어 있으면
    # 그 달을 적는다(위 `contract_done_at` 과 같은 자리 — `contract_day7.before_flush`). 이미
    # 있으면 안 건드리고, 지난 계약은 빈칸으로 시작한다. Series A 줄과 따라 고친다
    # (`company_sync.FIELDS`). 홍보메일삭제(`contract_month`)와 다른 칸이다.
    contract_ym: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 계약서를 **실제로 받았는가** — `O` / `X`, 아직 안 정했으면 NULL(빈 칸).
    #
    # 위 `contract_status` 와 다른 사실이다. `유료계약완료` 인데 서류는 아직인
    # 기업이 있어서, 계약 상태 하나로는 적을 자리가 없었다.
    #
    # **NOT NULL 로 두지 않는다.** 둘 중 하나를 고르게 하면 아직 아무도 확인
    # 안 한 기업이 `X`("확인했는데 안 왔다")로 적히고, 받은 곳을 세는 순간 그
    # 거짓말이 그대로 숫자가 된다. 빈칸이 곧 `미정`이고, 필터에서는
    # `(비어 있음)` 으로 골라진다(`static/js/filters.js`).
    # 같은 모양의 칸이 이미 있다 — `VcContact.kakao_joined`(카톡방 참여여부).
    #
    # **같은 물음을 적는 칸이 셋이다.** 이 문단이 그 셋을 적어 두는 한 곳이고,
    # 나머지 두 곳은 여기를 가리킨다(설명을 세 벌 두면 한 벌이 낡는다).
    #
    #   · `IrCompany.contract_received` — 이 칸. `딜 진행 관리` 의 IR 기업
    #     현황에 `계약서 수신 여부` 로 선다(`routers/companies.py` 의
    #     `RECEIVED_CHOICES` · `received_key`).
    #   · `ConsultingCompany.contract_received` — `투자컨설턴트` 의 `계약` 탭
    #     `계약서 수신여부` · `관리 스타트업` 탭 `계약서 수신완료여부`
    #     (`routers/consulting.py` 의 `CONTRACT_COLUMNS` · `STARTUP_COLUMNS`).
    #   · `VcContact.notes["invoice_received"]` — `스타트업` 명단의
    #     `계약서 수신여부`(`services/contact_columns.py` 의 `STARTUP_LAYOUT`).
    #     머리글만 바뀌고 열쇠는 옛 이름 그대로다.
    #
    # ★ **10/23(2단계)부터 IR 기업에 이어진 줄끼리는 따라 고친다**
    #   (`services/company_sync.py` — `O`/`X`, 날짜 글은 IR 에 `O` 로). 아래
    #   "주고받지 않는다" 는 그 전 이야기이고, 이어지지 않은 줄에는 지금도 맞다.
    #
    # **셋은 값을 주고받지 않는다.** 한 곳에 `O` 를 넣어도 나머지 둘은 계속
    # 비어 있다. 세 화면이 같은 기업을 함께 보고 있다고 읽으면 안 된다.
    #
    # **합치려면 칸을 지우는 게 아니라 기업 목록부터 맞춰야 한다.** 기업명으로
    # 맞춰 봐도 `스타트업` 명단과 `투자컨설턴트` 가 **겹치지 않는다**
    # (2026-09-09 에 개발 자료로 세었을 때 0곳) — 서로 다른 기업 무리를 본다.
    # 목록을 잇지 않은 채 칸만 하나로 모으면 값이 옮겨지는 것이 아니라 갈 곳이
    # 없어 사라진다.
    #
    # **이제 잇는 칸은 있다 — `IrCompany` 가 공통 축이다.** 나머지 둘은 서로
    # 닿지 않고, `VcContact` 는 사람 줄 · `ConsultingCompany` 는 시트 줄이라
    # (`sheet` 칸) 한 기업이 여러 번 실린다 — 기업 하나에 줄 하나인 것은 이
    # 표뿐이다. 그래서 둘 다 **이 표를** 가리킨다(`VcContact.ir_company_id` ·
    # `ConsultingCompany.ir_company_id` — 사람이 `/ir-link` 에서 잇는다).
    # 서로를 가리키는 칸은 없다.
    #
    # **이어도 값은 아직 오가지 않는다.** 잇는 칸이 생긴 것과 세 칸이 하나가
    # 되는 것은 다른 일이다 — 이은 줄에서 무엇을 어느 쪽으로 옮길지는 따로
    # 정한다(읽는 자리는 `services/ir_link.company_for` 하나).
    #
    # 주석은 낡는다. 셋이 여전히 서로 다른 자리라는 사실 쪽은 시험이 지킨다
    # (`tests/test_contract_received_xref.py`).
    contract_received: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # ── 투자컨설턴트 메타 탭에만 있던 **기업 사실** 셋(0116 · 10/22 요청) ────────
    #
    # 기준 값은 여기다. 이어진 컨설턴트 · 스타트업 줄의 같은 칸과는 고칠 때 서로
    # 따라 고친다(`services/company_sync.py`). 셋 다 빈칸이 `아직 안 정함` 이다.
    #
    #   region          지역               — 컨설턴트 `region`(계약 탭 제외)
    #   quote_attached  견적서 첨부 여부   — 메타 `contract_management` · 스타트업 `notes.quote_attached`
    #   kakao_joined    카톡 연결 여부     — 메타 `kakao_joined` · 스타트업 `kakao_joined`
    #
    # 뒤의 둘은 `O` / `X` 만 담는다(`routers/companies.RECEIVED_CHOICES` 와 같은 보기).
    # 컨설팅 진행 기록(미팅일 · 기업 관리)은 여기 담지 않는다 — 결정 3.
    region: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    quote_attached: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    kakao_joined: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 성공보수율(0119 · 결정 10) — 적힌 글자 그대로(`3%` · `3프로`). 투자컨설턴트 계약 탭
    # `success_fee` · 스타트업 `notes.success_fee` 와 따라 고친다. 계약금은 계약 탭에만 둔다.
    success_fee: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    contract_month: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    is_top_deal: Mapped[int] = mapped_column(Integer, default=0)
    # ── `투자 현황` — **화면에서 뺀 칸이다. 값은 여기 그대로 있다.** ──────────
    #
    # 사용자가 IR 기업 현황 구조를 다시 그리면서 `투자현황 -> 삭제` 라고 적었다.
    # 그런데 이 칸에는 운영 281줄에 값이 들어 있어서, 판(migration)으로 떨구면
    # 그 값이 사라진다. 그래서 **칸은 화면에서만 빼고 열은 남겼다** — 이
    # 저장소가 `회신 상태` 를 뺄 때 세운 방식 그대로다.
    #
    # 빼기 전에 옮길 것을 먼저 옮겼다. 이 칸에만 있고 다른 칸에는 없던 글
    # 19줄은 `note`(메모)로 옮겼다. 나머지 258줄은 `one_liner`·`business_desc`
    # 와 글자까지 같은 사본이라 화면에서 읽을 곳이 그대로 남아 있다.
    #
    # **지금 이 값을 읽을 수 있는 자리는 엑셀 내려받기 하나뿐이다**
    # (`routers/data_io.py` 의 `COMPANY_HEADERS`). 거기서까지 빼면 DB 를 직접
    # 여는 것 말고는 읽을 길이 없어진다.
    #
    # **새로 쓰이지 않는다.** [수정] 창 · 표 · 저장 길(`CompanyIn`) · 응답
    # (`company_rows`) · 검색(`search_text`) · 시트 가져오기(`apply_sheet_b`)
    # 에서 전부 뺐다. 어디를 뺐는지는 한 곳에 적혀 있다 —
    # `tests/test_company_funding_status_removed.py`.
    #
    # ★ 이름이 같은 **다른 칸**이 있다: `VcContact.notes["funding_status"]`
    #   (스타트업 명단의 `투자유치 상태`). 그쪽은 그대로 쓰인다 — 남남이다.
    funding_status: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 기업 쪽 연락 담당자(시트 '스타트업' 명단의 성함/연락처/이메일).
    # owner_user_id(우리 팀 담당자)와 다른 사람이다 — 섞이지 않게 이름을 구분해 둔다.
    contact_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    contact_phone: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    contact_email: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 이 기업 대표와의 **카톡방 제목**. 달마다 한 번 나가는 「IR 자료를 요청한
    # 투자사 목록」이 이 방으로 간다(`services/startup_send.py`).
    #
    # ## 왜 여기인가
    #
    # 방을 여는 상대가 **기업 한 곳의 대표**다. 투자사 담당자 쪽 방 이름은
    # 사람 줄에 붙어 있는데(`VcContact.kakao_room_name`), 이쪽은 사람을 가리키는
    # 줄이 따로 없다 — 앱이 아는 대표는 이 표의 `contact_name` 한 칸뿐이라
    # 기업 줄이 곧 상대다.
    #
    # ## 글자까지 정확해야 한다
    #
    # 발송기는 카톡 목록에서 **제목이 똑같은 방**을 찾는다. 한 글자만 달라도
    # 못 찾고(`room_mismatch`), 같은 이름의 방이 둘이면 어느 쪽인지 모른다.
    # 그래서 여기 적는 값은 카톡에 보이는 제목을 그대로 옮긴 것이어야 한다.
    #
    # ## 비어 있으면 **못 보낸다 — 조용히 빠지지 않는다**
    #
    # 빈 칸은 "보내지 말라" 가 아니라 **아직 안 적었다**는 뜻이다. 목록에서
    # 조용히 빼면 그 기업만 매달 빠지는데 아무도 그 사실을 모른다. 화면이 그
    # 줄을 `방 이름 없음` 으로 드러내 고르지 못하게 하고(`startup_send.rows`),
    # 주소로 억지로 넣어도 목록을 만드는 자리가 거절한다.
    kakao_room_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 그 방 제목을 **카톡에서 확인했는가.** unverified | verified | ambiguous | not_found
    #
    # `VcContact.room_verified`(172줄 옆)와 **같은 모양·같은 값**이다. 투자사
    # 담당자 쪽에만 있던 칸인데, 기업 쪽도 같은 것을 물어야 할 자리가 생겼다 —
    # 위 칸에 적힌 글자가 **카톡에 실제로 있는 방 제목**인지 아닌지를 적어 둘
    # 데가 없었다.
    #
    # ## 발송을 막는 칸이 아니다  ★
    #
    # 이 값이 `verified` 가 아니어도 **보낼 수 있다**. 막으면 찾기가 한 번
    # 실패한 달에 월간 발송이 통째로 서고, 그 까닭은 "방 이름이 틀렸다" 가
    # 아니라 "카톡을 못 뒤졌다"(PC 가 꺼져 있었다·검색이 한 박자 늦었다)다.
    # 보낼 수 있는지는 **방 이름이 적혀 있는가** 하나로 갈린다
    # (`services/startup_send.rows`) — 이 칸은 **화면에 드러내는 표시**다.
    # 투자사 쪽도 `unverified` 를 막지 않는다(`routers/deals.py` 의 `room_ok`).
    #
    # **`server_default` 까지 둔다**(`VcContact.room_verified` 에는 없는 것이다).
    # `default=` 는 ORM 이 줄을 만들 때만 걸려서, **ORM 을 지나지 않는 INSERT**
    # 가 `NOT NULL constraint failed` 로 터진다 — 이 표는 그런 길이 여럿이다
    # (옛 판을 흉내 내는 검사 · 자료를 밀어 넣는 스크립트). 판(0082)도 같은
    # 값을 넣으므로 새 DB 와 이미 있는 DB 의 모양이 갈리지 않는다.
    room_verified: Mapped[str] = mapped_column(String, default="unverified",
                                               server_default="unverified")
    # **카톡에서 회사명으로 찾아 나온 방 제목들**(JSON). 사람이 고를 후보다.
    #
    #     {"at": "2026-10-01T12:00:00+09:00", "query": "샘플가", "rooms": ["…", "…"]}
    #
    # ## 왜 담아 두나
    #
    # 방 제목은 **규칙으로 지어낼 수 없다.** 사용자가 든 실제 모양이
    # `대표자 대표 회사명 , 팀원 직함` 인데 띄어쓰기가 제각각이고
    # (`회사 명` / `회사명`), 꼬리의 우리 팀원을 채울 칸이 이 표에 없다
    # (`assignee_name` 은 이관 이력 메모다 — `A -> B` · 날짜 접두가 섞여 있다).
    # 그래서 **카톡에 있는 제목을 그대로 가져와 사람이 고르는** 길뿐이다.
    #
    # 가져오는 길은 이미 있다 — 방 확인 잡(`verify_room`)이 카톡을 검색해
    # 제목 목록을 올린다(`agent/main.py: process_verify_job` 의 `candidates`).
    # 지금까지 서버가 그 목록을 버리고 있었고, 이 칸이 그것을 받는 자리다.
    #
    # ## 여기 든 값은 **아직 방 이름이 아니다**  ★
    #
    # 후보는 후보다. 고르는 것은 사람이고(`/deals/startup-ir/rooms`), 고른
    # 뒤에야 위 `kakao_room_name` 에 들어간다. 서버가 하나뿐인 후보를 혼자
    # 집어넣지 않는다 — 회사명이 든 방이 꼭 대표 방인 것은 아니다(그 회사
    # 이름이 들어간 다른 방일 수 있다). 짐작해서 넣으면 엉뚱한 방으로 간다.
    room_candidates: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Amounts in 백만원 (millions of KRW); displayed in 억 (÷100).
    # 연도별 매출. 시트가 22~25년을 따로 들고 있다 — 한 해만 남기면 성장 추세가
    # 사라진다("작년 대비" 가 딜소개에서 자주 쓰인다).
    #
    # **글자로 담는다.** 원본에 `8.2억` · `1,224백만원` · `150억 ~ 200억` 이
    # 한 칸에 섞여 있어서, 숫자로 바꾸려면 단위를 판별해야 한다. 잘못 읽으면
    # 100배가 틀어진 채 딜소개 문구에 실려 나간다 — 적은 그대로가 안전하다.
    revenue_2022: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    revenue_2023: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    revenue_2024: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    revenue_2025: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 26~30년은 **미리 판 칸**이다(0121 · #75). 표 · 창은 올해 기준 지난 세 해만 세우고
    # (`services/revenue_years.py`), 해가 바뀌면 `revenue_recent` 가 지난해 칸으로 옮겨
    # 적힌다. 2032년 1월 전에 `revenue_2031` 하나를 더한다 — 함께 적을 곳은 그 파일 머리말.
    revenue_2026: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    revenue_2027: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    revenue_2028: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    revenue_2029: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    revenue_2030: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    founded_year: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 홍보메일 답장을 **받은 날**. 시트에서는 스타트업DB 의 맨 앞 칸이다.
    # 이 칸이 없어서 그 뒤가 통째로 한 칸씩 밀려 보였다.
    received_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 스타트업DB 시트의 `사업분야` — **카테고리가 아니라 사업 설명**이다.
    # (카테고리는 sector_major/minor 로 따로 있다.)
    # 한줄 소개의 **첫 토막**이 이 값이다:
    #   {사업 설명} | 매출 N억 | 누적투자금액 N억 | … | {특이사항}
    business_desc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 두 칸을 하나로 합치기 **전**의 값을 담아 둔 자리(0051).
    #
    # `사업분야`(business_desc)와 `기업 한줄 소개`(one_liner)는 이름만 다를 뿐
    # 둘 다 사업 설명이었는데, 서로 다른 탭에서 따로 고쳐 왔다 — 운영 321곳 중
    # 235곳에 둘 다 들어 있고 그중 97곳은 글자가 서로 달랐다. 이제 one_liner
    # 하나만 고치게 바꾸므로, **합치기 전에 무엇이 어디에 적혀 있었는지**를
    # 여기 한 번 굳혀 둔다. 사람이 나중에 "원래 사업분야에는 뭐라고 적혀
    # 있었지" 를 물을 때 돌아볼 곳이 이 칸뿐이다.
    #
    # **한 칸에 둘을 담는다** — JSON 한 덩이다.
    # `{"one_liner": "…", "business_desc": "…"}`
    # 칸을 둘로 파면 어느 쪽이 어느 쪽의 짝인지 지켜 주는 것이 없어서, 한쪽만
    # 채워진 줄이 생기는 순간 되살릴 수가 없다. 키 이름이 곧 **어느 칸에서 온
    # 값인지**라 따로 표를 볼 필요도 없다(`company_names` 가 같은 방식이다).
    #
    # 두 값 다 비어 있던 줄은 NULL 로 둔다 — 지킬 것이 없는데 `{}` 를 적어 두면
    # "백업이 있다" 는 줄과 구분이 안 된다.
    desc_backup: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # `핵심` · `TOP` · `핵심, TOP`. 켜짐/꺼짐 하나로는 어느 쪽인지 알 수 없다.
    # `is_top_deal` 은 그대로 둔다 — 발송 화면의 '추천 딜' 이 그 값을 쓴다.
    top_deal_kind: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 기보·신보·중진공 — 보증/정책자금 이력. 투자사가 자주 묻는다.
    guarantee: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 이 기업을 맡은 팀원. 투자사 쪽 `assignee_name` 과 같은 성격이다.
    assignee_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    # ── 금액 넷 — **사람이 적은 글자 그대로**, 단위는 억 ─────────────────
    #
    # `Integer`(백만원)였다. 그래서 화면 입력이 `<input type="number">` 였고
    # **정확히 모르는 금액을 적을 길이 없었다** — `5-10억 사이` · `~` 를 넣고
    # 싶다는 요청이 여기서 막혀 있었다(0074 가 옮겼다).
    #
    # 숫자로 쓰는 곳이 여섯이다(문구 · 한줄소개 · 소개가능 판정 · LLM 구간 ·
    # 엑셀 · 매칭). **뽑는 규칙은 `services/amount.py` 하나뿐이다** — 여섯이
    # 각자 해석하면 숫자가 갈리고, 갈린 숫자는 겉보기에 멀쩡하다.
    #
    # 단위가 억인 것은 표 머리글·수정 창(`단위: 억`)·엑셀이 모두 억이기 때문이다.
    # 보는 단위와 저장 단위가 같아야 `5-10억` 에서 곱할 자리가 안 생긴다.
    revenue_recent: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    funding_total: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    raise_target: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    pre_value: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    competitiveness: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Deal summary: cached auto-composed text; manual edit takes priority.
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    summary_status: Mapped[str] = mapped_column(String, default="draft")  # done | draft | insufficient

    @property
    def desc_before_merge(self) -> dict:
        """합치기 전 두 칸의 값 — `{칸 이름: 값}`.

        키는 **모델의 칸 이름 그대로**다(`one_liner` · `business_desc`).
        화면 이름으로 적어 두면 머리글을 고치는 날 백업이 안 읽힌다.

        값이 깨져 있어도 화면을 죽이지 않는다 — 되살려 보려고 연 화면이
        그것 때문에 안 열리면 백업을 둔 뜻이 없다(`SheetPage.companies` 와
        같은 방식). 비어 있던 칸은 아예 빼고 돌려준다: 화면에 빈 줄을
        보여 줘 봐야 되살릴 것이 없다.
        """
        import json

        if not self.desc_backup:
            return {}
        try:
            data = json.loads(self.desc_backup)
        except (ValueError, TypeError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {k: str(v) for k, v in data.items()
                if isinstance(v, str) and v.strip()}

    @property
    def introducible(self) -> bool:
        """딜소개 문구를 만들 수 있는가 (= 발송 대상에 띄울 수 있는가).

        조건은 **실제 문구에 들어가는 것**만 본다. 시리즈(화면 이름 `투자라운드`,
        2026-09 까지 `기업구분`)는 문구에
        쓰이지 않는다 — 예전엔 이걸 필수로 걸어두어 실데이터 297개 중
        소개 가능이 0개가 됐다.

        **문구는 이제 갈래가 둘이다**(`services/message_composer`):
        `딜 소개 문구`(`one_liner`)에 적어 둔 글이 있으면 **그것만** 나가고,
        비었을 때만 `[분야] | 매출 … | 누적투자 … | Pre Value …` 로 조합된다.
        아래 조건이 `분야 **또는** 문구` 인 한 **문구가 빈 채로도 소개 대상에
        선다** — 그 기업이 조합으로 나가는 쪽이다. 여기를 `문구 필수` 로
        조이면 조합 갈래가 영영 안 쓰이는 대신, 지금 소개되고 있는 기업이
        소리 없이 목록에서 빠진다(개발 사본에서 소개 가능 114곳 중 문구가 빈
        곳은 0곳이라 오늘 당장 달라질 것은 없지만, 금액 한 칸을 채우는 순간
        갈리는 판단이다). 바꾼다면 화면의 `내용 부족` 이유
        (`routers/companies.REQUIRED_FIELDS`)에 `딜 소개 문구` 를 함께
        넣어야 한다 — 지금 그 목록에는 이 칸이 없어서, 문구가 비었다고
        알려 주는 화면이 한 곳도 없다.

        - summary_status 는 사람의 판단 스위치로 남긴다(insufficient=보류).
        - 소개할 내용(분야 또는 한줄소개)과 숫자 하나 이상은 있어야 한다.
          숫자가 하나도 없으면 '이름만 나열'이 되어 소개가 되지 않는다.

        **금액은 이제 글자다**(0074). '숫자 하나 이상' 을 세는 규칙은
        `services/amount.py: is_countable` 하나이고, 예전 판정을 그대로 옮겼다:

          · `0`  — 세지 않는다(예전 `v not in (None, 0)` 그대로). 넷이 다 0 이면
                   '이름만 나열' 이라는 원래 근거가 그대로 선다. 다만 문구에는
                   예전처럼 `누적투자금액 0억` 으로 나간다 — 아는 사실이다.
          · `~`  — 세지 않는다. **`0` 과 다른 값이다**: `0` 은 '없음' 이고 `~` 는
                   '모름' 이라, 문구에도 LLM 자료에도 나가지 않는다. 화면에는
                   적은 그대로 남아 빈 칸('아직 안 봤다')과 눈으로 구별된다.
          · 구간 — **센다.** `5~10억` 은 문구에 그대로 실려 나가므로 소개할
                   근거가 된다. 이 줄이 요청의 요점이다.
          · 못 읽는 글자 — 세지 않는다. 문구에 못 나가는 값은 근거가 못 된다.
        """
        if not self.name or self.summary_status == "insufficient":
            return False
        has_text = bool(self.sector_major or self.one_liner)
        has_number = any(
            amount.is_countable(v)
            for v in (self.revenue_recent, self.funding_total,
                      self.raise_target, self.pre_value)
        )
        return has_text and has_number


class SeriesACompany(TimestampMixin, Base):
    """IR 기업 현황 메뉴의 `Series A 이상 딜 소싱` 탭 — **받은 딜 한 건이 한 줄**.

    시트 `Series A 이상 기업` 을 옮긴 표다. 한 줄은 "언제(`received_at`) 어느
    투자사(`source_firm`)의 누가(`shared_by`) 어떤 길로(`deal_type` — 딜 소싱
    네트워크 · 후속 투자 연계) 이 기업을 넘겨 주었고, 우리 쪽 누가 맡았나
    (`assignee_name`)" 다.

    ## `ir_companies` 와 왜 따로인가

    `IrCompany` 는 **우리가 투자사에 소개하는 기업**이고, 이 표는 **딜 소싱으로
    받은 딜**이다. 받은 날 · 넘겨 준 투자사 · 공유 심사역 · Type 은 `ir_companies`
    에 칸 자체가 없고, 처음 들일 때 기업명을 `deal_history._key` 로 맞춰 보니
    대부분이 IR 기업 현황에 없는 기업이었다(개발 자료 11곳 중 2곳만 있다). 한
    표에 섞으면 소개 목록(`/deals`)에 받기만 한 기업이 뜨고, 받은 날마다 줄이
    서야 하는 이 표의 모양도 못 담는다.

    **같은 기업이 IR 기업 현황에도 있으면 이름으로 그때그때 잇는다**
    (`routers/series_a.py` 의 `IR 현황` 딱지 — IR 자료를 어느 쪽에 적나).

    **10/26 부터 줄을 IR 기업에 매어(`ir_company_id`) 칸을 따라 고친다**(기업 동기화
    3단계 — `services/company_sync.py`). 투자컨설턴트 · 스타트업 명단과 같은 규칙이다:
    새 줄은 이름이 정확히 하나 맞으면 저절로 잇고, 대표자 · 매출 · 금액 칸은 어느
    쪽에서 고쳐도 다른 쪽이 따라온다(비운 칸은 안 따라간다).

    ## 칸

    글자는 **적힌 그대로**다. `series`(투자라운드)만은 일곱 단계로 맞춰 넣는다(#162 —
    `services/series_stage.py`, IR 기업 현황의 `투자라운드` 와 같다).

    대표자 · 매출 · 금액 칸(0112 — 개선 과제 #24)은 **시트에 없고 탭에서 사람이
    적는다**(사용자 결정: "별도로 기록하고 있기 때문에 IR 기업현황에 자료가 없을것
    … 직접 입력"). 시트 가져오기(`series_a_import.HEADERS`)는 이 칸을 안 건드린다.
    IR 기업에 이어진 줄은 그 기업의 같은 칸과 따라 고친다(위 · 10/26 사용자 제보 —
    "기업명을 동일하게 넣었는데 대표자명이랑 연동이 안됨").
    """

    __tablename__ = "series_a_companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 수신 일자 — `YYYY-MM-DD` 글자. 표가 이 칸으로 최신순이다.
    received_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 후속라운드 시작 — `YYYY-MM`(#98 · 0127, 탭의 `수신일` 오른쪽). 사람이 적는다 —
    #: 매출예상리스트의 `후속라운드 시작 년월`(관리자 추가 칸 · 기업 × 투자사 줄마다)과는
    #: 줄의 단위가 달라 값을 나누지 않는다. 적는 꼴은 그 화면 `예상 시기` 와 같다(`forecast.month`).
    follow_round_month: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: IR 투자컨설팅 미팅일시 — `YYYY-MM-DD HH:MM`, 시각을 모르면 날짜만(#143 · 0131, 탭의
    #: `후속라운드 시작` 오른쪽 · `routers/series_a.meeting_text`). 사람이 적는다. 투자컨설턴트의
    #: `컨설팅 미팅일`(자유 글)과는 잇지 않는다 — 진행 기록은 안 잇는다(`company_sync` 결정 3).
    consulting_meeting_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: Type — 딜이 들어온 길(`딜 소싱 네트워크` · `후속 투자 연계`).
    deal_type: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 담당팀원 — 우리 팀에서 이 딜을 맡은 사람. IR 기업에 이어진 줄은 IR `담당자` 와
    #: 따라 고친다(11/08 #188 · `company_sync.FIELDS`).
    assignee_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 공유 심사역 — 딜을 넘겨 준 투자사 쪽 사람(`홍길동 이사` 처럼 직함까지).
    shared_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: **확정한 공유 심사역** — 딜 소싱 명단(`sourcing_contacts`)의 그 분 줄.
    #:
    #: `shared_by` 는 사람이 시트에 적은 자유 글자라, Series A 딜 공유가 "이 딜을
    #: 넘겨 준 분께는 이 딜을 빼고 보낸다" 를 정할 때 이름 · 회사를 맞춰 짐작한다
    #: (`services/series_a_share.is_own`). 짐작이 틀리는 줄(이직 · 영문 회사명 ·
    #: 동명이인)은 탭의 `공유 심사역` 칸에서 사람이 [이 분으로 확정]을 누른다 —
    #: **값이 있으면 짐작하지 않고 이 번호만 본다.** 비어 있으면 지금처럼 짐작한다.
    #:
    #: `shared_by` 글자를 다른 사람으로 고치면 비운다(`routers/series_a._assign`) —
    #: 옛 사람이 확정된 채 남으면 새로 적은 분께 자기 딜이 간다. 그 소싱 줄을 지우면
    #: 이 칸도 비운다(`series_a_share.forget_sharers` — 세션 이벤트).
    #: 운영 DB 에는 ALTER 로 붙여 외래키가 없다(`0101_series_a_shared_by`).
    shared_by_contact_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sourcing_contacts.id"), nullable=True)
    #: 회사 — 딜을 넘겨 준 투자사. 기업명이 아니다.
    source_firm: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 기업명 — 받은 딜의 기업.
    name: Mapped[str] = mapped_column(String)
    #: 메모(#142 · 0131, 탭의 `기업명` 오른쪽) — 이 딜에 팀이 적는 글. IR 기업 현황의 `메모`
    #: (`IrCompany.note`)와 같은 보기지만 줄 단위(받은 딜 한 건)가 달라 잇지 않는다.
    memo: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 대분류(시트 머리글 `사업분야 대분류`) · 소분류.
    sector_major: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    sector_minor: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 투자라운드(시트 머리글 `기업구분`) — 일곱 단계로 맞춰 넣는다(#162 · IR 기업 현황과 같다).
    series: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    @validates("series")
    def _series_stage(self, _key, value):
        return series_stage.clean(value)
    #: 상세 내용 — 여러 줄 글(천 자가 넘는 줄도 있다).
    detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 딜소개 문구. IR 기업 현황의 `딜 소개 문구`(`IrCompany.one_liner`)와
    #: **다른 표의 다른 값**이다. 딜 제안 관리 › 딜 소싱 제안의 [Series A 딜 공유]
    #: 가 기업 덩어리의 `소개` 로 이 문구를 쓴다(비면 `상세 내용` 앞부분 —
    #: `services/series_a_share.pitch_of`).
    deal_pitch: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 대표자명 · 핸드폰 · 이메일 — 받은 딜 기업의 대표(우리 팀 담당자가 아니다).
    ceo_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    ceo_phone: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    ceo_email: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 계약여부 · 계약서 수신 여부(0125 · 10/28 요청 — 탭의 `이메일` 오른쪽). IR 기업 현황의
    #: 같은 두 칸과 **같은 값 · 같은 보기**다 — 계약여부는 열쇠(`paid`, 화면은
    #: `companies.CONTRACT_LABELS` 의 말 · 비면 `미계약`), 계약서 수신은 `O` / `X` / 빈칸.
    #: IR 기업에 이어진 줄은 따라 고친다(`company_sync.FIELDS` — `딜소개 불가` 는 저절로 안 옮긴다).
    contract_status: Mapped[Optional[str]] = mapped_column(String, nullable=True,
                                                           active_history=True)
    contract_received: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 계약년월(0129 · #122) — `IrCompany.contract_ym` 과 같은 칸 · 같은 규칙(탭의 `계약여부` 왼쪽).
    #: 위 `contract_status` 는 옛 값을 늘 읽어 둔다 — 계약 완료로 **바뀐** 순간을 가른다.
    contract_ym: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 연도별 매출 · 누적투자금액 · 투자유치희망금액 · 프리밸류 — 단위 억, **적은
    #: 그대로 글자**다(`IrCompany` 의 같은 이름 칸과 같은 까닭 — `5-10억` · `~`).
    #: 이 줄의 `딜 소개 문구`(`deal_pitch`)가 이 칸들로 따라 만들어진다(과제 168 — 비었거나
    #: 조합값 그대로일 때만, `one_liner.follow`). 숫자로 읽는 자리는 `raise_target` 하나 — Series A 딜 공유의
    #: [후보 자동 채우기] 차례(`services/series_a_share.autofill` → `amount.million_top`).
    revenue_2024: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    revenue_2025: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    revenue_2026: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    revenue_2027: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    funding_total: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    raise_target: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    pre_value: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 가져오기 열쇠 — **가져온 그때의 시트 줄**(기업명 · 수신 일자 · 공유 심사역 ·
    #: 회사를 다듬은 값, `services/series_a_import.import_key`). 다시 가져올 때 이
    #: 값으로 같은 딜을 알아본다. **앱에서 고쳐도 다시 셈하지 않는다** — 고칠 때마다
    #: 바뀌면 다음 가져오기에서 같은 딜이 새 줄로 또 선다. 앱에서 더한 줄 · 이 칸이
    #: 생기기 전에 들어온 줄은 비어 있고, 다음 가져오기가 맞춰 채운다.
    import_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 보낼 IR 자료의 **파일 이름** — `IrCompany.ir_file_name` 과 같은 칸 · 같은 규칙이다
    #: (경로 · 주소가 아니라 자료 폴더 안의 이름 하나, 발송기가 `/setup` 폴더 + 이 이름으로
    #: 붙인다). 딜 진행 관리의 [자료 보내기]가 이 기업 요청에도 이 이름으로 파일을 붙인다
    #: (0118 · 10/22 요청 "Series A 이상 딜 소싱에 있는 기업도 IR 자료 등록").
    #:
    #: **IR 기업 현황에 같은 이름 기업이 있으면 적지 않는다**(`routers/series_a._assign` 이
    #: 막는다) — 그 이름의 요청은 IR 줄로 이어져(`pipeline.match_company`) IR 쪽 자료가
    #: 나가므로, 여기 적은 값은 아무 데도 안 쓰이는 두 번째 벌이 된다.
    ir_file_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: **이 딜이 IR 기업 현황의 어느 기업인가**(0122 · 기업 동기화 3단계). 투자컨설턴트 ·
    #: 스타트업 명단의 같은 칸과 같다(`VcContact.ir_company_id` 주석). 한 기업이 여러 날
    #: 들어오면 여러 줄이 한 IR 기업에 이어진다.
    ir_company_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("ir_companies.id"), nullable=True)
    #: 이름으로 **저절로**(또는 일괄 연결로) 이어졌는가 — 화면의 `자동 연결` 표시.
    ir_link_auto: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class SeriesAShare(TimestampMixin, Base):
    """**이 기업을 이 심사역에게 Series A 딜 공유로 보냈다** — 한 줄이 (기업 × 사람 × 발송 건).

    딜 제안 관리 › 딜 소싱 제안의 [보낼 문구 › Series A 딜 공유]가 발송 목록을
    만들 때 적는다(`routers/deals.create_send_list` → `services/series_a_share.record`).
    받는 사람은 딜 소싱 명단(`sourcing_contacts`)의 `시리즈 A 이상 딜 소싱 참여
    심사역` 갈래 줄이고, 기업은 `Series A 이상 딜 소싱` 탭의 줄(`series_a_companies`)이다.

    ## 왜 표를 새로 세우나

    딜 소개의 발송 기록(`deal_batch_companies`)은 **`ir_companies` 를 가리킨다**
    (외래키). 이 탭의 기업은 다른 표라 거기에 담을 수 없고, 받는 사람도 투자사
    담당자가 아니라 딜 소싱 명단이다.

    ## 무엇을 "받았다" 로 세나 — 발송 건의 상태를 따라간다

    줄은 발송 건(`send_item_id`)에 매여 있고, **그 건이 살아 있을 때만** 받은
    것으로 센다 — 대기 · 보내는 중 · 보냄(`series_a_share.LIVE_ITEM`). 회차를
    [중단]해 `canceled` 가 되거나 `failed` 로 끝나면 저절로 안 센다. 줄을 지우거나
    고치지 않아도 되는 까닭이 그것이다 — 상태는 발송 건 한 곳에 있다
    (`services/twin_send.py` 가 같은 규칙으로 센다).

    이 수가 쓰이는 곳: 딜 제안 관리의 기업 고르개 `이미 받은 분 N명`, 받는 사람
    목록의 `이미 이 기업들을 받은 분 제외`, `Series A 이상 딜 소싱` 탭의 `공유한
    심사역`, 딜 소싱 줄의 `Series A 딜 공유 N건`.
    """

    __tablename__ = "series_a_shares"
    __table_args__ = (
        Index("ix_series_a_shares_company", "series_a_company_id"),
        Index("ix_series_a_shares_contact", "sourcing_contact_id"),
        # 같은 발송 건에 같은 기업은 한 번 — 같은 회차를 두 번 적지 않는다.
        Index("uq_series_a_shares_item_company", "send_item_id",
              "series_a_company_id", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_a_company_id: Mapped[int] = mapped_column(
        ForeignKey("series_a_companies.id"))
    sourcing_contact_id: Mapped[int] = mapped_column(
        ForeignKey("sourcing_contacts.id"))
    #: 이 기업이 실린 발송 건. 받았는지는 이 건의 상태가 정한다(머리말).
    send_item_id: Mapped[int] = mapped_column(ForeignKey("send_items.id"))
    #: 문구에 실린 차례(`[기업1]` 의 1). 사람마다 받은 기업이 다를 수 있어
    #: (이미 받은 기업은 그 분 문구에서 뺀다) 건마다 적는다.
    position: Mapped[int] = mapped_column(Integer, default=1)
    #: 누가 보냈나(발송 목록을 만든 사람).
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"),
                                                   nullable=True)


class DealBatch(TimestampMixin, Base):
    __tablename__ = "deal_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String)
    sent_date: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    cycle_type: Mapped[str] = mapped_column(String, default="adhoc")  # regular | weekly | adhoc
    opening_template_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("message_templates.id"), nullable=True
    )
    body_override: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: IR 자료 전달 회차에 실린 **Series A 이상 딜 소싱 기업 이름**(JSON 목록, 0118).
    #: `deal_batch_companies` 는 `ir_companies` 만 가리켜(외래키) 그 기업을 못 담는다.
    #: 보낸 뒤 `pipeline.close_requests_for` 가 이 이름으로 그 요청을 닫는다 — IR 기업
    #: 현황 · 딜 소개 이력 · 번호(`deal_numbers`)는 이 칸을 안 읽는다(섞이지 않게).
    series_a_names: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    companies: Mapped[list["DealBatchCompany"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", order_by="DealBatchCompany.position"
    )


class DealBatchCompany(Base):
    __tablename__ = "deal_batch_companies"

    batch_id: Mapped[int] = mapped_column(ForeignKey("deal_batches.id"), primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("ir_companies.id"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=1)  # 1~3

    batch: Mapped["DealBatch"] = relationship(back_populates="companies")
    company: Mapped["IrCompany"] = relationship()


class DealQueueItem(TimestampMixin, Base):
    """예약 큐 한 줄 — **그룹 + 기업 묶음 + 문구**. 아직 아무에게도 안 나갔다.

    그룹마다 붙일 기업이 달라서 생긴 자리다. 미리 줄을 세워 두고, 사람이
    [시작] 을 누르면 그때 `SendJob` 이 만들어진다. **자동으로 나가는 장치는
    없다**(크론도 워커도 없다) — 예약 시각이라는 칸을 두지 않은 이유다.

    ## 왜 `DealBatch` 에 `group_name` 을 더하지 않았나

    `DealBatch` 는 모양만 보면 이미 `기업 묶음 + 문구` 라 칸 하나만 더하면
    될 것 같다. 그런데 그 표를 읽는 곳을 전부 세어 보니 **회차를 세는 자리가
    아니라 "보낸 것" 을 세는 자리**였고, 예약 줄을 그 표에 섞으면 세 곳이
    조용히 틀린다.

      · `services/deal_history.py` 의 `last_sent_map` 은 `deal_batches` 를
        **조건 없이 통째로** 훑는다. 예약 줄이 섞이면 아직 안 보낸 기업이
        `최근에 소개함` 으로 찍혀 발송 화면의 기업 목록에서 밀려난다.
      · `routers/companies.py` 의 삭제 막이는 `DealBatchCompany` 가 있으면
        **"이미 발송한 회차에 들어 있어"** 라며 막는다 — 예약해 둔 것뿐인데
        보냈다고 말하는 거짓말이 된다.
      · `scripts/purge_demo.py` 는 `deal_batches` 를 **조건 없이 지운다**.
        예약이 데모 정리에 통째로 쓸려 나간다.

    `deal_batches` 에는 유일 제약도 자연키도 없어서, 칸 하나로 갈라 둔 것을
    지켜 주는 것은 **앞으로 쓰는 모든 질의가 잊지 않고 거르는 것**뿐이다.
    이 저장소는 그것을 이미 한 번 놓쳤다 — `SEND_KINDS` 주석에 적힌 대로
    "세는 곳이 여럿이라 각자 걸러 두면 한 곳이 빠진다(실제로 네 곳이 빠져
    있었다)". 그래서 **표를 따로 둔다.** 예약은 기록이 아니라 계획이라,
    회차 이력과 같은 표에 있을 이유도 없다.

    ## 대상은 담지 않는다

    이 줄에는 **그룹 이름만** 있다. 받는 사람 목록을 굳혀 두면 예약해 둔 사이에
    카톡방을 나갔거나 `검토중단` 이 된 분께 그대로 나간다. [시작] 을 누를 때
    `sheet_owner.recipients` 로 **그때의 명단**을 다시 계산한다.
    """

    __tablename__ = "deal_queue_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    #: 어느 그룹에 보낼 예약인가. **빈 문자열이 `(그룹 없음)` 이다** — NULL 이
    #: 아니다. `sheet_owner.group_of()` 가 돌려주는 값을 그대로 담아야, 그룹이
    #: 없다는 것을 말하는 방법이 두 가지가 되지 않는다(NULL 과 "" 가 갈리면
    #: 한쪽으로 넣고 다른 쪽으로 찾는 날 예약이 조용히 사라진다).
    group_name: Mapped[str] = mapped_column(String, default="")
    title: Mapped[str] = mapped_column(String)
    opening_template_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("message_templates.id"), nullable=True)
    closing_template_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("message_templates.id"), nullable=True)
    #: waiting(대기) | started(시작함) | canceled(취소).
    #: 값과 한글 이름은 `services/deal_queue.py` 한 곳에 있다.
    status: Mapped[str] = mapped_column(String, default="waiting")
    #: [시작] 으로 만들어진 발송 잡. 보낸 뒤 그 줄이 **무엇이 되었는지** 화면이
    #: 이어 준다 — 예약이 끝나고 나서 어디로 갔는지 못 찾으면, 보냈는지 안
    #: 보냈는지를 화면에서 확인할 길이 없다. 회차(`batch_id`)는 여기 두지
    #: 않는다: 잡이 이미 들고 있어서, 두 벌로 두면 어긋날 자리만 생긴다.
    job_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("send_jobs.id"), nullable=True)
    started_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    companies: Mapped[list["DealQueueCompany"]] = relationship(
        back_populates="item", cascade="all, delete-orphan",
        order_by="DealQueueCompany.position")


class DealQueueCompany(Base):
    """예약 줄에 붙인 기업. 순서까지 그대로 회차로 넘어간다(문구의 번호다)."""

    __tablename__ = "deal_queue_companies"

    item_id: Mapped[int] = mapped_column(
        ForeignKey("deal_queue_items.id"), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("ir_companies.id"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=1)  # 1~3

    item: Mapped["DealQueueItem"] = relationship(back_populates="companies")
    company: Mapped["IrCompany"] = relationship()


class SendJob(TimestampMixin, Base):
    __tablename__ = "send_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String, default="deal_intro")  # deal_intro | ir_delivery
    batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("deal_batches.id"), nullable=True)
    ir_request_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # Sprint 2
    # draft | queued | running | paused | done | done_with_errors | canceled
    status: Mapped[str] = mapped_column(String, default="draft")
    total: Mapped[int] = mapped_column(Integer, default=0)
    sent: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    finished_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    #: **언제 내보낼까** — 예약 발송(`services/scheduled_send.py`).
    #:
    #: 비어 있으면 예약이 아니다(지금까지와 같다). 값이 있으면 회차는 `draft`
    #: 로 서서 기다린다 — **`queued` 로 미리 만들어 두지 않는다.** 발송기는
    #: `queued` 만 집어가므로(`routers/agent_api.py: poll`), `queued` 인 채로
    #: 시각을 재서 거르면 그 사이 폴링에 그대로 새어 나간다. 결과 문의 대기
    #: 목록이 같은 이유로 `draft` 를 골랐다(`services/auto_send.py`).
    #:
    #: 저장 모양은 이 앱의 다른 시각 칸과 같다 — `clock.now_iso()` 의
    #: `2026-09-10T14:00:00+09:00`.
    scheduled_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    #: 그 예약을 **푼 시각.** 예약이 두 번 풀리지 않게 하는 자물쇠다.
    #:
    #: 푸는 쪽은 이 칸이 빈 줄만 원자적으로 집는다(`scheduled_send._claim` —
    #: `agent_api.poll` 의 선점과 같은 방식). 상태(`draft`→`queued`)로 집지
    #: 않는 이유: 상태를 먼저 올려 커밋하면 그 순간 발송기가 집어갈 수 있는데,
    #: 뒤이어 대기 건을 세우는 쪽이 상태를 한 번 더 만지면 이미 `running` 인
    #: 회차를 `queued` 로 되돌려 **같은 사람에게 두 번** 나갈 수 있다.
    released_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    #: **무슨 문구로 나간 회차인가** — 스타트업 안내 카톡(`STARTUP_MSG_KIND`)만
    #: 채운다. 값은 그 문구의 종류(`message_templates.kind` — 예:
    #: `startup_msg_quote`)이고, 고를 수 있는 것은
    #: `services/startup_outreach.TOPICS` 한 곳이 정한다.
    #:
    #: 잡 종류 하나(`startup_msg`)에 문구가 셋이라(투자유치 문의 · 견적서 안내 ·
    #: 무료 투자유치 제안) 종류만으로는 "이 기업이 **이 문구**를 언제 받았나" 를
    #: 알 수 없다. 문구마다 잡 종류를 따로 두지 않는 까닭: 종류가 늘 때마다
    #: 발송기를 다시 받아야 한다(`agent/main.py: SUPPORTED_KINDS` — 모르는
    #: 종류는 큐에 그대로 선다).
    #:
    #: 회차명(`DealBatch.title`)에서 읽지 않는다 — 사람이 고쳐 쓰는 칸이다.
    #:
    #: 방 확인 잡(`verify_room`)에서는 **무엇을 하러 선 잡인가**를 담는다 —
    #: `ROOM_SEARCH_TOPIC` 이면 스타트업 명단 줄의 카톡방 **후보 찾기**다
    #: (아래 그 값의 설명). 나머지 잡 종류에서는 비어 있다.
    topic: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    #: **자동 회차의 사고를 관리자에게 알린 시각**(0086) — 실패로 끝났거나
    #: 예약 시각을 놓쳤을 때(`services/send_guard.notify`). 한 회차로 메일이
    #: 두 번 가지 않게 하는 자물쇠다: 이 칸이 빈 줄만 원자적으로 집는다.
    #: 사람이 회차를 다시 살리면(`routers/jobs._requeue`) 비워진다 — 그다음
    #: 결과는 새로 알릴 일이다.
    alerted_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    items: Mapped[list["SendItem"]] = relationship(
        back_populates="job", cascade="all, delete-orphan", order_by="SendItem.id"
    )


#: **실제로 문구가 나간** 잡 종류.
#:
#: `verify_room`(방 연결 확인)은 방 제목만 대조하고 아무것도 보내지 않는데,
#: 끝난 건이 `status="sent"` 로 남아서 발송 건수에 함께 세어졌다(방 확인만
#: 눌렀는데 이번 주 보낸 건수가 116건으로 찍혔다).
#:
#: 세는 곳이 여럿이라 각자 걸러 두면 한 곳이 빠진다 — 실제로 네 곳이 빠져
#: 있었다. 여기 한 곳만 보게 한다.
SEND_KINDS = ("deal_intro", "ir_delivery", "sourcing_intro")

#: 시험 발송 — `/setup` 의 **시험용** 자리가 만든다. 문구도 파일도 실제로
#: 나가지만, 가는 곳은 `config.TEST_ROOM` 하나뿐이다(사람이 방을 고르지 못한다).
#:
#: ★ **이 값이 시험방과 실방을 가르는 선이다.** 시험방으로 가는 발송은 이
#: 종류뿐이고, 이 종류를 만드는 곳은 `routers/setup.py: _queue_test_job` 하나다
#: (거기서 방 이름이 `config.TEST_ROOM` 과 같은지 못박는다). 일반 발송을 만드는
#: `routers/deals.py: create_send_list` 는 시험방을 아예 읽지 않는다.
#:
#: 예전에는 가르는 선이 **`config.TEST_ROOM` 이 비었는가** 였다 — 값이 있으면
#: 모든 발송이 시험방으로 모였다. 운영에 값이 한 번 들어가자 딜 소개가 투자사
#: 대신 시험방으로 갔다. 종류로 가르면 값이 남아 있어도 새지 않는다.
#:
#: **`SEND_KINDS` 에 넣지 않는다 — 바로 위와 같은 이유다.** 이건 투자사에게 보낸
#: 것이 아니라 발송기가 도는지 본 것이라, 이번 주 보낸 건수·팀 현황·주간 보고에
#: 섞이면 숫자가 더러워진다. 세는 자리가 전부 `SEND_KINDS` 한 곳을 읽으므로
#: 여기 넣지 않는 것만으로 그 자리들이 함께 빠진다.
#:
#: 발송 프로그램 쪽에도 같은 값이 있다(`agent/main.py: TEST_KIND`). 거기 없으면
#: 잡을 집어가지 않아 큐에 그대로 멈춘다.
TEST_SEND_KIND = "test_send"

#: 스타트업 월간 발송 — 그 달 **IR 자료를 요청한 투자사 목록**(가려서)을 그
#: 기업 대표 카톡방으로 보내는 잡.
#:
#: **`SEND_KINDS` 에 넣지 않는다.** 그 목록은 "투자사에게 딜을 보낸 건" 을 세는
#: 자리들이 함께 읽는 값이다(이번 주 보낸 건수 · 팀 현황 · 주간 보고). 받는
#: 쪽이 투자사가 아니라 **스타트업 대표**인 이 발송이 거기 섞이면 팀원의 딜소개
#: 실적이 부풀고, 그 수를 보고 다음 회차 대상을 정하는 사람이 틀린 수를 본다.
#: 시험 발송이 같은 이유로 빠져 있다(바로 위).
#:
#: 발송 프로그램 쪽에도 같은 값이 있다(`agent/main.py: STARTUP_KIND`).
#: **거기 없으면 잡을 집어가지 않아 큐에 그대로 멈춘다** — 딜 소싱 제안이
#: 실제로 그렇게 멈춘 적이 있다.
STARTUP_SEND_KIND = "startup_ir"

#: 스타트업 **안내 카톡** — 각 팀원이 자기가 맡은 스타트업(좌측 [스타트업]
#: 명단의 내 줄)에 보내는 안내 문구(투자유치 진행 문의 · 견적서 공유 안내 ·
#: 무료 투자유치 제안). 무슨 문구였는지는 `SendJob.topic` 이 담는다.
#:
#: **월간 발송(`startup_ir`)과 종류를 나눈다.** 매월 자동 발송(A5)은 그 달에
#: `startup_ir` 회차가 이미 있으면 그 달을 건너뛴다(`services/startup_monthly.
#: month_job`). 같은 종류를 쓰면 안내 카톡 한 번에 그 달 월간 발송이 조용히
#: 빠진다. 받는 줄도 다르다 — 저쪽은 기업 표(`IrCompany`), 이쪽은 명단의 줄
#: (`VcContact`)이고, 저쪽은 정해진 한 계정만 보내지만 이쪽은 딜소개처럼
#: **각자** 보낸다.
#:
#: **`SEND_KINDS` 에 넣지 않는다** — 받는 쪽이 투자사가 아니다(바로 위와 같은
#: 이유). 발송 프로그램 쪽에도 같은 값이 있다(`agent/main.py:
#: STARTUP_MSG_KIND`) — 그 값을 모르는 낡은 발송기에는 서버가 이 잡을 내주지
#: 않는다(`routers/agent_api.poll` 은 발송기가 밝힌 종류만 준다).
STARTUP_MSG_KIND = "startup_msg"

#: 받는 쪽이 **스타트업 한 곳**인 발송 잡 — 세는 말이 `곳` 이다
#: (`services/scheduled_send.unit`).
STARTUP_JOB_KINDS = (STARTUP_SEND_KIND, STARTUP_MSG_KIND)

#: 스타트업 명단 줄의 카톡방 **후보 찾기** — 방 확인 잡(`verify_room`)의
#: `SendJob.topic` 에 이 값이 들면, 그 잡의 줄(`VcContact`)은 **회사명으로**
#: 찾고(`room_match.search_query`), 찾은 제목은 **후보로만** 담는다
#: (`VcContact.room_candidates` — 방 이름도 확인 표시도 안 건드린다).
#:
#: **새 잡 종류를 만들지 않는다.** 종류가 늘면 그 종류를 모르는 발송기가 잡을
#: 집어가지 않아 큐에 그대로 선다(`app/version.py` 의 0.9.0 · 0.10.0). 발송기는
#: 줄마다 실린 `query` · `target` 만 보고 움직이므로(`agent/main.py:
#: process_verify_job`), 어느 표의 줄인지는 서버만 알면 된다.
#:
#: 이 값이 없는 담당자 줄 방 확인(투자사 · [방 연결 확인])은 지금까지와 같다 —
#: 이름+직함으로 대조하고, 결과가 하나면 그 제목을 방 이름으로 넣는다.
ROOM_SEARCH_TOPIC = "room_search"
#: 방 확인 잡(`verify_room`)의 `SendJob.topic` — **딜 소싱 명단** 줄의 카톡방
#: 후보 찾기(`services/sourcing_rooms.py`). 그 잡의 줄은 `sourcing_contact_id`
#: 를 가리키고, 찾은 제목은 그 줄의 `room_candidates` 에 후보로 담는다 — **하나뿐이면
#: 그 방으로 확정**한다(사용자 결정 2026-11-10). 둘 이상이면 사람이 고른다.
#: 잡은 [방 후보 찾기] 를 누른 사람 계정에 선다 — 그 사람 PC 카톡에서 찾는다.
SOURCING_ROOM_TOPIC = "sourcing_room"


class SendItem(TimestampMixin, Base):
    __tablename__ = "send_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("send_jobs.id"))
    # 받는 사람은 둘 중 **하나**다. 투자사 담당자(딜소개·IR·후속)이거나,
    # 딜 소싱 명단(우리 딜을 같이 볼 사람)이거나. 소싱은 다른 표에 있어서
    # 가리키는 칸이 따로 있고, 그래서 이 칸이 빌 수 있다.
    contact_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("vc_contacts.id"), nullable=True)
    sourcing_contact_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sourcing_contacts.id"), nullable=True)
    # 받는 쪽이 **스타트업 기업**일 때(월간 발송). 투자사도 소싱 명단도 아니라
    # 가리키는 칸이 또 하나 필요했다 — 위 둘과 마찬가지로 셋 중 하나만 찬다.
    #
    # 사람 줄이 아니라 **기업 줄**을 가리키는 것이 이 칸의 성질이다. 앱이 아는
    # 대표는 `IrCompany.contact_name` 한 칸뿐이고 그 사람을 가리키는 표가 없다
    # (`routers/startup.py` 에 왜 대표로 묶지 않는지 적어 두었다).
    ir_company_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("ir_companies.id"), nullable=True)
    # FK to send_sequences arrives in Sprint 3 — kept nullable, no constraint yet.
    sequence_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    stage: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 1 day1 | 2 remind | 3 meeting
    # 어디로 나가는가. kakao = 각자 PC의 발송 프로그램, email = 서버가 SMTP 로 직접.
    # 나가는 길이 달라서, 이 값이 없으면 메일 건을 카톡 프로그램이 집어간다.
    channel: Mapped[str] = mapped_column(String, default="kakao")
    room_name: Mapped[str] = mapped_column(String)  # 카톡방 제목 · 메일이면 받는 주소
    subject: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # 메일 제목
    message: Mapped[str] = mapped_column(Text)      # rendered final text snapshot (immutable)
    # **여러 통으로 나눠 보낼 때**의 순서(JSON 배열).
    #
    # IR 자료 전달이 그랬다 — 구글 드라이브 링크를 한 통씩 먼저 던지고 마지막에
    # 설명을 붙였다. 그 방식은 폐기했고(0053) 자료는 사람이 PC 에서 첨부하므로
    # 지금은 이 칸을 채우는 자리가 없다. **칸과 발송 프로그램 쪽 처리는
    # 남겨 둔다** — 나눠 보내는 길 자체가 없어진 것은 아니다.
    #
    # 비어 있으면 `message` 를 한 통으로 보낸다(지금까지의 동작).
    # `message` 는 항상 **합친 전문**이라, 이 칸을 모르는 예전 발송 프로그램도
    # 순서가 맞는 한 통을 보낸다.
    parts_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # **함께 붙여 보낼 자료 파일의 이름들**(JSON 배열). 경로가 아니라 이름이다.
    #
    # 자료 전달에서만 채워진다. 발송기가 **먼저 파일을, 그다음 문구 한 통**을
    # 보낸다 — 순서가 이 칸의 차례 그대로여야 투자사가 기억하는 번호와 맞는다.
    #
    # `message` 와 같은 **스냅숏**이다. 목록을 만든 뒤에 기업의 자료 칸을 고쳐도
    # 이미 만들어 둔 발송은 그때 고른 자료를 보낸다 — 문구는 "[기업1] …" 이라고
    # 적힌 채 다른 파일이 나가는 일이 없어야 한다.
    #
    # 비어 있으면 **지금까지의 동작**: 문구만 나가고 자료는 사람이 PC 에서
    # 손으로 첨부한다. 자동 첨부를 켠 계정에서만 채워진다
    # (`services/ir_attach.py: auto_attach_enabled`).
    files_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # **투자사 [방 연결 확인]이 이름으로 찾은 방 제목들**(JSON) — 저절로 확정하지 못한
    # 건의 진행 화면 사유 칸에 후보 단추로 선다(11/13). 사유 글(`error`)은 잘린 참고
    # 글이라 다시 쪼개 읽지 않는다 — 발송기가 올린 제목을 **자르지 않고** 여기 담는다.
    # 모양 · 읽고 쓰는 함수는 `services/vc_room_search`(`save_rooms` · `pick_view`).
    # 다른 잡(발송 · 스타트업 · IR 기업 · 딜 소싱 찾기)은 비워 둔다 — 그쪽은 줄에 담는다.
    room_candidates: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # pending | sending | sent | failed | canceled
    status: Mapped[str] = mapped_column(String, default="pending")
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    screenshot_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    sent_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    job: Mapped["SendJob"] = relationship(back_populates="items")
    contact: Mapped[Optional["VcContact"]] = relationship()
    sourcing_contact: Mapped[Optional["SourcingContact"]] = relationship()
    ir_company: Mapped[Optional["IrCompany"]] = relationship()

    @property
    def recipient_name(self) -> Optional[str]:
        """누구에게 갔는가. 화면·기록에서 이 값만 쓴다 —
        받는 사람이 **세 표**에 나뉘어 있는 것을 부르는 쪽이 알 필요는 없다.

        스타트업 월간 발송은 기업 줄이 곧 상대라 **기업 이름**이 나온다. 대표
        이름을 대신 내놓지 않는다 — 그 이름이 정말 대표인지 말해 주는 칸이
        없고(`services/ir_kakao.contact_of`), 진행 화면에 사람 이름이 뜨면
        그것이 확인된 사실로 읽힌다.

        스타트업 **안내 카톡**은 받는 줄이 명단의 줄(`VcContact`)인데, 그
        명단에서 줄을 알아보는 이름은 성함이 아니라 **기업명**이다(성함이 빈
        줄이 흔하다 — `contact_columns.STARTUP_LAYOUT.required`). 그래서
        `기업명 · 성함` 으로 적는다 — 성함만 적으면 진행 화면이 빈 줄로 선다.
        같은 명단 줄의 카톡방 **후보 찾기**(`ROOM_SEARCH_TOPIC`)도 같다.
        """
        if (self.contact is not None and self.job is not None
                and (self.job.kind == STARTUP_MSG_KIND
                     or self.job.topic == ROOM_SEARCH_TOPIC)):
            parts = [p for p in ((self.contact.firm or "").strip(),
                                 (self.contact.name or "").strip()) if p]
            return " · ".join(parts) or None
        who = self.contact or self.sourcing_contact or self.ir_company
        return who.name if who else None


class AgentDevice(TimestampMixin, Base):
    __tablename__ = "agent_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    token: Mapped[str] = mapped_column(String, unique=True)
    hostname: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    last_poll_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    agent_version: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 어떤 발송기가 붙었는지(mock/kakao_windows/kakao_mac/telegram).
    # mock 이 붙은 채로 실발송을 시도하면 잡을 가로채므로 화면에 드러내야 한다.
    sender: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # IR 자료를 둔 **그 PC 의 폴더 경로**. 발송기가 켜질 때 받아 간다.
    #
    # 왜 여기인가: 계정이 아니라 **기기**의 성질이다. `hostname`·`sender` 와 같은
    # 자리 — 같은 사람이 PC 를 바꾸면 함께 바뀌어야 하는 값이다.
    # 왜 config.yaml 이 아닌가: 발송기를 새로 내려받으면 설치 스크립트가
    # config.yaml 을 다시 만들어 손으로 적은 값이 데모 값으로 되돌아간다.
    # **본인만 넣는다.** 그 PC 앞에 앉은 사람만 그 경로가 맞는지 안다(관리자도 대신
    # 넣지 않는다 — `app/routers/setup.py: save_ir_root`).
    ir_root: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class SourcingContact(TimestampMixin, Base):
    """딜 소싱에 참여하는 심사역·투자사.

    투자사 관리 현황(딜소개를 **보내는** 명단)과는 성격이 다르다. 여기는
    "우리 딜을 같이 볼 사람" 이라 시리즈 A 이상·개인 참여·M&A·후속투자처럼
    **찾는 것**으로 나뉜다. 같은 사람이 여러 갈래에 들어갈 수 있다.

    `bucket` 이 그 갈래(원본 시트의 탭 이름)다.
    """

    __tablename__ = "sourcing_contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bucket: Mapped[str] = mapped_column(String)          # 시트 탭 이름
    position: Mapped[int] = mapped_column(Integer, default=0)

    name: Mapped[str] = mapped_column(String)
    title: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    firm: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    assignee_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    requested_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    share_method: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    sectors: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    round_size: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    tips: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    memo: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    kakao_reply: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    call_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # 소싱 명단은 투자사 관리 현황과 거의 겹치지 않는다 — 39명 중 7명뿐이다.
    # 기존 담당자를 찾아 붙이는 방식으로는 나머지 32명에게 못 보내므로
    # 여기도 자기 카톡방을 가진다.
    kakao_room_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    room_verified: Mapped[str] = mapped_column(String, default="unverified")
    #: **보내는 사람 카톡에서 찾아 온 방 제목들**(JSON) — 딜 소싱 화면의
    #: [방 후보 찾기]가 담는다(`services/sourcing_rooms.py`). 모양과 읽고 쓰는
    #: 함수는 `VcContact.room_candidates` 와 같다(`room_match.save_candidates` ·
    #: `candidates`). **아직 방 이름이 아니다** — 둘 이상이면 사람이 골라 확정해야
    #: 위 `kakao_room_name` 이 된다. **하나뿐이면 찾기 결과를 받을 때 그 방으로
    #: 확정된다**(사용자 결정 2026-11-10 — 딜 소싱만, `sourcing_rooms._confirm_single`).
    #: (열린 PR #277 이 같은 이름 · 같은 모양으로 만들려던 칸이다 — 그 이주는
    #: 있는지 보고 만든다.)
    room_candidates: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # ── 투자사 관리 현황과 잇기 (`services/sourcing_sync.py`) ─────────────
    #
    # **이 줄이 투자사 관리 현황의 어느 줄과 같은 사람인가.** 잇는 것은
    # 잇는 갈래(`sourcing_sync.BRANCHES` — 원본 시트의 다섯 갈래)의 줄뿐이다 —
    # 투자사 관리 현황의 `딜 소싱` 칸이 이 줄들을 보고 갈래마다 딱지로 선다. 그
    # 칸은 **따로 저장하지 않는다**: 이어진 줄이 있고 아래 `participation` 이
    # `불참여` 가 아니면 그 갈래를 고른 것, `불참여` 면 흐린 딱지, 없으면 딱지 없음.
    # 두 화면이 같은 칸 하나를 읽으므로 한쪽에서 고치면 다른 쪽도 그대로다.
    #
    # **카톡방은 잇지 않는다.** 소싱 줄의 방은 보내는 사람 카톡의 **딜 소싱
    # 방**이고, 투자사 줄의 방은 그 담당 팀원의 딜소개 방이다 — 다른 방이다.
    # 이 갈래 줄은 자기 방 이름이 없으면 보내지 않는다(`sourcing_link.linked_rooms`).
    #
    # 한 투자사 줄에는 갈래마다 많아야 한 줄만 이어진다(유일 색인). 투자사 줄을 지우면
    # 이 칸만 비우고 소싱 줄은 남긴다(`sourcing_sync.detach`) — 리마인드 ·
    # `딜 받음` 이력이 이 줄에 달려 있다.
    vc_contact_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("vc_contacts.id"), nullable=True)
    #: 위 잇기를 **사람이 [이 분으로 확정]으로** 정했나(1) · 앱이 저절로 이었나(0).
    #: 시트를 다시 가져오면(`scripts/import_sourcing.py`) 갈래를 통째로 갈아 끼워
    #: 잇기가 사라진다 — 저절로 이은 줄은 같은 규칙으로 다시 잇지만, 사람이 확정한
    #: 줄은 이름 · 번호가 둘 다 맞지 않아 그 규칙으로는 못 잇는다. 그 줄만 이 표시로
    #: 기억해 되살린다(`sourcing_sync.confirmed_links` · `restore_confirmed`). 이 칸이
    #: 생기기 전부터 이어져 있던 줄도 1 이다(이주 `0104` — 받아들인 잇기). 잇기가 없으면
    #: 뜻이 없다 — 이을 때마다 다시 적는다(`sourcing_sync.link`).
    vc_link_confirmed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    #: `참여` | `불참여`. 불참여인 분은 딜 소싱 제안(처음 안내 · 월간 리마인드)
    #: 대상에서 빠진다. **줄을 지우지 않는다** — 다시 참여하면 그 이력 그대로 돌아온다.
    participation: Mapped[str] = mapped_column(String, default="참여",
                                               server_default="참여")

    __table_args__ = (
        # 한 투자사 줄에는 **갈래마다** 한 줄(이주 `0114` — 그 전에는 갈래를 가리지
        # 않고 한 줄이었다. 잇는 갈래가 여럿이 되며 같은 분이 Series A · M&A 에 다 있다).
        Index("uq_sourcing_contacts_vc_contact_bucket", "vc_contact_id", "bucket",
              unique=True),
    )


class SourcingTab(TimestampMixin, Base):
    """딜 소싱 화면의 [+ 탭 추가]로 만든 갈래(탭) 이름 — **사람이 없어도 탭이 선다.**

    갈래는 원래 `sourcing_contacts.bucket` 에 적힌 글자를 모은 것이라
    (`services/sourcing_buckets.py`) 사람이 한 명도 없는 갈래는 탭이 서지 않는다.
    새 탭은 이름만 여기 남기고, 줄 · 문구는 이 이름을 그대로 쓴다. 투자사 관리
    현황과는 잇지 않는다(잇는 갈래는 `sourcing_sync.BRANCHES` 뿐이다).
    """

    __tablename__ = "sourcing_tabs"
    __table_args__ = (UniqueConstraint("name", name="uq_sourcing_tabs_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String)


class SourcingReceipt(TimestampMixin, Base):
    """**이 달 이 사람에게서 딜을 받았다** — 딜 소싱 화면의 `딜 받음` 표시.

    달마다 한 줄 — `(사람, 달)` 이 열쇠다. 사람이 화면에서 누르거나
    (`source="manual"`), 회사 받은 편지함(POP3)의 머리글을 읽어 보낸 주소가
    명단에 있으면 저절로 선다(`source="mail"` — `services/sourcing_mail.py` →
    `sourcing_receipts.record_from_mail`). 메일로 선 줄은 **어느 메일로**
    섰는지(날짜 · 제목 · Message-ID)를 들고 있다 — 본문은 어디에도 없다.

    소싱 리마인드 자동화(#277, 아직 안 들어옴)가 이 표를 보고 이 달 딜을 **안
    준** 사람에게만 보낸다. 그 PR 이 같은 이름 · 같은 칸으로 이 표를 만들려 했으므로,
    여기서 먼저 세운 뒤 그 PR 은 제 사본을 빼고 이 표를 쓴다(그 이주는 `if` 로
    있는지 보고 만들어 겹쳐도 깨지지 않는다).
    """

    __tablename__ = "sourcing_receipts"
    __table_args__ = (
        UniqueConstraint("sourcing_contact_id", "month",
                         name="uq_sourcing_receipts_month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sourcing_contact_id: Mapped[int] = mapped_column(
        ForeignKey("sourcing_contacts.id"))
    #: `YYYY-MM`.
    month: Mapped[str] = mapped_column(String)
    #: manual(화면에서 누름) | mail(받은 편지함에서 저절로).
    source: Mapped[str] = mapped_column(String, default="manual")
    #: 누가 눌렀나(메일로 적힌 줄은 비어 있다).
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"),
                                                   nullable=True)
    #: 메일로 섰으면 그 메일의 날짜(`2026-10-15T18:00:00+09:00`, 이 프로세스
    #: 시간대). 화면이 `메일 10/15` 로 적는다.
    mail_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 그 메일의 제목 — **잘라서**(`sourcing_mail.SUBJECT_MAX`). 화면의 풍선말.
    mail_subject: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 그 메일의 Message-ID.
    mail_message_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class SourcingMailSeen(TimestampMixin, Base):
    """**이 메일은 이 사람 것으로 이미 보았다** — 메일 확인이 같은 메일로 두 번 서지 않게.

    `딜 받음` 은 `(사람, 달)` 에 한 줄이라 같은 메일을 열 번 읽어도 줄은
    하나다. 이 표가 따로 있는 까닭은 **사람이 거둔 표시**다. 딜이 아닌 메일
    (미팅 감사 인사 등)로 선 표시를 사람이 거두면, 다음 확인이 같은 메일을 또
    읽고 또 세운다 — 사람이 이길 수 없는 싸움이다. 그래서 본 메일은
    Message-ID 로 남기고 다시 세우지 않는다. **새 메일**이 오면 다시 선다.

    본문은 없다. 머리글 중 Message-ID 와 날짜만.
    """

    __tablename__ = "sourcing_mail_seen"
    __table_args__ = (
        UniqueConstraint("message_id", "sourcing_contact_id",
                         name="uq_sourcing_mail_seen_message"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(String)
    sourcing_contact_id: Mapped[int] = mapped_column(
        ForeignKey("sourcing_contacts.id"))
    #: `YYYY-MM` — 그 메일이 센 달.
    month: Mapped[str] = mapped_column(String)
    mail_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class SourcingMailCheck(TimestampMixin, Base):
    """**받은 편지함을 한 번 훑었다** — 딜 소싱 메일 확인 한 회.

    정해진 회차(매일 18:00)는 `run_key`(`2026-10-15:daily`)에 유일 색인이
    걸려 **하루 한 회차는 한 번**이다(`auto_send_runs` 가 자리를 먼저 잡는 것과
    같은 방식). 관리자가 누른 [지금 메일 확인] · 팀 현황의 [연결 시험] 은
    `run_key` 가 비어 있다 — 누를 때마다 한 줄.

    화면(딜 소싱 머리 줄 · 팀 현황 판)과 오늘 할 일이 이 표를 읽는다. 실패
    사유(`error`)는 사람이 읽는 말이다 — 비밀번호 · 서버 응답 원문은 담지 않는다.
    """

    __tablename__ = "sourcing_mail_checks"
    __table_args__ = (
        UniqueConstraint("run_key", name="uq_sourcing_mail_checks_run_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 정해진 회차의 열쇠(`YYYY-MM-DD:<slot>`). 손으로 누른 회는 비어 있다.
    run_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: daily(매일) | pre_remind(리마인드 전) | manual(지금 메일 확인) | test(연결 시험)
    #: — 처음에 돌던 mid(15일) · end(말일) 줄도 남아 있을 수 있다.
    slot: Mapped[str] = mapped_column(String)
    #: 돈 날 `YYYY-MM-DD`.
    day: Mapped[str] = mapped_column(String)
    #: 본 달 `YYYY-MM`.
    month: Mapped[str] = mapped_column(String)
    #: running | ok | failed
    status: Mapped[str] = mapped_column(String, default="running")
    started_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    finished_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 머리글을 읽은 메일 수(연결 시험이면 편지함의 메일 수).
    scanned: Mapped[int] = mapped_column(Integer, default=0)
    #: 그중 이 달 · 명단의 주소에서 온 메일 수.
    matched: Mapped[int] = mapped_column(Integer, default=0)
    #: 이번에 새로 `딜 받음` 이 선 줄 수.
    marked: Mapped[int] = mapped_column(Integer, default=0)
    #: 새로 선 사람들(`홍길동(가나다벤처스), …`) — 오늘 할 일 한 줄에 싣는다.
    detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 실패 사유(사람이 읽는 말).
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: [지금 메일 확인] · [연결 시험] 을 누른 사람.
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"),
                                                   nullable=True)


class SourcingMailSetting(TimestampMixin, Base):
    """**딜 소싱 메일 확인이 읽을 편지함** — 팀 현황 판에서 관리자가 넣는다. 한 줄.

    비어 있으면(줄이 없거나 서버 · 계정 · 비밀번호가 다 비면) 서버 환경변수
    `DEALFLOW_POP3_*` 를 쓴다(`services/sourcing_mail.load_settings`).

    **비밀번호는 암호화해서만** 담는다(`password_enc` — `services/secret_box.py`,
    서버 `.env` 의 비밀값에서 뽑은 열쇠). 화면에 되돌려 그리지 않고, 수정
    로그에는 `바뀜` 으로만 남는다(칸 이름에 `password` 가 들어 있어 값 허용
    목록에 오를 수 없다 — `edit_log.SECRET_HINTS`).
    """

    __tablename__ = "sourcing_mail_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: POP3 서버 이름(`pop3.example.com`). 주소 앞의 `pop3://` 같은 것은 없다.
    host: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    port: Mapped[int] = mapped_column(Integer, default=995)
    #: 로그인 계정(대개 메일 주소).
    username: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 암호화한 비밀번호(Fernet 토큰). 평문은 어디에도 없다.
    password_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 켜짐(1) · 꺼짐(0). 꺼 두면 값이 있어도 아무것도 안 한다.
    enabled: Mapped[int] = mapped_column(Integer, default=1)


class RefSheet(TimestampMixin, Base):
    """참고 시트 — 원본 스프레드시트의 '자료' 탭들.

    투자사 명단 말고도 시트에는 스크립트·가이드·성격 정리 같은 탭이 여럿
    있었다. 매번 구글 시트를 따로 열어 보던 자료라 화면 안으로 들여온다.

    모양이 제각각이다:
      table — `투자사 성격정리` 처럼 진짜 표 (머리글 + 행)
      text  — `딜소개 스크립트` 처럼 줄글

    **지울 수 있어야 한다.** 다 옮겨 놓고 쓰면서 추리는 것이 순서라,
    안 쓰는 탭이 남아 있으면 자리만 차지한다.
    """

    __tablename__ = "ref_sheets"

    # 어느 화면에 붙는가. contacts = 투자사 관리 현황 · consulting = 투자컨설턴트
    # 현황. 스크립트·가이드는 화면마다 다른데 붙일 자리가 한 곳뿐이었다.
    page: Mapped[str] = mapped_column(String, default="contacts")

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String, default="text")   # table | text
    # table 이면 {"columns": [...], "rows": [[...]]}, text 면 {"body": "..."}
    content_json: Mapped[str] = mapped_column(Text, default="{}")
    position: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[int] = mapped_column(Integer, default=1)


class ConsultingSheet(TimestampMixin, Base):
    """투자컨설턴트 현황의 **탭 하나**.

    탭 셋(`스타트업` · `경영본부 전달 기업` · `월간 계약 업무현황표`)은 코드에
    박힌 목록이었다. 그래서 이름을 고치려면 배포를 해야 했고, 실제로 한 번
    고쳤을 때(`중요 스타트업` → `스타트업`) 이미 들어간 줄이 옛 이름의 유령
    탭으로 갈라져 마이그레이션으로 옮겨야 했다(0039).

    **이름을 값으로 뺀다.** `SheetOwner.layout`·`is_hidden`·`is_deal_list` 와
    같은 방식이다 — 화면에서 고치는 것은 값이고, 코드는 그 값을 읽기만 한다.

    ## `kind` 가 열쇠고 `label` 이 이름이다

    두 칸으로 나누는 이유가 이 표의 핵심이다. `월간 계약 업무현황표` 는 다른
    두 탭과 **표 자체가 다른데**(`routers/consulting.py` 의 `CONTRACT_COLUMNS`),
    지금까지 그 짝을 **이름으로** 맞추고 있었다. 이름을 고칠 수 있게 하는
    순간 그 방식은 깨진다 — 탭 이름을 한 글자 바꾸면 계약 표가 조용히 일반
    표로 돌아가고, `계약월`·`성공보수율` 칸이 화면에서 사라진다.

    그래서 **바뀌지 않는 열쇠**(`kind`)를 따로 두고 표 모양은 그것으로 고른다.
    `label` 은 화면 글자일 뿐이라 얼마든지 바뀌어도 된다.

    ## 탭은 사람마다가 아니라 팀 공용이다

    셋은 팀이 함께 쓰는 업무 단계라(스타트업 → 경영본부 전달 → 계약) 새
    컨설턴트도 **같은 탭 셋**을 그대로 받아야 한다. 사람마다 이름을 따로 두면
    관리자가 팀 전체를 볼 때 같은 탭이 여러 이름으로 갈라져 보인다.
    """

    __tablename__ = "consulting_sheets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # **바뀌지 않는 열쇠.** 표 모양을 고르는 것이 이 값이다(위 참고).
    # 화면에 보이지 않으므로 사람이 신경 쓸 것이 없다.
    kind: Mapped[str] = mapped_column(String, unique=True)
    # 화면에 보이는 탭 이름. 사람이 고친다.
    label: Mapped[str] = mapped_column(String)
    position: Mapped[int] = mapped_column(Integer, default=0)   # 탭 순서


class ConsultingColumn(TimestampMixin, Base):
    """투자컨설턴트 현황표의 '월별 리마인드' 열.

    원본 시트에는 `8월 마지막주 리마인드 톡 or TEL` 같은 열이 달마다 하나씩 늘어난다.
    이걸 테이블 컬럼으로 두면 매달 마이그레이션을 해야 하므로 **행으로** 둔다.
    열 이름을 그대로 보관해 화면이 시트와 같아 보이게 한다.

    ## 칸은 **사람마다가 아니라 탭마다**다

    오래 `user_id` 를 달고 있었다. 컨설턴트가 한 사람뿐이던 동안에는 사람과 탭이
    일대일이라 아무 차이가 없었는데, **두 사람째가 들어오는 순간** 같은 탭에
    `8월 마지막주 리마인드 톡 or TEL` 이 사람 수만큼 서게 된다. 그 화면이
    이 표의 본래 자리다 — 팀이 컨설턴트들의 표를 `담당: 전체` 로 나란히 놓고
    보는 자리(`routers/consulting.py` 의 `scope`).

    거기서 벌어지는 일이 셋이다.

      · 머리글이 `8월 …` · `8월 …` 로 겹쳐 서고, 줄마다 **자기 담당의 칸에만**
        값이 있어 표의 절반이 늘 빈칸이다. 어느 칸이 내 칸인지 화면에 안 나온다.
      · `지난달 리마인드 미완료` KPI 가 거짓말을 한다. 지난달 칸을 이름으로
        찾는데(`_prev_month_label`) 먼저 걸린 **한 사람의 칸**만 보므로,
        나머지 담당의 줄은 전부 미완료로 세어진다.
      · 담당을 옮기면 그 줄의 기록이 통째로 안 보인다. `notes` 의 열쇠가
        옛 담당의 칸 id 인데 새 담당의 표에는 그 칸이 없다.

    그래서 **탭마다 한 벌**로 둔다. 탭 셋은 팀이 함께 쓰는 업무 단계이고
    (`ConsultingSheet` 참고) `마지막주 리마인드` 는 그 단계의 리듬이지 사람의
    취향이 아니다. 같은 모양을 옆 표가 이미 그렇게 풀어 두었다 —
    `ContactColumn` 은 처음부터 **명단마다**이고, 자동 생성도 명단 단위로 돈다
    (`services/monthly_columns.py` 의 `ensure_contact`).

    칸에 주인이 없으므로 **고치는 것은 관리자뿐**이다. 새 규칙이 아니라 이미
    있는 판정이 그대로 답한 것이다(`routers/consulting.py` 의 `may_edit_row` —
    주인 없는 것은 관리자만). 팀이 함께 보는 머리글을 한 사람이 지우면 그 달
    기록이 팀 전체에서 사라지므로 결과도 맞다.
    """

    __tablename__ = "consulting_columns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 월 컬럼은 시트마다 다르다 — `스타트업` 은 6·7·8월, `경영본부 전달
    # 기업` 은 6·7월처럼. 섞으면 없는 달의 빈 칸이 생긴다.
    #
    # 기본값이 `중요 스타트업` 이었다. 이름만 고치면 이미 들어간 줄이 옛 이름의
    # 유령 탭으로 갈라지므로 **자료도 함께 옮긴다**(0039 마이그레이션).
    #
    # **이 기본값에 기대지 않는다.** 탭 이름은 이제 화면에서 고치는 값이라
    # (`ConsultingSheet.label`) 여기 적힌 글자는 고친 순간 낡는다. 줄을 만드는
    # 자리는 지금 쓰는 이름을 넣는다(`consulting_sheets.default_label`).
    # 남겨 두는 것은 그것마저 못 주고 들어온 줄이 빈 탭에 떨어지지 않게 하는
    # 마지막 그물이다.
    sheet: Mapped[str] = mapped_column(String, default="스타트업")
    label: Mapped[str] = mapped_column(String)          # 시트의 열 이름 그대로
    position: Mapped[int] = mapped_column(Integer, default=0)   # 왼→오 순서
    # `ContactColumn.month`·`kind` 와 **같은 칸**이다(뜻도 규칙도 같다 — 저쪽
    # 설명 참고). 두 표가 달마다 늘어나는 같은 모양이라 읽는 쪽이 표마다 다른
    # 방식을 배우지 않아도 되게 맞춘다.
    month: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    kind: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class ConsultingCompany(TimestampMixin, Base):
    """투자컨설턴트 현황표 한 줄 = 기업 하나.

    시트가 원본이라 값은 대부분 자유 문장이다(미팅일이 `9/16 PM2 (화상미팅)` 처럼
    적혀 있다). 형식을 강제하면 원본을 옮길 수 없으므로 문자열로 받는다.
    월별 리마인드 내용은 열이 늘어나므로 JSON 으로 담는다(키 = 열 id).
    """

    __tablename__ = "consulting_companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 누구의 표인가. 컨설턴트가 여럿이면 각자 올린 시트가 서로를 덮는다.
    # 컨설턴트는 자기 줄만 보고, 전체를 보는 사람은 화면 위 `담당` 에서
    # 한 사람만 골라 본다(`routers/consulting.py` 의 `scope`).
    #
    # **담당이 갈리는 것은 줄이지 칸이 아니다.** 월별 리마인드 칸은 탭마다
    # 한 벌이라(`ConsultingColumn`) 담당을 바꿔도 같은 칸에 그대로 적힌다.
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"), nullable=True)
    # 어느 시트에서 왔는가. 원본이 `스타트업`·`경영본부 전달 기업` 처럼
    # 나뉘어 있고 관리하는 사람이 다르다 — 한 표에 쏟으면 자기 명단을 못 찾는다.
    sheet: Mapped[str] = mapped_column(String, default="스타트업")
    position: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)   # 시트의 NO
    region: Mapped[Optional[str]] = mapped_column(String, nullable=True)      # 지역
    meeting_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # 미팅일
    # **어떤 자리에서 만났는가** — `화상미팅` / `회의실 미팅`. 빈칸은
    # `아직 안 정함`이다(옆의 `contract_received` · `contract_done` ·
    # `kakao_joined` 와 같다). 둘 중 하나로 채워 두면 앱이 아무도 확인한 적
    # 없는 사실을 단정하는 것이 된다(0047 · 0048 · 0049 · 0065 · 0068 · 0077 이
    # 같은 이유로 backfill 을 안 했다).
    #
    # ## 왜 `meeting_at` 에서 갈라 나오나
    #
    # 원본 시트의 머리글이 **`미팅일(화상, 회의실)`** 이다
    # (`routers/consulting.py` 의 `FIXED_COLUMNS`). 시트는 처음부터 두 가지를
    # 한 칸에 적으라고 했고, 실제 값이 `9/16 PM2 (화상미팅)` 처럼 날짜와 자리가
    # 괄호로 붙어 있다. 섞여 있으면 **화상으로만 만난 기업**을 골라낼 수가
    # 없다 — 적힌 것은 검색으로 찾아지지만 적는 꼴이 줄마다 달라
    # (`화상`·`화상미팅`·`(화상)`) 머리글 필터에 올릴 값이 모이지 않는다.
    # 옆 `기업 관리` 에서 `견적서 첨부 여부` 셋을 갈라낸 것과 같은 자리다.
    #
    # ## `Meeting.meet_mode` 와 **다른 칸이다**
    #
    # 저쪽은 IR 미팅 줄(`meetings`)에 붙고 값이 `in_person`/`video` 라는
    # **열쇠**이며, 화면에 보일 때만 `대면`/`화상` 으로 옮겨진다
    # (`services/pipeline.py` 의 `MEETING_MODES`). 이 칸은
    # `consulting_companies` 의 컨설턴트 줄에 붙고, **화면에 보이는 말이 곧
    # 저장되는 값**이다 — 이 표의 편집기가 칸에 보이는 글자를 그대로 보내기
    # 때문이다(`static/js/consulting.js`). 말과 값을 갈라 두면 표가 보내는
    # 글자가 어느 값에도 안 맞아 조용히 안 저장되는 자리가 생긴다
    # (`routers/companies.py` 의 `CONTRACT_FROM_LABEL` 이 그 사고다).
    #
    # 부르는 말도 다르다. 사용자가 고른 것은 `화상미팅`·`회의실 미팅` 이고
    # 그것이 이 시트가 쓰는 말이다(머리글의 `(화상, 회의실)`). 저쪽 말
    # (`대면`)을 끌어다 쓰면 시트에 없던 낱말이 이 표에 선다.
    # 두 표를 잇는 열쇠도 없다 — `kakao_joined` 주석이 같은 이야기를 한다.
    #
    # **어떤 판정에도 안 쓴다.** 칩·KPI 는 `기업 관리` 한 갈래만 본다
    # (`services/consulting_status.py`).
    meeting_kind: Mapped[Optional[str]] = mapped_column(
        String, nullable=True)                                                 # 미팅종류
    company_name: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # 기업명/계약일/무료유료/수수료
    management: Mapped[Optional[str]] = mapped_column(Text, nullable=True)    # 기업 관리
    # `기업 관리` 칸에서 **갈라져 나온 상세 내용**. 긴 글이라 `Text` 다
    # (`deal_pitch` · `notes` 와 같다). 줄바꿈도 적힌 그대로 남는다.
    #
    # ## 무엇이 갈라져 나왔나 — 시트 머리글이 이미 둘을 부르고 있었다
    #
    # 원본 머리글이 **`기업 관리 [ 드랍 이유 상세하게 기입 / 관리중 /
    # 백업팀으로 전환 ]`** 이다. 한 칸에 **상태**(관리중 · 드랍 · 백업팀 전환)
    # 와 **그 이유를 상세하게 적은 글**을 같이 적으라고 했고, 실제 값이
    # `드랍 : 몇 차례 연락했으나 …` 처럼 `상태 : 상세` 꼴로 적혀 있다.
    #
    # 섞여 있으면 잃는 것이 있다. 이 칸의 값으로 칩·KPI·머리글 필터가 갈래를
    # 세는데(`services/consulting_status.py` 가 `관리`·`드랍`·`백업팀` 이라는
    # **낱말**을 찾는다), 상세 글이 길어질수록 그 낱말이 우연히 들어가 엉뚱한
    # 갈래에 걸린다 — `deal_pitch` 를 이 칸에서 갈라낼 때 이미 적어 둔 이유다.
    #
    # 그래서 **상태는 `management` 에 남고 상세만 이 칸으로 온다.** 옮기는 것은
    # 이주가 아니라 손으로 돌리는 스크립트다
    # (`scripts/split_consulting_management.py` — 운영 자료를 건드리는 일이라
    # 사람이 확인하고 돌린다). 0079 는 **칸만** 세운다.
    #
    # **가르는 자리는 `:` 하나뿐이다.** 시트를 적은 사람이 스스로 찍어 둔
    # 구분자라 추측이 아니다. 구분자가 없는 줄은 어디까지가 상태인지 아무도
    # 정한 적이 없으므로 **통째로 `management` 에 남는다** — 빈칸에서 갈라
    # 넣으면 앱이 아무도 쓴 적 없는 경계를 지어내는 것이 된다.
    #
    # ## `deal_pitch` 와 다른 칸이다
    #
    # 저기는 **투자사에게 이 기업을 어떻게 소개할지** 적는 말이고, 여기는
    # **이 기업이 지금 어떤 상태인지 그 이유**다(드랍이면 왜 드랍인가).
    # 묻는 것이 다르고 적는 사람의 목적이 다르다.
    #
    # ## 어떤 판정에도 안 쓴다
    #
    # 칩·KPI·머리글 필터는 `management` 한 칸만 본다. 이 칸이 판정에 끼면
    # 갈라낸 보람이 없다 — 상세 글의 낱말이 다시 갈래를 흔든다. **담기만
    # 한다**(`deal_pitch` 와 같다).
    #
    # `관리 스타트업` · `경영본부 전달 기업` 두 탭에 선다. 계약 탭의 같은 저장
    # 자리(`management`)는 `계약여부`(`무료`/`유료`)라는 다른 물음이라 갈라낼
    # 상세가 없다(`routers/consulting.py` 의 `CONTRACT_COLUMNS`).
    management_detail: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True)                                                   # 기업 내용
    ceo_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)    # 대표자
    phone: Mapped[Optional[str]] = mapped_column(String, nullable=True)       # 연락처
    email: Mapped[Optional[str]] = mapped_column(String, nullable=True)       # 이메일
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)         # {"열id": "내용"}
    # **칸마다 마지막으로 바뀐 시각** — `{"deal_pitch": "2026-09-21T14:30:12+09:00",
    # "note:12": …}`. 화면의 `수정한 날짜` 잔글씨가 이 값을 읽는다.
    #
    # ## 왜 `updated_at` 으로 안 되나
    #
    # 저것은 **줄 전체**가 마지막으로 바뀐 때다. 딜 소개문구만 고쳤는데 옆
    # `카톡 연결 여부` 칸 밑에도 같은 날짜가 뜨면, 화면이 "그때 카톡 칸을
    # 고쳤다" 고 **거짓말**을 한다. 사용자가 부른 것은 칸마다의 날짜다
    # (월별 리마인드는 석 달치가 각자 제 날짜를 가져야 한다).
    #
    # ## 왜 `edit_logs` 에서 못 끌어오나 — **두 가지가 다 막는다**
    #
    #   · **자기 줄을 고친 것은 아예 안 남는다.** `services/edit_log.py` 의
    #     `_row_scope` 가 `owner_id == actor_id` 인 UPDATE 를 버린다(하루 수백
    #     줄이 쌓이면 아무도 안 보기 때문이다). 이 표는 줄마다 담당이 붙어 있고
    #     그 담당이 자기 줄을 고치는 화면이라, **거의 모든 편집이 안 남는다.**
    #   · **달을 구분할 수가 없다.** 월별 리마인드 석 달치가 `notes` **한 칸**에
    #     JSON 으로 들어 있어서, 로그에는 `notes 바뀜` 한 줄만 남는다. 어느 달을
    #     고쳤는지는 로그 어디에도 없다.
    #
    # 그 둘을 고쳐 로그를 쓰게 만드는 길도 있었지만, 그러면 **보안·용량 규칙을
    # 바꾸는 일**(자기 줄 편집까지 다 남기기)이 되고 344줄짜리 표를 그릴 때마다
    # 로그 표를 뒤져야 한다. 값은 줄에 붙어 있는 편이 맞다 — 표를 그릴 때
    # **조회가 한 번도 안 는다.**
    #
    # ## 담기는 꼴
    #
    # 열쇠는 모델 칸 이름(`deal_pitch`)이고, 월별 리마인드는 `note:<열 id>` 다
    # (`routers/consulting.py` 의 `note_stamp_key`). 값은 `clock.now_iso()` 가
    # 적는 그 글자 그대로이고, 화면 꼴로 줄이는 것은 `clock.stamp_text` 한
    # 곳이다 — 여기서 잘라 담으면 같은 값이 두 꼴로 남는다.
    #
    # **바뀐 칸만** 적힌다(`_assign`). 같은 값을 다시 저장해도 날짜가 안
    # 움직인다 — 안 그러면 칸을 눌렀다 그냥 나온 것도 `고쳤다` 가 된다.
    #
    # **사람이 못 고친다.** 화면에서 눌러 고칠 수 없고(`td.cell` 이 아니다)
    # API 에도 안 실린다(`CompanyIn` 에 없다) — 고칠 수 있으면 "언제 고쳤나"
    # 가 곧 거짓이 된다(`services/contact_columns.py` 의 `source="stamp"` 가
    # 같은 이유로 갈래를 따로 두었다).
    field_stamps: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # `월간 계약 업무현황표` 탭에만 값이 있는 칸들. 그 시트는 머리글 있는 표가
    # 아니라 **한 칸에 슬래시로 이어 붙인 줄**이었다:
    #
    #     기업명 / 계약금액 / 성공보수율 / 계약일
    #
    # 한 칸에 뭉쳐 있으면 계약금으로 거를 수도, 보수율만 고칠 수도 없다.
    # 시트가 스스로 적어 둔 머리글 순서대로 나눠 담는다(0040 마이그레이션).
    #
    # 다른 탭에서는 비어 있다 — 탭마다 표가 다르다는 것은 화면이 정하고
    # (`routers/consulting.py` 의 `SHEET_LAYOUTS`) 칸은 그냥 비워 둔다.
    # 시트마다 테이블을 나누면 같은 성격의 줄이 두 곳에 흩어진다.
    #
    # ★ 11/04 #154 — `성공보수율` 은 **메타(관리 스타트업) 탭에도 선다**(`등록일` 오른쪽
    #   계약 묶음). 같은 칸이고, 이어진 줄은 IR 과 따라 고친다(`company_sync.FIELDS`).
    success_fee: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # 성공보수율
    contract_fee: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # 계약금
    # 계약년월(0133 · #154) — `YYYY-MM` 글자. `IrCompany.contract_ym` 과 같은 이름 · 같은 꼴
    # (`companies.checked_ym` 을 지난다). 메타 탭 `등록일` 오른쪽 계약 묶음의 첫 칸이고,
    # 이어진 줄은 IR 과 따라 고친다(`company_sync.FIELDS`). 계약 탭의 `계약월`
    # (`meeting_at` — `미정` · `8` 같은 글)과는 다른 칸이다. 지난 줄은 빈칸으로 시작한다.
    contract_ym: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 계약서를 받았는가 — `O` / `X`. **빈칸은 `아직 안 정함`이다.**
    #
    # 두 값뿐이면 미정을 적을 자리가 없다. 그렇다고 이미 들어 있는 줄을 전부
    # `X` 로 채우면 앱이 "안 받았다"고 **단정**하는 것이 되는데, 그건 아무도
    # 확인한 적 없는 사실이다(0047 이 backfill 을 안 하는 이유다). 세 번째
    # 값(`미정`)을 만들지 않는 것은 사용자가 `O, X` 두 가지로 적어 달라고 했고,
    # 빈칸이 이미 그 뜻을 갖고 있어서다 — 머리글 필터에서 `(비어 있음)` 으로
    # 골라 볼 수 있으므로(`static/js/filters.js` 의 `EMPTY`) 미정인 줄을 찾는
    # 길도 막히지 않는다.
    #
    # **두 탭이 이 한 칸을 함께 쓴다.** `월간 계약 업무현황표` 에서는
    # `계약서 수신여부`, `관리 스타트업` 에서는 `계약서 수신완료여부` 라는
    # 이름으로 선다(`routers/consulting.py` 의 `CONTRACT_COLUMNS` ·
    # `STARTUP_COLUMNS`). 묻는 사실이 **같아서** 칸을 새로 만들지 않았다 —
    # 계약서가 왔는가, 하나뿐인 물음이다. 뜻이 같은데 칸을 둘로 두면 같은
    # 기업의 같은 사실이 두 군데에 갈려 어느 쪽이 맞는지 알 수 없게 된다(이
    # 저장소가 되풀이해 겪은 유형이다).
    #
    # 탭마다 이름이 다른 것은 이 표에서 이미 하는 일이다 — 같은 `meeting_at`
    # 이 한 탭에서는 `미팅일`, 계약 탭에서는 `계약월` 로 선다.
    # 이름은 탭이 정하고 담기는 칸은 하나다.
    #
    # 나머지 탭(`경영본부 전달 기업` · 사람이 시트를 올려 만든 탭)에서는 비어
    # 있고 화면도 이 칸을 안 세운다.
    #
    # **탭 둘이 아니라 화면 셋이 같은 물음을 적는다.** 이 칸 말고도
    # `IrCompany.contract_received`(IR 기업 현황)와
    # `VcContact.notes["invoice_received"]`(`스타트업` 명단)이 같은 것을 묻고,
    # 셋은 값을 주고받지 않는다. 어디에 무엇이 있고 왜 아직 못 합치는지는
    # `IrCompany.contract_received` 의 주석에 적혀 있다 — 합치기 전에 읽어라.
    contract_received: Mapped[Optional[str]] = mapped_column(
        String, nullable=True)                                                 # 계약서 수신(완료)여부
    # 투자사에 이 기업을 어떻게 소개할지. **메모처럼 쓰는 긴 글**이라 `Text` 다
    # (`management` · `notes` 와 같다). 줄바꿈도 적힌 그대로 남는다.
    #
    # 바로 옆 `기업 관리` 와 섞어 두지 않는 이유가 있다. 그 칸은 **지금 어떻게
    # 되고 있는가**를 적는 자리이고 그 값으로 칩·KPI 를 세는데
    # (`services/consulting_status.py` 가 `관리`·`드랍` 이라는 낱말을 찾는다),
    # 소개 문구가 거기 들어가면 문구 안에 우연히 든 낱말 하나로 엉뚱한 갈래에
    # 걸린다. 그래서 이 칸은 **어떤 판정에도 안 쓴다** — 담기만 한다.
    #
    # `관리 스타트업` 탭에만 값이 있다. 소개 문구는 아직 관리 중인 기업에 대고
    # 쓰는 말이라 화면도 그 탭에서만 이 칸을 세운다
    # (`routers/consulting.py` 의 `STARTUP_COLUMNS`).
    #
    # ★ IR 기업 현황의 **`딜 소개 문구`**(`IrCompany.one_liner`)와 **다른 칸이다.**
    #   띄어쓰기 하나만 다른 이름이 됐지만(그 칸에서 `회사개요` 를 뺐다 — 사용자
    #   요청) 서로 남남이다: 저기는 투자사에게 나가는 딜소개 문구에 그대로 실리는
    #   회사 개요 한 줄이고 자동 조합(`services/one_liner.py`)이 붙어 있다.
    #   여기는 컨설팅 담당자가 손으로만 쓰는 메모이고 발송에는 안 쓰인다.
    #   표가 다르니(`consulting_companies` / `ir_companies`) 한쪽을 고쳐도 다른
    #   쪽은 그대로다. 위 `IrCompany.one_liner` 주석에 같은 설명이 있다.
    deal_pitch: Mapped[Optional[str]] = mapped_column(Text, nullable=True)     # 딜 소개문구
    # 견적서를 보냈는가 — `O` / `X`. **화면 이름은 `견적서 첨부 여부` 인데
    # 칸 이름은 `contract_management` 다.** 처음에는 `계약관리` 라는 자유 글
    # 칸이었고(0065), 뒤에 묻는 것이 `견적서를 보냈는가` 하나로 정해지면서
    # 이름과 입력 방식만 바뀌었다. **열쇠를 같이 바꾸면 이미 들어 있던 값이
    # 통째로 끊긴다** — 바꿀 때 이 칸은 비어 있었지만(128줄 중 0건) 규칙은
    # 규칙이다. 이름과 열쇠가 어긋난 것은 알고 둔 것이니 "오타" 로 보고 고치지
    # 마라(`VcContact.notes["invoice_received"]` 가 같은 자리다).
    #
    # **빈칸은 `아직 안 정함`이다**(아래 `contract_done` · 위 `contract_received`
    # 와 같다). 둘 중 하나로 채워 두면 앱이 아무도 확인한 적 없는 사실을
    # 단정하는 것이 된다.
    #
    # 자료형은 `Text` 그대로 둔다. 자유 글이던 때에 정해진 것인데, SQLite 에서
    # `String` 과 담기는 모양이 같아 바꿔 봐야 표를 다시 만드는 이주 하나가
    # 늘 뿐이고 값이 달라지지 않는다 — **이름만 바뀐 일에 이주를 붙이지 않는다.**
    #
    # **어떤 판정에도 안 쓴다.** 칩·KPI 는 `기업 관리` 한 갈래만 본다
    # (`services/consulting_status.py`).
    contract_management: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True)                                     # 견적서 첨부 여부
    # 계약이 **끝났는가, 어느 쪽으로** — `무료계약완료` / `유료계약완료`.
    # **빈칸은 `아직 안 정함`이다**(위 `contract_received` 와 같다). 아직 안
    # 정한 기업이 대부분이라 기본값을 두지 않는다 — 둘 중 하나로 채우면 앱이
    # 아무도 확인한 적 없는 사실을 단정하는 것이 된다(0047·0048·0049·0065 가
    # 같은 이유로 backfill 을 안 했다).
    #
    # **화면에 보이는 말이 곧 저장되는 값이다.** 이 표의 다른 고르는 칸
    # (`O`/`X`)과 같은 방식이고, 이 표의 편집기는 칸에 보이는 글자를 그대로
    # 보낸다(`static/js/consulting.js`) — 말과 값을 갈라 두면 표가 보내는
    # 글자가 어느 값에도 안 맞아 조용히 안 저장되는 자리가 생긴다
    # (`routers/companies.py` 의 `CONTRACT_FROM_LABEL` 이 그 사고다).
    #
    # **`IrCompany.contract_status` 와는 다른 칸이다.** 저쪽은 IR 기업 현황의
    # 기업 줄(`ir_companies`)에 붙고 이쪽은 컨설턴트 표의 줄
    # (`consulting_companies`)에 붙는다. 두 표를 잇는 열쇠가 없어서(기업명이
    # 같다는 보장도 없다) 값을 한쪽에서 가져올 수 없다 — 같은 기업의 계약을
    # 두 화면에서 각자 적는 셈인 것은 맞지만, 그것을 하나로 만드는 것은 이
    # 요청의 범위 밖이다. **말만은 한 곳에서 가져온다** —
    # `routers/consulting.py` 의 `CONTRACT_DONE_CHOICES` 가
    # `routers/companies.CONTRACT_LABELS` 에서 뽑는다. 한쪽에서 글자를 고치면
    # 다른 쪽도 같이 바뀐다.
    #
    # `관리 스타트업` 탭에만 값이 있다(`routers/consulting.py` 의
    # `STARTUP_COLUMNS`). **어떤 판정에도 안 쓴다** — 칩·KPI 는 `기업 관리`
    # 한 갈래만 본다.
    contract_done: Mapped[Optional[str]] = mapped_column(
        String, nullable=True)                                                 # 계약완료여부
    # 이 기업과 **카톡방이 연결됐는가** — `O` / `X`. `관리 스타트업` 탭의
    # `카톡 연결 여부` 다(`routers/consulting.py` 의 `STARTUP_COLUMNS`).
    # **빈칸은 `아직 안 정함`이다** — 위 `contract_received` · `contract_done`
    # 과 같다. 둘 중 하나로 채워 두면 앱이 아무도 확인한 적 없는 사실을
    # 단정하는 것이 된다(0047 · 0048 · 0049 · 0065 · 0068 이 같은 이유로
    # backfill 을 안 했다).
    #
    # **이름을 `VcContact.kakao_joined` 와 일부러 같게 두었다.** 묻는 사실이
    # 같은 칸에는 같은 이름을 쓰는 것이 이 표의 방식이다 —
    # `IrCompany.contract_received` 와 `ConsultingCompany.contract_received`
    # 가 이미 그렇게 서 있다(다른 표의 다른 칸, 같은 이름, 같은 물음).
    # 이름을 달리 지으면 같은 물음이라는 사실이 코드에서 사라져, 다음 사람이
    # 둘을 견주어 볼 생각조차 못 한다.
    #
    # ★ **10/22 부터 IR 기업에 이어진 줄끼리는 따라 고친다** — 이 칸 · 스타트업 줄의
    #   `VcContact.kakao_joined` · `IrCompany.kakao_joined`(`services/company_sync.py`,
    #   `O`/`X` 만). 아래 "오가지 않는다" 는 그 전 이야기이고, 이어지지 않은 줄과
    #   월별 `N월 카톡 연결` 메모에는 지금도 그대로 맞다.
    #
    # ## 같은 물음을 적는 자리가 **셋**이다 — 값은 서로 오가지 않는다
    #
    #   · `VcContact.kakao_joined` — **줄마다 하나**. `내 투자사` 화면의
    #     `카톡방 참여여부` 이고 대시보드의 `카톡방 연결 상태` 가 이 값을
    #     읽는다. **발송 가능 여부까지 이 칸이 정한다**
    #     (`services/sheet_import.connect_stage` → `is_connected` →
    #     `services/sheet_owner.py` 의 `can_send_to`).
    #   · `VcContact.notes["<열id>"]` 의 월별 `N월 카톡 연결` — **달마다
    #     하나**. `스타트업` 명단이 달마다 세우는 칸이다
    #     (`services/contact_columns.py` 의 `STARTUP_LAYOUT`). 애초에 고르는
    #     칸이 아니라 **그 달에 무엇을 했는지 적는 여러 줄 메모**라, 이 칸
    #     (`O`/`X`)과 같은 것으로 읽고 한쪽을 지우면 그 달 기록이 사라진다.
    #   · **이 칸** — `투자컨설턴트` 표의 컨설턴트 줄에만 산다.
    #
    # **왜 안 이었나.** `consulting_companies` 와 `vc_contacts` 는 서로를
    # 가리키지 않고(둘 다 `users` 와, 사람이 이어 둔 `ir_companies` 만
    # 가리킨다 — `ir_company_id`) 기업명으로 맞춰도 겹치지
    # 않는다 — 어느 쪽도 이름에 유일성이 없고, `VcContact` 는 사람 줄이라
    # 한 기업에 여러 줄이 실린다. 세는 방법과 근거는
    # `IrCompany.contract_received` 의 주석에 한 벌로 적혀 있다(같은 세 표
    # 이야기라 여기에 다시 적지 않는다). 이어 주는 것이 없는 채로 값을
    # 끌어오면, 같은 이름의 다른 기업 줄에서 값이 넘어온다.
    #
    # **그래서 같은 기업이 스타트업 화면과 컨설턴트 화면에서 서로 다른
    # 답을 보일 수 있다.** 사용자가 알고 정한 것이다 — 컨설턴트가 자기
    # 표에서 보는 사실과 명단이 달마다 적는 사실이 애초에 다른 일이다.
    # 한 화면만 보고 `카톡 연결이 된 곳이 몇 곳` 을 세면 안 된다.
    #
    # 주석은 낡는다. 셋이 여전히 서로 다른 자리라는 사실 쪽은 시험이 지킨다
    # (`tests/test_consulting_kakao_joined.py`).
    #
    # **어떤 판정에도 안 쓴다.** 칩·KPI 는 `기업 관리` 한 갈래만 본다
    # (`services/consulting_status.py`). 발송은 이 칸을 아예 모른다.
    kakao_joined: Mapped[Optional[str]] = mapped_column(
        String, nullable=True)                                                 # 카톡 연결 여부
    # 나누기 **전의 한 줄**. 지우지 않는다 — 나눈 결과가 틀렸을 때 여기서 다시
    # 나눌 수 있어야 하고, 원본 시트와 글자 그대로 대조할 수 있어야 한다.
    source_line: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # **이 줄이 IR 기업 현황의 어느 기업인가.** `VcContact.ir_company_id` 와
    # 같은 칸 · 같은 규칙이다(사람이 `/ir-link` 에서 잇는다 — 이름은
    # `startup_handoff.company_name_of` 로 꺼내 후보만 세운다).
    #
    # 이 표는 시트 줄이라 한 기업이 탭마다 한 줄씩 실린다(`sheet`) — 그래서
    # 한 IR 기업에 여러 줄이 이어지는 것이 정상이다. 이어진 줄끼리 값을 따라
    # 고치는 일은 `services/company_sync.py`(10/22).
    ir_company_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("ir_companies.id"), nullable=True)
    # `VcContact.ir_link_auto` 와 같다(0117).
    ir_link_auto: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ConsultingRowGrant(TimestampMixin, Base):
    """**이 사람의 줄을 고쳐도 되는 팀원.** 관리자가 팀 현황에서 정한다.

    ## 왜 칸이 아니라 표인가

    옆의 `users.can_view_consulting` 은 **화면 하나를 열고 닫는** 참거짓이라
    칸으로 충분했다. 이번 것은 다르다 — 주는 단위가 `누구의 줄인가` 이고,
    한 사람의 줄에 **여러 팀원**을 붙일 수 있어야 한다. 계정 칸에 담으려면
    글자에 번호를 이어 붙이는 수밖에 없는데(`"3,7"`), 그러면 계정이 지워질 때
    남는 번호를 아무도 못 치우고 조회로 거를 수도 없다.

    그래서 **줄 하나 = 허락 하나**로 둔다. 지우는 것도 줄을 지우는 것이라
    상태가 반쪽으로 남지 않는다.

    ## 두 칸이 각각 무엇인가

    `user_id` 는 **줄의 주인**이다 — `ConsultingCompany.user_id` 와 같은 것을
    가리킨다. 이름을 맞춰 둔 이유가 있다: 수정 로그가 `누구의 것인가` 를 이
    칸 이름으로 읽으므로(`services/edit_log.py` 의 `Watch`), 여기서 다른 이름을
    쓰면 로그의 판정과 화면의 판정이 갈린다.

    `editor_user_id` 는 그 줄을 고쳐도 되는 사람이다.

    ## 이 표가 **판정을 새로 짓지는 않는다**

    고칠 수 있는가는 지금도 `routers/consulting.py` 의 `may_edit_row`
    한 곳이 답한다. 이 표는 그 함수가 읽는 자료일 뿐이다 — 판정이 두 곳에
    적히면 한쪽이 낡아, 화면에는 고칠 수 있게 그려 두고 누르면 404 가 난다.

    특히 **보기 권한을 여기서 다시 정하지 않는다.** 못 보는 사람은 못 고친다는
    것을 `may_edit_row` 가 `deps.may_view_all_consulting` 을 그대로 태워서
    답한다 — 투자컨설턴트가 이 길로 남의 줄에 닿지 못하는 것도 같은 한 줄에서
    나온다(그 화면은 각자의 개인 표라 서로를 덮는다).

    ## 같은 짝은 한 번만

    두 번 눌러 줄이 둘 생겨도 결과는 같지만, 뺄 때 하나만 지워지면 **화면에는
    빠졌는데 서버는 아직 허락하는** 상태가 된다. 열쇠로 막는다.
    """

    __tablename__ = "consulting_row_grants"
    __table_args__ = (
        UniqueConstraint("user_id", "editor_user_id", name="uq_consulting_grant"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 줄의 주인. `ConsultingCompany.user_id` 와 같은 것을 가리킨다.
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # 그 줄을 고쳐도 되는 팀원.
    editor_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))


class ScheduleRule(TimestampMixin, Base):
    """발송 주기 규칙 — 코드가 아니라 DB 가 정한다.

    "매월 첫째·셋째 수요일", "딜소개 6~7일 뒤 리마인드" 같은 값은 운영하며 바뀐다
    (실제로 '매주'에서 '월 2회'로 한 번 바뀌었다). 코드에 박아 두면 바뀔 때마다
    배포해야 하고, 언제부터 바뀐 규칙인지도 남지 않는다.

    두 종류를 한 테이블에 담는다.
    - `monthly_weekday` : 회차일. weekday + nth_weeks 를 쓴다 (수요일 · 1,3번째)
    - `offset_days`     : 후속. offset_min_days ~ offset_max_days 뒤 (6~7일 뒤)
    """

    __tablename__ = "schedule_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String, unique=True)   # deal_cycle | remind | meeting
    label: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)               # monthly_weekday | offset_days
    weekday: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)      # 0=월 … 2=수
    nth_weeks: Mapped[Optional[str]] = mapped_column(String, nullable=True)     # "1,3"
    offset_min_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    offset_max_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # 주말에 걸리면 다음 영업일로 민다. 토요일에 딜소개를 보내지는 않는다.
    skip_weekend: Mapped[int] = mapped_column(Integer, default=1)
    effective_from: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    is_active: Mapped[int] = mapped_column(Integer, default=1)
    # 규칙에서 벗어난 일회성 회차일(YYYY-MM-DD, 쉼표로 여러 개).
    # 실제로 "다음 회차는 8/26" 처럼 규칙 밖 날짜가 정해져 내려온다.
    # 규칙을 고치면 그 달 이후가 전부 따라 바뀌므로, 한 번짜리는 여기 둔다.
    extra_dates: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 반대로 규칙상 잡히지만 건너뛰는 날.
    skip_dates: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class SendSequence(TimestampMixin, Base):
    """담당자 한 명의 후속 흐름 — 딜소개 → 리마인드 → 미팅 요청 → 전화 요청.

    딜소개가 **성공한 뒤에만** 시작한다. 발송 목록을 만든 시점에 시작하면
    실패한 건까지 후속이 예약되어, 받은 적 없는 사람에게 "지난번 공유드린" 이 나간다.

    답이 오면 멈춘다(`responded`). IR 요청이나 미팅이 잡혔는데도 리마인드가
    계속 나가는 것이 이 기능에서 가장 나쁜 실패다. **마지막 전화 단계도 그
    규칙을 지난다** — 답이 온 상대에게 전화할 곳 목록이 뜨면 안 된다.

    마지막 단계만 앱이 못 한다. 카톡 셋은 발송기가 보내지만 **전화는 사람이
    건다** — 그래서 그 단계는 저절로 올라가지 않고 화면의 [전화함] 이 올린다
    (`services/cadence.mark_called`).

    **단계 값이 늘어도 판은 그대로다.** `stage`·`next_stage` 는 제약 없는
    정수 칸이라 값 하나를 더 쓰는 데 옮길 판이 없다.
    """

    __tablename__ = "send_sequences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    contact_id: Mapped[int] = mapped_column(ForeignKey("vc_contacts.id"))
    batch_id: Mapped[Optional[int]] = mapped_column(ForeignKey("deal_batches.id"), nullable=True)
    # 지금까지 끝낸 마지막 단계
    # (1 딜소개 · 2 리마인드 · 3 미팅요청 · 4 전화요청 — `services/cadence.STAGE_*`)
    stage: Mapped[int] = mapped_column(Integer, default=1)
    # active(예약됨) | responded(답 옴) | stopped(사람이 중단) | done(끝까지 보냄)
    status: Mapped[str] = mapped_column(String, default="active")
    day1_sent_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    last_sent_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    next_stage: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)   # 2 | 3 | 4
    next_due_date: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # YYYY-MM-DD
    stopped_reason: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class SheetOwner(TimestampMixin, Base):
    """명단(시트) 하나 = 담당 팀원 한 명.

    담당은 사람이 아니라 **명단 단위**로 정해진다. "○○○ 딜소개현황" 은 그 사람의
    명단이고, 신규 연결 명단은 다른 팀원의 명단이다. 한 사람이 두 명단에 겹쳐
    있어도 담당은 명단이 정한다.

    이걸 두지 않으면 시트를 올린 사람에게 팀 전체가 붙는다 — 실제로 한 사람의
    대시보드에 333명이 '내 담당'으로 잡혔다.

    `user_id` 가 비어 있으면 아직 그 팀원의 계정이 없다는 뜻이다. 그 명단은
    누구의 대시보드에도 잡히지 않고, 계정을 만들어 연결하면 그때 넘어간다.
    """

    __tablename__ = "sheet_owners"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String, unique=True)     # source_sheet 값
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    assignee_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # 시트의 담당자 원문
    # 이 명단을 어떤 표로 보여 줄까. `app/services/contact_columns.py` 의 배치 키.
    #
    # **명단 이름을 코드가 알아야 할 이유를 없앤다.** 성격이 다른 명단이 들어올
    # 때마다 `if 이름 == "…"` 를 어딘가에 심으면, 다음 명단에서 또 심어야 하고
    # 심는 것을 잊은 화면만 조용히 옛 칸을 보여 준다.
    layout: Mapped[str] = mapped_column(String, default="investor")
    # 투자사로 세지 않는 명단인가.
    #
    # 명단이라고 다 투자사는 아니다 — 스타트업 리마인드 명단처럼 **같은 표에
    # 얹혀 있을 뿐 투자사가 아닌** 줄이 섞이면 투자사 수가 부풀고, 딜소개
    # 발송 대상 목록에도 함께 뜬다. 지우는 것이 아니라 **투자사로 안 세는**
    # 것이라, 그 명단 탭에서는 그대로 보인다.
    is_hidden: Mapped[int] = mapped_column(Integer, default=0)
    # 이 명단으로 **딜 소개를 보내는가**.
    #
    # 발송 대상의 모집단이 여기서 정해진다. 예전에는 "내가 들고 있는 줄 중
    # 카톡방 연결이 끝난 사람" 이 기준이었는데, 그러면 **딜 소개 명단에 올린
    # 적 없는 풀 사람**까지 목록에 떴다(실데이터에서 17명이 그랬다).
    #
    # **명단 이름을 코드에 적지 않는다.** 지금 이름은 `전체 딜소개현황(125명)`
    # 처럼 괄호 안 인원이 붙어 있고 그 수는 늘어난다 — 이름으로 맞추면 사람이
    # 한 명 늘 때 조용히 깨진다. `layout`·`is_hidden` 과 같은 방식으로
    # **명단에 붙은 값**으로 정한다.
    #
    # 세 가지 상태다(`None` 이 기본).
    #   None  아직 사람이 정하지 않았다 → **할당 여부를 따른다.** 이 모듈의
    #         정의가 이미 그렇다: "내 명단 = 풀에서 할당받아 **내가 딜소개를
    #         보내는** 사람들"(`services/sheet_owner.py` 첫 줄). 새 명단이
    #         들어와도 조용히 발송 대상에서 빠지지 않는다.
    #   1     사람이 켰다 — 풀이어도 딜 소개를 보낸다
    #   0     사람이 껐다 — 할당받은 명단이어도 딜 소개는 안 보낸다
    is_deal_list: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True, default=None)
    # **탭 차례**(#181). 작은 수가 앞이고, 비어 있으면 지금까지의 차례(연결 완료 →
    # 인원 → 이름)로 그 뒤에 선다(`services/sheet_owner.sheet_rows`). 위 두 칸과
    # 같은 이유로 **명단에 붙은 값**이다 — 이름으로 차례를 적으면 탭 이름이 바뀔
    # 때마다(11/04 처럼) 조용히 어긋난다. 화면에서 고치는 자리는 없다(관리자가
    # 청하면 운영에서 값만 넣는다).
    position: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True, default=None)


class ContactColumn(TimestampMixin, Base):
    """명단(시트)마다 **달마다 하나씩 늘어나는** 열.

    스타트업 리마인드 명단의 `7월 리마인드 문자 (7/28)` · `7월 리마인드 TEL` ·
    `7월 카톡 연결` 이 그렇다. 8월이 되면 같은 모양의 열 세 개가 오른쪽에 더
    붙는다. 테이블 컬럼으로 두면 **달마다 마이그레이션**을 해야 하므로 행으로
    둔다 — 투자컨설턴트 현황이 `ConsultingColumn` 으로 이미 같은 문제를 그렇게
    풀었고, 같은 모양에 다른 장치를 하나 더 만들면 배울 것도 고칠 곳도 두 벌이
    된다.

    `ConsultingColumn` 과 **같은 규칙**이다 — 둘 다 표(명단·탭)마다 한 벌이지
    사람마다가 아니다. 열을 정하는 것은 올린 사람이 아니라 원본 시트이고,
    명단·탭은 담당이 바뀌어도 같은 명단·탭이기 때문이다. 저쪽은 한동안
    사람마다였는데, 두 번째 컨설턴트가 들어오는 순간 같은 달 머리글이 사람
    수만큼 서는 것이 드러나 이쪽으로 맞췄다(`ConsultingColumn` 참고).

    값은 담당자 행의 `VcContact.notes` 에 `{"열id": "내용"}` 으로 담는다.
    """

    __tablename__ = "contact_columns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sheet: Mapped[str] = mapped_column(String)          # SheetOwner.label
    label: Mapped[str] = mapped_column(String)          # 시트의 열 이름 그대로
    position: Mapped[int] = mapped_column(Integer, default=0)   # 왼→오 순서
    # 이 칸이 가리키는 **연·달**(`"2026-09"`)과 **종류**(`"리마인드 문자"`).
    #
    # 지금까지 그 둘은 이름 안에만 있었다(`9월 리마인드 문자`). 그래서 어느 달
    # 칸인지 물으려면 읽는 쪽마다 이름을 다시 뜯어야 했고, **해는 아예 적혀
    # 있지 않아** 12월과 1월이 나란히 서면 어느 해 것인지 이름으로 가릴 수가
    # 없었다. 이름에만 있던 것을 값으로 올린다.
    #
    # `label` 은 **그대로 둔다.** 원본 시트·엑셀과 나란히 놓고 대조하는 글자라
    # 앱이 다시 지어내면 안 된다(`services/monthly_columns.py` 모듈 설명).
    # 여기 둘은 그 이름에서 읽어 낸 것이지 이름을 대신하는 것이 아니다.
    #
    # 달을 못 읽는 칸은 **둘 다 비운다**(`카톡방 연결여부` 처럼 애초에 월별 칸이
    # 아닌 것들). 지어내면 없던 달이 생긴다 — 비어 있는 것이 "월별 칸이 아니다"
    # 라는 뜻이다.
    month: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    kind: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 이 칸을 **표에서 뺄까.**
    #
    # 명단마다 시트에서 그대로 딸려 온 옛 칸이 있다. 팀이 쓰는 한 가지 모양으로
    # 맞추면서 그 칸들은 더 안 쓰는데, **지우면 적혀 있던 내용이 함께 사라진다**
    # (`routers/contacts.py` 의 `delete_column` 이 그 값을 `notes` 에서 지운다).
    # 지난달까지의 기록은 남겨 두고 표에서만 빼야 한다.
    #
    # `SheetOwner.is_hidden` 과 **같은 방식**이다 — 지우는 것이 아니라 세지
    # 않는 것. 켜고 끄는 자리도 같은 자리(탭 옆 단추)이고, 되돌리면 값이 그대로
    # 다시 보인다. 새 장치를 하나 더 만들면 배울 것도 고칠 곳도 두 벌이 된다.
    #
    # 숨긴 칸은 **달마다 늘어나는 칸의 본이 되지 않는다**
    # (`services/monthly_columns.py` 의 `plan`). 안 쓰기로 한 옛 칸을 본떠
    # 새 달 칸을 만들면, 뺀 모양이 매달 다시 생긴다.
    is_hidden: Mapped[int] = mapped_column(Integer, default=0)


class MonthlyColumnRun(TimestampMixin, Base):
    """월별 칸을 **그 달에 한 번 만들었다**는 표시.

    `ConsultingColumn` · `ContactColumn` 은 달마다 한 칸씩 늘어나는데, 지금까지는
    사람이 [칸 추가] 를 눌러야 했다. 월 초에 저절로 생기게 하려면 두 가지를
    막아야 하는데 **칸 자체로는 둘 다 막을 수 없다.**

      1. 같은 달 칸이 두 번 생기는 것. 화면 두 개를 동시에 열면 양쪽이 "없네"
         라고 보고 각각 만든다 — 그러면 그 달 기록이 두 칸으로 갈린다.
      2. **사람이 일부러 지운 칸을 되살리는 것.** 칸만 보고 판단하면 지운 다음
         요청에서 "없으니 만들자" 가 그대로 다시 돈다. 지운 사람 눈에는 지워지지
         않는 칸이다.

    그래서 칸이 아니라 **만들었다는 사실**을 남긴다. 지워도 이 줄은 남으므로
    되살아나지 않고, `(target, scope, month)` 에 유일 색인이 걸려 있어 동시에
    들어온 요청 중 하나만 성공한다(나머지는 IntegrityError 로 조용히 물러난다).

    예약 실행 장치(크론·워커)를 새로 들이지 않는다. 이 앱은 이미 주간 업무를
    같은 방식으로 채운다 — 화면을 열 때 그 주 것이 없으면 만든다
    (`services/weekly.py` 의 `fill_week`).
    """

    __tablename__ = "monthly_column_runs"
    __table_args__ = (
        UniqueConstraint("target", "scope", "month",
                         name="uq_monthly_column_runs_target_scope_month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 어느 표인가. consulting = 투자컨설턴트 · contact = 투자사 관리 현황 ·
    # revenue_year = IR 기업 연도별 매출 옮겨 적기(해마다 한 번 — `month` 에 해,
    # `services/revenue_years.roll_over`)
    target: Mapped[str] = mapped_column(String)
    # 그 표 안에서 칸이 갈리는 단위. 투자컨설턴트는 **사람마다·탭마다**라
    # `"3:스타트업"`, 투자사 관리 현황은 **명단마다**라 명단 이름 그대로다.
    scope: Mapped[str] = mapped_column(String)
    month: Mapped[str] = mapped_column(String)          # "2026-08"
    # 무엇을 만들었는지. 되짚어 볼 때 칸이 이미 지워졌을 수 있어 이름을 남긴다.
    labels: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class IrRequest(TimestampMixin, Base):
    """투자사가 "이 기업 IR 자료 주세요" 한 건.

    딜소개를 보내면 여기서 답이 온다. 요청을 받고 자료를 보내기까지가 이 화면의 일이다.
    받은 것을 놓치면 그 회차에서 가장 뜨거운 반응을 흘려보내는 셈이라,
    **열린 요청**이 먼저 보여야 한다.

    기업은 우리 DB 에 없을 수도 있다(투자사가 다른 이름으로 부르거나, 아직
    등록 안 된 기업). 그래서 `company_id` 는 비워 둘 수 있고 이름은 늘 남긴다.
    """

    __tablename__ = "ir_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    contact_id: Mapped[int] = mapped_column(ForeignKey("vc_contacts.id"))
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("ir_companies.id"),
                                                      nullable=True)
    company_name: Mapped[str] = mapped_column(String)      # 요청받은 그대로
    requested_at: Mapped[str] = mapped_column(String)      # YYYY-MM-DD
    # open(요청받음) | delivered(자료 전달함) | dropped(보내지 않기로 함)
    status: Mapped[str] = mapped_column(String, default="open")
    delivered_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 전달한 **시각**(`HH:MM`, 0137) — 날짜는 위 `delivered_at`. 미팅의
    # `scheduled_at` · `scheduled_time` 과 같은 짝이다. 업무 보고 상태 칸이
    # `IR 자료 전달 완료 · 날짜 시각` 으로 읽는다(`report.request_status_note`).
    # 그 전에 전달된 줄과 지난 날짜로 적힌 줄은 몇 시였는지 모르므로 비어 있다.
    delivered_time: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Meeting(TimestampMixin, Base):
    """투자사 미팅 한 건.

    미팅이 잡히면 그날까지 챙겨야 하고, 끝나면 **열흘 뒤 결과를 물어야** 한다.
    그 열흘을 사람이 기억하는 대신 여기 적어 둔다.
    """

    __tablename__ = "meetings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    contact_id: Mapped[int] = mapped_column(ForeignKey("vc_contacts.id"))
    company_id: Mapped[Optional[int]] = mapped_column(ForeignKey("ir_companies.id"),
                                                      nullable=True)
    company_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    scheduled_at: Mapped[str] = mapped_column(String)      # YYYY-MM-DD
    # 몇 시 미팅인지. **날짜와 같은 칸에 붙이지 않는다** — 이 값을 날짜 문자열로
    # 견주는 곳이 여럿이고(업무 보고의 월간 집계가 `scheduled_at <= 월말` 로
    # 자른다, 오늘 미팅은 `== 오늘`), 뒤에 `T14:00` 이 붙는 순간 그 달 마지막
    # 날의 미팅이 통째로 빠지고 오늘 미팅이 하나도 안 잡힌다.
    #
    # 비어 있을 수 있다. 날짜만 아는 단계가 실제로 있고(“다음 주 화요일쯤”),
    # 필수로 만들면 그 단계를 기록할 수 없다. 이미 들어 있는 미팅도 시각을
    # 모르므로 **비운 채로 둔다 — 지어내지 않는다.**
    #
    # 벽시계 시각(`HH:MM`)이다. `clock.py` 가 다루는 '적힌 순간'(오프셋이 붙는
    # 값)과는 다르다 — 사람이 약속한 시각이라 서버가 언제 적었는지와 무관하다.
    scheduled_time: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # HH:MM
    kind: Mapped[str] = mapped_column(String, default="first")   # first | second | etc
    # **대면인가 화상인가.** 캘린더 제목 앞머리의 세 번째 자리가 이 값이다.
    #
    # 비어 있을 수 있다 — **NOT NULL 로 두지 않는다.** 이 칸이 생기기 전에
    # 잡힌 미팅이 수백 건이고, 둘 중 하나를 기본값으로 채우면 아무도 고르지
    # 않은 미팅이 `대면` 으로 적히다가 그 날 아무도 안 나타난다. 빈칸이 곧
    # `안 정함` 이고, 제목에서는 그 자리가 통째로 빠진다.
    # 같은 모양의 칸이 이미 있다 — `IrCompany.contract_received`.
    meet_mode: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # in_person | video
    # **어디서 만나나**(0140). 기본은 투자사 쪽이다 — 캘린더 장소가 담당자 주소
    # (없으면 같은 투자사 다른 줄의 주소)가 된다. 가끔 스타트업 쪽에서 만나는
    # 날이 있어 체크 하나로 고르고, 그 주소는 `place` 에 사람이 적는다 — IR 기업
    # 현황에는 기업 주소 칸이 없다(`region` 은 시·군까지라 찾아갈 자리가 못 된다).
    at_startup: Mapped[int] = mapped_column(Integer, default=0)
    place: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # scheduled(예정) | done(완료) | canceled(취소)
    status: Mapped[str] = mapped_column(String, default="scheduled")
    done_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 미팅 결과 — pass(투자 의사 없음) | hold(투자 보류) | investing(투자 검토 진행)
    #   | reviewing(검토 중 — 예전 값, 이제 안 고른다). 이름은 `pipeline.OUTCOMES`.
    outcome: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 미팅 뒤 결과를 물어볼 날. 완료 처리하면 자동으로 잡힌다.
    followup_due: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    followup_done: Mapped[int] = mapped_column(Integer, default=0)
    # 결과는 `outcome` 한 칸(진행/보류/거절)뿐이라 **왜 그런지**가 남지 않는다.
    # 다음 회차에 이 투자사를 어떻게 대할지는 거기서 나온다.
    #
    # 둘을 나눈다 — 미팅 자리에서 들은 것과 열흘 뒤 전화로 들은 것은 다른
    # 시점의 이야기라, 한 칸에 섞으면 언제 들은 말인지 알 수 없다.
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    followup_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    followup_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class WeeklyRoutine(TimestampMixin, Base):
    """매주 되풀이하는 업무. 요일이 오면 그 주 목록에 저절로 생긴다.

    시트에는 목록 아래에 규칙이 글로 적혀 있었다("* 이메일 발송 — 매주 화요일,
    목요일"). 사람이 그걸 읽고 매주 손으로 옮겨 적다 보니 빠지는 주가 생겼다.
    """

    __tablename__ = "weekly_routines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    category: Mapped[str] = mapped_column(String)          # 항목
    title: Mapped[str] = mapped_column(Text)               # 세부업무
    weekdays: Mapped[str] = mapped_column(String, default="")   # "0,2" = 월,수
    # 달의 몇째 주에 하는가 — `"1,3"` 이면 1주차·3주차(격주).
    #
    # **`ScheduleRule.nth_weeks` 와 같은 모양이다.** 회차일이 "매월 첫째·셋째
    # 수요일" 인 것과 같은 결의 값이라, 담는 모양을 새로 만들 이유가 없다.
    # 주차를 세는 규칙도 하나뿐이다 — `sheet_import.week_of_month`(**1~7일이
    # 1주차**). 두 번째 규칙을 만들면 같은 날이 화면마다 3주차·4주차로 갈린다.
    #
    # **비어 있으면 매주다.** 이 칸이 생기기 전의 규칙 전부가 그 상태로 남고,
    # 지금까지처럼 매주 돈다.
    nth_weeks: Mapped[Optional[str]] = mapped_column(String, nullable=True)    # "1,3"
    # 언제 하는 일인지 — 시트에 "화요일 오전" 처럼 시간대까지 적혀 있었다.
    # 비어 있으면 하루 중 아무 때나(예: 이메일 정리).
    time_of_day: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # am | pm
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[int] = mapped_column(Integer, default=1)


class OneLinerBackup(TimestampMixin, Base):
    """[전체 자동조합] 을 되돌릴 버퍼 — 묶음 하나가 '한 번 누른 것'이다(0052).

    **`IrCompany.desc_backup` 과 다른 것이다.** 그쪽은 0051 이 두 칸을 합치기
    직전에 딱 한 번 찍어 둔 스냅숏이라 덮으면 영영 사라진다. 이쪽은 누를
    때마다 쌓였다가 되돌리면 없어지는 버퍼다.

    칸 하나로 두지 않고 표로 둔 이유는 **묶음**이다. [되돌리기] 는 방금 누른
    그 묶음만 되돌려야 하는데, 기업마다 칸 하나로는 두 번째 적용이 첫 번째의
    흔적을 덮어써서 어느 줄이 어느 묶음이었는지 남지 않는다.
    """

    __tablename__ = "one_liner_backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 일괄 적용 한 번 = 한 묶음. `max(batch)+1` 로 매긴다.
    batch: Mapped[int] = mapped_column(Integer, index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("ir_companies.id"))
    # **NULL 이면 그때 비어 있었다**는 뜻이다 — `''` 와 구분한다.
    previous: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 우리가 써 넣은 값. 되돌릴 때 **그 뒤에 사람이 또 고쳤는가**를 이 값과
    # 맞춰 본다. 다르면 그 줄은 건드리지 않는다(0051 의 downgrade 와 같은 방식).
    applied: Mapped[str] = mapped_column(Text)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"),
                                                   nullable=True)


class WeeklyTask(TimestampMixin, Base):
    """주간 업무 한 줄 — 항목 · 세부업무 · 일시 · 상태.

    시트의 체크리스트를 그대로 옮긴다. 손으로 적던 것이라 **고칠 수 있어야** 한다.
    시스템이 아는 일(후속 발송·IR 요청 등)은 여기 넣지 않고 화면에서 따로 보여준다 —
    같은 것을 두 곳에 적으면 어긋난다.
    """

    __tablename__ = "weekly_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    week_start: Mapped[str] = mapped_column(String)        # 그 주 월요일 (YYYY-MM-DD)
    category: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    due_date: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # todo(예정) | doing(진행중) | done(완료)
    status: Mapped[str] = mapped_column(String, default="todo")
    position: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 반복 업무에서 생긴 줄이면 그 규칙. 어디서 온 줄인지 보여 주려고 남긴다 —
    # **같은 주에 두 번 만들지 않는 판정은 이 칸이 아니라 `WeeklyRoutineRun`**
    # 이 한다(그 표의 설명 참고).
    routine_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("weekly_routines.id"), nullable=True)


class WeeklyRoutineRun(TimestampMixin, Base):
    """반복 업무를 **그 주에 한 번 만들었다**는 표시.

    지운 항목이 되살아나던 자리
    ---------------------------
    주간 업무 줄은 모두 [삭제] 로 지울 수 있다. 그런데 반복 업무에서 생긴 줄을
    지우고 `/todo` 로 돌아오면 **그 자리에 다시 서 있었다.** 화면을 열 때 도는
    `fill_week`(`services/weekly.py`)가 "이 규칙 줄이 이번 주에 있나" 를 **지금
    남아 있는 `WeeklyTask.routine_id`** 로만 봤기 때문이다 — 지우면 그 자취까지
    사라져 없는 것이 되고, 곧바로 "없으니 만들자" 가 그대로 다시 돈다.
    지운 사람 눈에는 지워지지 않는 줄이다.

    `MonthlyColumnRun`(0041) 이 이미 같은 문제를 같은 방식으로 풀었다. **줄이
    아니라 만들었다는 사실을 남긴다.** 지워도 이 표시는 남으므로 되살아나지
    않는다.

    한 번 더 얻는 것
    ----------------
    `(user_id, week_start, routine_id)` 에 유일 색인이 걸려 있어, 화면 두 개를
    같은 순간에 열어도 **한쪽만 줄을 넣는 데 성공한다**(나머지는 IntegrityError
    로 조용히 물러난다). 세어 보고 넣는 방식은 두 요청이 같은 순간에 세면 둘 다
    통과한다 — 지금까지는 같은 반복 업무가 한 주에 두 줄로 앉을 수 있었다.

    왜 `WeeklyTask` 에 '지웠음' 칸을 붙이지 않았나
    ---------------------------------------------
    지운 줄을 숨긴 채 남겨 두는 길도 있었다. 그러면 이 표를 읽는 모든 자리
    (`task_rows` · `carry_over_candidates` · `carry_over` · 다음 `position`)가
    전부 "지운 것은 빼고" 를 따로 기억해야 하고, 한 곳만 잊으면 지운 줄이 거기서
    다시 보인다. 사람이 직접 만든 줄까지 안 지워지는 것도 이상하다 — 지우기는
    지우기여야 한다.
    """

    __tablename__ = "weekly_routine_runs"
    __table_args__ = (
        UniqueConstraint("user_id", "week_start", "routine_id",
                         name="uq_weekly_routine_runs_user_week_routine"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    week_start: Mapped[str] = mapped_column(String)        # 그 주 월요일 (YYYY-MM-DD)
    routine_id: Mapped[int] = mapped_column(ForeignKey("weekly_routines.id"))


class SmsNotice(TimestampMixin, Base):
    """**팀원에게 문자로 알렸다는 표시.** 하루·한 사람·한 종류에 한 줄이다.

    **지금은 아무도 쓰지 않는다.** 문자 발송(솔라피)은 2026-11-01 앱에서 걷었고
    (사용자 결정 — 결과 문의 · 계약서 수신 확인은 카톡 자동화로 옮겼다), 표와 이
    모델은 마이그레이션 없이 그대로 둔다(운영 0줄). 아래는 그때의 설명이다.

    왜 줄을 남기나
    --------------
    알림을 보내는 실은 30분마다 깨어난다(`services/followup_sms.py`). 깰 때마다
    "오늘 물어볼 미팅이 있나" 만 보고 보내면 **하루에 스무 통이 간다.** 그래서
    보냈다는 사실을 남기고, `(kind, day, user_id)` 에 유일 색인을 걸어 그날의
    자리를 하나만 잡게 한다 — `monthly_column_runs`(0041) 가 같은 이유로 있다.

    미팅 쪽에 `문자 보냄` 칸을 붙이지 않은 이유
    ------------------------------------------
    한 통에 여러 건이 실린다(`홍길동님(가나벤처스) 외 2건`). 미팅마다 표시하면
    한 통이 세 칸을 건드리고, 그 사이에 미팅이 하나 더 완료되면 **같은 날 두
    번째 문자**가 나간다. 보낸 단위(사람·날)로 남겨야 보낸 횟수와 맞는다.

    왜 보내기 **전에** 줄을 넣나
    ----------------------------
    성공한 뒤에 남기면, 업체가 받아 놓고 응답만 실패했을 때 다음에 깨어나 또
    보낸다 — 문자는 돈이 나가고, 받는 사람 폰은 30분마다 울린다. 그래서 줄을
    먼저 넣어 그날을 잡고(`sending`), 결과가 오면 그 줄을 고친다. **하루 한 번,
    성공이든 실패든.** 실패한 날은 다음 날 다시 간다 — 결과 문의는 그때까지
    그대로 밀려 있다(`followup_due_now` 는 `물어볼 날 <= 오늘`).

    번호도 문구도 여기 적지 않는다
    ------------------------------
    누구에게 갔는지는 `user_id` 로 충분하다. 번호를 한 번 더 적어 두면 지울 곳이
    한 곳 늘어날 뿐이다.
    """

    __tablename__ = "sms_notices"
    __table_args__ = (
        UniqueConstraint("kind", "day", "user_id",
                         name="uq_sms_notices_kind_day_user"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 무슨 알림인가. 지금은 `meeting_followup`(미팅 결과 문의) 하나다.
    kind: Mapped[str] = mapped_column(String)
    day: Mapped[str] = mapped_column(String)                   # YYYY-MM-DD
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # 그 문자에 몇 건이 실렸는가. 화면이 "3건 알림" 으로 되짚는다.
    count: Mapped[int] = mapped_column(Integer, default=0)
    # sending(자리를 잡았다) | sent(업체가 접수했다) | failed(못 보냈다)
    #
    # `sending` 인 채로 남는 줄이 있을 수 있다 — 보내는 중에 컨테이너가 내려간
    # 경우다. 그것도 **보이는 편이 낫다**: 조용히 지우면 그날 문자가 안 간 것을
    # 아무도 모른다.
    status: Mapped[str] = mapped_column(String, default="sending")
    # 왜 못 보냈나. 화면에 그대로 보여 준다 — 조용히 삼키지 않는다.
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sent_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class AutoSendSetting(TimestampMixin, Base):
    """**결과 문의 대기 목록을 때맞춰 세워 둘지**를 정하는 줄. 종류마다 하나다.

    #31 에서 그 엔진(`meeting_review`)과 스타트업 매월 30일 자동을 걷었다 — 결과
    문의는 A7, 매월은 A5 하나다. 지금 읽히는 것은 스타트업 월간 발송 메뉴
    (`startup_ir` 줄)의 켜짐 · 계정뿐이고, 나머지 줄 · 칸은 이력으로 남는다.

    켜 두면 물어볼 때가 된 건을 모아 발송 목록이 저절로 선다. **보내는 것은
    사람이다** — 목록은 `draft` 로 서고, 그 계정이 진행 화면에서 [발송 시작] 을
    눌러야 나간다(`services/auto_send.py` 머리말).

    담는 것은 넷이다: 켜기/끄기 · **어느 계정 것으로 세우는가** · 언제 세우는가 ·
    하루 몇 건까지. **기본은 꺼짐**이고, 줄이 아예 없는 것도 꺼짐이다 — 아무것도
    안 넣으면 아무 일도 일어나지 않는다(메일·문자 설정이 그렇다).

    ## 왜 계정 칸(`users.can_…`)이 아니라 이 줄인가

    이 저장소는 비슷한 것을 두 번 계정 칸으로 풀었다(`can_view_consulting` ·
    `can_auto_attach_ir`). 그 둘은 **여러 사람에게 저마다 열어 주는 권한**이라
    계정마다 켜는 칸이 맞았다.

    여기는 다르다. 목록은 팀 전체에서 **한 계정 것으로만** 서고, 그 계정이
    누구인지는 이 기능의 설정값 그 자체다. 계정 칸으로 두면 "켜짐인 계정"과
    "이 기능이 쓰는 계정"이 두 벌이 되어, 둘이 갈리는 날 누구 카톡에서 나갈지
    아무도 확신할 수 없다. 한 줄에 함께 둔다.

    ## 종류마다 한 줄인 이유

    지금 서 있는 종류는 미팅 후기(`meeting_review`) 하나다. 월말 기업 리마인드도
    같은 방식으로 세울 수 있어, 그때는 **줄 하나만 더 서면 된다** — 표도 실도
    화면도 그대로다(`services/auto_send.py` 머리말에 무엇을 더하면 되는지
    적어 두었다).
    """

    __tablename__ = "auto_send_settings"
    __table_args__ = (
        UniqueConstraint("kind", name="uq_auto_send_settings_kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 어느 설정인가 — `startup_ir`(스타트업 월간 발송 메뉴 · `services/startup_send`)
    #: 와 옛 `meeting_review`(#31 에서 걷은 결과 문의 대기 목록 — 이력으로 남는다).
    kind: Mapped[str] = mapped_column(String)
    #: **기본은 꺼짐.** 줄이 아예 없는 것도 꺼짐이다.
    enabled: Mapped[int] = mapped_column(Integer, default=0)
    #: **어느 계정 것으로 세우는가.** 회차가 이 계정 것으로 서고, 그 계정의 기기
    #: 토큰으로만 내려간다(`routers/agent_api.py: poll`). 누르는 것도 그 계정이다.
    #: 비어 있으면 꺼짐과 같다 — 세워 줄 곳이 없으면 아무것도 못 한다.
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"),
                                                   nullable=True)
    #: 몇 시부터 몇 시까지 목록을 세우는가(그 날의 지역 시각). 세운 뒤 사람이
    #: 곧바로 눌러 보내는 자리라, 받는 쪽(**투자사**)의 업무시간 안이어야 한다.
    #: 고를 수 있는 폭 자체를 코드가 좁혀 둔다
    #: (`auto_send.EARLIEST_HOUR`~`LATEST_HOUR`).
    from_hour: Mapped[int] = mapped_column(Integer, default=10)
    until_hour: Mapped[int] = mapped_column(Integer, default=17)
    #: **하루에 몇 건까지 세우는가.** 회당이 아니라 하루다 — 옛 결과 문의 대기
    #: 목록의 실이 30분마다 깨어났다(#31 에서 걷어 지금은 읽는 코드가 없다).
    max_per_day: Mapped[int] = mapped_column(Integer, default=10)
    #: **옛 매월 30일 자동 예약**의 두 칸 — 스타트업 월간 발송(`startup_ir`) 줄만
    #: 썼다. #31 에서 그 자동을 걷어 **읽는 코드가 없다**(매월은 2단계 자동화 A5
    #: 하나 — `services/startup_monthly.py` 머리말). 칸과 값은 이력으로 남긴다 —
    #: 이주(0105)가 `monthly_auto` 를 0 으로 내리고 그 설정으로 A5 줄을 세웠다.
    monthly_auto: Mapped[int] = mapped_column(Integer, default=0,
                                              server_default="0")
    monthly_time: Mapped[str] = mapped_column(String, default="17:00",
                                              server_default="17:00")


class AutoSendRun(TimestampMixin, Base):
    """**대기 목록에 세웠다는 표시.** 한 건에 한 줄, 영구히 남는다.

    ## 왜 줄을 남기나 — 두 번 세우면 두 번 나간다

    `SmsNotice` 와 같은 자리, 같은 이유다. 다만 열쇠가 다르다.

    문자는 `(종류, 날, 사람)` 이었다. 하루 한 통이면 되는 알림이라 그렇다.
    여기는 **미팅 한 건에 카톡 한 통**이고, 그 미팅은 담당자가 결과를 적기 전까지
    `due_followups` 에 계속 남는다(`pipeline.followup_due_now` 는 `물어볼 날 <=
    오늘`). 날짜를 열쇠에 넣으면 **다음 날 또 선다** — 실투자사에게 같은 문구가
    매일 갈 목록이 매일 만들어진다는 뜻이다. 그래서 `(kind, ref_id)` 하나로 잡고,
    그 자리는 영원히 비지 않는다.

    `ref_id` 는 그 종류가 가리키는 대상의 id 다. 미팅 후기는 `meetings.id`,
    나중에 설 월말 리마인드는 그 달의 기업 줄이 된다.

    ## 왜 목록을 만들기 **전에** 넣나

    만든 뒤에 남기면, 목록은 섰는데 그 줄을 못 쓴 사이에 실이 다시 깨어나
    **한 벌 더** 세운다. 같은 사람에게 두 통이 실린 회차가 둘 서고, 사람이 둘 다
    누르면 두 번 간다. 그래서 먼저 자리를 잡고(`claimed`), 목록이 서면 그 줄을
    고친다(`ready`).

    목록을 못 세운 줄은 `failed` 로 남고 **다시 시도하지 않는다.** 조용히
    되풀이하는 것보다, 사람이 화면에서 그 사유를 보고 손으로 보내는 편이
    안전하다 — 그 건은 결과 문의 목록에 그대로 남아 있다.

    ## `sent` 를 두지 않는 이유

    이 표는 **두 번 세우지 않으려고** 있는 것이다. 실제로 나갔는지는 `send_items`
    가 안다 — 여기에 `sent` 를 두면 발송기가 꺼져 있어 한 통도 안 나간 회차를
    화면이 `보냄` 이라고 말한다(`deal_queue` 가 같은 이유로 `시작함` 이라고만
    적는다).

    ## 미팅 표에 칸을 붙이지 않은 이유

    `meetings.followup_done` 은 **물어보고 답을 들었다**는 뜻이다(무엇을 들었는지
    `followup_note` 에 적는다). 여기서 그 칸을 켜면 목록에서 사라져 아무도 답을
    적지 않는다.
    """

    __tablename__ = "auto_send_runs"
    __table_args__ = (
        UniqueConstraint("kind", "ref_id", name="uq_auto_send_runs_kind_ref"),
        # 그날의 회차 자리를 이 두 칸으로 훑는다(`automation_runner.today_items` ·
        # `status_of`).
        Index("ix_auto_send_runs_kind_day", "kind", "day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String)
    #: 무엇 한 건인가. 미팅 후기는 `meetings.id`.
    ref_id: Mapped[int] = mapped_column(Integer)
    #: 어느 계정 것으로 세웠나(그때의 설정값). 나중에 계정을 바꿔도 이 줄은
    #: 그날 누구 것으로 섰는지를 그대로 들고 있어야 한다.
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    #: 하루 상한을 세는 열쇠. `YYYY-MM-DD`.
    day: Mapped[str] = mapped_column(String)
    #: 어느 발송 회차가 되었나. 화면이 `/jobs/{id}` 로 데려간다 — 누르기 전에
    #: **누구에게 어느 방으로 갈지** 사람이 봐야 하고, 누른 뒤에는 어디까지
    #: 갔는지를 그 화면이 이어서 말한다.
    job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("send_jobs.id"),
                                                  nullable=True)
    #: claimed(자리를 잡았다) | ready(목록이 섰다) | failed(못 세웠다).
    #: 값은 `services/auto_send.py` 의 `STATUS_*` 한 곳에서 온다.
    status: Mapped[str] = mapped_column(String, default="claimed")
    #: 왜 못 세웠나. 조용히 삼키지 않는다.
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class EditLog(Base):
    """**남의 것 · 공용 자료를 고치면 여기 한 줄이 남는다.**

    두 가지를 한 곳에 묶는다.

    * 남의 것을 고쳤을 때 — 곧 팀원이 서로의 명단을 고칠 수 있게 된다. 그 순간
      `이거 누가 바꿨지?` 가 반드시 생기고, 이 명단은 **발송 대상**이라 잘못
      바뀐 채로 지나가면 그대로 오발송이다.
    * 공용 화면을 고쳤을 때 — IR 기업 현황 · 딜 소싱 · 딜 제안 문구처럼 주인이
      없는 자료는 누가 고쳐도 팀 전체에 그대로 보인다.

    **자기 것만 고친 것은 남지 않는다.** 남기면 하루에 수백 줄이 쌓여 아무도
    안 본다 — 볼 수 있는 로그여야 쓸모가 있다. 판정은 `services/edit_log.py`
    한 곳에서 한다.

    `TimestampMixin` 을 쓰지 않는다. 이 표는 고쳐지지 않는 기록이라
    `updated_at` 이 뜻을 갖지 않고, 언제인지는 `at` 하나로 충분하다.
    """

    __tablename__ = "edit_logs"
    __table_args__ = (
        # 화면은 늘 최신순으로 읽는다.
        Index("ix_edit_logs_at", "at"),
        # `이 줄이 그동안 어떻게 바뀌었나` — 한 줄의 이력을 모을 때.
        Index("ix_edit_logs_row", "table_name", "row_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 언제. `2026-09-10T14:00:00+09:00` (이 저장소의 모든 시각과 같은 모양).
    at: Mapped[str] = mapped_column(String, default=_now_iso)
    #: 누가. 계정은 지우지 않고 정지시키므로(`deactivate_member`) 이름을 따로
    #: 베껴 두지 않는다 — 화면에서 이어 붙인다.
    actor_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    #: **누구 것이 바뀌었나.** 주인 없는 공용 자료는 비어 있다. 나중에 `내 것이
    #: 바뀐 것만` 을 걸러 보여 줄 때 쓰는 칸이다.
    target_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"),
                                                          nullable=True)
    #: `others`(남의 것) | `shared`(공용). 자기 것은 애초에 남지 않는다.
    scope: Mapped[str] = mapped_column(String)
    #: `create` | `update` | `delete`.
    action: Mapped[str] = mapped_column(String)
    #: 어느 표의 몇 번 줄인가. 화면 이름이 아니라 표 이름을 적는다 — 화면
    #: 이름은 바뀌지만(`ui.MENU`) 표 이름은 이주 없이는 안 바뀐다.
    table_name: Mapped[str] = mapped_column(String)
    row_id: Mapped[int] = mapped_column(Integer)
    #: 어느 화면의 줄인가 — 그때의 화면 이름을 **베껴 둔다.** 메뉴 이름이
    #: 바뀌어도 그날 사람이 본 화면 이름으로 읽혀야 한다.
    screen: Mapped[str] = mapped_column(String, default="")
    #: 그 줄이 무엇인가(기업 이름 · 명단 이름 …). 없으면 `vc_contacts 418`
    #: 이라고만 남아 사람이 읽을 수가 없다.
    row_label: Mapped[str] = mapped_column(String, default="")
    #: 어느 주소를 눌러 일어난 일인가. 같은 표를 여러 화면이 고치므로
    #: (참고 자료가 그렇다) 어디서 눌렀는지가 따로 필요하다.
    method: Mapped[str] = mapped_column(String, default="")
    path: Mapped[str] = mapped_column(String, default="")
    #: 무엇이 어떻게 바뀌었나. `[{"field": …, "before": …, "after": …}]` 또는
    #: 값을 남기지 않는 칸이면 `[{"field": …, "changed": true}]`.
    #: **무엇을 남기고 무엇을 `바뀜` 으로만 둘지는 허용 목록 한 곳**에서
    #: 정한다(`services/edit_log.VALUE_FIELDS`). 목록에 없는 칸의 값은 절대
    #: 실리지 않는다 — 비밀번호·토큰이 여기 쌓이지 않게 하는 것이 그 방식의
    #: 첫째 이유다.
    changes_json: Mapped[str] = mapped_column(Text, default="[]")


class Notice(TimestampMixin, Base):
    """**이번에 무엇이 바뀌었는지** 팀에게 알리는 한 장. 관리자가 손으로 적는다.

    왜 있는가
    ---------
    화면을 여덟 군데 고쳐 놓아도 **팀이 모르면 없는 것과 같다.** 지금까지는
    고친 사람이 카톡방에 따로 적었고, 그 방을 안 보는 사람에게는 닿지 않았다.
    닿아야 하는 자리는 그 사람이 **반드시 지나는 곳**, 곧 로그인한 뒤 열리는
    화면이다.

    **자료가 바뀐 일(`EditLog`)과 다른 표다.** 저쪽은 기계가 flush 마다 남기는
    기록이라 하루에 수백 줄이 쌓이고 관리자만 본다(`/team/edit-log`). 이쪽은
    사람이 한 달에 몇 번 적는 글이고 팀 전체가 본다. 둘을 한 표에 묶으면
    "누가 무슨 기업 줄의 어느 칸을 고쳤다" 가 전원의 화면에 뜬다 — 그건 공지가
    아니라 남의 근무 기록이다.

    누가 적는가
    -----------
    관리자만(`/team` 의 공지 판). 코드가 만들어 내지 않는다 — 기계가 뽑은
    변경 목록은 `수정 로그` 가 이미 하고 있고, **사람에게 읽히는 말**로
    옮기는 일은 사람이 해야 한다.

    끄는 길
    -------
    `is_active` 를 내리면 그 순간 아무에게도 안 뜬다. 줄을 지우지 않는 것은,
    지우면 누가 무엇을 언제 알렸는지가 통째로 사라지기 때문이다 — 이 앱이
    계정을 지우지 않고 정지시키는 것과 같은 판단이다(`User.is_active`).

    한 번 본 것은 다시 안 뜬다
    --------------------------
    본 사람은 옆 표(`NoticeRead`)에 한 줄로 남는다. **띄운 것만으로는 안 남고**
    [확인] 을 눌러야 남는다 — 스쳐 지나간 것을 읽은 것으로 세면, 그 공지는
    아무도 안 읽은 채로 영영 사라진다.
    """

    __tablename__ = "notices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 한 줄 제목. 이것만 읽고 닫는 사람이 대부분이라 여기에 알맹이가 있어야 한다.
    title: Mapped[str] = mapped_column(String)
    #: 본문(여러 줄). 비어 있어도 된다 — 제목 한 줄이면 되는 공지가 많다.
    body: Mapped[str] = mapped_column(Text, default="")
    #: 띄우고 있는가. 0 이면 아무에게도 안 뜬다(`끄는 길`).
    is_active: Mapped[int] = mapped_column(Integer, default=1)
    #: 누가 올렸나. 화면에 이름을 적어 준다 — 누가 알린 것인지 모르면
    #: 되물을 자리가 없다. 계정은 지우지 않고 정지시키므로 이름을 따로
    #: 베껴 두지 않는다(`EditLog.actor_user_id` 와 같은 판단).
    author_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))


class NoticeRead(Base):
    """**이 사람이 이 공지를 봤다**는 표시 한 줄.

    왜 따로 표인가 — 공지 한 장을 사람 수만큼이 읽으므로 `notices` 쪽에 담을
    자리가 없다. `(notice_id, user_id)` 에 유일 색인을 걸어 두 번 눌러도 줄이
    하나다(`SmsNotice` 가 `(kind, day, user_id)` 로 그날 자리를 하나만 잡는
    것과 같은 방식이다 — 열쇠만 다르다).

    `TimestampMixin` 을 쓰지 않는다. 이 줄은 고쳐지지 않아 `updated_at` 이
    뜻을 갖지 않고, 언제인지는 `at` 하나로 충분하다(`EditLog` 와 같다).
    """

    __tablename__ = "notice_reads"
    __table_args__ = (
        UniqueConstraint("notice_id", "user_id", name="uq_notice_reads_notice_user"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    notice_id: Mapped[int] = mapped_column(ForeignKey("notices.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    #: 언제 확인했나. 관리자 화면에서 `몇 명이 봤나` 를 세는 근거다.
    at: Mapped[str] = mapped_column(String, default=_now_iso)


class Automation(TimestampMixin, Base):
    """**자동화 하나의 스위치** — 켜짐/꺼짐 · 보내는 계정 · 시험 모드 · 시험방.

    2단계 자동화(미팅 후 문의 · 미팅 요청 · 소싱 리마인드 · 채널방 · 스타트업
    월간)는 **사람 확인 없이** 나간다. 그래서 켜기 전에 시험할 길이 있어야 하고,
    시험이 실제 상대에게 새어 나가면 안 된다. 그 둘을 한 줄에 담는다.

    ## 시험 모드 (`test_mode`)  ★ 기본은 켜짐

    시험 모드에서는 자동화가 보낼 **모든 한 통**이 원래 방이 아니라 이 줄의
    시험방(`test_room`)으로 간다. 글 맨 앞에 `[시험] 원래 받을 방: …` 이 붙어
    시험하는 사람이 **어디로 갈 뻔했는지**를 본다(`services/automation.route`).
    회차는 `test_send` 종류로 선다 — 이 종류는 실적·후속·이력 어디에도 안
    잡힌다(`models.TEST_SEND_KIND`). 새 시험 장치를 만들지 않고 그 종류를
    그대로 쓴다.

    ## 왜 `auto_send_settings` 에 칸을 더하지 않았나

    그 표의 `meeting_review` 줄은 **사람이 [발송 시작] 을 누르는** 대기 목록
    준비이고, 운영에서 이미 켜져 있다. 같은 줄을 쓰면 이 판이 배포되는 순간
    "누르면 나간다" 가 "저절로 나간다" 로 바뀐다. 새 자동화는 **전부 꺼진 채로**
    시작해야 해서 따로 둔다.

    ## 보내는 계정 (`user_id`)

    비어 있으면 **기본 보내는 계정**이다(`automation.default_sender_id` —
    스타트업 월간 발송을 보내는 그 계정). 회차가 그 계정 것으로 서므로 그
    계정 PC 의 발송기만 집어간다(`routers/agent_api.poll` 은 회차 주인의 기기
    토큰에만 내준다). 다른 팀원의 발송은 이 줄과 아무 상관이 없다.
    """

    __tablename__ = "automations"
    __table_args__ = (
        UniqueConstraint("key", name="uq_automations_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 어느 자동화인가 — `services/automation.KEYS` 가 아는 값만 온다.
    key: Mapped[str] = mapped_column(String)
    #: **기본은 꺼짐.** 줄이 없는 것도 꺼짐이다.
    enabled: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    #: 보내는 계정. 비어 있으면 기본 보내는 계정.
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"),
                                                   nullable=True)
    #: **기본은 켜짐.** 끄는 순간부터 진짜 방으로 나간다.
    test_mode: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    #: 시험 모드에서 모든 한 통이 가는 방(보내는 계정 카톡의 방 제목).
    test_room: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 자동화마다 다른 값(며칠 뒤 · 몇 시 · 그룹 · 채널방 목록 …) — JSON.
    #: 무엇이 들어가는지는 그 자동화의 모듈이 안다(`DEFAULTS`).
    params: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class AutomationSend(TimestampMixin, Base):
    """**자동화가 이 대상에게 보냈다**는 표시 — 한 대상에 한 줄, 영구히 남는다.

    `AutoSendRun` 은 **회차**(자동화 × 날·주·달)를 두 번 세우지 않게 하는 줄이다.
    이 표는 그 안의 **대상**을 두 번 보내지 않게 한다 — 미팅 하나에 문의 한 번,
    IR 전달 하나에 미팅 요청 두 번, 기업 하나에 90일에 한 번 채널방.

    ## 열쇠 — `(automation, ref, test)`

    `ref` 는 자동화가 정한다(`meeting:12` · `ask:34:2026-10-01:1` …). `test` 가
    열쇠에 들어가는 까닭: **시험 모드로 보낸 것이 실제 발송을 막으면 안 된다.**
    시험을 마치고 끄는 순간 그 대상들이 진짜로 나가야 한다.

    ## 실제로 나갔는가는 여기 없다

    `AutoSendRun` 과 같은 까닭이다 — 나갔는지는 `send_items` 가 안다(`item_id`).
    채널방 기록(기업마다 마지막으로 채널에 나간 날)도 그 건이 `sent` 인 줄만
    센다.
    """

    __tablename__ = "automation_sends"
    __table_args__ = (
        UniqueConstraint("automation", "ref", "test",
                         name="uq_automation_sends_ref"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 어느 자동화인가(`services/automation.KINDS` 의 열쇠).
    automation: Mapped[str] = mapped_column(String)
    #: 그 자동화 안에서 이 대상을 가리키는 열쇠.
    ref: Mapped[str] = mapped_column(String)
    #: 시험 모드로 보낸 것인가. 시험방으로 갔고 받는 줄을 안 가리킨다.
    test: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    #: 어느 회차의 자리에서 섰나(`auto_send_runs`).
    run_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("auto_send_runs.id"), nullable=True)
    job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("send_jobs.id"),
                                                  nullable=True)
    item_id: Mapped[Optional[int]] = mapped_column(ForeignKey("send_items.id"),
                                                   nullable=True)
    #: **원래 받을 방** — 시험 모드에서도 진짜 방이 남는다(나간 곳은 시험방).
    room: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 받는 줄. 시험 모드에서도 여기는 찬다 — 회차의 발송 건은 안 가리키지만
    #: 무엇을 위한 한 통이었는지는 남아야 한다.
    contact_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    sourcing_contact_id: Mapped[Optional[int]] = mapped_column(Integer,
                                                               nullable=True)
    #: 한 통에 실린 기업(채널방). 한 통에 셋이면 줄도 셋이다.
    company_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


#: 방 확인 잡(`verify_room`)의 `SendJob.topic` — **보내는 계정 카톡 기준의 방
#: 제목**을 찾는 확인이다(`services/sender_rooms.py`). 이 값이면 그 잡의 줄
#: (`VcContact` · 딜 소싱 명단 `SourcingContact`)은 적어 둔 방 제목으로 찾고, 찾은
#: 제목은 그 줄이 아니라 `sender_rooms` 에 담긴다 — 적어 둔 방 이름도 확인 표시도
#: 안 건드린다.
SENDER_ROOM_TOPIC = "sender_room"


class SenderRoom(TimestampMixin, Base):
    """**보내는 계정의 카톡에서 이 담당자 방의 제목.**

    카톡 단톡방 제목은 **사람마다 따로 바꿀 수 있다.** 담당 팀원이 적어 둔 방
    이름(`VcContact.kakao_room_name`)은 그 팀원 카톡의 제목이고, 같은 방이라도
    자동화를 보내는 계정(모든 방에 들어가 있는 한 계정)의 카톡에서는 다른
    제목일 수 있다. 발송기는 제목으로 방을 찾으므로, 그 계정 카톡 기준 제목이
    따로 있어야 한다.

    - 확인 잡이 담당자 주인의 제목으로 찾아 **똑같은 제목이 정확히 하나**면
      저절로 넣는다(`verified=1`).
    - 제목이 다르거나 여럿이면 **후보만** 담고(`candidates`) 사람이 고른다.
    - 자동화가 방을 고를 때: 확인된 제목이 있으면 그것, 없으면 주인의 제목
      (`sender_rooms.room_for`).

    **딜 소싱 명단 줄도 담는다**(0135). 딜 소싱 방 이름은 그 방을 찾아 확정한
    팀원 카톡의 제목이라, 보내는 계정 카톡에서는 다를 수 있다. 한 줄은 투자사
    담당자(`contact_id`)와 딜 소싱 분(`sourcing_contact_id`) 중 **하나만** 가리킨다.
    딜 소싱 분은 찾은 제목이 **하나뿐이면** 그 제목으로 확정된다(사용자 결정
    2026-11-10 — `sender_rooms.apply_result`).

    **아무것도 보내지 않는다** — 확인 잡은 방 제목만 읽는다.
    """

    __tablename__ = "sender_rooms"
    __table_args__ = (
        UniqueConstraint("sender_user_id", "contact_id",
                         name="uq_sender_rooms_pair"),
        UniqueConstraint("sender_user_id", "sourcing_contact_id",
                         name="uq_sender_rooms_sourcing"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sender_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    #: 투자사 담당자 줄. 딜 소싱 분의 줄이면 비어 있다.
    contact_id: Mapped[Optional[int]] = mapped_column(ForeignKey("vc_contacts.id"),
                                                      nullable=True)
    #: 딜 소싱 명단 줄(0135). 투자사 담당자의 줄이면 비어 있다.
    sourcing_contact_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sourcing_contacts.id"), nullable=True)
    #: 보내는 계정 카톡에서의 방 제목(확정된 것). 비어 있으면 주인의 제목을 쓴다.
    room_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 1 이면 `room_name` 이 그 계정 카톡에서 확인된 제목이다.
    verified: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    #: 확인 잡이 찾아 온 제목들(JSON 배열) — 사람이 고를 후보.
    candidates: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 마지막으로 찾아본 시각. 비어 있으면 아직 안 찾아봤다.
    checked_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class SectorTerm(TimestampMixin, Base):
    """**분야 기준 목록**의 한 줄 — 대분류(`parent_id` 가 빈 줄) 또는 소분류.

    IR 기업 현황의 `대분류`·`소분류` 와 투자사의 `선호 투자분야` 가 **같은
    말**을 쓰게 하려는 목록이다(사용자 결정 2026-10-17 — IR 기업 현황의 말이
    기준). 관리자가 `분야 기준 목록` 화면에서 다룬다(`routers/taxonomy.py`).

    **지우지 않는다.** 줄을 지우면 그 이름을 쓰던 값이 어디로 가야 하는지가
    사라진다. 대신 숨기고(`is_hidden`), 합친 줄은 숨긴 채로 **어디로 합쳤는지**
    (`merged_into_id`)를 남긴다 — 정리 화면이 옛 이름(`신약개` · `뷰티`)을 만나면
    그 화살표를 따라 기준 이름으로 바꾼다(`services/taxonomy.Resolver`).

    이름은 적힌 그대로 두고, 같은 말인지는 **가운뎃점·공백·대소문자를 지운
    꼴**로 견준다(`services/taxonomy.norm`).
    """

    __tablename__ = "sector_terms"
    __table_args__ = (
        Index("ix_sector_terms_parent", "parent_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 비어 있으면 대분류, 있으면 그 대분류 아래 소분류.
    parent_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sector_terms.id"), nullable=True)
    name: Mapped[str] = mapped_column(String)
    #: 같은 부모 안에서의 차례(작을수록 위).
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    #: 1 이면 고를 거리에서 빠진다. 값은 그대로다(지우는 것이 아니다).
    is_hidden: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    #: 다른 줄로 **합쳐졌다**면 그 줄. 합친 줄은 늘 숨김이다.
    merged_into_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("sector_terms.id"), nullable=True)


class InvestorFirm(TimestampMixin, Base):
    """투자사 **회사 단위** 값 — `챗GPT 조사 소유펀드`(개선 과제 #1) · `펀드 종류` · `소분류`.

    투자사 관리 현황은 **사람 줄**이다(`VcContact`). 같은 회사의 심사역이
    여럿이면 줄도 여럿인데, 회사가 가진 펀드는 사람마다 다를 수가 없다. 사람
    줄에 칸을 두면 한 줄만 고쳐지고 나머지는 옛 값으로 남는다. 그래서 회사
    하나에 줄 하나를 두고, 사람 줄은 회사명으로 이 줄을 찾아 **같은 값을 보여
    준다**(`services/investor_firms.py`).

    회사를 가리키는 열쇠는 **정규화한 회사명**이다(`firm_key` — `(주)`·띄어쓰기·
    대소문자를 지운 꼴, 딜 기업을 맞추는 `deal_history._key` 와 같은 규칙).
    사람 줄에 회사 번호 칸을 새로 두지 않은 까닭: 시트 가져오기 · 화면 수정 ·
    이관이 모두 `firm` 글자를 고치는 길이라, 번호를 따로 두면 글자와 번호가
    갈리는 날이 온다. 글자에서 열쇠를 그때그때 지으면 갈릴 자리가 없다.
    """

    __tablename__ = "investor_firms"
    __table_args__ = (
        UniqueConstraint("firm_key", name="uq_investor_firms_firm_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 정규화한 회사명. 사람 줄의 `firm` 에서 같은 규칙으로 지어 맞춘다.
    firm_key: Mapped[str] = mapped_column(String)
    #: 화면에 부르는 이름 — 처음 적힌 회사명 그대로.
    display_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 소유 펀드(화면 이름 `챗GPT 조사 소유펀드`). 자유 글(펀드 이름 여럿을 쉼표로 적는다).
    owned_funds: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 펀드 종류 — 이 회사가 결성한 펀드의 갈래(`모태 문화계정, 청년창업`). 쉼표로 여럿(0124).
    fund_types: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 소분류 — 실제로 투자한 기업의 소분류. 분야 기준 목록의 소분류만 · 5개까지
    #: (`services/investor_firms.clean_sub_sectors`). 쉼표로 여럿(0124).
    sub_sectors: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 마지막으로 고친 사람(언제는 `updated_at`).
    updated_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"), nullable=True)


class DealFollowup(TimestampMixin, Base):
    """**리마인드를 보냈는데 답이 없다 — 전화가 필요하다** 는 표시와 메모.

    10/17 회의(#37): 리마인드 카톡을 보낸 뒤 팀원·담당자가 확인해서 답이 없으면
    `답 없음 · 전화 필요` 를 켜고, 들은 것·할 것을 메모로 남긴다. 켜 두면 그
    담당 팀원의 오늘 할 일에 `전화 필요` 로 선다(`services/call_flags.py`).

    ## 왜 **담당자(투자사 사람) 한 명에 한 줄**인가

    딜 진행 관리에서 리마인드가 나가는 흐름은 셋이고(딜소개 후속 사다리 ·
    IR 자료 전달 뒤 미팅 요청 · 미팅 뒤 결과 문의), 줄은 각자 다른 표에 선다
    (`send_sequences` · `ir_requests` · `meetings`). 그런데 "답이 없어 전화해야
    한다" 는 **그 사람**에 대한 말이다 — 세 표에 따로 두면 한 사람에게 표시가
    셋 생기고, 하나를 끄면 나머지가 남는다. 그래서 사람 하나에 한 줄을 두고,
    그 사람의 줄이 서는 자리마다 같은 배지를 단다.

    ## 누가 언제

    켜고 끈 사람·때(`call_by`·`call_at`), 메모를 마지막으로 적은 사람·때
    (`memo_by`·`memo_at`)를 줄에 바로 적는다 — 화면 배지가 그대로 읽는다.
    수정 로그(`edit_log`)에 따로 남기지 않는 까닭은 `edit_log.UNWATCHED` 에.

    **아무것도 보내지 않는다.** 전화는 사람이 건다 — 이 줄은 할 일 표시다.
    """

    __tablename__ = "deal_followups"
    __table_args__ = (
        UniqueConstraint("contact_id", name="uq_deal_followups_contact"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("vc_contacts.id"))
    #: 1 이면 `답 없음 · 전화 필요` 가 켜져 있다.
    call_needed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    #: 마지막으로 켜거나 끈 사람과 그 시각.
    call_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    call_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 메모 — 통화 메모·답 상황. 비우면 지워진다.
    memo: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    memo_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    memo_at: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class RevenueForecast(TimestampMixin, Base):
    """업무 보고 › `매출예상리스트` 한 줄 — **기업 하나 × 투자사 하나**(개선 과제 #46).

    ## 자동 칸은 값을 베껴 두지 않는다

    아래 `비면 자동` 칸 열하나는 **사람이 적은 값만** 담는다. 비어 있으면 화면이 열릴
    때마다 원본(스타트업DB · 투자사 관리 현황 · 딜 진행 관리 미팅)에서 읽어
    보인다(`services/forecast.py`). 원본을 옮겨 적으면 두 벌이 되어 한쪽만
    고쳐진다 — `SeriesACompany` 머리말과 같은 까닭이다. 원본과 글자까지 같은 값은
    저장하지 않는다(빈칸 = 자동이 그대로 남는다).

    ## 기업은 번호로, 투자사 · 심사역은 글자로 잇는다

    기업(`ir_company_id`)은 같은 이름의 IR 기업이 둘인 곳이 있어 사람이 고른 것을
    남겨야 하고, 이름을 고쳐도 끊기지 않아야 한다(미팅 · IR 요청과 같은 방식).
    투자사 쪽은 사람 줄(`vc_contacts`)이라 시트를 다시 가져오면 줄 번호가 바뀐다 —
    회사명 글자에서 열쇠를 그때그때 짓는다(`InvestorFirm` 머리말과 같은 까닭).
    """

    __tablename__ = "revenue_forecasts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 이 줄의 담당(만든 사람). 자동 칸이 찾는 명단 · 미팅도 이 사람 것이다.
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    #: 투자사명 · 기업명 — 사람이 적은 그대로.
    firm: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    company_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 이은 IR 기업. 기업명을 적을 때 후보가 하나면 잇고, 여럿이면 사람이 고른다.
    ir_company_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("ir_companies.id"), nullable=True)
    # ── 비면 자동 ────────────────────────────────────────────────────────────
    vc_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    vc_phone: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    ceo_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    ceo_phone: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    pre_value: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    raise_target: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    meeting_plan: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    meeting1_done: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    meeting2_done: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 2판(0111) — 이 표의 매출은 **우리 수수료(성공보수)**다. 보수율은 이어 둔
    # 기업에서, 수수료는 희망 투자유치금액 × 보수율로 읽는다(`services/forecast.py`).
    fee_rate: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    expected_fee: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # ── 직접 적는 칸(원본이 없다) ────────────────────────────────────────────
    post_value: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    ceo_share: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 예상 시기 `YYYY-MM` · 가능성 `상`/`중`/`하` — 적을 때 맞춘다(`forecast.clean`).
    expected_month: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    #: 후속라운드 시작 `YYYY-MM`(#94 · 0128) — 관리자 추가 칸이던 것을 칸으로 올렸다.
    #: 이 값(그달 1일)으로 `automations/remind_ahead` 가 팀원에게 D-10·7·4·1 에 알린다.
    follow_round_month: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    likelihood: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    result_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class CustomColumn(TimestampMixin, Base):
    """관리자가 표에 붙인 **추가 칸** 하나(개선 과제 #6 · #7 · #8 · #12 · #46).

    칸을 붙이는 일은 관리자 메뉴 `컬럼 관리` 에서만 한다 — 팀원은 표에서 값만
    적는다. 숨기면(`is_hidden`) 화면 · 엑셀에서 빠지고 적힌 값은 그대로 남아, 다시
    보이면 함께 돌아온다. 지우면 값도 함께 지운다(`custom_columns.delete`).

    `target` 은 **화면**이다 — 표 단위가 아니다. IR 기업 현황의 탭 셋은 표가
    둘인데(`ir_companies` · `series_a_companies`) 같은 칸을 같이 쓴다(사용자
    결정 — 탭마다 따로 두지 않는다). 어느 화면이 어느 표의 줄을 그리는지는
    `services/custom_columns.TARGETS` 한 곳에 있다.

    달마다 늘어나는 칸(`ContactColumn` · `ConsultingColumn`)과는 **따로 산다.**
    그쪽은 원본 시트를 따라 달마다 생기는 칸이고, 이쪽은 관리자가 정하는 칸이다.
    """

    __tablename__ = "custom_columns"
    __table_args__ = (
        UniqueConstraint("target", "name", name="uq_custom_columns_target_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: 어느 화면의 칸인가(`custom_columns.TARGETS` 의 열쇠).
    target: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    #: `memo`(글) · `ox`(O/X).
    kind: Mapped[str] = mapped_column(String, default="memo")
    position: Mapped[int] = mapped_column(Integer, default=0)
    #: 어느 기존 칸 **뒤에** 서나 — 그 칸의 머리글 이름(`custom_columns.anchors`).
    #: 비면 표 오른쪽 끝. 같은 칸 뒤에 여럿이면 `position` 차례다(0110).
    after_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    is_hidden: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"), nullable=True)


class CustomColumnValue(TimestampMixin, Base):
    """추가 칸 하나 × 줄 하나의 값.

    **줄의 표에 칸을 더하지 않는다.** 붙일 표 여섯 중 넷에는 값을 담을 JSON 칸이
    없고, 있는 둘(`VcContact.notes` · `ConsultingCompany.notes`)은 달 칸이 이미
    쓰는 자리다 — 열쇠가 섞이면 달 칸을 지울 때 이 값까지 쓸려 간다.

    줄은 `(row_table, row_id)` 로 가리킨다. 칸 하나가 두 표의 줄에 서는 화면이
    있어서(IR 기업 현황의 탭 셋) 번호만으로는 어느 표의 줄인지 모른다. 외래키를
    걸 수 없으니 **줄이 지워지면 세션 flush 가 값을 함께 지운다**
    (`custom_columns.forget_deleted` — 어느 길로 지워도 빠뜨리지 않게).
    빈 값은 줄을 남기지 않는다(지우면 줄째 지운다).
    """

    __tablename__ = "custom_column_values"
    __table_args__ = (
        UniqueConstraint("column_id", "row_table", "row_id",
                         name="uq_custom_column_values_cell"),
        Index("ix_custom_column_values_row", "row_table", "row_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    column_id: Mapped[int] = mapped_column(ForeignKey("custom_columns.id"))
    row_table: Mapped[str] = mapped_column(String)
    row_id: Mapped[int] = mapped_column(Integer)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"), nullable=True)


def _forget_custom_values(session, flush_context, instances) -> None:
    """지워지는 줄의 추가 칸 값을 함께 지운다(`custom_columns.forget_deleted`).

    `_forget_series_a_sharers` 와 같은 자리 · 같은 까닭이다 — 줄을 지우는 길이
    표마다 여럿이라(한 줄 · 여러 줄 · 탭 · 강제 삭제) 길마다 적으면 하나는 빠진다.
    """
    from .services import custom_columns

    custom_columns.forget_deleted(session)


event.listen(OrmSession, "before_flush", _forget_custom_values)
