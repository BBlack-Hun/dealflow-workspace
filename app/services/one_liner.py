"""스타트업DB 칸 → IR 기업현황 `딜 소개 문구` 의 **자동 조합** — 재료를 고치면 따라온다.

**재료 칸을 저장하면 문구가 따라 바뀐다**(과제 168 · 170 — "컬럼에 내용 기입하면 딜소개
문구 자동으로 기입되게"). 단 **사람이 쓴 문장은 저절로 안 덮는다** — 따라 바뀌는 것은
칸이 비었거나, 칸의 글자가 **고치기 전 재료로 만든 조합값 그대로**일 때뿐이다(`follow`).
손으로 쓴 문장을 조합으로 갈아 끼우는 길은 예전 그대로 사람이 고르는 자리다 —
[자동 조합으로 바꾸기](창) · [전체 자동조합] · `POST /api/companies/{id}/one-liner`.
아래 `따라 고치기` 칸을 보라.

시트를 쓰던 사람은 **스타트업DB 탭**(기업 한줄 소개 · 연도별 매출 · 누적투자금액 ·
투자유치희망금액 · Pre Value · 특이사항)에 값을 넣는다. 그런데 정작 딜소개에
쓰이는 것은 옆 탭의 한 칸이라, 같은 내용을 **두 번 적고 있었다.**
그래서 여기서 그 칸들을 이어 붙여 한 줄을 만든다.

    기업 한줄 소개 | 매출 … | 누적투자금액 N억 | N억 투자유치중 | Pre Value N억 | 특이사항

**만든 줄이 서는 자리는 IR 기업 현황 탭 하나다**(`one_liner`, 머리글
`딜 소개 문구`). 재료가 있는 스타트업DB 탭에는 재료가 그대로 보인다
(`business_desc`, 머리글 `기업 한줄 소개`) — 넣는 자리에 조합 결과가 서면
무엇을 고쳐야 그 줄이 바뀌는지 알 수 없다(0058).

**형식은 지어낸 것이 아니라 실데이터에서 세어 뽑았다.** 344행의 `한줄 소개`·
`사업분야` 를 `|` 로 쪼개 표기를 세어 보면 아래가 가장 많다 — 사람이 쌓아 온
표기가 정답이라, 새로 만드는 줄도 같은 모양이어야 섞어 놓고 봤을 때 티가 안 난다.

    · 매출          `매출 13억`      (연도가 둘 이상이면 `매출 23년 A, 24년 B, 25년 C` —
                                      한줄 소개의 `매출 13억` 토막 자리에 선다, 과제 214)
    · 누적투자금액   `누적투자금액 11억`   (`누적투자 …` 보다 흔하다)
    · 투자유치       `30억 투자유치중`     (`투자유치 30억` 보다 두 배 넘게 흔하다)
    · Pre Value     `Pre Value 200억`   (대소문자는 이 모양이 가장 많다)

**금액은 고치지 않는다.** 연도별 매출은 원본에 `8.2억` · `1,224백만원` ·
`150억 ~ 200억` · `4월 기준 3억` 이 한 칸에 섞여 있어서, 숫자로 바꾸려면 단위를
판별해야 한다. 잘못 읽으면 100배가 틀어진 채 딜소개 문구에 실려 나간다 —
**적힌 그대로** 옮기고 단위를 붙이거나 다듬지 않는다.
(누적투자금액·투자유치·Pre Value 도 **적은 그대로**다 — 0074 부터 이 셋도
글자로 담긴다. 문구에 실을 수량은 화면·딜소개와 같은 `format_eok`
(= `services/amount.py`)가 고른다. 표와 문구가 다른 숫자를 보이면 안 된다.)

`funding_status`(투자현황)는 **쓰지 않는다.** (그 칸은 이제 화면에도 없다 —
`app/models.py` 의 그 칸 주석. 아래 이유는 왜 그런 칸이 되었는지까지 말해 준다.) 이름만 보면 '진행 상태' 같지만
실데이터 344행 중 335행이 `한줄 소개` 와 **글자까지 똑같은 사본**이고, 나머지도
`메일함에 없음, 자료 필요` 같은 메모다. 그대로 붙이면 한 줄 소개 안에 한 줄
소개가 통째로 한 번 더 들어간다.
"""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import List, Optional, Tuple

from sqlalchemy.orm.attributes import get_history

from ..models import IrCompany, SeriesACompany
from . import amount, revenue_years
from .message_composer import format_eok, pitch_edge

# 조합에 쓰는 칸. 다른 곳(화면 안내·테스트)에서 "무엇이 합쳐지는가"를 물을 때
# 목록을 두 벌로 적지 않게 여기 한 군데만 둔다.
SOURCE_FIELDS = [
    # 이름이 `사업분야` 였다. 그런데 IR 기업 현황에 `대분류`(`sector_major`
    # — 2026-09 까지 이름이 `사업분야 대분류` 였다)가 따로 있어서 **같은 말이 서로 다른 두 칸**을 가리켰다 —
    # 하나는 갈래(`헬스케어`)고 이 칸은 문장이다. 그래서 한동안 `사업 설명`
    # 이라 불렀는데, 그때는 이 칸이 표 어디에도 없어 맞출 상대가 없었다.
    # 이제 **스타트업DB 표의 `기업 한줄 소개` 가 곧 이 칸**이라(0058) 화면
    # 이름을 그것으로 맞춘다. 두 벌로 두면 화면과 이 목록이 갈린다.
    ("business_desc", "기업 한줄 소개"),
    # 연도별 매출은 해마다 바뀌어 여기 못 박지 않는다 — 올해 기준 지난 세 해 · 올해 ·
    # 내년 예상(`ir_revenue` · #75 · 과제 168).
    ("funding_total", "누적투자금액"),
    ("raise_target", "투자유치 진행금액"),
    ("pre_value", "Pre Value"),
    ("competitiveness", "특이사항"),
]

