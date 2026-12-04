"""수정 로그 — **남의 것과 공용 자료를 고친 일을 한 곳에 모은다.**

왜 만드는가
-----------
곧 팀원이 서로의 명단을 고칠 수 있게 된다. 그 순간 **"이거 누가 바꿨지?"** 가
반드시 생기고, 이 명단은 **발송 대상**이라 잘못 바뀐 채로 지나가면 그대로
오발송이다. 공용 화면(IR 기업 현황 · 딜 소싱 · 딜 제안 문구 · 참고 자료)도
마찬가지다 — 주인이 없으니 누가 고쳐도 팀 전체에 그대로 보인다.

**자기 것만 고친 것은 남기지 않는다.** 남기면 하루에 수백 줄이 쌓여 아무도 안
본다. 볼 수 있는 로그여야 쓸모가 있다.

**다만 지운 것은 자기 것이라도 남긴다.** 고친 값은 그 줄에 그대로 있어 다시
고치면 되지만, 지운 줄은 화면 어디에도 없다 — 무엇이 있었는지 물을 자리가
여기밖에 없다. 그 범위가 `SCOPE_MINE` 이다(`_row_scope`).

왜 세션 이벤트 한 곳인가 (고른 근거)
------------------------------------
공용·타인 화면의 쓰기 경로는 지금 **49개**다(companies 7 · ir 11 ·
consulting 8 · templates_crud 5 · sourcing 4 · contacts 14). 49곳에 로그 호출을
손으로 흩뿌리면 몇 개는 반드시 빠지고, **앞으로 생기는 새 경로에는 아무도 안
붙인다.** 이 저장소가 반복해서 당한 사고가 정확히 그것이다(좌측 메뉴 목록과
라우터 목록이 갈려 투자컨설턴트에게 화면이 다 열려 있던 일).

후보를 셋 견주었다.

* **의존성(`Depends`)으로 묶기** — 라우터마다 붙여야 한다. 붙이는 것을 잊으면
  그 길만 조용히 안 남는다. 목록과 라우터가 갈리는 그 사고와 같은 모양이다.
  게다가 의존성은 **무엇이 어떻게 바뀌었는지**를 모른다 — 요청이 들어온 것만
  안다.
* **미들웨어에서 쓰기 메서드를 잡기** — 새 라우트까지 저절로 지난다는 점은
  좋다(투자컨설턴트 차단을 이미 이렇게 하고 있다). 그러나 미들웨어가 아는
  것은 `POST /api/contacts/418` 까지다. **어느 줄의 어느 칸이 무엇에서
  무엇으로 바뀌었는지**는 알 수 없고, 그 줄이 남의 것인지 공용인지도 모른다.
  앞뒤 값을 알려면 요청 전후로 표를 통째로 떠 봐야 하는데 그럴 수는 없다.
* **SQLAlchemy 세션 이벤트로 바뀐 줄을 잡기** — 골랐다. ORM 으로 들어가는
  모든 INSERT · UPDATE · DELETE 가 **한 번의 flush 를 반드시 지나고**,
  그 자리에서 `get_history()` 로 **전→후 값**을 그대로 읽을 수 있다.
  라우터가 몇 개든, 앞으로 몇 개가 더 생기든 이 자리를 건너뛸 수 없다.
  세션은 `db.SessionLocal` 하나뿐이라(라우터는 전부 `Depends(get_db)`) 걸 자리도
  하나다.

세션 이벤트가 **모르는 것 하나**가 누구인가다 — 세션은 요청을 모른다. 그래서
`app/main.py` 의 미들웨어가 **쓰기 요청일 때만** 누가 어느 주소를 눌렀는지를
문맥변수에 심어 준다(`begin`/`end`). 두 조각이 하는 일이 갈라져 있다: 미들웨어는
**누구인지**만, 세션 이벤트는 **무엇이 바뀌었는지**만 안다.

문맥변수가 비어 있으면(백그라운드 스케줄러 · 가져오기 스크립트 · 검사) 아무
것도 남기지 않는다. 발송 실이 만든 줄까지 남으면 "누가 바꿨나" 를 보려고 연
목록이 기계 기록으로 덮인다.

**GET 은 아예 지나지 않는다.** 미들웨어가 쓰기 메서드에서만 문맥을 심으므로,
읽기 중에 무엇이 저장되더라도(마지막 접속 시각 같은 것) 로그에 남지 않는다.

시트 가져오기는 **한 판에 한 줄**이다 (`log_import`)
----------------------------------------------------
가져오기(`/api/import/contacts` · `scripts/import_investor_list.py`)는 위
얼개를 지나지 않는다. 스크립트에는 요청 문맥이 없어 애초에 아무 것도 안 남고,
화면 업로드는 문맥이 있어도 거의 안 남는다 — 담당자 줄은 대개 **올린 사람
자신의 담당**이라 `_row_scope` 가 걸러 내고, 가져오기가 만드는 활동 줄은
`source="import"` 라 `WATCHED["contact_activities"].only` 가 걸러 낸다.
실제로 운영에서 1,360줄이 들어간 날 `edit_logs` 는 그 일에 대해 0건이었다.
앱 안에서 **언제 누가 넣었는지 볼 길이 없었다.**

그래서 가져오기만은 **부르는 쪽이 한 줄을 적는다**(`log_import`). 줄마다
남기지 않는 이유는 이 파일 머리글에 이미 있다 — 하루에 수백 줄이 쌓이면
아무도 안 본다. 1,360줄이 그대로 로그가 되면 그날의 다른 변경이 통째로
묻히고, 되돌릴 것을 고르기는커녕 로그를 열 이유가 없어진다.

한 줄에 무엇을 싣나 — **되짚을 수 있는 만큼.** 언제 · 누가 · 어느 명단 ·
어느 시트 · 몇 줄 · 무엇이 몇 칸 바뀌었나(채움 · 덮어씀 · 다른데 안 덮음) ·
활동 줄 몇 건. 줄 단위로 되돌릴 값은 여기 싣지 않는다 — 그것은 가져오기가
뜨는 되돌리기 파일(`--save-baseline`)과 그날 백업(`/team/restore`)의 몫이고,
로그가 자료를 두 벌로 들고 있을 이유가 없다.

로그를 못 남기면 저장도 안 된다
-------------------------------
이 자리에서 예외가 나면 **그 요청의 저장이 통째로 실패한다.** 삼키지 않는다.
로그가 조용히 비는 쪽이 더 나쁘기 때문이다 — 비어 있는 로그를 보고 "아무도
안 건드렸다" 고 읽게 된다. 그래서 여기 들어오는 코드는 값을 읽을 때 기본값을
두고(`getattr(row, name, "")`), 무엇이든 글자로 바꿀 수 있게 해 둔다.

한계 — ORM 을 지나지 않는 쓰기
------------------------------
`db.execute(delete(...))` · `db.query(...).delete()` 같은 **한꺼번에 지우기**는
flush 를 지나지 않아 이 자리에서 안 잡힌다. 지금 그런 자리가 어디인지는
`tests/test_edit_log.py` 의 `KNOWN_BULK` 에 이유와 함께 적혀 있고, 새로 생기면
시험이 깨진다.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm.attributes import get_history

from ..clock import now_iso
# 사람이 손으로 적은 줄을 가리는 값. **여기 글자를 다시 적지 않는다** —
# 저장하는 쪽과 가리는 쪽이 다른 글자를 쓰면 로그가 통째로 빈다.
from ..models import SOURCE_MANUAL

# 쓰기로 보는 메서드. 읽기(GET·HEAD·OPTIONS)는 여기 없으므로 문맥이 심기지
# 않고, 문맥이 없으면 아무 것도 남지 않는다.
WRITE_METHODS = frozenset({"POST", "PATCH", "PUT", "DELETE"})

SCOPE_OTHERS = "others"   # 남의 것
SCOPE_SHARED = "shared"   # 공용
#: 자기 것 — **지운 것과 한 판에 통째로 갈아 끼운 것**만 이 범위로 남는다
#: (아래 `_row_scope` · `log_import`). 손으로 고친 것은 자기 것이면 남기지
#: 않는다. 그 규칙은 그대로다.
SCOPE_MINE = "mine"

ACTION_CREATE = "create"
ACTION_UPDATE = "update"
ACTION_DELETE = "delete"
#: 시트 한 장을 넣은 **한 판**. 줄 하나가 아니라 명단 한 장에 일어난 일이라
#: 위 셋과 다른 말을 쓴다(`log_import`).
ACTION_IMPORT = "import"

#: **사람이 누른 요청이 아니라 앱이 혼자 고친 일** — `begin` 의 메서드 자리에 이 값을
#: 넣는다(구글 드라이브 IR 수신 확인 · #155). 계정 칸에는 그 자동화를 켠 관리자가 남고
#: (표가 계정을 요구한다), 로그 화면과 표의 `수정한 팀원` 은 `자동` 으로 읽는다.
AUTO_METHOD = "AUTO"
AUTO_ACTOR = "자동"

#: 값 하나를 로그에 남길 때의 길이 상한. 넘으면 잘리고 `…` 이 붙는다.
#: 허용 목록에 있는 칸은 원래 짧지만, 누가 긴 글을 그 칸에 넣기 시작해도
#: 로그가 통째로 부풀지 않게 막아 둔다.
VALUE_MAX = 120


# ─────────────────────────────────────────────────────────────────────────────
# 1. 어느 표를 보는가
#
# **표마다 하나씩 이유를 대고 고른다.** 새 표가 생기면
# `tests/test_edit_log.py` 의 표 훑기 검사가 깨지므로, 만든 사람이 여기
# 둘 중 하나에 적게 된다 — 조용히 빠지지 않는다.
# ─────────────────────────────────────────────────────────────────────────────

class Watch:
    """이 표의 줄이 **누구 것인지**와 **어느 화면의 줄인지**.

    `owner` 는 주인을 담은 칸 이름이고, `None` 이면 **주인이 없는 공용 자료**다.
    판정을 여기서 새로 짓지 않는다 — 화면과 라우터가 이미 쓰는 그 칸을 그대로
    읽는다(`VcContact.user_id` · `SheetOwner.user_id` · `ConsultingCompany.user_id`).
    새로 지으면 화면의 권한과 로그의 판정이 갈린다.
    """

    __slots__ = ("owner", "href", "label", "why", "only", "others_only")

    def __init__(self, *, owner: Optional[str], href, label: Callable[[Any], str],
                 why: str, only: Optional[tuple] = None,
                 others_only: bool = False) -> None:
        self.owner = owner
        #: **남의 줄일 때만** 남긴다 — 자기 줄은 지운 것도 안 남긴다.
        #:
        #: 보통은 지운 것은 자기 것이라도 남긴다(`_row_scope`). 그것은 지운 줄이
        #: 발송 대상·공용 자료라서 "그거 어디 갔지" 를 물을 자리가 여기밖에 없기
        #: 때문이다. **개인 할 일**(주간업무)은 다르다 — 사람마다 하루에 몇 줄씩
        #: 적고 지우는 메모라, 자기 것까지 남기면 로그가 할 일 정리로 덮인다.
        #: 남기려는 것은 하나뿐이다: **관리자가 팀원의 할 일을 대신 고쳤다.**
        self.others_only = others_only
        #: 이 줄을 보는 화면의 주소. 줄마다 다르면 함수로 준다(참고 자료).
        self.href = href
        #: 그 줄이 무엇인가 — 사람이 읽을 이름.
        self.label = label
        self.why = why
        #: **표 안에서 다시 가릴 때** — `(칸 이름, 그 값)`. 없으면 다 본다.
        #:
        #: 표 하나가 통째로 사람 자료이거나 통째로 기계 기록인 것이 보통이라
        #: 대개 비어 있다. 딱 한 표가 둘 다다 — `contact_activities` 는 같은
        #: 표에 가져오기·발송이 만든 줄(하루 수천)과 사람이 화면에서 적은
        #: 줄(`source="manual"`)이 함께 산다. 앞엣것까지 남기면 로그가 기계
        #: 기록으로 덮여 아무도 안 본다.
        #:
        #: **함수가 아니라 칸과 값이다.** 표를 훑는 검사
        #: (`tests/test_edit_log.py`)가 이 표의 줄을 하나 지어 보는데, 함수면
        #: 그 줄이 어떤 모양이어야 걸리는지 검사가 알 수 없어 **표 이름을 아는
        #: 예외**를 검사 안에 심게 된다. 칸과 값이면 검사가 그대로 채워 넣는다.
        self.only = only


def _attr(name: str) -> Callable[[Any], str]:
    return lambda row: str(getattr(row, name, "") or "")


def _contact_label(row) -> str:
    """담당자 줄 하나가 **무엇인가** — 이름, 비어 있으면 기업명.

    `_attr("name")` 하나로는 모자란다. 명단마다 **줄의 주인공이 다르다** —
    투자사 명단은 사람이지만 스타트업 명단은 기업이라, `성함` 이 비어 있는
    줄이 흔하다(담당자를 아직 모르는 기업 · `contact_columns.STARTUP_LAYOUT`
    의 `required`). 이름만 읽으면 그런 줄이 `vc_contacts 12` 로 남아, 무엇이
    생기고 사라졌는지 로그를 봐도 알 수가 없다 — 로그를 여는 까닭이 바로
    그것이라 여기가 비면 그 줄은 없는 것과 같다.

    **배치를 묻지 않는다.** 이 자리는 flush 를 지나는 길목이라 명단 설정을
    다시 조회하면 그 flush 가 또 돌고, 줄이 지워지는 판에서는 물어볼 명단도
    이미 없다. 채워진 쪽을 쓰는 것으로 족하다.
    """
    for name in ("name", "firm"):
        value = (getattr(row, name, "") or "").strip()
        if value:
            return value
    return ""


def _sequence_label(row) -> str:
    """리마인드 줄 하나가 **누구의 것인가** — 담당자 이름과 소속.

    다른 표는 줄 안에 이름 칸이 있어 `_attr` 로 끝나는데, 이 표에는 담당자
    **번호**만 있다(`contact_id`). 번호만 남기면 지운 줄을 되짚을 때 로그를
    봐도 누가 사라졌는지 알 수 없다 — 줄이 지워진 뒤에는 그 번호로 찾아갈
    화면도 없다.

    **flush 를 지나는 자리라 자동 flush 를 끄고 읽는다.** 켜 둔 채로 조회하면
    지금 밀어 넣는 중인 그 flush 가 다시 돌게 된다. 담당자 줄이 없으면(먼저
    지워졌거나 시험 자료) 빈 이름을 돌려주고, 그때는 화면이 `표 이름 + 번호`
    로 대신 보여 준다(`recent`).
    """
    from sqlalchemy.orm import object_session

    from ..models import VcContact

    session = object_session(row)
    if session is None or not getattr(row, "contact_id", None):
        return ""
    with session.no_autoflush:
        contact = session.get(VcContact, row.contact_id)
    if contact is None:
        return ""
    return " ".join(part for part in (contact.name, contact.firm) if part).strip()


def _activity_label(row) -> str:
    """활동 줄 하나가 **누구의 무엇인가** — 담당자 이름과 갈래.

    `_sequence_label` 과 같은 자리·같은 방식이다(이 표에도 담당자 **번호**만
    있어서, 번호만 남기면 되돌릴 판을 고를 때 누구 줄인지 알 수 없다).
    """
    return " · ".join(part for part in (_sequence_label(row),
                                        getattr(row, "kind", "") or "") if part)


WATCHED: Dict[str, Watch] = {
    # ── 주인이 있는 자료 ────────────────────────────────────────────────────
    "vc_contacts": Watch(
        owner="user_id", href="/contacts", label=_contact_label,
        why="투자사 담당자 명단 — 이 표가 곧 발송 대상이다. 남이 고치면 오발송이 된다."),
    "sheet_owners": Watch(
        owner="user_id", href="/contacts", label=_attr("label"),
        why="명단(시트)의 주인. 주인이 없는 명단은 아직 배정 전이라 공용으로 본다."),
    "consulting_companies": Watch(
        owner="user_id", href="/consulting", label=_attr("company_name"),
        why="투자컨설턴트 표의 줄. 주인 없는 줄은 배정 전이라 공용으로 본다."),
    "message_templates": Watch(
        owner="user_id", href="/templates", label=_attr("name"),
        why="딜 제안 문구. 주인이 없는 것이 **팀 기본 문구**라 공용으로 본다."),
    "ir_requests": Watch(
        owner="user_id", href="/followups", label=_attr("company_name"),
        why="IR 요청. 주인만 고치게 되어 있어(`ir._owned_request`) 대개 자기 것이지만, "
            "판정을 여기서 다시 좁히지 않는다 — 그 규칙이 넓어지면 로그가 같이 움직여야 한다."),
    "meetings": Watch(
        owner="user_id", href="/followups", label=_attr("company_name"),
        why="미팅. `ir_requests` 와 같은 이유."),
    "consulting_row_grants": Watch(
        owner="user_id", href="/team", label=lambda row: "줄 편집 허용",
        why="**누구의 줄을 누가 고쳐도 되는가.** 팀 현황에서 관리자가 정하는 것이라 "
            "바로 아래 `users` 와 같은 자리이고, 이 표가 늘어나면 그만큼 **남의 줄을 "
            "고치는 일이 늘어난다** — 권한을 넓힌 것 자체가 남아야 넓힌 뒤에 생긴 "
            "변경을 되짚을 수 있다. 주인은 줄의 주인이다(`user_id`) — "
            "`consulting_companies` 와 같은 칸 이름을 쓴 이유가 이것이다.",),
    "send_sequences": Watch(
        owner="user_id", href="/followups", label=_sequence_label,
        why="`IR 요청 투자사` 표의 줄. **사람이 화면에서 지울 수 있게 되어** 여기로 "
            "옮겼다(`/followups/{id}/delete`). 세우고 멈추는 것은 여전히 기계라 "
            "자기 줄을 고친 것은 안 남지만, **지운 것은 자기 것이라도 남는다**"
            "(`_row_scope`) — 지운 줄은 화면 어디에도 없어 무엇이 있었는지 물을 "
            "자리가 여기밖에 없다. 주인은 줄의 주인이고(`user_id`), 그 칸이 곧 "
            "[다시 켜기]·[지우기]가 보는 칸이다(`routers/followups._owned`)."),
    "weekly_tasks": Watch(
        owner="user_id", href="/todo",
        label=_attr("title"), others_only=True,
        why="주간업무 할 일 — 개인 화면이지만 **관리자가 팀원 것을 대신 고칠 수 있다**"
            "(`/todo?member=`). 그 일만 남긴다: 자기 할 일을 적고 지우는 것은 하루에도 "
            "몇 줄씩이라 남기면 로그가 덮인다(`Watch.others_only`). 남의 줄을 고치면 "
            "`누가` 가 관리자, `누구 것` 이 그 팀원으로 적힌다."),
    "weekly_routines": Watch(
        owner="user_id", href="/todo",
        label=_attr("title"), others_only=True,
        why="주간업무 반복 규칙 — 바로 위 `weekly_tasks` 와 같은 까닭. 지우는 것은 "
            "줄을 내리는 것(`is_active=0`)이라 `고침` 으로 남는다."),
    "revenue_forecasts": Watch(
        owner="user_id", href=lambda row: "/report/forecast",
        label=_attr("company_name"),
        why="업무 보고 › 매출예상리스트 줄(#46). 줄 담당자의 표지만 **관리자가 팀원 "
            "줄을 고치고 지울 수 있다**(`routers/forecast._owned`) — 그 일이 남는다. "
            "자기 줄을 고친 것은 안 남고, 지운 것과 기업을 잇고 푼 것은 남는다."),
    "users": Watch(
        owner="id", href="/team", label=_attr("name"),
        why="계정. 남의 권한·투자현황·비밀번호를 바꾸는 것은 공용 화면(팀 현황)에서 "
            "남의 것을 고치는 일 그 자체다. 자기 비밀번호를 바꾸는 것은 자기 것이라 안 남는다."),

    # ── 주인이 없는 공용 자료 ──────────────────────────────────────────────
    "ir_companies": Watch(
        owner=None, href="/companies", label=_attr("name"),
        why="IR 기업. `owner_user_id` 칸이 있기는 하지만 **아무 조회도 그 칸으로 "
            "좁히지 않고**(`company_rows` 는 `user` 를 받지도 않는다) 손으로 세운 줄에만 "
            "채워진다 — 시트에서 넘어온 줄은 전부 비어 있다(`services/pipeline.py`). "
            "화면이 이미 '누구나 어느 기업이든 고친다' 로 움직이므로 공용이 맞다. "
            "**지우는 것도 같은 결이다** — 관리자뿐 아니라 팀원도 기업을 지운다"
            "(`routers/companies.can_delete_company`). 지울 수 있는 사람이 늘어난 "
            "만큼 이 줄이 '누가 지웠나' 를 답하는 유일한 자리다."),
    "series_a_companies": Watch(
        owner=None, href="/companies", label=_attr("name"),
        why="IR 기업 현황 메뉴의 `Series A 이상 딜 소싱` 탭 — 딜 소싱으로 받은 딜. "
            "주인 칸이 없고 옆 두 탭(`ir_companies`)과 같이 **누구나 고치고**, "
            "지우는 사람도 같은 판정이다(`routers/companies.can_delete_company`). "
            "시트에서 넘어온 줄을 손으로 고치는 자리라, 누가 언제 무엇을 바꿨는지가 "
            "여기 말고 남는 곳이 없다."),
    "contact_activities": Watch(
        owner=None, href="/contacts", label=_activity_label,
        only=("source", SOURCE_MANUAL),
        why="담당자 활동 이력 — **사람이 손으로 적은 줄만** 본다"
            "(`source=\"manual\"` · `services/manual_send.py`). "
            "가져오기와 발송이 만드는 줄은 안 남긴다: 시트 한 번에 수백 줄, "
            "회차 한 번에 수십 줄이 쌓여 로그가 기계 기록으로 덮인다. "
            "손으로 적는 길은 다르다 — **묶음 입력이 남의 담당자 줄에도 닿고**, "
            "80줄을 한 판에 적으므로 되돌릴 근거가 여기 말고 없다. "
            "주인 칸이 없어 공용으로 본다(줄의 주인은 담당자 줄 쪽에 있다) — "
            "그래서 자기 담당분을 적어도 남는다. 그게 맞다: 되돌릴 판을 고르려면 "
            "누구 것이었는지가 아니라 **언제 무엇이 들어왔는지**가 필요하다.",
    ),
    "sourcing_contacts": Watch(
        owner=None, href="/sourcing", label=_attr("name"),
        why="딜 소싱 명단. 주인 칸이 없고 로그인한 사람이면 누구나 고친다."),
    "sourcing_tabs": Watch(
        owner=None, href="/sourcing", label=_attr("name"),
        why="딜 소싱 [+ 탭 추가]로 만든 갈래(탭) 이름. 공용 화면의 탭이라 누가 만들고 "
            "바꿨는지 남긴다."),
    "sourcing_receipts": Watch(
        owner=None, href="/sourcing", label=_attr("month"),
        why="딜 소싱 명단의 달마다 `딜 받음` 표시. 사람이 누르거나 메일 확인이 "
            "세운다 — 잘못 눌리면 누가 이 달 딜을 줬는지가 틀린다."),
    "sourcing_mail_settings": Watch(
        owner=None, href="/team", label=_attr("host"),
        why="딜 소싱 메일 확인이 읽을 편지함(관리자). 비밀번호 칸은 이름에 "
            "`password` 가 들어 있어 값 없이 `바뀜` 으로만 남는다."),
    "consulting_sheets": Watch(
        owner=None, href="/consulting", label=_attr("label"),
        why="투자컨설턴트 화면의 탭. `탭은 사람마다가 아니라 팀 공용이다`(models)."),
    "consulting_columns": Watch(
        owner=None, href="/consulting", label=_attr("label"),
        why="월 열. 탭에 붙어 있어 주인이 없고, 하나 지우면 팀 전체 줄에서 그 달이 사라진다."),
    "contact_columns": Watch(
        owner=None, href="/contacts", label=_attr("label"),
        why="투자사 명단의 추가 열. 명단마다 하나뿐이라 그 명단을 보는 사람이 같이 쓴다."),
    "ref_sheets": Watch(
        owner=None, href=lambda row: "/" + (getattr(row, "page", "") or ""),
        label=_attr("title"),
        why="참고 자료(스크립트·표). 화면마다 하나씩 서 있고 주인이 없다. "
            "어느 화면 것인지는 줄의 `page` 칸이 말한다."),
    "auto_send_settings": Watch(
        owner=None, href="/team", label=_attr("kind"),
        why="자동 준비 설정. 팀 현황에서 관리자가 켜고 끄는 팀 공용 스위치다."),
    "automations": Watch(
        owner=None, href="/team", label=_attr("key"),
        why="2단계 자동화 스위치. 팀 현황에서 관리자가 켜고 끄는 팀 공용 자리이고, "
            "시험 모드를 끄는 순간 **진짜 상대에게** 나가기 시작한다 — 누가 언제 "
            "껐는지 물을 자리가 여기뿐이다."),
    "contact_cards": Watch(
        owner=None, href="/contacts", label=_sequence_label,
        why="투자사 줄의 명함 이미지(상세 창 `명함` 탭에서 올리고 바꾸고 지운다). "
            "주인 칸이 없어(줄의 주인은 담당자 줄 쪽) 공용으로 본다 — 관리자가 남의 "
            "줄에 올리거나 지운 것이 여기 말고 안 남는다. **이미지는 실리지 않는다** — "
            "`data` · `mime` 은 값 허용 목록 밖이라 고칠 때 `바뀜` 으로만 남고, "
            "생기고 사라질 때는 `추가` · `삭제` 표시만 남는다."),
    "sender_rooms": Watch(
        owner=None, href="/team", label=_attr("room_name"),
        why="보내는 계정 카톡 기준 방 제목. 자동화가 이 제목으로 보낸다 — 잘못 "
            "확정하면 자동화가 엉뚱한 방으로 간다. 관리자가 고르는 공용 자리다."),
    "schedule_rules": Watch(
        owner=None, href="/followups", label=_attr("label"),
        why="발송 일정 규칙. 팀 전체의 날짜를 정하는 자리라 공용이다."),
    "sector_terms": Watch(
        owner=None, href="/taxonomy", label=_attr("name"),
        why="분야 기준 목록(#2). 관리자가 이름을 바꾸거나 합치면 그 말을 쓰는 IR "
            "기업 현황 값과 투자사 선호분야 값이 함께 바뀐다 — 바뀐 값은 그 표들에 "
            "줄마다 남고, 목록이 언제 누구 손에 바뀌었는지는 여기 남는다."),
    "investor_firms": Watch(
        owner=None, href="/contacts", label=_attr("display_name"),
        why="투자사 회사 단위 값(`챗GPT 조사 소유펀드` · `펀드 종류` · `소분류` · #1). "
            "주인 칸이 없다 — 팀원이 자기 줄에서 고쳐도 **같은 회사의 남의 줄**에 같은 값이 서므로, 누가 언제 바꿨는지가 "
            "여기 말고는 안 남는다. 엑셀로 한꺼번에 넣은 것도 회사마다 남는다."),
    "notices": Watch(
        owner=None, href="/team", label=_attr("title"),
        why="공지. 팀 현황에서 관리자가 올리고 내리는 **팀 전원의 화면에 뜨는 글**이라 "
            "바로 위 `auto_send_settings` 와 같은 자리다. 내린 것은 아무에게도 안 뜨는데 "
            "줄은 그대로 남으므로(`services/notices.turn_off`), 누가 언제 내렸는지는 "
            "여기 말고 물을 자리가 없다. **본문(`body`)은 값이 안 실린다** — 허용 "
            "목록에 없는 칸이라 `바뀜` 으로만 남고, 공지에는 사람·기업 이름이 실릴 수 "
            "있어 그 편이 맞다."),
    "custom_columns": Watch(
        owner=None, href="/columns", label=_attr("name"),
        why="관리자가 표에 붙인 추가 칸(#6 · #7 · #8 · #12 · #46). 이름 하나를 바꾸거나 "
            "숨기거나 지우면 그 화면을 쓰는 **팀 전체의 머리글**이 바뀐다 — 주인 없는 공용 자리라 "
            "누가 언제 바꿨는지가 여기 말고 안 남는다."),
}


#: 보지 않는 표와 그 이유. **비워 두지 않는다** — 이유를 적어 두지 않으면
#: 다음 사람이 '빠뜨린 것인지 일부러 뺀 것인지' 를 알 수 없다.
UNWATCHED: Dict[str, str] = {
    "edit_logs": "이 표 자신. 로그가 로그를 남기면 끝이 없다.",
    "sessions": "로그인 세션. 기계 기록이고 값에 세션 열쇠가 들어 있다.",
    "agent_devices": "보내는 기기의 상태(몇 초마다 오는 신호). 사람이 고친 것이 아니다.",
    "template_choices": "어느 문구 본을 쓸지 고른 표시. 화면에 보이는 자료가 아니라 "
                        "`message_templates` 를 가리키는 손가락이고, 갈래 이름을 한 번 "
                        "바꾸면 사람 수만큼 줄이 쌓인다. 이름이 바뀐 것은 문구 쪽에 남는다.",
    "deal_batches": "딜소개 발송 회차. 보낸 기록이지 고친 기록이 아니다.",
    "deal_batch_companies": "발송 회차에 실린 기업. 위와 같다.",
    "deal_queue_items": "발송 대기 목록. 기계가 세운다.",
    "deal_queue_companies": "발송 대기에 실린 기업. 위와 같다.",
    "send_jobs": "발송 작업. 보낸 기록이다.",
    "send_items": "발송 한 건. 보낸 기록이다(문구가 통째로 들어 있기도 하다).",
    "series_a_shares": "Series A 딜 공유로 어느 심사역에게 어느 기업을 보냈나 — 발송 "
                       "목록을 만들 때 기계가 발송 건마다 적는 보낸 기록이다"
                       "(`send_items` 와 같은 결). 사람이 고치는 길이 없다.",
    "monthly_column_runs": "이달 열을 이미 세웠다는 표시. 사람이 보는 자료가 아니다.",
    "weekly_routine_runs": "주간 업무를 이번 주에 이미 세웠다는 표시.",
    "sms_notices": "옛 문자 알림 발송 기록(문자 발송은 걷었다 — 표만 남았다).",
    "one_liner_backups": "한 줄 소개 되돌리기용 버퍼. 되돌릴 값을 담아 두는 자리이고, "
                         "무엇이 바뀌었는지는 `ir_companies` 쪽에 이미 남는다.",
    "template_apply_backups": "[모든 팀원에게 적용] 되돌리기용 버퍼(`services/template_apply.py`). "
                              "덮기 전의 선택과 끈 개인 문구 번호를 담아 두는 자리이고, "
                              "남의 개인 문구가 꺼지고 다시 켜진 것은 `message_templates` "
                              "쪽에 줄마다 남는다. 누가 언제 적용 · 되돌렸는지는 이 표의 "
                              "줄 자체가 말한다(`user_id` · `created_at` · `restored_at`).",
    "auto_send_runs": "자동 준비가 오늘 몇 건 돌았나. 기계 기록이다.",
    "automation_sends": "2단계 자동화가 이 대상에게 보냈다는 표시. 자동화가 적는 "
                        "기계 기록이고, 나간 글은 `send_items` 에 있다.",
    "sourcing_mail_checks": "딜 소싱 메일 확인이 받은 편지함을 언제 훑었나(회차 · 건수 · "
                            "실패 사유). 기계 기록이다 — 그 결과로 선 `딜 받음` 은 "
                            "`sourcing_receipts` 에 있다.",
    "sourcing_mail_seen": "메일 확인이 이미 본 메일(Message-ID × 사람). 같은 메일로 두 번 "
                          "세우지 않으려는 기계 기록이다.",
    "deal_followups": "리마인드 뒤 `답 없음 · 전화 필요` 표시와 메모(10/17 회의 #37). "
                      "**누가 언제 켜고 끄고 메모했는지를 줄 자체가 적는다**"
                      "(`call_by`·`call_at`·`memo_by`·`memo_at` — 화면 배지가 그 값을 "
                      "읽는다). 주인 칸이 없는 표라(맡은 사람은 담당자 줄이 정한다) "
                      "여기 남기면 모든 줄이 `공용` 으로 쌓여, 하루에도 여러 번 켜고 "
                      "끄는 할 일 표시가 `누가 무엇을 고쳤나` 를 덮는다.",
    "custom_column_values": "추가 칸에 적은 값. **고친 일은 그 줄의 로그로 남는다**"
                            "(`custom_columns.write` → `touched`) — 값 줄은 주인 칸이 "
                            "없어 여기서 보면 모든 고침이 `공용` 으로 쌓이는데, 그 줄이 "
                            "누구 것인지는 줄의 표(기업 · 명단 · 매출예상리스트)가 안다. "
                            "줄과 함께 지워지는 값은 줄의 `삭제` 가 이미 말하고, "
                            "칸째 지운 값은 그 수가 칸의 `삭제` 에 실린다"
                            "(`custom_columns.delete` → `also`).",
    "notice_reads": "공지를 확인했다는 표시. 자기가 읽었다고 적는 줄이라 늘 자기 것이고"
                    "(남길 일이 아니다), 사람 수 × 공지 수만큼 쌓인다 — 남기면 로그가 "
                    "`누가 공지를 닫았다` 로 덮여 `누가 무엇을 고쳤나` 가 안 보인다. "
                    "공지 자체가 언제 올라오고 내려갔는지는 `notices` 쪽에 남는다.",
}


# ─────────────────────────────────────────────────────────────────────────────
# 2. 어느 칸의 **값**까지 남기는가
#
# **허용 목록이다.** 막을 칸을 적는 방식이면 칸이 하나 늘 때마다 적는 것을
# 잊고, 잊은 칸은 값이 그대로 새어 나간다 — 투자컨설턴트 차단을 허용 목록으로
# 세운 것과 같은 이유다. 목록에 없는 칸은 값 없이 `바뀜` 으로만 남는다.
#
# 무엇을 남기고 무엇을 `바뀜` 으로만 둘지의 기준
#   * 남긴다 — **짧고, 고르는 값이고, 잘못되면 발송이 어긋나는** 칸.
#     담당·명단·단계·켜짐꺼짐·카톡방 이름·날짜·이름표. 이런 칸은 전→후를
#     못 보면 로그를 봐도 무슨 일이 있었는지 알 수 없다.
#   * 남기지 않는다 — **메모·연락처·긴 글.** 메모(`memo` `notes` `note` `body`
#     `summary` `one_liner` …)와 연락처(`phone` `email` `address` …)는 값이
#     길고 개인정보이며, 로그에 통째로 쌓이면 같은 자료가 두 벌이 된다.
#     `바뀜` 만 남겨도 "누가 언제 손댔나" 는 그대로 알 수 있고, 되돌릴 값이
#     필요하면 되돌리기 화면(`/team/restore`)의 그날 백업을 쓴다.
#   * **비밀값은 어떤 경우에도 남기지 않는다.** 비밀번호·토큰은 이 목록에
#     없으므로 값이 실리지 않고, 실수로 여기 적히는 것은
#     `tests/test_edit_log.py` 가 막는다.
# ─────────────────────────────────────────────────────────────────────────────

VALUE_FIELDS = frozenset({
    # 명함 이미지의 형식(`image/png` · `image/jpeg` 둘뿐) — 이미지 자체(`data`)는
    # 싣지 않고, 올리고 지운 줄에 무엇이 있었는지만 남긴다(`contact_cards`).
    "mime",
    # 누가 맡았나 · 어디 속했나 — 남이 바꾸면 발송이 통째로 딴 사람에게 간다.
    "user_id", "assignee_name", "source_sheet", "sheet", "bucket",
    "group_name", "page", "role",
    # **누구에게 맡겼나.** 줄 자체가 `누가 누구의 줄을 고쳐도 되는가` 하나뿐이라
    # (`models.ConsultingRowGrant`) 이 칸이 안 실리면 `추가` 만 남고 **누구에게**
    # 가 빠진다 — 그 로그로는 아무 것도 알 수 없다.
    "editor_user_id",
    # `position`(줄·열 차례)은 일부러 뺐다. `차례 2 → 3` 은 읽는 사람에게
    # 아무 뜻이 없고, 표를 정렬하기만 해도 모든 줄에 그 한 줄이 붙는다.
    # 차례가 바뀐 것은 발송이 어긋나는 일도 아니다.

    # 이름표. 이름이 바뀌면 그 이름으로 이어진 것들이 같이 움직인다
    # (명단 이름 · 갈래 이름 · 탭 이름).
    "name", "label", "title", "firm", "company_name", "ceo_name",
    "department", "kind", "variant",
    # `Series A 이상 딜 소싱` 탭 — 딜을 **누가 · 어느 투자사가 · 어떤 길로** 넘겨
    # 주었나. 짧고 고르는 값이라(`firm` · `assignee_name` 과 같은 결) 값을 남긴다.
    "shared_by", "source_firm", "deal_type",

    # **딜 소싱의 어느 줄이 투자사 관리 현황의 어느 줄과 이어졌나 · 참여하나.**
    # 투자사 관리 현황의 `딜 소싱` 칸(갈래마다 딱지)이 이 둘에서 나온다
    # (`services/sourcing_sync.py`) — 잘못 이어지면 남의 방으로 딜 소싱 제안이
    # 나가고, 잘못 `불참여` 가 되면 그 분만 조용히 빠진다.
    "vc_contact_id", "participation",

    # 어디까지 왔나.
    "status", "connect_stage", "stages", "invited_status", "interest_level",
    "contract_status", "funding_status", "summary_status", "outcome",
    "meet_mode", "firm_type", "series", "sector_major", "sector_minor",
    "top_deal_kind", "share_method", "management", "contract_management",
    # 0116 · 0117 — IR 기업 현황의 지역 · 견적서 첨부 여부(짧은 고르는 값)와 자동 연결 표시.
    "region", "quote_attached", "ir_link_auto",

    # 켜짐 · 꺼짐. 하나 잘못 켜지면 안 나가야 할 곳으로 나간다.
    "is_active", "is_hidden", "is_deal_list", "is_top_deal", "enabled",
    "channel_kakao", "channel_email", "channel_sms", "room_verified", "kakao_joined",
    "can_view_consulting", "can_auto_attach_ir", "can_export_companies",
    "contract_received", "contract_done", "followup_done", "skip_weekend", "at_startup",
    "weekly_goal_sends", "from_hour", "until_hour", "max_per_day",
    # 계정마다 하루 발송 상한(`services/send_guard.py`) — 잘못 낮추면 그 계정의
    # 발송이 조용히 다음 날로 밀린다. 숫자 하나라 값을 남긴다.
    "daily_send_cap",
    # 이 계정의 잡을 **누구의 발송기가** 집어가나(`users.send_via_user_id`) — 잘못
    # 고르면 그 계정 발송이 엉뚱한 PC 의 카톡에서 나간다.
    "send_via_user_id",
    # 2단계 자동화의 시험 모드와 시험방(`services/automation.py`) — 시험 모드가
    # 꺼지면 진짜 방으로 나가고, 시험방이 틀리면 시험 글이 엉뚱한 방에 간다.
    "test_mode", "test_room",
    # 보내는 계정 카톡 기준 방 제목(`sender_rooms`) — 이 제목으로 자동화가 나간다.
    "room_name", "verified",

    # **어느 방으로 나가나.** 이 앱에서 오발송에 가장 가까운 칸이라 값을 남긴다.
    "kakao_room_name",

    # **분야 기준 목록**(`sector_terms`) — 어느 대분류 아래인가 · 어디로 합쳤나.
    # 번호지만 짧고, 잘못 옮기면 그 소분류를 쓰는 기업의 대분류가 따라 움직인다.
    "parent_id", "merged_into_id",
    # **투자사 회사 단위 값**(`investor_firms` · #1) — 회사 이름과 소유 펀드 · 펀드 종류 · 소분류.
    # 한 줄에서 고쳐도 같은 회사의 남의 줄에 그대로 서는 값이라, 전→후가 안
    # 보이면 "누가 우리 회사 펀드를 바꿨나" 에 답할 수 없다. 펀드 이름 몇 개라
    # 짧고, 사람 · 연락처가 아니다(길면 `VALUE_MAX` 에서 잘린다).
    "display_name", "owned_funds", "fund_types", "sub_sectors",

    # **어느 IR 기업에 이어 두었나**(`services/ir_link.py`). 번호로 남고, 로그
    # 화면이 그 번호를 기업 이름으로 바꿔 보여 준다(`recent`). 잇고 푼 것은
    # 자기 줄이라도 남는다 — 아래 `ALWAYS_FIELDS`.
    "ir_company_id",

    # 언제.
    "requested_at", "delivered_at", "delivered_time", "scheduled_at", "scheduled_time",
    "done_at", "followup_due", "followup_at", "meeting_offered_at",
    "received_at", "contract_month", "card_registered_at", "effective_from",
    "founded_year", "last_login_at", "contract_done_at", "follow_round_month", "contract_ym",
    "consulting_meeting_at",
    # 딜 제안 관리의 `반응 없음` 에서 손으로 뺀 시각(0136) — 비면 되돌린 것이다.
    "no_reaction_cleared_at",
    # 투자컨설턴트 줄의 `컨설팅 미팅일`(계약 탭에서는 `계약월`) — IR 기업 현황에서도 고치게
    # 되어(#166) 전→후가 보여야 "누가 미팅일을 옮겼나" 에 답한다. 짧은 날짜 글이다.
    "meeting_at",

    # 추가 칸의 자리 — 어느 기존 칸 뒤인가(`custom_columns.after_key`). 머리글
    # 이름이라 짧고, 바뀌면 그 화면을 쓰는 팀 전체의 칸 차례가 바뀐다.
    "after_key",

    # 일정 규칙의 짧은 설정값.
    "layout", "weekday", "nth_weeks", "offset_min_days", "offset_max_days",
})

#: 이름만 봐도 비밀값인 것. 위 허용 목록에 이 조각이 든 칸이 들어오면
#: 검사가 깨진다 — 목록은 사람이 손으로 늘리는 자리라 한 겹 더 둔다.
#:
#: 이 규칙 때문에 `must_change_password`(비밀번호를 바꿔야 하는가 — 참거짓 한
#: 칸)도 값이 안 남는다. 값을 남겨도 새는 것은 없지만, **예외를 하나 열면
#: 다음 사람이 두 번째 예외를 연다.** 그 칸은 비밀번호가 바뀔 때 같이 켜지고,
#: 비밀번호가 바뀐 것은 이미 `바뀜` 으로 남는다.
SECRET_HINTS = ("password", "token", "secret", "hash", "api_key", "credential")


# 화면에서 읽을 칸 이름. 없으면 칸 이름을 그대로 보여 준다 — 억지로 다 적어
# 두면 칸이 하나 늘 때 여기만 낡아서, 화면에 옛 이름이 남는다.
FIELD_LABELS = {
    "user_id": "담당 팀원", "editor_user_id": "줄 편집 허용",
    "assignee_name": "담당자 이름", "source_sheet": "명단",
    "sheet": "탭", "bucket": "탭", "group_name": "묶음", "role": "권한",
    "name": "이름", "label": "이름", "title": "제목", "firm": "소속",
    "company_name": "기업", "connect_stage": "연결 단계", "status": "상태",
    "kakao_room_name": "카톡방 이름", "room_verified": "카톡방 확인",
    "channel_kakao": "카톡 발송", "channel_email": "메일 발송",
    "channel_sms": "문자(직접 발송)",
    "is_hidden": "숨김", "is_active": "사용", "is_deal_list": "딜 명단",
    "is_firm_ceo": "투자사 대표",
    "can_view_consulting": "투자현황", "can_auto_attach_ir": "자료 자동 첨부",
    "can_export_companies": "엑셀 내려받기",
    "daily_send_cap": "하루 발송 상한", "send_via_user_id": "발송기",
    "must_change_password": "비밀번호 변경 필요", "password_hash": "비밀번호",
    "password_enc": "비밀번호", "host": "메일 서버", "username": "계정",
    "series": "라운드", "sector_major": "분야", "sector_minor": "세부 분야",
    "stages": "투자 단계", "interest_level": "관심도", "invited_status": "초대",
    "contract_status": "계약 상태", "funding_status": "투자 상태",
    "contract_done_at": "계약 완료로 바뀐 날",
    "outcome": "결과", "meet_mode": "미팅 방식", "kind": "종류",
    "at_startup": "스타트업에서 미팅", "place": "미팅 장소",
    "enabled": "켜짐", "firm_type": "기관 유형", "variant": "탭",
    "vc_contact_id": "투자사 관리 현황 연결", "participation": "참여",
    # `Series A 이상 딜 소싱` 탭 — 시트 머리글 그대로.
    "shared_by": "공유 심사역", "source_firm": "회사", "deal_type": "Type",
    # 받은 날 — `Series A 이상 딜 소싱` 탭의 `수신 일자` · 스타트업DB 의 `수신일`.
    # 이름표는 표를 가리지 않는 한 벌이라 두 탭에 다 맞는 이름을 단다. 같은
    # 까닭으로 `name`(이름) · `series`(라운드) · `assignee_name`(담당자 이름)도
    # 이 탭만의 이름(기업명 · 투자라운드 · 담당팀원)으로 바꾸지 않는다 — 바꾸면
    # 다른 표의 로그가 틀린 이름을 단다.
    "received_at": "수신일", "follow_round_month": "후속라운드 시작", "contract_ym": "계약년월",
    "consulting_meeting_at": "IR 투자컨설팅 미팅일시",
    "no_reaction_cleared_at": "반응 없음에서 뺀 때",
    # 투자컨설턴트 줄(#166 — IR 기업 현황에서도 고친다). 계약 탭에서는 같은 칸이 `계약여부` ·
    # `계약월` 이지만 로그 줄의 화면 이름(`/consulting`)이 어느 표인지 말해 준다.
    "management": "기업 관리", "meeting_at": "컨설팅 미팅일",
    "detail": "상세 내용", "deal_pitch": "딜 소개 문구",
    # 보낼 IR 자료 파일 이름 — IR 기업 현황 · `Series A 이상 딜 소싱`(0118) 두 탭의 `IR 자료 수신`
    # 칸 윗줄(i239 — 옛 `IR 자료`). 아랫줄 받은 기록은 추가 칸 이름(`추가 칸 · IR 자료 수신`)으로 남는다.
    "ir_file_name": "IR 자료 수신 파일",
    "memo": "메모", "notes": "칸 메모", "note": "메모", "body": "본문",
    "phone": "연락처", "email": "메일", "one_liner": "한 줄 소개",
    "summary": "요약", "business_desc": "사업 설명", "content_json": "내용",
    # 분야 기준 목록 · 회사 단위 값(#2 · #30 · #1).
    "parent_id": "대분류", "merged_into_id": "합친 곳", "sectors": "선호 투자분야",
    "owned_funds": "챗GPT 조사 소유펀드", "fund_types": "펀드 종류", "sub_sectors": "소분류",
    "display_name": "회사",
    # 줄 안에 없는 사실 — `also()` 로 얹는 칸(`routers/companies.py` 의 강제 삭제).
    "force_delete": "함께 움직인 것",
    # 추가 칸 지우기(`custom_columns.delete`) — 칸과 함께 지운 값 줄 수.
    "deleted_values": "함께 지운 값",
    # 시트 한 판(`log_import`). 표의 칸이 아니라 **그 판에 일어난 일**이라
    # 줄 안에서 읽어 올 수가 없다 — 부르는 쪽이 세어서 넘긴다.
    "import_source": "시트", "import_mode": "모드", "import_rows": "줄",
    "import_created": "새로 만든 줄", "import_filled": "빈 칸을 채움",
    "import_overwritten": "덮어씀", "import_kept": "다른데 안 덮음",
    "import_activities": "활동 줄 추가", "import_stale": "시트에 없어진 활동 줄",
    # 명단(탭) 지우기 한 번(`log_tab_delete`). 위 한 판과 같은 이유로 부르는
    # 쪽이 세어서 넘긴다.
    "tab_deleted_contacts": "함께 지운 투자사",
    "tab_kept_contacts": "다른 탭에 남은 투자사(탭 표시만 뺌)",
    "tab_deleted_activities": "함께 지운 활동 이력",
    "tab_deleted_sends": "함께 지운 발송 기록",
    "tab_deleted_sequences": "함께 지운 후속 발송",
    "tab_deleted_ir_requests": "함께 지운 IR 요청",
    "tab_deleted_meetings": "함께 지운 미팅",
    "tab_canceled_jobs": "비어서 취소한 발송 회차",
    "tab_deleted_columns": "함께 지운 달 열",
    "tab_snapshot": "지우기 직전 백업",
    # 계정 이름 바꾸기 한 번(`log_account_rename`). 위 두 판과 같은 이유로 부르는 쪽이
    # 세어서 넘긴다 — 줄마다는 안 남는다(`one_line`).
    "rename_tab": "같이 바꾼 탭",
    "rename_vc_contacts": "담당자 열 · 투자사 관리 현황",
    "rename_sourcing_contacts": "담당자 열 · 딜 소싱",
    "rename_ir_companies": "담당자 열 · IR 기업 현황",
    "rename_series_a_companies": "담당자 열 · Series A 이상 딜 소싱",
    "rename_sheet_owners": "담당자 열 · 명단 설정",
    "ir_company_id": "IR 기업 연결", "ir_link_auto": "자동 연결",
    "region": "지역", "quote_attached": "견적서 첨부 여부", "success_fee": "성공보수율",
    "contact_name": "대표자명", "contact_phone": "연락처", "contact_email": "이메일",
    "after_key": "위치",
    # 로그 화면에 칸 이름(`contract_management` · `kakao_joined` …)이 그대로 서던 것들
    # (UX 점검 11/16). 이름은 그 칸 머리글 그대로다(`custom_columns._HAND_ANCHORS`).
    # `contract_management` 는 이름과 열쇠가 어긋난 칸이다 — 화면 이름이 `견적서 첨부 여부`
    # (`ConsultingCompany.contract_management` 주석).
    "contract_management": "견적서 첨부 여부", "kakao_joined": "카톡 연결 여부",
    "contract_received": "계약서 수신 여부", "contract_done": "계약여부",
    "is_top_deal": "추천 딜", "top_deal_kind": "핵심/TOP Deal", "summary_status": "소개 상태",
    "revenue_recent": "최근 매출액", "funding_total": "누적투자금액",
    "raise_target": "투자유치희망금액", "pre_value": "Pre Value", "ceo_name": "대표자명",
    "founded_year": "설립년도", "meeting_offered_at": "미팅제공일자",
    "contract_month": "홍보메일삭제", "test_mode": "시험 모드", "test_room": "시험방",
    # 연도별 매출 칸(`revenue_2022` ~ `revenue_2030`) — 화면 이름 `24년 매출` 꼴.
    **{f"revenue_{year}": f"{year % 100}년 매출" for year in range(2022, 2031)},
}

#: **표마다 화면 이름이 다른 칸** — `(표, 칸)` 이 위 한 벌보다 먼저다. 같은 `kakao_joined`
#: 가 투자사 쪽에서는 `카톡방 참여여부`, 기업 쪽에서는 `카톡 연결 여부` 다.
TABLE_FIELD_LABELS = {
    ("contact_cards", "data"): "명함 이미지", ("contact_cards", "mime"): "이미지 형식",
    ("contact_cards", "created_by"): "올린 사람",
    ("vc_contacts", "kakao_joined"): "카톡방 참여여부",
}

#: 켜짐/꺼짐(0 · 1) 칸 — 로그에 `0` · `1` 대신 `X` · `O` 로 보인다(표시만, 저장은 그대로).
FLAG_FIELDS = frozenset({
    "is_active", "is_hidden", "is_deal_list", "is_top_deal", "enabled",
    "channel_kakao", "channel_email", "channel_sms",
    "can_view_consulting", "can_auto_attach_ir", "can_export_companies",
    "test_mode", "ir_link_auto", "verified", "followup_done", "skip_weekend",
})

#: 코드값으로 저장되는 칸 → 화면에 쓰는 말. 계약 상태 · 소개 상태는 그 화면의 사전을
#: 그대로 읽는다(`_value_label`) — 여기 글자를 다시 적으면 한쪽이 낡는다.
ROLE_LABELS = {"user": "팀원", "consultant": "투자컨설턴트", "admin": "관리자"}

#: **자기 줄이라도 남기는 칸.** 보통은 자기 것을 고친 것은 안 남긴다(머리글 —
#: 하루 수백 줄이 쌓여 아무도 안 본다). 이 칸은 다르다.
#:
#: `ir_company_id` 는 줄이 **세 화면이 함께 보는 기업 하나**를 가리키게 하는
#: 칸이다(`services/ir_link.py`). 이어 두면 그 줄이 IR 기업 현황의 기업과 한
#: 몸으로 읽히고, 나중에 값이 그 연결을 따라 오간다 — 잘못 이으면 남의 화면
#: 값이 엉뚱한 기업으로 간다. 줄의 주인이 잇는 것이 보통이라(자기 명단), 자기
#: 것이라고 빼면 이 로그가 비어 "누가 이 기업에 이었나" 를 물을 곳이 없다.
#: 한 번에 수십 줄을 잇는 단추(`후보가 하나인 줄 일괄 연결`)가 있어 더 그렇다.
ALWAYS_FIELDS = frozenset({"ir_company_id"})

#: 부르는 쪽이 **이 줄의 다음 저장 한 번은 자기 줄이라도 남긴다**고 짚은 표시(`always`).
_ALWAYS_ROW = "_edit_log_always"


def always(obj) -> None:
    """이 줄의 **다음 저장 한 번**은 자기 줄이라도 남긴다 — 부르는 쪽이 짚는다.

    IR 기업 현황에서 이어진 줄이 없는 기업의 `컨설팅 상태` · `컨설팅 미팅일` 을 적으면 그
    기업에 이어진 투자컨설턴트 줄이 **저절로 생긴다**(`routers/companies.save_consulting`).
    누른 사람은 칸 하나를 적었을 뿐 줄을 세운 줄 모른다 — 자기 줄이라고 빼면 "이 줄은 언제
    누가 세웠나" 를 물을 곳이 없다. 사람이 [기업 추가] 로 세운 줄은 짚지 않는다(그대로 안
    남는다 — 머리글의 `자기 것만 고친 것은 남기지 않는다`).

    고칠 때도 같다 — [방 연결 확인]이 이름으로 찾은 방으로 **사람이 적어 둔 방 이름을
    바꿀 때**(`vc_room_search._confirm`, 11/13). 기계가 사람이 적은 값을 덮는 일이라, 자기
    줄이라고 빼면 "언제 무엇에서 바뀌었나" 를 물을 곳이 없다.

    표시는 **한 번 쓰면 뗀다** — 같은 요청에서 그 줄을 또 고친 것까지 남기지 않는다.
    """
    setattr(obj, _ALWAYS_ROW, True)


def field_label(name: str, table: str = "") -> str:
    return TABLE_FIELD_LABELS.get((table, name)) or FIELD_LABELS.get(name, name)


def _value_label(field: str, value: Any) -> str:
    """로그에 남은 값 하나를 **화면에 쓰는 말**로(`none → free` 대신 `미계약 → 무료계약완료`).

    저장된 로그는 그대로 두고 보여 줄 때만 바꾼다. 모르는 값은 그대로 보인다.
    """
    if field in FLAG_FIELDS and value in (True, False, "0", "1"):
        return "O" if value in (True, "1") else "X"
    if field == "role":
        return ROLE_LABELS.get(str(value), str(value))
    if field in ("contract_status", "summary_status"):
        # 순환 import 를 피해 늦게 부른다(`company_sync` 와 같은 방식).
        from ..routers.companies import CONTRACT_ALIAS, CONTRACT_LABELS, SUMMARY_LABELS

        text = str(value)
        if field == "summary_status":
            return SUMMARY_LABELS.get(text, text)
        # 옛 값(`yes` · `no` · `pending`)도 지금 말로. Series A 탭은 말 그대로 담는다.
        return CONTRACT_LABELS.get(CONTRACT_ALIAS.get(text, text), text)
    return str(value)


# ─────────────────────────────────────────────────────────────────────────────
# 3. 누가 눌렀나 — 요청 문맥
# ─────────────────────────────────────────────────────────────────────────────

_ACTOR: ContextVar[Optional[dict]] = ContextVar("dealflow_edit_log_actor",
                                                default=None)


def begin(user_id: int, method: str, path: str) -> Token:
    """이 요청 동안 남길 사람을 심는다. `app/main.py` 의 미들웨어가 부른다."""
    # 덤 값 상자도 **요청마다 새로** 연다. 문맥변수는 요청 사이에 새지 않지만
    # (`end` 가 되돌린다), 여기서 비워 두지 않으면 `also` 가 먼저 열어 둔
    # 상자를 다음 요청이 물려받을 자리가 생긴다.
    _EXTRA.set(None)
    return _ACTOR.set({"user_id": user_id, "method": method, "path": path})


def end(token: Token) -> None:
    _EXTRA.set(None)
    _ACTOR.reset(token)


def actor() -> Optional[dict]:
    return _ACTOR.get()


@contextmanager
def one_line():
    """이 안에서 flush 된 줄은 **줄마다 남기지 않는다** — 부르는 쪽이 그 일을 한 줄로 적는다.

    계정 이름 바꾸기가 쓴다(`services/account_rename`). 이름 하나에 탭 · 담당자 칸
    수백 줄이 따라 움직이는데, 줄마다 남기면 그날의 다른 기록이 그 밑에 묻힌다 —
    시트 한 판(`log_import`) · 탭 지우기(`log_tab_delete`)를 한 줄로 적는 것과 같은
    까닭이다. **안에서 flush 까지 마쳐야 한다** — 바꾼 줄이 나간 뒤에 flush 되면
    그때는 문맥이 돌아와 있어 줄마다 남는다. 누른 사람은 들어가기 전에 잡아 둔다
    (안에서는 `_sender` 가 부르는 쪽이 준 사람으로 떨어진다).
    """
    token = _ACTOR.set(None)
    try:
        yield
    finally:
        _ACTOR.reset(token)


def _sender(fallback: int) -> int:
    """요청을 보낸 사람(세션 쿠키) — 요청 밖(스크립트)이면 부르는 쪽이 준 사람.

    관리자가 팀원 화면으로 보는 중이면 부르는 쪽이 아는 `user` 는 그 팀원이다
    (`deps.get_current_user`). 로그에는 **실제로 누른 관리자**가 남아야 한다.
    """
    ctx = _ACTOR.get()
    return ctx["user_id"] if ctx else fallback


#: 이 요청에서 **덤으로 실을 값**. `{표 이름: [{field, before, after}, …]}`.
#:
#: 왜 필요한가 — 세션 이벤트는 **줄 안에 있는 것**만 안다. 기업 강제 삭제는
#: 기업 줄 하나를 지우면서 딸린 표 여섯을 함께 움직이는데, 그 건수는 기업
#: 줄 어디에도 안 적혀 있다. 나중에 "그때 발송 이력이 몇 건 끊겼나" 를 물을
#: 자리가 로그 말고 없으므로, 부르는 쪽이 한 줄을 얹을 수 있게 열어 둔다.
#:
#: **표 이름으로만 좁힌다.** 줄 번호까지 받게 하면 아직 번호가 없는 줄
#: (새로 만드는 줄)에는 못 얹고, 부르는 쪽이 flush 순서를 알아야 한다.
#: 그 대신 이것을 쓰는 길은 **그 요청에서 그 표의 줄을 하나만 건드리는
#: 길이어야 한다** — 지금 쓰는 곳이 그렇다(기업 강제 삭제).
_EXTRA: ContextVar[Optional[Dict[str, List[dict]]]] = ContextVar(
    "dealflow_edit_log_extra", default=None)


def also(table_name: str, field: str, value) -> None:
    """이 요청에서 그 표의 줄에 **한 칸을 덤으로** 싣는다.

    문맥이 없으면(스케줄러 · 스크립트 · 검사) 아무 일도 안 한다 — 로그 자체가
    그때는 안 남으므로 얹을 자리도 없다.
    """
    if _ACTOR.get() is None:
        return
    box = _EXTRA.get()
    if box is None:
        box = {}
        _EXTRA.set(box)
    # **`before` 에 담는다.** 로그 화면은 `삭제` 줄에서 `before` 만 보여 준다
    # (`edit_log.html` — 지운 줄에 `→ (빈 값)` 을 붙여 봐야 읽는 눈만
    # 잡아먹는다). `after` 에 담으면 그 화면에 `(빈 값)` 으로 뜬다.
    box.setdefault(table_name, []).append(
        {"field": field, "before": _trim(value), "after": None})


def touched(table_name: str, field: str) -> None:
    """`also` 와 같은 자리에 **값 없이 `바뀜`** 한 칸을 싣는다.

    추가 칸 값(`custom_columns.write`)이 쓴다 — 값은 줄 밖의 표에 있어서 줄의
    로그에는 안 잡히는데, 누가 어느 줄의 어느 칸을 고쳤는지는 **그 줄의 주인
    판정 그대로** 남아야 한다(자기 줄이면 안 남고, 남의 줄 · 공용이면 남는다).
    값은 싣지 않는다 — 메모 칸과 같은 규칙이다(`VALUE_FIELDS` 머리말).
    """
    if _ACTOR.get() is None:
        return
    box = _EXTRA.get()
    if box is None:
        box = {}
        _EXTRA.set(box)
    box.setdefault(table_name, []).append({"field": field, "changed": True})


def actor_from_request(request) -> Optional[int]:
    """쿠키만 보고 누구인지 알아낸다 — 미들웨어는 `Depends` 를 쓸 수 없다.

    `deps.is_consultant` 가 이미 쓰는 방식 그대로다(세션을 직접 연다).
    **쿠키가 아예 없으면 조회하지 않는다** — 에이전트가 몇 초마다 두드리는
    주소와 로그인 요청이 그렇다.
    """
    from ..db import SessionLocal
    from . import auth as auth_svc

    token = request.cookies.get(auth_svc.SESSION_COOKIE)
    if not token:
        return None
    db = SessionLocal()
    try:
        user = auth_svc.user_for_token(db, token)
        return user.id if user else None
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────────────────────
# 4. 무엇이 바뀌었나 — flush 를 지나는 자리
# ─────────────────────────────────────────────────────────────────────────────

def _trim(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    return text if len(text) <= VALUE_MAX else text[:VALUE_MAX] + "…"


def _changes(obj, action: str) -> List[dict]:
    """이 줄에서 바뀐 칸들. 값은 허용 목록에 있는 칸만 싣는다.

    **줄이 통째로 생기거나 사라질 때는 값을 남기는 칸만 적는다.** 그때는
    `메모 바뀜` 같은 줄이 아무 것도 말해 주지 않는다 — 줄 전체가 생겼거나
    사라진 것은 `추가`·`삭제` 표시가 이미 말한다. 반대로 고칠 때의 `바뀜` 은
    **어느 칸에 손이 닿았는지**를 말하므로 뜻이 있다.
    """
    out: List[dict] = []
    table = obj.__table__
    for column in table.columns:
        key = column.key
        if key in ("created_at", "updated_at", "id", "field_stamps"):
            # 시각 칸들은 저장할 때마다 저절로 바뀐다 — 남기면 모든 줄에
            # `updated_at 바뀜` 이 붙어 정작 무엇이 바뀌었는지가 묻힌다.
            #
            # `field_stamps` 도 같다(`ConsultingCompany` — 칸마다 마지막으로
            # 바뀐 시각). 앱이 적는 칸이라 **사람이 고친 칸이 있으면 반드시
            # 같이 바뀌고**, 그 안에 든 것은 이미 이 로그에 한 줄씩 남는
            # 그 칸들의 이름과 시각이다. 남겨 봐야 `field_stamps 바뀜` 이
            # 줄마다 하나씩 더 붙을 뿐이다.
            continue
        if action == ACTION_CREATE:
            after = getattr(obj, key, None)
            if after in (None, ""):
                continue
            before = None
        elif action == ACTION_DELETE:
            before = getattr(obj, key, None)
            if before in (None, ""):
                continue
            after = None
        else:
            history = get_history(obj, key)
            if not history.has_changes():
                continue
            before = history.deleted[0] if history.deleted else None
            after = history.added[0] if history.added else None
            if before == after:
                continue

        if key in VALUE_FIELDS:
            out.append({"field": key, "before": _trim(before),
                        "after": _trim(after)})
        elif action == ACTION_UPDATE:
            # 메모 · 연락처 · 긴 글 · 비밀값. **값은 싣지 않는다.**
            out.append({"field": key, "changed": True})
    return out


def _row_scope(obj, watch: Watch, actor_id: int, action: str):
    """이 줄이 **내 것 · 남의 것 · 공용** 중 무엇인가.

    돌려주는 것은 `(남길까, 범위, 주인)`. 내 것이면 남기지 않는다.

    **고치기 전의 주인으로 판정한다.** 담당을 넘기는 일이 있어서다 — 넘긴
    뒤의 주인으로 보면, 내 줄을 남에게 넘기는 것은 `남의 것을 고쳤다` 가 되고
    남의 줄을 내게 가져오는 것은 `내 것을 고쳤다` 가 되어 **아무 것도 안
    남는다.** 물음은 언제나 "그 줄이 그때 누구 것이었나" 다.
    """
    if watch.owner is None:
        return True, SCOPE_SHARED, None
    owner_id = getattr(obj, watch.owner, None)
    if action == ACTION_UPDATE:
        history = get_history(obj, watch.owner)
        if history.has_changes() and history.deleted:
            owner_id = history.deleted[0]
    if owner_id is None:
        # 주인이 아직 없는 줄(배정 전 명단 · 배정 전 컨설팅 줄)은 공용으로 본다.
        return True, SCOPE_SHARED, None
    if owner_id == actor_id and watch.others_only:
        # 개인 할 일 — 자기 것은 지운 것도 남기지 않는다(`Watch.others_only`).
        return False, "", owner_id
    if owner_id == actor_id:
        # **지운 것은 자기 것이라도 남긴다.**
        #
        # 고치는 것과 지우는 것은 되돌릴 수 있느냐가 다르다. 고친 값은 그
        # 줄에 그대로 있어 다시 고치면 되고, 그래서 자기 줄을 고친 것까지
        # 남기면 하루에 수백 줄이 쌓여 아무도 안 본다(위 머리글). 지운 줄은
        # 화면 어디에도 없다 — 무엇이 있었는지 물을 자리가 **여기밖에** 없다.
        #
        # 계기는 투자사 관리 현황의 [선택 삭제] 다. 시트를 새로 올리며 감춘
        # 80줄을 한 번에 지우는 길인데, 그 80줄은 대개 **지우는 사람 본인의
        # 담당**이다. 자기 것이라고 빼면 80줄을 지우고도 로그가 비어, 다음
        # 달에 "그 투자사 어디 갔지" 를 물을 곳이 없어진다.
        if action == ACTION_DELETE:
            return True, SCOPE_MINE, owner_id
        return False, "", owner_id
    return True, SCOPE_OTHERS, owner_id


def _touches_always(obj) -> bool:
    """이 줄에서 `ALWAYS_FIELDS` 중 하나가 바뀌었는가."""
    columns = obj.__table__.c
    return any(name in columns and get_history(obj, name).has_changes()
               for name in ALWAYS_FIELDS)


def _href(watch: Watch, obj) -> str:
    return watch.href(obj) if callable(watch.href) else watch.href


def _screen(href: str) -> str:
    from ..ui import screen_label   # ui → services 는 순환이 아니다

    return screen_label(href)


def _collect(session: OrmSession, action: str, rows, ctx: dict) -> List[dict]:
    out = []
    for obj in rows:
        table = getattr(obj, "__tablename__", None)
        watch = WATCHED.get(table)
        if watch is None:
            continue
        # 표 안에서 다시 가리는 자리(지금은 `contact_activities` 하나).
        if watch.only is not None:
            field, want = watch.only
            if getattr(obj, field, None) != want:
                continue
        if action == ACTION_UPDATE and not session.is_modified(
                obj, include_collections=False):
            continue
        keep, scope, owner_id = _row_scope(obj, watch, ctx["user_id"], action)
        if not keep and action == ACTION_UPDATE and _touches_always(obj):
            # 자기 줄인데 `ALWAYS_FIELDS` 를 건드렸다 — 남긴다(그 주석 참고).
            keep, scope = True, SCOPE_MINE
        if getattr(obj, _ALWAYS_ROW, False) and action != ACTION_DELETE:
            # 부르는 쪽이 짚은 줄 — 자기 줄이라도 남긴다(`always`). 한 번 쓰면 뗀다.
            setattr(obj, _ALWAYS_ROW, False)
            if not keep:
                keep, scope = True, SCOPE_MINE
        if not keep:
            continue
        changes = _changes(obj, action)
        # 부르는 쪽이 얹어 둔 덤 값(`also`). 줄 안에 없는 사실을 싣는 자리다.
        changes = changes + (_EXTRA.get() or {}).get(table, [])
        if not changes and action == ACTION_UPDATE:
            # 저장은 했지만 실제로 바뀐 칸이 없다 — 남길 것이 없다.
            # 줄을 세우거나 지운 것은 **칸이 하나도 없어도** 남긴다.
            continue
        href = _href(watch, obj)
        out.append({
            "obj": obj,
            "row": {
                "at": now_iso(),
                "actor_user_id": ctx["user_id"],
                "target_user_id": owner_id,
                "scope": scope,
                "action": action,
                "table_name": table,
                "screen": _screen(href),
                "row_label": _trim(watch.label(obj)) or "",
                "method": ctx["method"],
                "path": ctx["path"],
                "changes_json": json.dumps(changes, ensure_ascii=False),
            },
        })
    return out


_PENDING = "dealflow_edit_log_pending"


def _before_flush(session: OrmSession, flush_context, instances) -> None:
    """바뀐 줄을 **여기서** 읽는다 — flush 가 끝나면 전 값이 사라진다."""
    ctx = _ACTOR.get()
    if not ctx:
        return
    pending = []
    pending += _collect(session, ACTION_CREATE, list(session.new), ctx)
    pending += _collect(session, ACTION_UPDATE, list(session.dirty), ctx)
    pending += _collect(session, ACTION_DELETE, list(session.deleted), ctx)
    if pending:
        session.info.setdefault(_PENDING, []).extend(pending)


def _after_flush(session: OrmSession, flush_context) -> None:
    """줄 번호가 정해진 뒤에 적는다.

    새로 만든 줄은 flush 전에는 번호가 없다. 그래서 읽는 것은 `before_flush`,
    적는 것은 `after_flush` 로 나눈다.

    적을 때 ORM 객체를 만들지 않고 **표에 바로 넣는다**(`Table.insert`). 객체를
    만들면 그것이 다시 `before_flush` 를 지나 로그가 로그를 남긴다.
    """
    pending = session.info.pop(_PENDING, None)
    if not pending:
        return
    from ..models import EditLog

    rows = []
    for item in pending:
        row = item["row"]
        state = inspect(item["obj"])
        ident = state.identity
        row["row_id"] = int(ident[0]) if ident else 0
        rows.append(row)
    session.execute(EditLog.__table__.insert(), rows)


_INSTALLED = False


def install() -> None:
    """세션 이벤트를 건다. `create_app()` 이 한 번 부른다.

    `SessionLocal` 하나에만 걸면 되지만, 클래스에 걸어 두면 어디서 세션을 새로
    만들어도(백업 · 되돌리기가 그렇다) 같이 지난다. 문맥이 없으면 아무 일도
    일어나지 않으므로 걸어 두는 값이 싸다.
    """
    global _INSTALLED
    if _INSTALLED:
        return
    event.listen(OrmSession, "before_flush", _before_flush)
    event.listen(OrmSession, "after_flush", _after_flush)
    _INSTALLED = True


# ─────────────────────────────────────────────────────────────────────────────
# 4-2. 시트 한 판 — **부르는 쪽이 적는 유일한 자리**
# ─────────────────────────────────────────────────────────────────────────────

#: 한 판에 실을 셈들. **차례가 곧 화면에 보이는 차례**다 — 먼저 궁금한 것부터
#: 둔다(어느 시트를 어떻게 넣었나 → 몇 줄에 닿았나 → 무엇이 몇 칸 바뀌었나).
#: 0 인 것은 싣지 않는다. `덮어씀 0 · 다른데 안 덮음 0` 이 줄마다 붙으면
#: 정작 봐야 할 수가 묻힌다.
IMPORT_COUNTS = ("import_rows", "import_created", "import_filled",
                 "import_overwritten", "import_kept", "import_activities",
                 "import_stale")


def log_import(db, *, actor_user_id: int, sheet_label: str,
               sheet_row_id: int = 0, owner_user_id: Optional[int] = None,
               source: str = "", mode: str = "", path: str = "",
               method: str = "", counts: Optional[Dict[str, int]] = None) -> None:
    """시트 한 판을 **한 줄로** 남긴다.

    이 파일에서 부르는 쪽이 직접 적는 곳은 여기뿐이다. 세션 이벤트가 못 보는
    일이라 그렇다 — 가져오기는 요청 문맥이 없거나(스크립트), 있어도 걸러진다
    (자기 담당분 · `source="import"` 활동 줄). 까닭은 머리글에 적었다.

    **`EditLog` 객체를 만들지 않는다.** 만들면 그것이 다시 `before_flush` 를
    지나 로그가 로그를 남긴다(`_after_flush` 와 같은 이유로 표에 바로 넣는다).

    **미리보기에서는 부르지 않는다.** DB 에 닿지 않은 일을 로그가 일어난 일로
    적으면, 그 로그를 보고 되돌릴 것을 찾는 사람이 없는 변경을 쫓게 된다.
    부르는 쪽이 `--apply` 인 줄에서만 부른다.
    """
    from ..models import EditLog

    actor_user_id = _sender(actor_user_id)
    counts = counts or {}
    if owner_user_id is None:
        scope = SCOPE_SHARED
    elif owner_user_id == actor_user_id:
        # **자기 명단이라도 남긴다.** `_row_scope` 가 지운 줄을 남기는 것과
        # 같은 까닭이다 — 한 판은 화면 어디에도 안 남는다. 명단을 열어 봐야
        # 지금 값이 보일 뿐, 그 값이 언제 어느 시트에서 왔는지는 물을 자리가
        # 여기밖에 없다.
        scope = SCOPE_MINE
    else:
        scope = SCOPE_OTHERS

    changes = [{"field": "import_source", "before": None,
                "after": _trim(source or sheet_label)}]
    if mode:
        changes.append({"field": "import_mode", "before": None,
                        "after": _trim(mode)})
    for name in IMPORT_COUNTS:
        value = counts.get(name) or 0
        if value:
            changes.append({"field": name, "before": None, "after": value})

    db.execute(EditLog.__table__.insert(), [{
        "at": now_iso(),
        "actor_user_id": actor_user_id,
        "target_user_id": owner_user_id,
        "scope": scope,
        "action": ACTION_IMPORT,
        # **명단 한 장에 일어난 일이다.** `vc_contacts` 로 적으면 줄 번호가
        # 가리킬 곳이 없다(한 판은 한 줄이 아니다).
        "table_name": "sheet_owners",
        "row_id": int(sheet_row_id or 0),
        "screen": _screen("/contacts"),
        "row_label": _trim(sheet_label) or "",
        "method": method,
        "path": path,
        "changes_json": json.dumps(changes, ensure_ascii=False),
    }])


#: 탭 지우기 한 번에 실을 셈들. 차례가 곧 화면에 보이는 차례다.
TAB_DELETE_COUNTS = ("tab_deleted_contacts", "tab_kept_contacts",
                     "tab_deleted_activities", "tab_deleted_sends",
                     "tab_deleted_sequences", "tab_deleted_ir_requests",
                     "tab_deleted_meetings", "tab_canceled_jobs",
                     "tab_deleted_columns")


def log_tab_delete(db, *, actor_user_id: int, label: str,
                   sheet_row_id: int = 0, owner_user_id: Optional[int] = None,
                   path: str = "", method: str = "", href: str = "/contacts",
                   counts: Optional[Dict[str, int]] = None,
                   snapshot: str = "") -> None:
    """명단(탭) 하나를 지운 일을 **한 줄로** 남긴다 — 누가 · 어느 탭 · 몇 명.

    `log_import` 와 같은 자리 · 같은 방식이다. 탭 하나를 지우면 설정 줄 하나에
    사람 여럿 · 활동 이력 · 달 칸이 함께 움직이는데, 그 건수는 어느 줄에도 안
    적혀 있다. 사람은 줄마다 따로 남는다(`db.delete` → `_row_scope` 의 삭제)
    — 여기는 **그 일 전체**를 한 줄로 묶어 "그 탭에서 몇 명이 사라졌나" 를
    물을 자리다.

    값은 `before` 에 담는다(`also` 와 같은 이유 — 로그 화면은 `삭제` 줄에서
    `before` 만 보여 준다). 0 인 것은 싣지 않는다.
    """
    from ..models import EditLog

    actor_user_id = _sender(actor_user_id)
    counts = counts or {}
    if owner_user_id is None:
        scope = SCOPE_SHARED
    elif owner_user_id == actor_user_id:
        scope = SCOPE_MINE
    else:
        scope = SCOPE_OTHERS

    changes = [{"field": "label", "before": _trim(label), "after": None}]
    for name in TAB_DELETE_COUNTS:
        value = counts.get(name) or 0
        if value:
            changes.append({"field": name, "before": value, "after": None})
    if snapshot:
        # 지우기 직전에 뜬 백업 파일 — 잘못 지웠으면 [되돌리기] 에서 이 이름을 고른다.
        changes.append({"field": "tab_snapshot", "before": _trim(snapshot),
                        "after": None})

    db.execute(EditLog.__table__.insert(), [{
        "at": now_iso(),
        "actor_user_id": actor_user_id,
        "target_user_id": owner_user_id,
        "scope": scope,
        "action": ACTION_DELETE,
        "table_name": "sheet_owners",
        "row_id": int(sheet_row_id or 0),
        # 탭이 사는 화면(투자사 관리 현황 · 스타트업). 부르는 쪽이 탭을
        # 지우기 **전에** 읽어 넘긴다 — 지운 뒤에는 배치가 없어 알 수 없다.
        "screen": _screen(href),
        "row_label": _trim(label) or "",
        "method": method,
        "path": path,
        "changes_json": json.dumps(changes, ensure_ascii=False),
    }])


def log_account_rename(db, *, actor_user_id: int, member_id: int, before: str,
                       after: str, tabs=(), counts: Optional[Dict[str, int]] = None,
                       path: str = "", method: str = "") -> None:
    """계정 이름을 바꾼 일을 **한 줄로** 남긴다 — 누가 · 누구 이름을 · 무엇이 몇 줄 같이.

    `log_tab_delete` 와 같은 자리 · 같은 방식이다. 따라 바뀐 탭 · 담당자 칸은 줄마다
    안 남는다(`one_line`) — 대신 여기 탭은 하나하나(전 → 후), 담당자 칸은 표마다 줄 수를
    싣는다. 담당자 칸은 `옛 이름 → 새 이름 · N줄` 로 적는다(로그 화면이 고친 줄을
    `전 → 후` 로 그린다). 0 인 표는 싣지 않는다.

    **자기 이름이라도 남긴다**(`SCOPE_MINE`). 자기 것을 고친 것은 보통 안 남기지만,
    이 한 판은 남의 탭 · 공용 표(IR · 딜 소싱)의 담당자 칸까지 움직인다.
    """
    from ..models import EditLog

    actor_user_id = _sender(actor_user_id)
    scope = SCOPE_MINE if member_id == actor_user_id else SCOPE_OTHERS
    changes = [{"field": "name", "before": _trim(before), "after": _trim(after)}]
    changes += [{"field": "rename_tab", "before": _trim(a), "after": _trim(b)}
                for a, b in tabs]
    for name, value in (counts or {}).items():
        if value:
            changes.append({"field": name, "before": _trim(before),
                            "after": _trim(f"{after} · {value}줄")})
    db.execute(EditLog.__table__.insert(), [{
        "at": now_iso(),
        "actor_user_id": actor_user_id,
        "target_user_id": member_id,
        "scope": scope,
        "action": ACTION_UPDATE,
        "table_name": "users",
        "row_id": int(member_id),
        "screen": _screen("/team"),
        "row_label": _trim(after) or "",
        "method": method,
        "path": path,
        "changes_json": json.dumps(changes, ensure_ascii=False),
    }])


# ─────────────────────────────────────────────────────────────────────────────
# 5. 얼마나 보관하나 (정책만 — 지우는 것은 이번에 만들지 않는다)
# ─────────────────────────────────────────────────────────────────────────────

#: **13개월.** 이 로그를 여는 상황은 "이번 달 발송이 이상하다 → 지난달에 누가
#: 뭘 바꿨나" 이고, 이 앱은 달 단위로 돈다(월별 리마인드 열 · 월간 보고).
#: 작년 같은 달과 견주는 일이 있어 12개월에 한 달을 더 얹는다. 그보다 오래된
#: 줄은 아무도 열지 않는데 이름·명단 이름 같은 개인정보만 남는다.
#:
#: **지우는 것은 이번에 만들지 않았다.** 만들 때는 백업과 같은 자리
#: (`services/backup.py` 처럼 이 프로세스 안 스케줄러)에 하루 한 번 돌리고,
#: 지우기 전에 **그날 백업이 있는지 먼저 본다** — 로그를 지우는 코드가
#: 백업 없이 도는 날이 가장 위험하다.
RETENTION_MONTHS = 13


# ─────────────────────────────────────────────────────────────────────────────
# 6. 보는 자리 — 팀 현황 안의 `수정 로그`
# ─────────────────────────────────────────────────────────────────────────────

#: 한 번에 보여 주는 줄 수. 더 보려면 범위·화면으로 걸러 본다 —
#: 페이지 나누기를 두면 "언제부터 언제까지 봤는지" 를 사람이 기억해야 한다.
PAGE_SIZE = 200


def _one_change(item: dict, names: dict,
                companies: Optional[dict] = None, table: str = "") -> dict:
    """화면이 그대로 그릴 수 있게 한 줄로 편다."""
    field = item.get("field", "")
    out = {"label": field_label(field, table), "value_kept": "changed" not in item}
    if not out["value_kept"]:
        return out

    def shown(value):
        if value is None or value == "":
            return "(빈 값)"
        # 담당 칸은 번호로 남아 있다 — 번호를 보여 주면 아무도 못 읽는다.
        if field in ("user_id", "owner_user_id", "actor_user_id"):
            return names.get(int(value), f"#{value}")
        # 이어 둔 IR 기업도 번호로 남아 있다. 지운 기업이면 번호만 남는다.
        if field == "ir_company_id" and companies is not None:
            return companies.get(int(value), f"#{value}")
        return _value_label(field, value)

    out["before"] = shown(item.get("before"))
    out["after"] = shown(item.get("after"))
    return out


def recent(db, *, scope: str = "", screen: str = "", limit: int = PAGE_SIZE):
    """최신 줄부터. 화면이 그릴 수 있는 모양으로 돌려준다.

    걸러 보는 칸을 둘만 둔다 — **범위**(남의 것 / 공용)와 **화면**. 이 로그를
    여는 까닭이 "내가 안 한 변경이 어디서 났나" 라서, 그 둘이면 좁혀진다.
    """
    from sqlalchemy import select

    from ..models import EditLog, User

    names = {u.id: u.name for u in db.execute(select(User)).scalars().all()}

    stmt = select(EditLog).order_by(EditLog.at.desc(), EditLog.id.desc())
    if scope in (SCOPE_OTHERS, SCOPE_SHARED, SCOPE_MINE):
        stmt = stmt.where(EditLog.scope == scope)
    if screen:
        stmt = stmt.where(EditLog.screen == screen)
    rows = list(db.execute(stmt.limit(limit)).scalars().all())

    # IR 기업 이름은 **그 칸이 실린 줄이 있을 때만** 떠 온다 — 로그 대부분은
    # 그 칸과 상관없다.
    companies = None
    if any('"ir_company_id"' in (row.changes_json or "") for row in rows):
        from ..models import IrCompany

        companies = {c.id: c.name for c in db.execute(select(IrCompany)).scalars().all()}

    out = []
    for row in rows:
        try:
            changes = json.loads(row.changes_json or "[]")
        except ValueError:
            changes = []
        out.append({
            "at": row.at or "",
            "actor": (AUTO_ACTOR if row.method == AUTO_METHOD
                      else names.get(row.actor_user_id, f"#{row.actor_user_id}")),
            "target": (names.get(row.target_user_id, f"#{row.target_user_id}")
                       if row.target_user_id else ""),
            "scope": row.scope,
            "action": row.action,
            "screen": row.screen or row.table_name,
            "row_label": row.row_label or f"{row.table_name} {row.row_id}",
            "path": row.path or "",
            "changes": [_one_change(c, names, companies, row.table_name or "")
                        for c in changes],
        })
    return out


def screens() -> list:
    """걸러 보기 목록에 세울 화면 이름 — **보는 표에서 만든다.**

    손으로 적어 두면 표가 하나 늘 때 그 화면만 목록에서 조용히 빠진다.
    """
    from ..ui import screen_label

    out = []
    for watch in WATCHED.values():
        if callable(watch.href):
            continue
        label = screen_label(watch.href)
        if label and label not in out:
            out.append(label)
    return sorted(out)
