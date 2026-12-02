"""이번 달 어느 투자사가 어느 기업 IR 을 요청했는가 — **한 곳에서 답한다.**

## 왜 한 함수인가

요청 기록이 **두 곳에 갈려 있다.**

- `ir_requests` — 이 앱에서 누른 것. `company_id` 가 외래키다.
- `contact_activities` 중 `kind='ir_request'` — 시트에서 옮겨 온 것.
  `company_id` 가 없고 `company_names` 텍스트(JSON)뿐이라 **이름 문자열로**
  맞춰야 한다.

둘이 덮는 달이 서로 다르다. 한쪽만 읽으면 어떤 달은 통째로 빈다.

화면이 세는 곳과 발송이 세는 곳이 따로 있으면, 문서에 `3곳` 이라고 적어 보내 놓고
화면은 `2곳` 을 보여 주는 날이 온다 — 이 저장소가 여러 번 겪은 부류다(투자사
117명·123명, 화면마다 다른 참고자료 질의). 그래서 세는 자리는 이 파일 하나다.

## 못 맞춘 것은 **지어내지 않는다**

기업명이 잘 안 붙는다. 완전 일치는 일부뿐이고, 부분 일치까지 넓혀도 나머지는
못 맞춘다. `핵심 딜 8개사` 처럼 **개수만 적힌 요청**도 있어서 어느 기업 몫인지
알 길이 없다.

맞출 수 없는 요청은 **세지 않는다.** 대신 몇 건이 그렇게 빠졌는지를 같이
돌려준다(`skipped`) — 조용히 빠지면 아무도 모르고, 문서의 `2곳` 이 진짜 2곳인지
못 맞춰서 2곳인지 구분할 수 없다.

## 가리기는 여기서 하지 않는다

`services/ir_mask.py` 한 곳에 있다. 이 파일은 그것을 부르기만 한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import clock
from ..models import ContactActivity, IrCompany, IrRequest, SeriesACompany, VcContact
from . import ir_mask
from .pipeline import SENT_WITHOUT_REQUEST
from .sheet_import import normalize_company_name

# 이 문서를 받는 기업. **관계가 맺어진 곳만**이다 — 계약검토중·계약진행중·미계약
# 기업에 우리가 받은 투자사 반응을 보내면 그것 자체가 영업 자료가 된다.
#
# 계약 둘(`free`·`paid`)에 더해 **무료 IR 미팅 둘**(`free_meet_planned` ·
# `free_meet_done`)도 대상이다. 무료 IR 미팅은 계약 전 단계지만 이미 미팅을
# 드리기로 한 곳이라 사용자가 대상에 넣기로 정했다 — 되돌릴 수 없는 종류의
# 결정이라 여기 적어 둔다.
#
# 값은 `routers/companies.CONTRACT_LABELS` 의 키다(`무료계약완료` ·
# `유료계약완료` · `무료IR 미팅제공예정` · `무료 IR 미팅제공완료함`).
#
# **대상을 고르는 곳은 여기 한 줄뿐이다.** 아래 `contracted()` 만 이것을 읽고,
# 문서·보고·카톡 세 화면이 모두 그 함수를 지난다. 화면마다 따로 세면 문서에는
# 실리고 카톡에는 안 실리는 기업이 생긴다.
#
# **폐업한 기업은 계약여부와 상관없이 뺀다**(사용자 결정 2026-10-31). 팀은 폐업을
# 계약여부 칸이 아니라 이름 뒤 표시(`[26년 3월 폐업함]`)로 적는다 — `is_closed`.
#
# **딜소개 불가 기업도 계약여부와 상관없이 뺀다**(사용자 결정 2026-11-13 — 유료 계약이어도).
# 판정은 딜 소개와 같은 함수다(`routers/companies.deal_blocked` — 계약여부 `딜소개 불가`
# 또는 기업명 꼬리표). 계약여부 값은 그대로 둔다.
CONTRACTED = ("free", "paid", "free_meet_planned", "free_meet_done")

# 못 맞춘 까닭. 화면에 그대로 뜬다 — 숫자만 보여 주면 무엇을 고쳐야 할지 모른다.
SKIP_NO_MATCH = "기업 이름을 우리 목록에서 못 찾음"
SKIP_AMBIGUOUS = "기업 이름이 여러 기업에 걸림"
SKIP_COUNT_ONLY = "기업 목록 없이 개수만 적힌 요청"


@dataclass(frozen=True)
class Requester:
    """요청한 투자사 한 곳 — **이미 가려진 값**이다.

    원래 이름은 이 자료구조에 담지 않는다. 담아 두면 화면이 실수로 그것을 그릴
    수 있고, 그 실수는 이름이 새고 나서야 발견된다.

    **직함은 가리지 않는다.** `이사` · `심사역` 은 이름이 아니라 **여러 사람이
    함께 쓰는 말**이라 한 사람을 가리키지 못한다. 가려 봐야 `이***` 이 되어
    읽는 사람에게 주는 것만 사라지고, 가려지는 것은 없다. 가리는 것은 사람을
    집어내는 값뿐이다(`ir_mask` 의 규칙 — 회사명과 사람 이름).
    """

    firm: str        # 가려진 회사명
    person: str      # 가려진 담당자 이름
    date: str        # YYYY-MM-DD (모르면 "")
    source: str      # app(이 앱에서 누름) | sheet(시트에서 옮겨 옴)
    # 직함 **원문 그대로**. 모르면 빈 문자열 — 없는 직함을 지어내지 않는다.
    # 표기가 자유로워(`이사` · `이사님` · `대표`) 여기서 다듬지 않는다:
    # 다듬으면 명단에 적힌 말과 대표가 받는 글의 말이 갈린다.
    title: str = ""


@dataclass(frozen=True)
class Tally:
    """한 기업(또는 여러 기업)의 요청 **수** — 글 머리에 적히는 요약이다.

    ## 왜 `곳` 과 `명` 이 둘 다 있나

    줄은 **사람마다 하나씩** 선다(`monthly_requests` 의 묶는 규칙 — 한 투자사에서
    둘이 물어보면 두 건이다). 그래서 `12곳` 이라고만 적으면 줄이 15개인 글이
    나가고, 받는 대표는 **셈이 안 맞는다**고 읽는다. 둘이 다를 때는 둘 다 적는다.

    ## 곳(투자사) 수를 **가려진 이름으로 세지 않는다**

    가려진 값은 서로 다른 두 곳이 같아질 수 있다(`가***` 은 여럿이다). 그것으로
    세면 조용히 적게 센다. 그래서 세는 일은 **원래 이름을 아는 이 파일**에서
    하고, 밖으로는 수만 나간다.
    """

    firms: int        # 곳 — 서로 다른 투자사 수
    people: int       # 명 — 줄 수와 같다
    new_firms: int    # 그 달에 **처음** 들어온 곳
    new_people: int   # 그 달에 처음 들어온 명


@dataclass(frozen=True)
class Skip:
    label: str
    count: int


@dataclass
class MonthlyRequests:
    """한 달치 답 전부."""

    month: str
    # **그 달 하나인가, 그 달 말까지 쌓인 것 전부인가.**
    #
    # 문서(#131)는 한 달치를 싣고, 카톡 글은 `7월 말까지` 로 누적을 싣는다.
    # 어느 쪽인지 값으로 들고 있어야 화면이 `3곳` 이라고 적어 둔 것이
    # 한 달치인지 누적인지 나중에 읽는 사람이 알 수 있다.
    cumulative: bool = False
    # {기업 id: 요청한 투자사들}. 요청이 없는 기업은 **키 자체가 없다.**
    by_company: Dict[int, List[Requester]] = field(default_factory=dict)
    # 어느 기업 몫인지 몰라 어디에도 못 붙인 요청들.
    skipped: List[Skip] = field(default_factory=list)
    # {기업 id: [(투자사 묶음키, 그 달에 처음인가)]} — 요약을 세는 재료다.
    #
    # **묶음키는 이름이 아니다.** 이 호출 안에서만 뜻이 있는 번호라, 새어도
    # 어느 투자사인지 알 수 없다. 이름을 담아 두면 화면이 그것을 그리는 날
    # 통째로 샌다(`Requester` 와 같은 까닭).
    keys_by_company: Dict[int, List[Tuple[str, bool]]] = field(default_factory=dict)

    @property
    def skipped_count(self) -> int:
        return sum(s.count for s in self.skipped)

    def of(self, company_id: int) -> List[Requester]:
        return self.by_company.get(company_id, [])

    def tally_of(self, *company_ids: int) -> Tally:
        """기업 하나(또는 여럿)의 요약 수.

        **여럿을 그냥 더하지 않는다** — 한 투자사가 두 기업에 물어봤으면 그것은
        한 곳이다. 더하면 `곳` 이 부풀고, 부푼 수가 대표에게 그대로 나간다.
        """
        rows = [pair for cid in company_ids
                for pair in self.keys_by_company.get(cid, [])]
        fresh = [key for key, is_new in rows if is_new]
        return Tally(firms=len({key for key, _ in rows}), people=len(rows),
                     new_firms=len(set(fresh)), new_people=len(fresh))


# ── 기업명 맞추기 ────────────────────────────────────────────────────────────

def _key(name: Optional[str]) -> str:
    """비교용 이름. `(주)`·띄어쓰기·대소문자 차이로 다른 기업이 되지 않게.

    `services/deal_history.py` 가 쓰는 것과 같은 규칙이다 — 두 곳이 다르게 맞추면
    같은 기록이 화면마다 다른 기업에 붙는다.
    """
    return normalize_company_name(name or "").replace(" ", "").lower()


class _Index:
    """이름 → 기업 id. 못 맞추면 **까닭**을 함께 돌려준다."""

    def __init__(self, companies: List[IrCompany], series_a=()) -> None:
        self._exact: Dict[str, List[int]] = {}
        for company in companies:
            key = _key(company.name)
            if key:
                self._exact.setdefault(key, []).append(company.id)
        # Series A 이상 딜 소싱 기업 이름(IR 쪽에 같은 이름이 없는 것)은 **부분
        # 일치로 IR 기업에 붙이지 않는다** — 딜 진행 관리에서 그 이름으로 요청을
        # 적는다(`pipeline.series_a_names`). 붙이면 이름이 비슷한 남의 기업 문서에
        # 그 투자사가 실린다.
        self._series_a = {_key(n) for n in series_a} - set(self._exact)

    def find(self, raw: Optional[str]) -> Tuple[Optional[int], str]:
        key = _key(raw)
        if not key:
            return None, SKIP_NO_MATCH

        hit = self._exact.get(key)
        if hit is not None:
            # 같은 이름의 기업이 둘이면 **고르지 않는다.** 아무거나 고르면
            # 남의 기업 문서에 남의 투자사가 실린다.
            return (hit[0], "") if len(hit) == 1 else (None, SKIP_AMBIGUOUS)

        # 부분 일치. 시트 원문은 `샘플가 주식회사` · `샘플가(구 샘플나)` 처럼
        # 덧붙은 말이 흔해서, 완전 일치만으로는 대부분이 빠진다.
        #
        # **한 곳에만 걸릴 때만** 받아들인다. 여럿에 걸리면 어느 쪽인지 알 수
        # 없고, 짧은 이름(한 글자)은 아무 데나 걸리므로 아예 보지 않는다.
        if len(key) < 2 or key in self._series_a:
            return None, SKIP_NO_MATCH
        found = {ids[0] for other, ids in self._exact.items()
                 if len(ids) == 1 and len(other) >= 2
                 and (key in other or other in key)}
        if len(found) == 1:
            return found.pop(), ""
        return None, (SKIP_AMBIGUOUS if found else SKIP_NO_MATCH)


# ── 두 출처 ──────────────────────────────────────────────────────────────────

def act_month(happened_at: Optional[str], month: Optional[str]) -> str:
    """이 활동은 어느 달 것인가 — **판정은 여기 하나뿐이다.**

    날짜가 있으면 날짜가 정하고, 없으면 시트가 적어 둔 달을 쓴다 —
    `routers/contacts._activity_date` 와 같은 순서다.

    값 두 개를 받는다(줄 통째가 아니라). 세는 쪽이 늘 ORM 객체를 들고 있는
    것은 아니라서다 — 대시보드의 달별 반응은 칸 셋만 뽑아 온다. 객체를 받는
    모양으로 두면 그쪽이 같은 판정을 한 줄 더 적게 되고, 그 한 줄이 낡는다.
    """
    if happened_at and len(happened_at) >= 7:
        return happened_at[:7]
    return month or ""


def _act_month(act: ContactActivity) -> str:
    return act_month(act.happened_at, act.month)


def _within(got: str, month: str, cumulative: bool) -> bool:
    """이 기록이 우리가 보는 창(窓) 안에 드는가.

    `YYYY-MM` 은 **글자로 비교해도 시간 순서와 같다**(자리수가 고정이고 앞이
    0 으로 채워져 있다). 그래서 `<=` 하나로 `그 달 말까지` 가 된다 — 달을
    날짜로 바꿔 마지막 날을 계산하면 윤달·월말 계산이 하나 더 생기고,
    그 계산은 두 출처(날짜 있는 것 · 달만 적힌 것)에서 서로 다르게 틀린다.
    """
    if not got:
        return False
    return got <= month if cumulative else got == month


def monthly_requests(db: Session, month: str,
                     cumulative: bool = False) -> MonthlyRequests:
    """`2026-09` 한 달치. **두 출처를 합쳐** 기업별로 나눈다.

    ### `cumulative=True` — 그 달 **말까지 쌓인 것 전부**

    카톡 글이 `7월 말까지 … 요청한투자사 리스트` 라고 적혀 나간다. 그 말은
    7월 한 달이 아니라 **그때까지 들어온 것 전부**다. 한 달치만 실으면 지난
    달에 물어본 곳이 목록에서 사라지고, 대표는 그 사이에 무슨 일이 있었는지를
    매달 조각으로만 본다.

    누적에서도 **같은 심사역 × 같은 기업은 한 줄**이다(아래 참고). 8월에 또
    물어봤다고 두 줄이 되면 `몇 곳이 요청했는가` 가 틀어진다 — 남는 것은
    **먼저 온 날**이라, 그 심사역이 언제부터 관심을 보였는지가 남는다.

    ### 같은 요청이 두 번 세어지지 않게

    이 앱에서 누른 것과 시트에서 옮겨 온 것이 같은 건일 수 있다(옮겨 온 뒤에
    앱에서도 눌렀다면). 한 달 안에서 **같은 심사역 × 같은 기업**은 한 줄로
    친다 — 문서가 세는 것은 요청 횟수가 아니라 `몇 곳이 요청했는가` 라서,
    두 줄로 두면 `2곳` 이라고 적히지만 실제로는 한 건이다.
    """
    out = MonthlyRequests(month=month, cumulative=cumulative)
    if not month:
        return out

    companies = db.execute(select(IrCompany)).scalars().all()
    index = _Index(companies, db.execute(select(SeriesACompany.name)).scalars())
    known = {c.id for c in companies}

    skips: Dict[str, int] = {}

    def skip(reason: str, count: int = 1) -> None:
        skips[reason] = skips.get(reason, 0) + count

    # {심사역 id: 투자사 묶음키}. **이름이 아니라 번호**다(위 `keys_by_company`).
    # 같은 이름이면 같은 번호가 되어야 곳 수가 맞으므로, 법인 표기를 뗀 이름으로
    # 맞춘다(`normalize_company_name` — 가리는 자리가 쓰는 것과 같은 규칙).
    firm_keys: Dict[str, str] = {}
    key_of_contact: Dict[int, str] = {}

    def firm_key(contact: VcContact) -> str:
        name = normalize_company_name(contact.firm or "")
        # 투자사명이 비어 있으면 **한 곳으로 묶지 않는다** — 빈 값끼리 묶으면
        # 서로 다른 곳이 한 곳으로 줄어든다.
        seed = name or f"(빈칸 {contact.id})"
        return firm_keys.setdefault(seed, str(len(firm_keys)))

    # {(심사역 id, 기업 id): Requester} — 겹치면 **먼저 온 날**을 남긴다.
    #
    # 묶는 자리가 투자사가 아니라 **사람**인 까닭: 같은 투자사에서 두 심사역이
    # 물어보면 그것은 두 건이다. 투자사로 묶으면 한 건으로 줄고, 한 사람이
    # 목록에서 통째로 사라진다. 카톡 글이 줄마다 심사역까지 적게 된 지금은
    # 그 사람이 **보이지 않는 채로** 빠지는 셈이라 더 그렇다.
    picked: Dict[Tuple[int, int], Requester] = {}

    def add(contact: Optional[VcContact], company_id: int,
            date: str, source: str) -> None:
        if contact is None:
            skip(SKIP_NO_MATCH)
            return
        # 투자사는 **꼬리말만 드러내는 쪽**으로 가린다(`ir_mask.mask_firm`) —
        # 사용자가 `파트너스` · `인베스트먼트` · `자산운용` 은 보이게 하라고
        # 정했다. 얼마나 덜 가려지는지는 `ir_mask` 에 재어 적어 두었다.
        row = Requester(firm=ir_mask.mask_firm(contact.firm),
                        person=ir_mask.mask_person(contact.name),
                        date=(date or "")[:10], source=source,
                        title=(contact.title or "").strip())
        key_of_contact.setdefault(contact.id, firm_key(contact))
        key = (contact.id, company_id)
        old = picked.get(key)
        if old is None or (row.date and (not old.date or row.date < old.date)):
            picked[key] = row

    # ── 출처 1: 이 앱에서 누른 요청 ──────────────────────────────────────
    # 날짜 문자열의 앞 일곱 자가 곧 달이다(`2026-09-22` → `2026-09`).
    # 누적이면 `<=`, 한 달치면 `==` — 판정은 `_within` 과 **같은 규칙**이다.
    req_month = func.substr(IrRequest.requested_at, 1, 7)
    rows = db.execute(
        select(IrRequest, VcContact)
        .outerjoin(VcContact, IrRequest.contact_id == VcContact.id)
        .where(req_month <= month if cumulative else req_month == month,
               # 요청 줄 없이 보낸 IR 로 만든 줄(`pipeline.SENT_WITHOUT_REQUEST`)은 대표에게
               # "이 투자사가 IR 을 요청했다" 로 나가는 글이라 뺀다 — 청하지 않았는데 먼저
               # 보낸 것도 섞일 수 있다(12/02, 넣을지는 사용자 결정 대기).
               or_(IrRequest.note.is_(None), IrRequest.note != SENT_WITHOUT_REQUEST))
    ).all()
    for req, contact in rows:
        # 외래키가 있으면 그것이 답이다 — 이름으로 다시 맞추지 않는다.
        # 사람이 화면에서 고른 기업을 문자열 규칙이 뒤집으면 안 된다.
        company_id = req.company_id if req.company_id in known else None
        if company_id is None:
            company_id, reason = index.find(req.company_name)
            if company_id is None:
                skip(reason)
                continue
        add(contact, company_id, req.requested_at, "app")

    # ── 출처 2: 시트에서 옮겨 온 요청 ────────────────────────────────────
    acts = db.execute(
        select(ContactActivity, VcContact)
        .outerjoin(VcContact, ContactActivity.contact_id == VcContact.id)
        .where(ContactActivity.kind == "ir_request")
    ).all()
    for act, contact in acts:
        if not _within(_act_month(act), month, cumulative):
            continue
        names = act.companies
        if not names:
            # `핵심 딜 8개사` — 몇 건인지는 알지만 어느 기업 몫인지 모른다.
            # 적힌 개수만큼 빠졌다고 적는다(개수도 없으면 한 건으로 친다).
            skip(SKIP_COUNT_ONLY, max(act.company_count or 0, 1))
            continue
        for name in names:
            company_id, reason = index.find(name)
            if company_id is None:
                skip(reason)
                continue
            add(contact, company_id, act.happened_at or "", "sheet")

    by_company: Dict[int, List[Requester]] = {}
    for (_contact_id, company_id), row in picked.items():
        by_company.setdefault(company_id, []).append(row)
    for rows_ in by_company.values():
        rows_.sort(key=lambda r: (r.date or "9999", r.firm, r.person))

    out.by_company = by_company
    # 요약을 셀 재료. **그 달에 처음인가**는 남아 있는 날짜로 본다 — 겹친 줄은
    # 먼저 온 날을 남기므로(위 참고), 지난 달에 물어본 사람은 이번 달에 또
    # 물어봐도 신규가 아니다. 날짜를 모르는 줄은 신규로 세지 않는다.
    keys: Dict[int, List[Tuple[str, bool]]] = {}
    for (contact_id, company_id), row in picked.items():
        keys.setdefault(company_id, []).append(
            (key_of_contact.get(contact_id, str(contact_id)),
             bool(row.date) and row.date[:7] == month))
    out.keys_by_company = keys
    # 많은 것부터 — 무엇을 먼저 손봐야 하는지가 위에 온다.
    out.skipped = [Skip(label=label, count=count)
                   for label, count in sorted(skips.items(), key=lambda kv: -kv[1])]
    return out


# ── 문서가 읽는 것 ───────────────────────────────────────────────────────────

def is_closed(company: IrCompany) -> bool:
    """폐업한 기업인가 — 이름에 `폐업` 이 들었나(`[딜소개 불가/폐업함]` 등).
    `폐업위기` 는 아직 폐업이 아니라 세지 않는다 — 계약이 있으면 받는다.

    계약여부 칸은 `유료계약완료` 그대로 남아 있어 칸만 보면 대상에 든다."""
    return "폐업" in (company.name or "").replace("폐업위기", "")


def contracted(db: Session) -> List[IrCompany]:
    """문서를 받는 기업 — `CONTRACTED` 에 들고 **폐업도 딜소개 불가도 아닌** 곳만, 이름 순.

    무엇이 대상인지는 **위 `CONTRACTED` 한 줄과 `is_closed` · `deal_blocked` 가 정한다.**
    여기서 조건을 다시 적지 않는다."""
    # 순환 import 를 피해 늦게 부른다
    from ..routers.companies import contract_key, deal_blocked

    rows = db.execute(select(IrCompany).order_by(IrCompany.name)).scalars().all()
    return [c for c in rows
            if contract_key(c.contract_status) in CONTRACTED
            and not is_closed(c) and not deal_blocked(c)]


def uncontracted(db: Session) -> List[IrCompany]:
    """받는 기업도 계약여부 `딜소개 불가` 도 아닌 나머지 전부, 이름 순 — **보기만 한다**(#93).

    미계약 · 빈칸 · 계약검토중 · 계약진행중 · 목록에 없는 글자 · **폐업** · **기업명에
    `딜소개 불가` 꼬리표**(계약여부는 유료여도)가 다 든다. 계약여부가 `딜소개 불가` 인
    기업은 전처럼 안 든다. 문서·카톡·발송은 이것을 읽지 않는다 — 받는 기업은 위
    `contracted()` 하나다."""
    from ..routers.companies import BLOCKED_CONTRACT, contract_key

    sent = {c.id for c in contracted(db)}
    rows = db.execute(select(IrCompany).order_by(IrCompany.name)).scalars().all()
    return [c for c in rows
            if c.id not in sent and contract_key(c.contract_status) != BLOCKED_CONTRACT]


def contract_label(company: IrCompany) -> str:
    """`무료계약완료` 처럼 **화면에 보이는 말**. 말은 이미 있는 곳에서 가져온다 —
    여기서 다시 적으면 IR 기업 현황과 다른 말이 뜬다."""
    from ..routers.companies import CONTRACT_LABELS, contract_key

    key = contract_key(company.contract_status)
    return CONTRACT_LABELS.get(key, key)


def is_month(value: Optional[str]) -> bool:
    """`2026-09` 꼴인가. 주소로 들어온 값을 그대로 믿지 않는다."""
    return bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value or ""))


def this_month() -> str:
    return clock.today().strftime("%Y-%m")


def month_options(db: Session, limit: int = 24) -> List[str]:
    """고를 수 있는 달. **기록이 있는 달** + 이번 달, 최근 것부터.

    달을 손으로 적어 두지 않는다 — 두 출처가 덮는 달이 서로 다르고 앞으로도
    달라진다. 있는 것을 세어서 만든다.
    """
    months = {this_month()}
    for value in db.execute(select(IrRequest.requested_at)).scalars().all():
        if value and len(value) >= 7:
            months.add(value[:7])
    for act in db.execute(
        select(ContactActivity).where(ContactActivity.kind == "ir_request")
    ).scalars().all():
        got = _act_month(act)
        if got:
            months.add(got)
    return sorted((m for m in months if len(m) == 7), reverse=True)[:limit]


def overview(db: Session, month: str) -> dict:
    """목록 화면이 읽는 것 — 계약 기업마다 이번 달 몇 곳이 요청했는가.

    **요청이 0곳인 기업도 목록에 남긴다.** 빼 버리면 계약 기업인데 안 보이는
    까닭을 화면에서 물을 수가 없다 — 진짜로 0곳인 것과 이름을 못 맞춰 0곳이 된
    것이 똑같이 사라지고, 그 둘은 해야 할 일이 정반대다. 대신 문서는 만들지
    않는다(`sendable=False`).
    """
    data = monthly_requests(db, month)
    # 카톡 글은 **그 달 말까지 쌓인 것 전부**를 싣는다(`ir_kakao`). 그래서
    # 한 달치로 `0곳` 인 기업도 글은 나갈 수 있다 — 두 수를 나란히 두지 않으면
    # 목록에서 `요청 없음` 으로 보이는 줄에 [문구 보기] 가 서 있는 꼴이 되고,
    # 그것이 고장으로 읽힌다.
    total = monthly_requests(db, month, cumulative=True)
    rows = []
    for company in contracted(db):
        got = data.of(company.id)
        piled = total.of(company.id)
        rows.append({
            "company": company,
            "contract_label": contract_label(company),
            "count": len(got),
            # 그 달 말까지 쌓인 수 — 카톡 글에 실리는 줄 수다(줄 하나 = 심사역 한 명).
            "total_count": len(piled),
            # 그 줄들이 몇 **곳**(투자사)인가 — 원래 이름으로 센다(`tally_of`).
            "total_firms": total.tally_of(company.id).firms,
            # 보낼 수 있는 문서가 되는가. 0곳이면 적을 것이 없다.
            "sendable": bool(got),
            # 보낼 수 있는 **카톡 글**이 되는가. 누적이 0곳이면 짓지 않는다.
            "msg_sendable": bool(piled),
            # 한 곳뿐이면 **가릴 상대가 없다.** 받는 대표가 가려진 이름 하나만 보고
            # 누구인지 짐작할 여지가 가장 큰 자리라, 보내는 사람이 알고 보내야 한다.
            "alone": len(got) == 1,
        })
    # 계약 안 한 기업 중 그 달 말까지 요청이 쌓인 곳 — **보기만 한다**(#93).
    # `rows` 에 섞지 않는다: 섞으면 `sendable` 을 지나 대표 카톡방으로 나간다.
    # 폐업 · 딜소개 불가(기업명 꼬리표) 기업은 요청이 없어도 남긴다 — 대상 목록에서 말없이
    # 사라지면 왜 빠졌는지 물을 데가 없다. 계약여부 옆에 `· 딜소개 불가` · `· 폐업` 을
    # 붙여 까닭을 보인다(엑셀도 이 값). 계약여부 `딜소개 불가` 는 `uncontracted` 에 없어
    # 여기 `deal_blocked` 는 꼬리표만 걸린다.
    from ..routers.companies import deal_blocked

    uncontracted_rows = [
        {"company": c,
         "contract_label": " · ".join(
             [contract_label(c)] + (["딜소개 불가"] if deal_blocked(c) else [])
             + (["폐업"] if is_closed(c) else [])),
         "total_count": len(total.of(c.id)),
         "total_firms": total.tally_of(c.id).firms}
        for c in uncontracted(db) if total.of(c.id) or is_closed(c) or deal_blocked(c)]
    return {
        "month": month,
        "rows": rows,
        "uncontracted": uncontracted_rows,
        "skipped": data.skipped,
        "skipped_count": data.skipped_count,
        "sendable_count": sum(1 for r in rows if r["sendable"]),
        "msg_sendable_count": sum(1 for r in rows if r["msg_sendable"]),
    }


def report(db: Session, company_id: int, month: str) -> Optional[dict]:
    """문서 한 장에 들어가는 것 전부. 없는/계약 안 한 기업이면 `None`.

    화면도 나중의 발송도 **이 함수 하나**를 부른다.
    """
    company = next((c for c in contracted(db) if c.id == company_id), None)
    if company is None:
        return None
    data = monthly_requests(db, month)
    rows = data.of(company.id)
    return {
        "company": company,
        "month": month,
        "requesters": rows,
        "count": len(rows),
        "alone": len(rows) == 1,
        # 적을 것이 없는 달. 문서는 열리되 **보낼 것이 아니라고** 말한다.
        "empty": not rows,
        "skipped": data.skipped,
        "skipped_count": data.skipped_count,
    }