# 연도별 매출 칸(`_revenue_segment`) — **오래된 해부터** 늘어놓는다. 한 해뿐일 때는
# 맨 뒤가 가장 최근이다.
#
# 짝(`revenue_years.shown`)의 뒷값은 한 줄에 적을 **연도 글자**다. `2023년` 이 아니라
# `23년` 인 것은 실데이터가 그렇게 적기 때문이다 — 매출 토막 안의 연도 표기를 세면
# `23년` 꼴 25회 · `2023년` 꼴 6회다.
#
# **22년은 한동안 일부러 빼 두었다.** 그때 근거는 "소개 문구에 22년 매출을 적은
# 예가 시트에 하나도 없다" 였다. 그 근거가 **지금은 성립하지 않아서 되돌린다** —
# 22년 값이 136곳에 쌓였고(그중 92곳이 금액), 사용자가 22·23년 매출도 소개에
# 나오게 해 달라고 직접 요청했다. 사람이 22년을 안 적었던 것은 그 해가 필요
# 없어서가 아니라 **한 줄에 한 해만 적는 표기**를 쓰고 있었기 때문이고, 여러
# 해를 늘어놓게 된 지금은 뺄 이유가 없다.
#
# ── 이제 해를 **못 박지 않는다** (#75) ──
# 표 · 창과 같은 해, 곧 올해 기준 **지난 세 해**다(`services/revenue_years.shown`).
# 2026년이면 23·24·25년 — 위에서 되돌린 22년은 표에서 빠지면서 조합에서도 빠진다
# (값은 그대로 남는다). 표에 안 보이는 해가 문구에만 실리면 무엇을 고쳐야 그 토막이
# 바뀌는지 화면에서 알 수 없다. 해가 바뀌면 저절로 한 해씩 넘어간다.
#
# ── 올해 · 내년 예상도 싣는다 (과제 168 · 170) ──
# 사용자가 차례를 정했다: `23년 · 24년 · 25년 · 26년 매출, 27년 예상매출액`. 표에 선 칸
# 그대로라(`revenue_years.columns` — 올해 `revenue_recent` · 내년 `forecast`) 위 규칙과도
# 맞는다. 내년 칸은 `27년(예상) 30억` 으로 적어 실제 매출과 갈라 읽히게 한다.


def _text(value: Optional[str]) -> str:
    return (value or "").strip() if isinstance(value, str) else ""


# 시트에서 옮겨 온 글자 안의 **구분자 흔들림**. `|` 를 치려다 같은 자리의 다른
# 글자를 친 흔적이 그대로 남아 있다 — 대문자 `I` · 소문자 `l` · 한글 자모 `ㅣ`.
# 344행의 사업분야·특이사항 중 22개 값이 여기 걸린다(전부 눈으로 확인했다).
# `I`·`l` 은 **앞뒤에 공백이 있을 때만** 구분자로 본다 — 그래야 낱말 속 글자를
# 가르지 않는다. `ㅣ` 는 홀로 쓰이는 낱자라 붙어 있어도 낱말의 일부일 수 없다.
_SEPARATOR = re.compile(r"\s*\|\s*|\s+[Il]\s+|\s*ㅣ\s*")
# `-` 하나만 적힌 토막. 시트에서 '해당 없음'을 그렇게 적어 뒀다.
# 그대로 이어 붙이면 `… | - | …` 라는 **빈 칸이 보이는 줄**이 된다.
_PLACEHOLDER = re.compile(r"^[-–—·.\s]*$")
# 금액에 단위가 적혀 있나(`8.2억` · `5천만원`) — `company_sync.UNIT` 과 같은 규칙.
_UNIT = re.compile(r"[억만천원]")
# 기업 한줄 소개 안의 **매출만 적힌 토막** — `매출 13억` · `매출액: 3.2억` · `25년 매출 13억` ·
# `매출 3억(25년 기준)`. 금액 · 연도 · 단위 말고 다른 말이 섞이면(`매출 3억 흑자 전환`) 아니다
# (과제 214 — `_swap_revenue`). 운영 사본에서 매출이 든 토막 74개 중 58개가 이 모양이다.
_REVENUE_ONLY = re.compile(
    r"^(?:(?:20)?\d{2}\s*년\s*)?(?:예상\s*)?매출(?:액)?(?:[\s\d.,~+\-()년월억만천백원약:]|기준|예상)*$")
# 기업 한줄 소개에서 **회사 매출 숫자를 말하는 토막** — 토막(` | ` · `/` 로 가른 조각)이 매출로
# 시작하고 곧 숫자 · `:` · `약` · `예상` 이 온다: `매출 13억` · `25년 매출 …` · `2026매출 2,5억` ·
# `매출 11억 원 이상` · `연매출 30억` · `총매출 …` · `(25년) 매출 …` · `FY25 매출 …`. 문장 속에
# 섞인 매출(`30억 원대 매출을 기반으로` · `반복매출 구조` · `…매출 5배 성장 경력`)이나 매출로
# 시작하는 사업 설명(`매출채권 기반 선정산` · `매출 데이터 기반 대출`)은 회사 매출 숫자 토막이
# 아니라서 칸의 여러 해를 막지 않는다 — 막던 때는 그 낱말 하나로 연도별 매출이 통째로
# 빠졌다(12/03 사용자 "23년~27년 매출 반영안됨", 운영 3곳). `_says_revenue` 가 이것과
# `_REVENUE_ONLY` 를 함께 본다(매출만 적힌 토막은 늘 매출 토막이다).
_REVENUE_LEAD = re.compile(
    r"^[\s(\['‘’]*(?:FY\s*)?(?:(?:20)?\d{2}\s*년?\s*\)?\s*)?(?:예상\s*)?(?:연간?\s*|총\s*)?"
    r"매출(?:액)?\s*(?:[\d:(약~]|예상|기준|$)")
