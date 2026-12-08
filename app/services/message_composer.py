"""Message composition service (ROADMAP task 1.4, FEATURE_SPEC §5 조합 규칙).

Pure functions with no DB dependency so they are trivially unit-testable.
Callers adapt SQLAlchemy models into the light dataclasses below.

Assembly (Day 1):
    {오프닝}
    <blank>
    [1] {기업A 요약}
    <blank>
    [2] {기업B 요약}
    <blank>
    [3] {기업C 요약}
    <blank>
    {클로징}

Remind / meeting stages repeat NO company summaries — short opening + closing only.
Money fields hold the text the human wrote, in 억 (`5.6` · `5-10억 사이` · `~`).
`services/amount.py` is the single place that reads a number out of that text.
Empty summary segments are dropped entirely (no "매출 억").
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from . import amount, deal_numbers

# Stage constants
STAGE_DAY1 = 1
STAGE_REMIND = 2
STAGE_MEETING = 3

# Length warning threshold (kept in sync with app.config.MESSAGE_WARN_CHARS).
MESSAGE_WARN_CHARS = 3000

#: 딜 소개에 기업을 하나도 안 골랐을 때의 경고. **본문에는 들어가지 않는다** —
#: 경고 목록에만 선다. 발송 화면은 이것을 사람마다의 경고로 세우지 않고 미리보기
#: 위 빈 상태 한 줄로 바꿔 적는다(`routers/deals.py` 의 `NO_COMPANIES_NOTE`).
NO_COMPANIES = "선택된 기업이 없습니다."

# 1회 딜소개에 담을 수 있는 기업 수 상한.
# 실제 운영 문구가 "핵심 딜 7개사" 형태로 나가므로 3개 제한은 현실과 맞지 않는다.
MAX_COMPANIES_PER_SEND = 10


@dataclass
class CompanyView:
    """Minimal company projection used for summary composition."""

    name: str
    sector_major: Optional[str] = None
    sector_minor: Optional[str] = None
    one_liner: Optional[str] = None
    # 금액 넷은 **사람이 적은 글자**다(단위 억). `5-10억 사이` · `~` 가 들어온다.
    # 문구에 실을 수량은 `services/amount.py` 가 정한다 — 여기서 해석하지 않는다.
    revenue_recent: Optional[str] = None   # 억 (적은 그대로)
    funding_total: Optional[str] = None    # 억 (적은 그대로)
    raise_target: Optional[str] = None     # 억 (적은 그대로)
    pre_value: Optional[str] = None        # 억 (적은 그대로)
    competitiveness: Optional[str] = None
    summary: Optional[str] = None          # manual/cached summary; takes priority when set


@dataclass
class ContactView:
    """Minimal contact projection for template substitution."""

    name: str
    title: Optional[str] = None
    firm: Optional[str] = None


@dataclass
class ComposeResult:
    text: str
    char_count: int
    too_long: bool
    warnings: List[str] = field(default_factory=list)
    # 여러 통으로 나눠 보낼 때의 순서. 한 통이면 비어 있다.
    # `text` 는 언제나 이것을 합친 전문이라, parts 를 모르는 쪽은 한 통으로 보낸다.
    parts: List[str] = field(default_factory=list)


def format_eok(value) -> Optional[str]:
    """문구에 실을 **금액 표기**. 못 읽는 값이면 `None`(토막째 뺀다).

    이름은 예전 그대로지만 **하는 일이 바뀌었다.** 예전에는 백만원 정수를 억으로
    나누는 계산이었고, 지금은 사람이 적은 글자(`5-10억 사이`)에서 문구에 실을
    표기(`5~10억`)를 고르는 일이다 — 그 판단은 `services/amount.py` 한 곳이 한다.

    **단위까지 붙어서 온다.** 그래서 아래 틀에 `억` 이 없다. 틀에 `억` 을 적어
    두면 `5천만원` 을 적은 순간 `5천만원억` 이 된다 — 단위를 아는 곳은
    `services/amount.py` 하나여야 한다.

    옛 자료는 글자로 옮겨져 있어(0074) `"5.6"` → `"5.6억"` 으로, 예전 문구와
    한 글자도 다르지 않게 지난다.
    """
    return amount.phrase(value)


#: 특이사항(기업 장점)이 이 줄 수를 **넘으면**(5줄 이상) 딜 소개 문구에 싣지 않는다(과제 187 —
#: "특이사항 5줄 이상부터는 딜소개 문구에 안 들어가게"). 운영 IR 124곳 중 14곳이 5줄 이상이고
#: 길게는 천 자가 넘는다 — 한 줄 소개에 붙이면 문구가 특이사항으로 덮인다.
EDGE_MAX_LINES = 4


def pitch_edge(value: Optional[str]) -> str:
    """문구에 실을 특이사항 — 빈 줄을 뺀 줄이 5줄 이상이면 통째로 빈칸이다(값은 그대로 둔다).

    자동 조합(`one_liner.compose_one_liner`)과 문구가 빈 기업의 발송 토막
    (`auto_company_summary`)이 이 하나를 쓴다 — 두 곳이 따로 세면 한쪽만 실린다.
    """
    text = (value or "").strip() if isinstance(value, str) else ""
    lines = [line for line in text.splitlines() if line.strip()]
    return "" if len(lines) > EDGE_MAX_LINES else text


def auto_company_summary(company: CompanyView) -> str:
    """딜 소개에 실을 기업 한 토막.

    **`딜 소개 문구`(`one_liner`)에 적어 둔 글이 있으면 그 글자 그대로, 그것만
    나간다.** 앞의 `[분야]` 도 뒤의 재무 토막도 붙지 않는다.

    ── 왜 뒤집었나: 덧붙임을 막던 검사가 새는 검사였다 ──
    예전에는 `[분야] | 적은 글 | 매출 … | 누적투자금액 … | N억 투자유치중 |
    Pre Value 약 … | 특이사항` 을 만들고, 뒤 토막마다 **"적은 글에 그 낱말이
    이미 있는가"** 를 보고 없을 때만 붙였다(`said`). 그런데 그것은 낱말 포함
    검사라, 같은 사실을 **다른 말로** 적으면 그대로 빠져나간다 —
    `작년 30억을 팔았고` 에는 `매출` 이 없고 `시리즈 A 유치 완료` 에는
    `누적투자` 가 없다. 사람이 문장을 다듬을수록 더 잘 새는 검사다.

    운영에서 한 기업을 재어 보면 **적은 글 186자가 629자가 되어 나갔다.**
    443자가 앞뒤로 덧붙었고 그중 어느 한 글자도 사람이 이 칸에 적은 것이
    아니다 — 사람이 골라 쓴 문장이 코드가 이어 붙인 토막에 묻힌다.

    그래서 검사를 더 촘촘하게 만드는 대신 **갈래를 없앴다.** 적은 글이 있으면
    아무것도 안 붙이니 '이미 말했는가' 를 볼 일 자체가 없다(`said` 가 통째로
    사라진 이유다 — 그 검사는 *적은 글이 있을 때* 무엇을 덧붙일지 고르던
    자리였다). 남은 겹침 판정은 `services/one_liner.compose_one_liner` 한
    곳뿐이고, 그쪽은 여전히 필요하다: 거기 첫 토막(`기업 한줄 소개`)에는
    재무가 통째로 적혀 온 값이 실제로 있고, 그 줄은 **사람이 [자동 조합] 을
    눌렀을 때 만들어지는 제안**이라 이 함수와 하는 일이 다르다.

    #203 이 이 칸의 기본을 **사용자 정의 문구**로 뒤집은 것과 같은 결이다.
    거기서는 재료를 고쳐도 칸을 덮지 않게 했고, 여기서는 칸에 적힌 글을
    나가는 문구에서 덮지 않게 한다.

    ── 비어 있으면: 예전처럼 재료로 조합한다 ──
    아무것도 안 내는 쪽도 "기본은 사용자 정의" 와 결이 맞지만, 그러면 **빈 줄이
    그대로 투자사에게 나갈 자리**가 남는다.

    소개 대상에 서는 조건(`models.IrCompany.introducible`)은 `대분류
    **또는** 딜 소개 문구` + 금액 하나다 — 문구가 비어도 분야만 있으면 선다.
    `/deals` 의 `내용 부족` 딱지도 그 판정을 그대로 쓰고
    (`routers/pages.py` 의 `blocked_reasons`), 이유를 적는 쪽
    (`routers/companies.blocked_reason` → `REQUIRED_FIELDS`)에는 `one_liner`
    가 아예 없다. **문구가 비었다고 알려 주는 화면이 한 곳도 없다.**

    개발 사본에서 세어 보면 344곳 중 문구가 빈 곳은 6곳이고, 그 여섯은 금액이
    하나도 없어 지금은 소개 대상에 서지 않는다(소개 가능 114곳 중 문구가 빈
    곳은 **0곳**이다). 다만 그중 한 곳은 분야가 이미 적혀 있어 **금액 한 칸만
    채우면 그날로 소개 대상**이 된다 — 그때 `[기업1] ` 만 찍힌 줄이 카톡으로
    나간다. 그것을 막는 자리가 화면에 없으니 여기 남겨 둔다.

    **단위는 `format_eok` 가 붙인다.** 그래야 `5천만원` 처럼 억이 아닌 단위로
    적힌 값이 `누적투자금액 5천만원` 으로 나간다.

    `Pre Value 약 N억원` 이 `Pre Value 약 N억` 이 된 것도 그래서다 — 이 자리가
    이 저장소에서 **유일하게 `원` 을 붙이던 곳**이었고, 실데이터에서 사람이 쓰는
    모양은 `Pre Value 200억` 이다(세어 둔 것은 `services/one_liner.py`). 한줄소개
    쪽과도 이제 같은 모양이다.
    """
    typed = (company.one_liner or "").strip()
    if typed:
        return typed

    # ── 여기 아래는 `딜 소개 문구` 가 **빈** 기업뿐이다 ────────────────────
    # 그래서 '적은 글에 이미 있는가' 를 보지 않는다. 볼 글이 없다.
    segments: List[str] = []

    if company.sector_major:
        segments.append(f"[{company.sector_major}]")

    # 못 읽는 값(`투자 유치 협의중` 같은 자유 문장)은 `None` 이 되어 **토막째
    # 빠진다.** 사람이 아무 글자나 넣을 수 있게 된 이상, 못 읽는 것을 그대로
    # 실어 투자사에게 보내는 쪽이 훨씬 나쁘다 — 빼면 그 항목만 없는 문구가 되고,
    # 그것은 값이 비었을 때와 똑같은 모양이라 읽는 사람이 이상하게 보지 않는다.
    revenue = format_eok(company.revenue_recent)
    if revenue is not None:
        segments.append(f"매출 {revenue}")

    funding = format_eok(company.funding_total)
    if funding is not None:
        segments.append(f"누적투자금액 {funding}")

    raise_target = format_eok(company.raise_target)
    if raise_target is not None:
        segments.append(f"{raise_target} 투자유치중")

    pre_value = format_eok(company.pre_value)
    if pre_value is not None:
        segments.append(f"Pre Value 약 {pre_value}")

    edge = pitch_edge(company.competitiveness)      # 5줄 이상이면 안 싣는다(과제 187)
    if edge:
        segments.append(edge)

    return " | ".join(segments)


def company_summary(company: CompanyView) -> str:
    """Return the manual/cached summary if present, else auto-compose (수동 수정본 우선).

    **`summary` 는 지금 아무 데서도 채우지 않는다.** 화면의 수정 창에도
    (`routers/companies.CompanyIn`), 시트 가져오기에도(`services/sheet_import`
    가 "요약문(summary)은 임포트하지 않는다" 라고 적어 둔 그 칸이다) 넣는 길이
    없어 개발 사본 344곳이 전부 비어 있다. 그래서 실제로 나가는 것은 언제나
    아래 `auto_company_summary` 이고, `딜 소개 문구에 적은 것이 무조건 나간다`
    는 규칙이 이 한 줄에 가려지지 않는다.
    """
    if company.summary and company.summary.strip():
        return company.summary.strip()
    return auto_company_summary(company)


def render_template(text: str, contact: ContactView, company_name: Optional[str] = None,
                    ir_drive_url: Optional[str] = None,
                    company_count: Optional[int] = None,
                    company_list: Optional[str] = None,
                    file_links: Optional[str] = None) -> str:
    """Substitute template variables for a given contact.

    Supported: {담당자명} {직함} {투자사} {기업명} {ir_drive_url} {개수} {기업목록} {자료링크}
    Unknown {…} tokens are left untouched (so authors can spot typos).

    `{자료링크}` 는 **더 이상 채우지 않는다**(구글 드라이브 링크 방식 폐기).
    치환 목록에는 남아 있어야 옛 문구에 적힌 토큰이 빈칸으로 지워진다.

    `{기업목록}` 은 IR 자료 전달에서 "[기업2] 샘플애그" 처럼 **딜 소개에서 붙은
    번호**로 채운다(`services/deal_numbers.py`). 투자사는 그 번호로 기억하고 있어서,
    다른 번호로 짚으면 서로 다른 기업 이야기를 한다. 모양(`[기업2]`)도 딜 소개
    문구와 같은 자리에서 나온다(`deal_numbers.label`).
    """
    mapping = {
        "{담당자명}": contact.name or "",
        # 직함은 항상 존칭을 붙여서 치환한다(아래 greeting_title 참고).
        "{직함}": greeting_title(contact),
        "{투자사}": contact.firm or "",
        "{기업명}": company_name or "",
        "{ir_drive_url}": ir_drive_url or "",
        # 안내문 "핵심 딜 {개수}개사 …" 용 — 선택된 기업 수를 자동 반영.
        "{개수}": str(company_count) if company_count is not None else "",
        "{기업목록}": company_list or "",
        # **폐기한 자리.** 구글 드라이브 링크를 문구에 실어 보내는 방식은
        # 그만뒀다(자료는 사람이 PC 카톡에서 파일로 첨부한다). 그런데 치환
        # 자체는 남겨 둔다 — 모르는 `{…}` 는 그대로 두는 것이 이 함수의 규칙
        # 이라, 여기서 빼면 손으로 고쳐 둔 문구에 남아 있는 `{자료링크}` 가
        # **글자 그대로 투자사 카톡방에 나간다.** 빈칸으로 지우는 편이 맞다.
        "{자료링크}": file_links or "",
    }
    out = text
    for key, value in mapping.items():
        out = out.replace(key, value)
    return _fix_honorific(out)


#: 인사말에서만 직함으로 더 인정하는 낱말.
#:
#: 방 이름의 어휘(`room_name` 의 `_TITLE_WORDS`)를 바탕에 두고 **직급·자격만**
#: 더한다. 방 이름 쪽 어휘를 넓히면 이미 연결해 둔 카톡방과 글자가 어긋나
#: 발송이 조용히 건너뛰어진다 — 인사말에는 그 제약이 없다.
_GREETING_TITLE_WORDS = ("대리", "사원", "주임", "선임", "수석", "책임",
                         "변호사", "회계사", "변리사", "고문", "감사")


def name_carries_title(name: Optional[str]) -> bool:
    """이름 칸에 직함이 함께 적혀 있는가 — '최가온 대리 심사역'.

    딜 소싱 명단은 사람이 시트에 손으로 적어 온 것이라, 이름 칸에 직함이 섞여
    있는 줄이 있다. 그걸 모르고 직함을 또 붙이면 **'… 대리 심사역 심사역님'** 이
    나간다(사용자가 실제로 받은 문구다).

    **낱말이 따로 떨어져 있을 때만** 직함으로 본다. '김이사' 처럼 직함처럼
    보이는 이름을 잘라 내면 안 되기 때문이다(`room_name.split_name_title` 과
    같은 조심).
    """
    from . import room_name

    tokens = room_name.normalize_space(name or "").split(" ")
    if len(tokens) < 2:
        return False
    last = tokens[-1]
    if last.endswith("님"):
        return True
    # '이사/변호사' 처럼 빗금으로 이어 적기도 한다 — 앞쪽 낱말로 가른다.
    return room_name.looks_like_title(last.split("/")[0].strip(),
                                      _GREETING_TITLE_WORDS)


def primary_title(title: Optional[str]) -> str:
    """여러 직함이 이어져 있으면 **앞의 하나**만 부른다.

    명함에는 '팀장 / 수석심사역', '부장 / 본부장 / FRM' 처럼 겸직과 자격을 함께
    적어 둔다. 그대로 부르면 '한지우 팀장 / 수석심사역님' 이 되어 인사말로
    읽히지 않는다. 앞에 적힌 것이 그 사람을 부르는 직함이고, 뒤로 갈수록 겸직·
    자격증이 온다.

    **직함 칸의 값은 고치지 않는다** — 사람이 적어 둔 명함 정보다. 부를 때만
    하나를 고른다.
    """
    t = (title or "").strip()
    if "/" not in t:
        return t
    return t.split("/")[0].strip() or t


def greeting_title(contact: "ContactView") -> str:
    """인사말에 들어갈 직함. `{직함}` 이 이 값으로 바뀐다."""
    if name_carries_title(contact.name):
        # 이름이 이미 직함을 달고 있다. **존칭만** 붙인다 — 여기서 직함을 또
        # 붙이면 '최가온 대리 심사역 심사역님' 이 된다. 빈 직함과 같은 길로
        # 보내면 `_fix_honorific` 이 앞의 공백을 지워 '… 심사역님' 이 된다.
        return "님"
    return honorific_title(primary_title(contact.title))


def honorific_title(title: Optional[str]) -> str:
    """직함에 존칭('님')을 보장한다.

    시트 데이터가 뒤섞여 있다:
      - '대표님', '팀장님', '이사님'  → 이미 '님' 포함
      - '심사역', '파트너'            → '님' 없음 → 붙여야 함
    직함이 비어 있으면 '님'만 반환해 '{담당자명} {직함}' 이 '홍길동님' 이 되게 한다
    (뒤의 _fix_honorific 가 이름과 '님' 사이 공백을 정리).
    """
    t = (title or "").strip()
    if not t:
        return "님"
    return t if t.endswith("님") else t + "님"


def _fix_honorific(text: str) -> str:
    """존칭 표기 정리.

    1) '대표님님' 처럼 겹친 존칭을 하나로 (템플릿이 '{직함}님' 으로 쓰인 경우).
    2) 이름과 존칭 사이 공백 제거: '홍길동 님' → '홍길동님'
       (직함이 비어 '{직함}' 이 '님' 만으로 치환된 경우를 자연스럽게 만든다.
        '대표님' 처럼 앞이 공백이 아닌 경우는 영향 없음.)
    """
    while "님님" in text:
        text = text.replace("님님", "님")
    text = re.sub(r"[ \t]+님", "님", text)
    return text


def pick_opening_kind(has_history: bool) -> str:
    """First-contact vs re-contact opening selection based on prior send history."""
    return "opening_re" if has_history else "opening_first"


def compose_message(
    opening_body: str,
    closing_body: str,
    contact: ContactView,
    companies: Optional[List[CompanyView]] = None,
    stage: int = STAGE_DAY1,
    include_opening: bool = True,
    company_list: Optional[str] = None,
    file_links: Optional[str] = None,
    link_blocks: Optional[List[str]] = None,
    after_body: str = "",
    footer: str = "",
) -> ComposeResult:
    """Assemble the final Kakao message text for one contact.

    Day1 includes numbered company summaries (`[기업1] …`); remind/meeting
    stages omit them.

    ``include_opening=False`` 는 인사말을 빼고 본문만 보낸다. 이미 대화가 오간
    방에 한 줄만 덧붙일 때는 매번 "안녕하세요, ○○○ 님" 을 다시 붙이는 편이
    오히려 어색하다(선호 분야를 되묻는 문구가 그렇다).

    ``after_body`` 는 본문이 나간 뒤 같은 방에 **따로 한 통**으로 붙는다
    (`parts` 의 마지막). 비면 지금까지와 같다.

    ``footer`` 는 서명이다 — 글 **맨 끝**(기업 목록 아래)에 빈 줄 하나 두고 붙는다.
    `after_body` 가 있으면 그 한 통의 끝이다 — 메일은 통을 한 글로 잇기 때문에
    본문 끝에 두면 서명이 글 가운데에 낀다. 비면 지금까지와 같다.
    """
    warnings: List[str] = []
    companies = companies or []
    count = len(companies) if stage == STAGE_DAY1 else 0

    opening = render_template(opening_body, contact, company_count=count,
                              company_list=company_list,
                              file_links=file_links).strip()
    # 실제 운영 문구에서 안내문("핵심 딜 N개사 …/관심 가시는 기업 있으시면 IR Deck …")은
    # 기업 목록 '위'에 온다. closing_body는 그 안내문을 담는다.
    intro = render_template(closing_body, contact, company_count=count,
                            company_list=company_list,
                            file_links=file_links).strip()

    parts: List[str] = [opening, "", intro] if include_opening else [intro]

    if stage == STAGE_DAY1:
        if not companies:
            warnings.append(NO_COMPANIES)
        # 번호는 `deal_numbers` 가 정한다 — 회차에 남는 `position` 과 자료
        # 전달의 "[기업2] …" 이 같은 자리에서 나와야 서로 어긋나지 않는다.
        # **모양도 거기서 나온다**(`label`) — 투자사는 받은 글자 그대로
        # 기억해서 답하므로("기업2 자료 주세요"), 자료 전달이 다른 모양으로
        # 짚으면 같은 기업을 두 이름으로 부르게 된다.
        for idx, company in deal_numbers.numbered(companies):
            summary = company_summary(company)
            parts.append("")  # blank line separator
            parts.append(f"{deal_numbers.label(idx)} {summary}")

    body = "\n".join(parts).strip()
    # 안내문은 기업 목록 '위'에 놓인다 — 끝에 덧붙일 말을 거기 적으면 글 중간에 낀다.
    after = render_template(after_body, contact, company_count=count).strip()
    tail = render_template(footer, contact, company_count=count).strip()
    if tail and after:
        after = f"{after}\n\n{tail}"
    elif tail:
        body = f"{body}\n\n{tail}"

    # ── 여러 통으로 나눠 보내는 길 ─────────────────────────────────────
    #
    # `link_blocks` 를 받으면 그 덩어리를 한 통씩 순서대로 던지고 마지막에
    # 본문을 붙인다.
    #
    # **지금 이 길을 쓰는 곳은 없다.** 자료 전달이 구글 드라이브 링크를 이렇게
    # 나눠 보냈는데 그 방식을 폐기했다(0053) — 자료는 사람이 PC 카톡에서 파일로
    # 첨부한다. 길 자체는 남겨 둔다: 발송 프로그램이 0.2.0 부터 `parts` 를
    # 그대로 보내게 되어 있어(`SendItem.parts_json`), 다시 나눠 보낼 일이
    # 생겼을 때 양쪽을 함께 되살릴 필요가 없다.
    bubbles: List[str] = []
    if link_blocks:
        bubbles = [b.strip() for b in link_blocks if b.strip()]
        # 템플릿이 {자료링크} 로 링크를 이미 품고 있으면 본문에서 걷어낸다 —
        # 그대로 두면 같은 링크가 두 번 나간다.
        if file_links and file_links in body:
            body = body.replace(file_links, "").strip()
        if body:
            bubbles.append(body)

    if after:
        bubbles = [b for b in (bubbles or [body]) if b] + [after]

    text = ("\n\n".join(bubbles) if bubbles else body).strip() + "\n"
    char_count = len(text)
    too_long = char_count > MESSAGE_WARN_CHARS
    if too_long:
        warnings.append(
            f"메시지가 {char_count}자로 {MESSAGE_WARN_CHARS}자를 초과했습니다 "
            "(카톡 장문 붙여넣기 안정성 주의)."
        )

    return ComposeResult(text=text, char_count=char_count, too_long=too_long,
                         warnings=warnings, parts=bubbles)