# 예상 칸 값에 사람이 적어 둔 `(예상)` · `예상` — 연도 글자(`27년(예상)`)가 이미 말한다(과제 214).
_FORECAST_NOTE = re.compile(r"\s*\(\s*예상\s*\)|\s*예상\s*")


def _clean(value: Optional[str]) -> str:
    """시트에서 온 긴 글자를 한 줄에 붙일 수 있게 다듬는다.

    **내용은 손대지 않는다.** 구분자를 ` | ` 한 가지로 맞추고, `-` 하나만 적힌
    빈 토막을 뺄 뿐이다. 저장된 값 자체는 그대로 두고 **보여줄 때만** 다듬는다 —
    사람이 적어 둔 원문을 코드가 고쳐 쓰기 시작하면 되돌릴 수가 없다.
    """
    text = _text(value)
    if not text:
        return ""
    parts = [p.strip() for p in _SEPARATOR.split(text)]
    return " | ".join(p for p in parts if p and not _PLACEHOLDER.match(p))


def _is_amount(value: str) -> bool:
    """이 매출 칸이 **금액**인가, 아니면 '아직 못 찾았다'는 메모인가.

    실데이터 매출 칸에는 `최근데이터 확인X`(55) · `확인안됨`(40) · `검색안됨`(36) ·
    `매출액 없음`(1) 이 들어 있다. 그대로 옮기면 소개 문구가
    `매출 24년 확인안됨` 이 되어 그냥 안 쓴 것만 못하다.

    가르는 기준은 **숫자가 한 자라도 있는가** 하나다. 메모들은 대개 숫자가 없고,
    반대로 `4월 기준 3억`·`1.5억 목표`·`10억 이상` 처럼 말이 섞인 금액은 숫자가
    있어서 살아남는다 — 금액이면 손대지 않고 그대로 내보낸다.

    **숫자를 품은 메모**만 하나 따로 짚는다. `23, 24, 25 매출액 없음` 의
    23·24·25 는 금액이 아니라 **연도**다. 숫자 규칙만으로는 이런 줄이 그대로
    통과해 `매출 23, 24, 25 매출액 없음` 으로 나간다. 매출 칸에 든 값 639개 중
    `없음` 이 든 것은 4개뿐이고 **넷 다 이런 메모다** — 금액 쪽에 `없음` 이
    붙은 예는 하나도 없어서, 이 낱말 하나로는 금액을 잘못 버릴 일이 없다.
    (위에서 `매출액 없음` 을 이미 메모로 세어 두고도 마침 숫자가 없어서 걸렸을
    뿐이다. 같은 메모의 **숫자 든 변형**을 이제 함께 거른다.)
    """
    if "없음" in value:
        return False
    return any(ch.isdigit() for ch in value)


def _yy(year: int) -> str:
    return f"{year % 100:02d}"


def ir_revenue(year: Optional[int] = None, legacy: bool = False) -> List[Tuple[str, str, bool]]:
    """IR 기업에서 조합에 싣는 매출 칸 `[(칸, 연도 글자, 단위가 억인 칸인가)]` — 오래된 해부터.

    표의 차례 그대로다(`revenue_years.columns`): 지난 세 해 · 올해(`revenue_recent`) ·
    내년 예상(과제 168 · 170 — "23년 · 24년 · 25년 · 26년 매출, 27년 예상매출액").
    올해 · 내년 칸은 단위가 억으로 정해진 칸이라 `18.3` → `18.3억` 으로 단위를 붙여 싣는다
    (`revenue_years.roll_over` 와 같은 규칙). 지난 해 칸은 **적힌 그대로**다(아래).

    `legacy` 는 과제 168 전의 모양(지난 세 해만)이다 — 그때 만들어 둔 줄을 알아보는 데만
    쓴다(`_auto_texts`).
    """
    year = year or revenue_years.this_year()
    rows = [(f, f"{yy}년", False) for f, yy in revenue_years.shown(year)]
    if legacy:
        return rows
    rows.append(("revenue_recent", f"{_yy(year)}년", True))
    ahead = revenue_years.forecast(year)
    if ahead:
        rows.append((ahead[0], f"{_yy(year + 1)}년(예상)", True))
    return rows


def series_a_revenue(year: Optional[int] = None) -> List[Tuple[str, str, bool]]:
    """Series A 줄에서 싣는 매출 칸 — 지난 세 해 · 올해 · 내년 예상(그 표에 판 해만, 0112).

    그 표의 매출 칸은 모두 단위 억 글자다(`models.SeriesACompany`).
    """
    year = year or revenue_years.this_year()
    return [(f"revenue_{y}", f"{_yy(y)}년(예상)" if y > year else f"{_yy(y)}년", True)
            for y in range(year - revenue_years.SHOWN, year + 2)]


def _unit(value: str) -> str:
    """단위가 억인 칸의 맨 숫자에 `억` 을 붙인다(`18.3` → `18.3억`). 단위가 적힌 글은 그대로."""
    return value if _UNIT.search(value) else (amount.phrase(value) or value)


def _revenue_segment(written: List[Tuple[str, str]]) -> str:
    """`매출 …` 토막 — `_revenue_written` 이 고른 해들로. 지난 해 칸은 **적힌 그대로**다 —
    단위를 붙이거나 고치지 않는다. (단위가 억으로 정해진 올해 · 내년 칸만 맨 숫자에 `억` 을
    붙인다 — `ir_revenue`.)

    - 한 해뿐   `매출 13억`
    - 여러 해   `매출 23년 2억, 24년 4억, 25년 11억, 26년 15억, 27년(예상) 30억`
    - 예상뿐    `매출 27년(예상) 30억`

    **한 해뿐일 때 연도를 안 붙이는 것도 잰 결과다.** 사람이 쓴 매출 토막 중
    `매출 …` 로 시작하는 짧은 것 139개에는 연도가 없고, 연도를 적은 17개는
    하나같이 연도를 **앞에** 둔다(`25년 매출 13억`). 한 해짜리에 연도를 붙이면
    139개 쪽과 어긋나고, 그렇다고 `25년 매출 13억` 으로 뒤집으면 여러 해일 때의
    모양과 갈린다. 그래서 한 해는 연도 없이 둔다.

    여러 해의 모양은 실데이터에 **그대로 있는 줄**에서 가져왔다 —
    `매출 23년 2억, 24년 4억, 25년 11억` 이 글자까지 이 모양이다(쉼표를 뺀
    같은 모양이 하나 더 있다). 사람이 쓴 여러 해 표기에는 해마다 `매출` 을
    되풀이하는 꼴(`24년 매출 122억, 25년 매출액 270억`)도 있지만 그것은 쓰지
    않는다. `매출` 이 두 번 나오면 이 줄을 다시 읽어 토막을 가를 때 **두 토막**
    으로 보이고, compose_one_liner 의 '앞에서 이미 말했는가' 검사와도 엉킨다.

    ── 예전에 한 해만 쓰던 이유와, 그것을 왜 뒤집는가 ──
    이 함수는 한동안 **가장 최근 한 해만** 내보냈다. 근거는 기존 `한줄 소개` 와
    글자까지 맞춰 본 대조였다(가장 최근 한 해 40.9% vs 여러 해 6.8%). 그 수치는
    지금 사본에서도 그대로다 — 코드가 만든 줄을 빼고 **사람이 쓴 53곳**만 봐도
    `매출 {가장 최근}` 41.5% · 여러 해 0.0% 다.

    그런데도 여러 해로 가는 것은, 저 대조가 답할 수 있는 질문이 **"사람이 지금까지
    무엇을 적어 왔나"** 뿐이기 때문이다. 사람이 한 해만 적어 온 것은 손으로 옮겨
    적는 칸에서 **가장 적게 쓰고 가장 많이 전하는 선택**이었다. 자동 조합에는 그
    비용이 없고, 사용자는 "22·23년 매출도 반영되어야 한다"고 **명시적으로** 요청
    했다. 즉 이 대조는 *표기의 모양*을 고르는 데는 여전히 근거지만(그래서 위의
    `매출 23년 A, 24년 B` 를 실데이터에서 골랐다) *몇 해를 실을지*를 정하는
    근거로는 쓰지 않는다.

    (되돌리고 싶어지면 이 함수만 고치면 된다. 다만 **형식을 바꾸면 예전에 자동
    으로 만들어 둔 줄이 '사람이 쓴 값' 으로 보여 더는 따라오지 않는다** — 그래서
    바꾸기 전 모양을 `ir_revenue(legacy=True)` 로 남겨 두고 함께 알아본다(`_auto_texts`).
    과제 168 이 올해 · 내년 칸을 더할 때 테스트 사본에서 15곳이 그랬다. 과제 214 가 조합
    규칙을 바꿀 때도 같은 이유로 그 전 규칙을 `before_214` 로 남겼다.)
    """
    if not written:
        return ""
    # 한 해뿐이어도 **예상**이면 연도를 붙인다 — 안 붙이면 실제 매출로 읽힌다.
    if len(written) == 1 and "예상" not in written[0][0]:
        return f"매출 {written[0][1]}"
    return "매출 " + ", ".join(f"{year} {value}" for year, value in written)


def _revenue_written(company, revenue=None, before_214: bool = False) -> List[Tuple[str, str]]:
    """싣는 매출 `[(연도 글자, 금액 글자)]` — 오래된 해부터, 금액이 아닌 메모는 뺀다.

    예상 칸(`27년(예상)`)의 값에 사람이 `30억(예상)` 처럼 `예상` 을 또 적었으면 그 말을 뺀다 —
    안 빼면 `27년(예상) 30억(예상)` 으로 두 번 찍힌다(과제 214 — 운영의 27년 예상 값 32개가 이 모양). 금액은 그대로다.
    `before_214` 는 그 전 모양이다 — 그때 만든 줄을 알아보는 데만 쓴다(`_auto_texts`).
    """
    written = []
    for attr, year, unit in (ir_revenue() if revenue is None else revenue):
        value = _text(getattr(company, attr, None))
        if not (value and _is_amount(value)):
            continue
        if not before_214 and "예상" in year and "예상" in value:
            value = _FORECAST_NOTE.sub("", value, count=1).strip() or value
        written.append((year, _unit(value) if unit else value))
    return written


def _says_revenue(text: str) -> bool:
    """이 글에 **회사 매출 숫자를 말하는 토막**이 있나 — ` | ` · `/` 로 가른 조각 중 하나가
    매출 토막이면(`_REVENUE_LEAD` · `_REVENUE_ONLY`). 문장 속에 섞인 매출 낱말은 세지 않는다."""
    return any(_REVENUE_ONLY.match(piece) or _REVENUE_LEAD.match(piece)
               for part in text.split(" | ") for piece in re.split(r"\s*/\s*", part))


def _swap_revenue(head: str, revenue: str) -> str:
    """기업 한줄 소개의 **매출만 적힌 토막** 자리에 칸의 여러 해 토막을 넣는다(과제 214).

    시트에서 온 한줄 소개에는 `설명 | 매출 13억 | …` 처럼 한 해짜리 매출이 따로 적혀 온 줄이
    많다. 예전에는 '앞에서 이미 매출을 말했다' 고 보고 칸의 여러 해를 통째로 건너뛰어, 딜 소개
    문구에 **한 해만** 실렸다 — "년매출액 딜소개문구에 모두 빠지지 않게"(과제 214). 운영에서
    연도별 매출이 두 해 이상인 자동 문구 중 32곳이 이것 때문에 한 해뿐이었다.

    · 바꾸는 것은 **매출만 적힌 토막**뿐이다(`_REVENUE_ONLY`). `매출 3억 흑자 전환` 처럼 매출
      토막에 다른 말이 섞이면 떼어 내면 사람이 쓴 말이 잘린다 — 그대로 두고 칸도 안 붙인다.
    · 매출로 시작하지 않는 문장 속 매출(`반복매출 구조`)은 매출 토막으로 세지 않는다
      (`_says_revenue`) — 그 문장은 그대로 두고 매출 토막만 바꾼다.
    · 매출 토막이 둘이면 첫 자리에 하나만 선다(같은 말이 두 번 서지 않게).
    · 부르는 쪽이 **칸에 두 해 이상**일 때만 부른다. 연도 없는 `매출 13억` 을 다른 해 한 칸
      (`매출 9억`)으로 바꾸면 어느 해 매출인지 흐려진다.
    """
    parts = head.split(" | ")
    hits = [i for i, p in enumerate(parts) if _says_revenue(p)]
    if not hits or not all(_REVENUE_ONLY.match(parts[i]) for i in hits):
        return head
    parts[hits[0]] = revenue
    return " | ".join(p for i, p in enumerate(parts) if i not in hits[1:])


def _eok_segment(value, template: str) -> str:
    """금액 글자 → `{}` 자리에 금액 표기를 넣은 토막. **못 읽으면 토막째 뺀다.**

    빠지는 것은 셋이다: 빈 칸 · `~`(모름) · 숫자로 못 읽는 글자. 셋 다 문구에
    실을 수량이 없다는 점에서 같다 — 없는 숫자를 지어낼 수 없고, 사람이 적은
    자유 문장을 그대로 실어 투자사에게 보낼 수도 없다.

    **단위까지 붙어서 온다.** 그래서 틀에 `억` 이 없다 — 적어 두면 `5천만원` 을
    적은 순간 `5천만원억` 이 된다. 단위를 아는 곳은 `services/amount.py` 하나다.
    """
    quantity = format_eok(value)
    return "" if quantity is None else template.format(quantity)


def compose_one_liner(company, revenue=None, before_214: bool = False) -> str:
    """스타트업DB 칸들을 이어 붙인 `기업 한줄 소개` 한 줄.

    `before_214` 는 과제 214 전 규칙(한줄 소개에 매출이 있으면 칸의 여러 해를 건너뛰고, 예상
    칸의 `(예상)` 을 그대로 두던 모양)이다 — 그때 만든 줄을 알아보는 데만 쓴다(`_auto_texts`).

    **빈 칸은 토막째 빠진다.** 실데이터는 대부분 일부만 차 있어서(누적투자금액은
    344곳 중 42곳뿐이다) 자리를 비워 두면 `… | | …` 가 줄줄이 남는다.

    사업분야에 **이미 재무까지 적혀 있는 경우가 많다** — 시트를 쓰던 사람이 그
    한 칸에 `설명 | 매출 13억 | 누적투자금액 11억 | …` 을 통째로 적어 왔다.
    같은 항목을 또 붙이면 `매출 13억 … 매출 13억` 처럼 **중복되고 숫자가 어긋난다.**
    그래서 항목마다 '앞에서 이미 말했는가'를 보고 없을 때만 덧붙인다.

    **이 겹침 판정은 이제 여기에만 있다.** 딜 소개 문구
    (`message_composer.auto_company_summary`)에도 같은 검사가 한 벌 더 있었는데,
    그쪽은 갈래째 없앴다 — 사람이 `딜 소개 문구` 에 적어 둔 글이 있으면 아무것도
    덧붙이지 않으므로 판정할 것이 없다.

    **여기서는 없앨 수 없다.** 두 함수는 이름만 닮았지 하는 일이 다르다.
      · 저기는 **나가는 문구**를 정한다. 첫 토막이 사람이 그 칸에 적어 둔
        완성 문장이라, 뒤에 무엇을 붙일지 물을 것 없이 그대로 내보내면 된다.
      · 여기는 **제안을 만든다**(`[자동 조합]` 을 눌렀을 때만 칸에 들어간다,
        #203). 첫 토막은 스타트업DB 의 `기업 한줄 소개` 이고, 그 칸에는 재무가
        통째로 적혀 온 값이 실제로 들어 있다 — 그대로 이어 붙이면 사람이
        누르기도 전에 숫자가 두 번 적힌 제안이 만들어진다.
    즉 저쪽에서 검사가 없어진 것은 '덧붙이기를 그만둬서' 지 '겹침이 없어져서'
    가 아니다. 여기서 계속 덧붙이는 한 이 검사는 남는다.
    """
    head = _clean(getattr(company, "business_desc", None))
    written = _revenue_written(company, revenue, before_214)
    revenue = _revenue_segment(written)
    if not before_214 and len(written) >= 2 and "매출" in head:
        head = _swap_revenue(head, revenue)   # 한줄 소개의 한 해짜리 매출 → 칸의 여러 해
    segments: List[str] = [head] if head else []

    # 이미 말한 내용. 사업분야에 통째로 적혀 온 줄과 겹치지 않게 한다.
    said = head

    # 문장 속 매출 낱말만으로는 안 막는다(12/03). 214 전 모양은 그때 규칙(낱말만 있어도 막음)
    # 그대로 둔다 — 그때 만든 자동 문구를 알아보는 데만 쓴다(`_auto_texts`).
    said_revenue = ("매출" in said) if before_214 else _says_revenue(said)
    if revenue and not said_revenue:
        segments.append(revenue)

    funding = _eok_segment(getattr(company, "funding_total", None), "누적투자금액 {}")
    if funding and "누적투자" not in said:
        segments.append(funding)

    raising = _eok_segment(getattr(company, "raise_target", None), "{} 투자유치중")
    if raising and "투자유치" not in said and "투자 유치" not in said:
        segments.append(raising)

    pre = _eok_segment(getattr(company, "pre_value", None), "Pre Value {}")
    if pre and not any(k in said.lower() for k in ("pre value", "pre-value", "프리벨류", "밸류")):
        segments.append(pre)

    # 특이사항이 5줄 이상이면 싣지 않는다(과제 187 — `message_composer.pitch_edge`).
    edge = _clean(pitch_edge(getattr(company, "competitiveness", None)))
    if edge and edge not in said:
        segments.append(edge)

    return " | ".join(segments)


# --- 따라 고치기 — 비었거나 **자동 조합 그대로**인 칸만 (과제 168 · 170) -----------
#
# 지금 344곳 중 293곳에 **사람이 쓴 한줄 소개**가 들어 있다. 스타트업DB 를 고칠
# 때마다 무턱대고 덮으면 그게 소리 없이 사라진다 — 되돌릴 수 없다.
#
# 한때 사용자는 기본을 **사용자 정의 문구**로 정했다(#203 — "기본 값은 사용자 정의 문구
# 사용"). 그 뒤로는 재료를 고쳐도 칸이 그대로였고 조합값은 화면에 권하기만 했다.
# 11/07 사용자가 다시 요청했다(과제 168 · 170): **재료 칸에 값을 넣으면 딜소개 문구에도
# 저절로 들어가게.** 두 요청을 함께 지키는 규칙이 아래다 — 사람이 쓴 글은 여전히
# 기본이라 안 덮고, 사람이 안 쓴 칸(빈칸 · 조합값 그대로)만 따라온다.
#
#   · 재료를 고쳐 저장, 칸이 비었다            → 새 조합값이 들어간다
#   · IR 기업 — 어느 칸을 저장하든, 칸이 비었다 → 조합값이 들어간다(`_FILL_EMPTY`)
#   · 재료를 고쳐 저장, 칸 = 고치기 전 조합값   → 새 조합값으로 바뀐다
#   · 재료를 고쳐 저장, 칸 = 사람이 쓴 글       → **그대로 둔다**
#   · 같은 저장에서 칸을 비웠다                → 빈 채로 둔다(비우는 것도 사람의 결정)
#   · IR 기업에 기업 한줄 소개가 없다           → 안 만든다(숫자뿐인 문구 — `_HEAD`)
#   · [자동 조합으로 바꾸기] · [전체 자동조합] · `POST …/one-liner`
#                                            → 사람이 쓴 글까지 덮는 길(예전 그대로)
#
# '조합값 그대로인가' 는 표시 칸을 새로 파지 않고 **고치기 전 재료로 다시 만들어 맞춰
# 본다**(`_auto_texts`). 세션 flush 한 자리에서 한다(`follow` — `app/models.py` 가 건다).
# 화면 PATCH · 창 · 시트 올리기 · 따라 고치기(`company_sync`) 어느 길로 재료가 바뀌어도
# 지나고, 바뀐 칸은 같은 flush 의 수정 로그(`edit_log`)에 남는다.
#
# Series A 이상 딜 소싱의 `딜 소개 문구`(`SeriesACompany.deal_pitch`)도 같은 규칙으로
# 그 줄의 매출 · 금액 칸에서 만든다(`series_a_revenue`). 그 표에는 기업 한줄 소개 ·
# 특이사항 칸이 없어 그 두 토막은 빠진다. IR 의 문구와 잇지는 않는다 — 두 칸은 다른
# 표의 다른 값이다(`company_sync` 머리말 · Series A 딜 공유용 문구).
#
# **회사명은 싣지 않는다.** 딜 소개는 기업을 `[기업1]` 번호로 부르고(`deal_numbers`),
# Series A 딜 공유도 소개 속 이름을 번호로 바꾼다(`series_a_share._hide_name`) — 이름을
# 문구에 넣으면 가리던 이름이 그대로 나간다.

AUTO = "auto"        # 칸에 든 글자가 지금 재료로 만든 조합값과 같다
MANUAL = "manual"    # 사람이 쓴 글자다(조합값을 넣은 뒤 손댄 것도 여기다)
EMPTY = "empty"      # 아직 비어 있다


def origin(current: Optional[str], suggestion) -> str:
    """지금 칸에 든 글자가 조합값 그대로인가, 사람이 쓴 것인가. **읽기만 한다.**

    `suggestion` 은 지금 재료로 만든 한 줄(`compose_one_liner`) — 또는 그 모양들
    (`_auto_texts`, 예전 모양 · 지난해 모양까지).
    """
    text = _text(current)
    if not text:
        return EMPTY
    made = {suggestion} if suggestion is None or isinstance(suggestion, str) else suggestion
    return AUTO if text in {_text(m) for m in made} else MANUAL


def _layouts(obj) -> list:
    """이 줄을 조합할 매출 칸 모양들 — 맨 앞이 지금 모양, 뒤는 **알아보기만** 하는 모양.

    지난해 모양은 해가 바뀐 뒤 첫 저장에서 작년에 만든 줄을 알아보려고, 예전 모양은
    과제 168 전에 만든 줄을 알아보려고 둔다. 안 두면 그 줄들이 '사람이 쓴 값' 으로 굳는다.
    """
    year = revenue_years.this_year()
    if isinstance(obj, SeriesACompany):
        return [series_a_revenue(year), series_a_revenue(year - 1)]
    return [ir_revenue(year), ir_revenue(year - 1), ir_revenue(year, legacy=True)]


def _auto_texts(snapshot, layouts) -> set:
    """자동 조합 그대로로 읽는 글자들 — 칸 모양마다 지금 규칙 · 과제 214 전 규칙 둘 다.

    214 전 규칙을 함께 보는 것은 그때 만든 줄이 '사람이 쓴 값' 으로 굳지 않게 하려는 것이다
    (운영에서 한 해만 실린 자동 문구 32곳 · `(예상)` 이 두 번 찍힌 자동 문구가 그 모양이다).
    배포 뒤 한 번 그 줄들을 새 규칙으로 다시 조합한다(`scripts/one_liner_214_recompose.py`).
    """
    return {t for r in layouts for old in (False, True)
            for t in (compose_one_liner(snapshot, r, before_214=old),) if t}


def auto_texts(company) -> set:
    """이 기업 칸에 들어 있으면 '자동 조합 그대로' 로 읽는 글자들(`origin` 에 넘긴다)."""
    return _auto_texts(company, _layouts(company))


def one_liner_status(company, applied: bool = False) -> dict:
    """저장 응답에 실을 `딜 소개 문구` 의 상태. **칸을 건드리지 않는다.**

    돌려주는 값:
      applied     이 저장에서 칸이 조합값으로 따라 바뀌었는가 — 부르는 쪽이 안다
                  (`routers/companies._one_liner_result`)
      suggestion  지금 재료로 만든 한 줄. 화면이 이것으로 "이렇게 바꿀까요?" 를 권한다
      kept        사람이 쓴 문장을 그대로 두었는가
      origin      지금 칸의 출처(auto/manual/empty)
    """
    suggestion = compose_one_liner(company)
    where = origin(getattr(company, "one_liner", None), auto_texts(company) | {suggestion})
    return {"applied": applied, "suggestion": suggestion,
            "kept": where == MANUAL, "origin": where}


#: 표마다 문구 칸.
_PITCH = {IrCompany: "one_liner", SeriesACompany: "deal_pitch"}
#: 이 칸이 비면 저절로 안 만든다 — IR 문구가 숫자뿐이면 딜 소개에 기업 설명 없이 나가고,
#: 문구가 비었을 때 나가던 `[대분류] | …` 보다도 못하다(`message_composer.auto_company_summary`).
#: 문구가 생기면 '소개 가능'(대분류 또는 문구 + 금액)에도 서므로 숫자만으로 세우지 않는다.
#: Series A 딜 공유는 분야 · 투자라운드를 따로 싣는다(`series_a_share.block`) — 그 표는 매출 ·
#: 금액만으로 만든다(그 표에 기업 한줄 소개 칸이 없다).
_HEAD = {IrCompany: "business_desc"}
#: 문구가 비어 있으면 **어느 저장에서든** 채우는 표 — 재료를 고친 저장만 기다리면, 재료가
#: 다 들어온 뒤로 담당자 · 지역 같은 다른 칸만 고친 줄은 끝내 빈 채로 남는다(11/09 운영
#: 빈 칸 13곳이 그랬다). Series A 는 예전 그대로 재료를 고친 저장에서만 따라온다.
_FILL_EMPTY = {IrCompany}
#: 조합 재료 — 매출 칸은 표에 판 해 전부(`_sources`).
_PLAIN = ("business_desc", "funding_total", "raise_target", "pre_value", "competitiveness",
          "revenue_recent")


def _sources(model) -> List[str]:
    cols = model.__table__.columns.keys()
    return [c for c in cols if c in _PLAIN or re.fullmatch(r"revenue_\d{4}", c)]


def _before(obj, new: bool):
    """이번 flush 전의 재료 값 — 새 줄은 모두 빈칸. 전 값을 모르는 칸도 빈칸으로 본다(덮지 않는 쪽)."""
    values = {}
    for attr in _sources(type(obj)):
        if new:
            values[attr] = None
            continue
        history = get_history(obj, attr)
        if history.added:
            values[attr] = history.deleted[0] if history.deleted else None
        else:
            values[attr] = getattr(obj, attr)
    return SimpleNamespace(**values)


def follow(session) -> None:
    """flush 직전 — 재료가 바뀐 줄의 문구를 따라 고치고, 빈 IR 문구는 채운다. 규칙은 위
    `따라 고치기` 칸.

    `company_sync.before_flush` **뒤에** 걸린다(`app/models.py`) — 이어진 줄에서 따라 고친
    매출 · 금액도 여기서 읽힌다. 수정 로그(`edit_log`)보다는 앞이라 고친 문구가 함께 남는다.
    """
    for obj in list(session.new) + list(session.dirty):
        field = _PITCH.get(type(obj))
        if field is None or obj in session.deleted:
            continue
        head = _HEAD.get(type(obj))
        if head and not _clean(getattr(obj, head)):
            continue          # 기업 한줄 소개 없이 숫자만 든 IR 문구는 안 만든다(`_HEAD`)
        layouts = _layouts(obj)
        now = compose_one_liner(obj, layouts[0])
        if not now:
            continue          # 만들 것이 없다(빈 줄로 안 지운다)
        new = obj in session.new
        text = _text(getattr(obj, field))
        if not text and not new and _cleared(obj, field):
            continue          # 같은 저장에서 사람이 비웠다
        if not text and type(obj) in _FILL_EMPTY:
            setattr(obj, field, now)   # 빈 IR 문구는 재료가 안 바뀐 저장에서도 채운다
            continue
        before = _before(obj, new)
        if now == compose_one_liner(before, layouts[0]):
            continue          # 재료가 안 바뀌었다
        if text and text not in _auto_texts(before, layouts):
            continue          # 사람이 쓴 글 — 안 덮는다
        setattr(obj, field, now)


def _cleared(obj, field: str) -> bool:
    """이 저장에서 문구 칸에 빈 값을 넣었나 — 글이 있던 칸이거나, 전 값을 모르는 칸이면.
    **이미 있던 줄만** 묻는다(새 줄은 전 값이 없어 늘 '모름' 으로 나온다).

    전 값을 모르는 것은 만료된 줄에 바로 빈 값을 넣은 경우다. 비운 것인지 알 수 없어
    **비운 쪽으로** 본다(채우는 것은 다음 저장으로 미뤄도 되지만, 사람이 비운 칸을 다시
    채우면 되돌릴 수 없다). 원래 빈 칸에 빈 값을 다시 넣은 것은 바뀐 것이 아니다.
    """
    history = get_history(obj, field)
    if not history.added:
        return False
    return not history.deleted or bool(_text(history.deleted[0]))


def apply_one_liner(company) -> str:
    """사람이 "자동 조합을 쓰겠다"고 고른 경우 — 손으로 쓴 소개까지 덮는다.

    **사람이 쓴 글을 덮는 길은 이것 하나뿐이다**(저절로 따라 고치는 `follow` 는 비었거나
    조합값 그대로인 칸만 고친다). 부르는 곳도 사람이 고른 자리뿐이다
    (`POST /api/companies/{id}/one-liner` · [전체 자동조합] — 창의 [자동 조합으로 바꾸기]
    는 칸에 넣어만 준다). 새로 부르는 곳을 만들 때는 **사람이 누른 결과인지** 먼저
    따져라 — 아니면 293곳의 손글씨가 소리 없이 사라지는 길이 하나 더 생기는 것이다.

    조합할 내용이 없으면 아무것도 하지 않는다(빈 줄로 지우지 않는다).
    """
    suggestion = compose_one_liner(company)
    if suggestion:
        company.one_liner = suggestion
    return suggestion


# --- [전체 자동조합] — 미리보기와 적용이 함께 쓰는 하나의 판단 ----------------
#
# 한 곳씩 눌러야 하던 자동 조합을 표 전체에 한 번에 거는 기능이다. 그런데 이건
# **빈 칸을 채우는 일이 아니라 이미 적힌 문장을 갈아엎는 일**이다 — 운영과 같은
# 사본 344곳에서 45곳만 빈 칸이고 181곳은 사람이 쓴 값을 덮는 쪽이다.
#
# 그래서 **누르면 바로 바뀌지 않는다.** 먼저 바뀔 곳을 다 보여주고, 줄마다
# 골라서 적용한다. 그 '바뀔 곳' 을 정하는 판단이 아래 하나이고, 미리보기와
# 실제 적용이 **둘 다 이 함수를 지난다.** 두 벌로 만들면 "미리보기엔 A 인데
# 눌렀더니 B" 가 된다 — 이 저장소가 반복해 겪은 부류의 고장이다.

def bulk_rows(companies) -> List[dict]:
    """[전체 자동조합] 이 건드릴 줄들. 안 건드릴 줄은 **아예 안 싣는다.**

    빠지는 줄은 두 가지다.

      · 조합할 재료가 없는 곳 — 만들 것이 없으니 고를 것도 없다(사본에서 63곳).
        여기서 빈 줄을 만들어 멀쩡한 소개를 지우는 일은 절대 없어야 한다.
      · 이미 조합값과 글자까지 같은 곳 — 눌러도 아무 일이 안 난다(55곳).

    남는 것만 목록이 된다. `filled` 는 '지금 자리에 글자가 있는가' 다 —
    화면이 덮어쓰기와 빈 칸 채우기를 갈라 보여주는 데 쓴다.

    **`origin()` 으로 자동/수동을 매기지 않는다.** 여기서는 비교할 '고치기 전
    조합값' 이 없어서 `origin` 을 부르면 글자가 다른 줄이 전부 MANUAL 로 나온다 —
    예전에 이 코드가 만들어 둔 줄까지 '사람이 쓴 값' 으로 이름 붙게 된다.
    화면에는 **지금 값과 조합값을 나란히** 보여주고 판단은 사람이 한다.
    """
    rows: List[dict] = []
    for company in companies:
        suggestion = compose_one_liner(company)
        if not suggestion:
            continue
        current = _text(getattr(company, "one_liner", None))
        if current == suggestion:
            continue
        rows.append({
            "id": company.id,
            "name": getattr(company, "name", "") or "",
            "current": current,
            "suggestion": suggestion,
            "filled": bool(current),
        })
    return rows
