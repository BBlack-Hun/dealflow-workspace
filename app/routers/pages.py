"""Server-rendered HTML pages (Jinja2 SSR)."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..db import get_db
from ..deps import get_current_user, may_manage_team_contacts, proxy_job, templates
from ..models import ROOM_SEARCH_TOPIC, STARTUP_MSG_KIND, IrCompany, SendJob, User
from ..services import (cadence, contact_columns, custom_columns, dashboard, deal_history, deal_queue,
                        deal_stage, email_domains, group_name, investor_firms, ir_attach,
                        ir_outreach, ir_readonly, llm_brief, mailer, manual_send, memo_intro, no_reaction,
                        ref_panel, send_window, series_a_share, sheet_import,
                        sheet_owner, sourcing_link, sourcing_receipts,
                        sourcing_sync, startup_send, taxonomy)
from ..ui import MENU, base_ctx as _base_ctx
from .companies import deal_blocked_clause
from .companies import blocked_reason as company_blocked_reason
from .contacts import contact_rows
from .deals import MODE_DEAL, MODE_TITLES, TOPIC_TITLES
from .series_a import pick_rows as series_a_pick_rows
from .sourcing import assignee_chips as sourcing_assignee_chips
from .sourcing import assignee_of as sourcing_assignee_of
from .sourcing import buckets as sourcing_bucket_rows
from .sourcing import held_counts as sourcing_held_counts
from .sourcing import out_label as sourcing_out_label
from .sourcing import sendable_rows as sourcing_rows

router = APIRouter(tags=["pages"])

__all__ = ["router", "MENU"]


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
def index(request: Request, db: Session = Depends(get_db),
          user: User = Depends(get_current_user), top: int = 0):
    """메인 = 대시보드. 좌측 위 브랜드를 누르면 여기로 온다.

    투자컨설턴트를 자기 화면으로 돌려보내던 줄은 여기 없다 — 이 화면 하나만
    막아 봐야 나머지 주소가 다 열려 있었다. 지금은 app/main.py 의 미들웨어가
    허용 목록에 없는 경로를 통째로 끊는다.
    """
    from ..services import dashboard as dash

    # 몇 명까지 볼지. 기본값·선택지는 서비스가 갖는다 — 여기와 /dashboard 가
    # 각자 숫자를 박아 두면 한쪽만 고쳐진다(실제로 그랬다).
    top_n = dash.clamp_top(top or dash.TOP_DEFAULT)
    ctx = _base_ctx(request, db, user, "home")
    ctx.update(dash.user_dashboard(db, user, top_n=top_n))
    ctx["top_n"] = top_n
    ctx["top_choices"] = dash.TOP_CHOICES
    return templates.TemplateResponse(request, "dashboard.html", ctx)


def _drop_query(request: Request, key: str) -> str:
    """지금 주소에서 `key` 하나만 뺀 주소.

    안내창을 **닫을 때 돌아올 곳**이다. 스크립트로 닫지 않고 평범한 링크로
    닫기 때문에(아래 `ir_attach_guide` 주석), 같은 화면을 그대로 다시 열되
    안내창만 안 뜨는 주소가 필요하다 — 골라 둔 담당자·기업은 나머지 조각에
    그대로 실려 있어 다시 고를 필요가 없다.
    """
    left = [(k, v) for k, v in request.query_params.multi_items() if k != key]
    return request.url.path + (f"?{urlencode(left)}" if left else "")


@router.get("/deals", response_class=HTMLResponse)
def deals_page(
    request: Request,
    # IR 관리에서 [자료 보내기] 로 넘어왔는가. 넘어왔으면 "PC 에서 자료를
    # 첨부하세요" 안내창을 띄운다(`/ir/deliver-guide` 가 붙여 준다).
    attach: int = 0,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # **딜소개 불가로 표시한 기업은 아예 안 보여준다** — 계약여부든 기업명 꼬리표든
    # (`companies.deal_blocked_clause`). 내용이 부족한 기업과는 다르다 — 그건 채우면
    # 되지만, 이건 "보내면 안 되는 곳" 이라 목록에 있는 것만으로 실수로 고를 수 있다.
    companies = db.execute(
        select(IrCompany)
        .where(~deal_blocked_clause())
        .order_by(IrCompany.id)
    ).scalars().all()
    # 소개 가능한 기업을 앞에 세우되, 내용이 부족한 기업도 **감추지 않는다**.
    # 감추면 "왜 내가 넣은 기업이 없지?" 가 되고 어디를 고쳐야 하는지도 알 수 없다.
    companies = sorted(companies, key=lambda c: (not c.introducible, c.name or ""))
    # 발송 대상은 **딜소개를 보내기로 한 명단에 있고, 연결이 끝난 담당자**다.
    # 문이 둘인 것이 중요하다.
    #   ① 명단  — 딜소개 명단에 올린 적 없는 풀 사람이 연결만 됐다는 이유로
    #             목록에 떴다(실데이터 142명 중 17명). 발송은 되돌릴 수 없다.
    #   ② 연결  — 명단에 있어도 방이 없으면 못 보낸다. 연결 전 명단이 섞이면
    #             보낼 방도 없는 사람에게 체크를 하게 된다.
    # 투자사로 세지 않는 명단(스타트업 리마인드 등)과 감춘 줄도 여기 오면 안 된다.
    #
    # **그 판정을 여기 적지 않는다.** 투자사 관리 현황과 이 화면이 각자 질의를
    # 들고 있어서 같은 사람을 두고 두 수가 나왔다 — 지금은 둘 다
    # `sheet_owner` 한 곳을 지나고, 대시보드의 `연결 진행 중인 명단` 도 같은
    # 명단 판정을 읽는다. 조건이 하나 붙어도 세 화면이 같이 움직인다.
    contacts = sheet_owner.recipients(db, user)
    # 세 수는 **원래 다르다** — 여기는 `명단에서 지금 보낼 수 있는 사람`,
    # 투자사 관리 현황은 `내가 맡은 사람`이다. 다른 것 자체보다 **왜 다른지
    # 화면이 말하지 않는 것**이 문제였으므로, `명단 N명 중 M명 · 명단 밖 K명`
    # 과 막힌 사유를 함께 내놓는다.
    recipient_counts = sheet_owner.recipient_counts(
        db, user, team_wide=may_manage_team_contacts(user))
    # 딜소개를 보냈는데 IR 요청·미팅으로 이어지지 않은 담당자.
    # 무엇을 반응으로 보는지는 `services/no_reaction` 한 곳이다(앱 IR 요청 ·
    # 미팅 · 자료 전달 · `N월 IR 요청` 칸까지 — #200). 사람이 손으로 뺀 분은 따로
    # 받아 그 카드에 [되돌리기] 를 단다(11/11 — `no_reaction.judged`).
    no_reaction_ids, no_reaction_cleared = no_reaction.judged(db, user, contacts)
    # 딜 소싱 제안의 대상. 투자사 명단과 다른 표이고 **팀 공용**이다 —
    # 우리 딜을 같이 볼 사람이라 담당을 나눌 것이 아니다.
    #
    # 차례는 [딜 소싱] 화면과 **같은 함수**를 지난다(참여 요청일 최신순 —
    # `routers/sourcing.py` 의 `rows_of`). 여기가 질의를 따로 들고 있었는데,
    # 같은 명단을 두 화면이 각자 세우면 한쪽만 고쳐지는 날 순서가 갈린다.
    #
    # **참여 안내를 받는 분까지 싣는다**(`sourcing.sendable_rows(invite=True)`) —
    # 불참여와 사람이 적은 문구는 처음부터 없다. 제안 대기중 · 물어보는 중은 참여
    # 안내(처음)에서만, 참여는 다른 글에서만 고른다 — 앞의 카드에 딱지를 달고
    # (`sourcing_invite_only` 의 글자 — `sourcing.out_label`) 글에 따라 막는다(`deals.js`).
    # 발송 길도 같은 판정으로 한 번 더 거른다(`deals.create_send_list`). 뺀 수는 목록 위에 적는다.
    sourcing_contacts = sourcing_rows(db, invite=True)
    sourcing_invite_only = {c.id: sourcing_out_label(c) for c in sourcing_contacts
                            if not sourcing_sync.takes_part(c)}
    sourcing_held = sourcing_held_counts(db)
    # 갈래는 곧 문구다. 이름을 검색창에 쳐서 찾게 하면 갈래가 몇 개인지도
    # 모른 채 골라야 하므로, 누를 수 있는 필터로 내놓는다. 순서는 좌측
    # [딜 소싱] 탭에서 보던 그대로여야 헷갈리지 않는다.
    #
    # **명단을 훑어 세지 않는다.** 명단이 요청일 순이 된 뒤로는 줄을 훑으면
    # 갈래 차례가 그날 누가 참여를 수락했느냐를 따라 흔들린다 — 갈래 차례를
    # 정하는 곳(`buckets`, `position` 기준)을 그대로 쓴다.
    # 갈래마다의 수는 **이 목록에서** 센다 — 불참여를 뺀 목록과 칩 수가
    # 어긋나면 `M&A 9` 를 눌렀는데 카드가 8장이다.
    #
    # 띄어쓰기만 다른 글자는 **한 갈래**다 — 탭과 같은 이름(`key`)으로 센다.
    # 카드의 `data-bucket` 도 이 이름이라(`sourcing_bucket_of`) 칩 · Series A 딜
    # 공유가 글자로 견줘도(`deals.js`) 다른 글자의 분이 빠지지 않는다.
    bucket_tabs = sourcing_bucket_rows(db)
    sourcing_bucket_of = {v: b["key"] for b in bucket_tabs for v in b["variants"]}
    per_bucket: dict = {}
    for row in sourcing_contacts:
        name = sourcing_bucket_of.get(row.bucket, row.bucket)
        per_bucket[name] = per_bucket.get(name, 0) + 1
    sourcing_buckets = [{"name": b["key"], "count": per_bucket[b["key"]]}
                        for b in bucket_tabs if per_bucket.get(b["key"])]
    # 시리즈 A 갈래는 칩 둘 — `검토가능 심사역` · `참여 심사역`(#210, 딜 소싱 화면의 그 탭 칩과
    # 같은 수). 검토가능 = 참여 안내(처음)만 받는 카드(`sourcing_invite_only` — `can_get_invite`),
    # 참여 = 나머지(`takes_part`). 화면이 같은 셈으로 다시 센다(`deals.js` 의 `splitCount`).
    share_key = next((b["key"] for b in bucket_tabs if series_a_share.is_share_bucket(b["key"])),
                     series_a_share.BUCKET)
    share_cards = [c for c in sourcing_contacts
                   if sourcing_bucket_of.get(c.bucket, c.bucket) == share_key]
    share_invite = sum(c.id in sourcing_invite_only for c in share_cards)
    sourcing_split = {"invite": share_invite, "joined": len(share_cards) - share_invite}
    # 담당(우리 쪽 심사역)도 거를 수 있어야 한다 — 39명을 통째로 훑는 것과
    # 내 담당 14명만 보는 것은 다른 일이다. 많은 순으로 둔다.
    #
    # **칸 글자가 아니라 지금 맡은 사람**이다(`sourcing.assignee_of`). 칸에는
    # 넘긴 이력이 쌓여(`가담당 > 10/13 나담당`) 글자 그대로 세면 넘겨받은 사람의
    # 칩에 그 줄이 안 잡혔다. 칩과 카드 값(`data-assignee`)이 같은 함수를 지난다 —
    # 딜 소싱 메뉴의 [담당자] 필터도 같은 함수다.
    sourcing_assignees = sourcing_assignee_chips(sourcing_contacts)
    sourcing_assignee = {c.id: sourcing_assignee_of(c) for c in sourcing_contacts}
    # 이 달 `딜 받음` — 딜 소싱 제안의 [월간 리마인드] 가 기본으로 뺀다.
    # 화면을 연 뒤에 바뀐 것은 탭을 열 때 다시 읽는다(`/api/sourcing/state`).
    sourcing_month = sourcing_receipts.month_of()
    sourcing_received = sourcing_receipts.received_ids(db, sourcing_month)
    # 투자사 관리 현황에서 연결해 둔 방이 있으면 여기서도 '연결됨' 이어야 한다 —
    # 목록에는 '미등록' 인데 미리보기에는 방이 뜨면 어느 쪽을 믿을지 알 수 없다.
    sourcing_linked = sourcing_link.linked_rooms(db, sourcing_contacts)
    ctx = _base_ctx(request, db, user, "deal")
    # 매 회차 같은 기업을 또 보내면 받는 쪽에서는 지난번을 기억 못 한다고 읽는다.
    #
    # **훑기는 한 번이다**(`deal_history.scan`) — `최근에 소개함` 표시와 카드에
    # 서는 `N회` 가 같은 훑기에서 나와야 둘이 갈리지 않는다.
    #
    # `N회` · 45일 숨기기는 **팀 전체** 이력이다. 고르는 사람이 묻는 것은 "**내가**
    # 이 기업을 보냈나" 라서(#92) 내 딜소개 명단(위 `딜소개 명단 N명` 과 같은
    # 모집단 — `deal_list_contacts`) 중 받은 사람 수도 같은 훑기에서 함께 센다.
    my_list = {c.id for c in sheet_owner.deal_list_contacts(db, user)}
    history = deal_history.annotate(companies, deal_history.scan(db), mine=my_list)
    # 회차명은 **보내는 날에서 만든다.** 손으로 적으면 "8월회차" · "8월 셋째주" ·
    # "0826" 이 섞여 남아, 나중에 몇 주차에 뭘 보냈는지 찾을 때 이력이 갈라진다.
    #
    # 앞 날짜는 **오늘**이다. 회차 기준일을 쓰면 9/2 회차 주의 9/3 에 열어도
    # `09/02` 가 채워져, 오늘 만드는 회차 이름에 어제가 적혔다. 규칙과 그 예외
    # (회차일이 아직 안 왔으면 회차 기준일)는 `cadence.default_batch_title` 한 곳에
    # 있다 — 화면 다른 곳의 '다음 발송일'은 그대로 다음 회차일이다(여기와 다른 질문).
    #
    # **정규 발송(딜 소개)만 주차를 단다.** 리마인드·미팅 요청은 회차에 매인
    # 것이 아니라, 주차 대신 무엇을 보내는지가 들어간다(`09/09 (리마인드)`).
    # 방식마다 한 벌씩 미리 만들어 화면에 실어 준다 — 탭을 누르면 회차명도
    # 따라 바뀌어야 하는데(`deals.js`), 그 계산을 JS 에서 또 하면 회차일·주차
    # 규칙이 두 벌이 된다. 괄호 안 말은 탭 이름 그대로다(`MODE_TITLES`).
    batch_titles = {
        mode: (cadence.default_batch_title(db) if mode == MODE_DEAL
               else cadence.default_batch_title(db, label=label))
        for mode, label in MODE_TITLES.items()
    }
    # 한 탭 안에서 고르는 문구(딜 소싱 제안의 월간 리마인드)도 제 이름을 단다 —
    # 처음 안내와 같은 이름이면 발송 이력에서 무엇을 보낸 회차인지 안 갈린다.
    # 열쇠는 문구 종류(`sourcing_remind`)다(`deals.js` 의 `titleKey`).
    batch_titles.update({
        topic: cadence.default_batch_title(db, label=label)
        for topic, label in TOPIC_TITLES.items()
    })
    startup_send_on = startup_send.may_send(db, user)
    startup_send_month = startup_send.default_month()
    ctx.update({
        "companies": companies,
        "default_batch_title": batch_titles[MODE_DEAL],
        "batch_titles": batch_titles,
        "history": history,
        "recent_count": sum(1 for h in history.values() if h["recent"]),
        "recent_days": deal_history.RECENT_DAYS,
        "my_total": len(my_list),
        "my_unsent_count": sum(1 for h in history.values() if not h["my_got"]),
        "contacts": contacts,
        "recipient_counts": recipient_counts,
        # 그룹으로 묶어 둔 사람만 추리는 필터. 투자사 관리 현황의 `그룹` 칸이
        # 거르는 그 값이라, 양쪽에서 고른 사람이 같아야 한다.
        "contact_groups": sheet_owner.group_rows(contacts),
        "empty_group": sheet_owner.EMPTY_GROUP,
        # 따로 딜을 받는 갈래 — 딜 소개 [전체선택] 기본에서 뺀다(`deals.js`).
        "separate_group": group_name.SEPARATE,
        # 예약 큐 — 그룹마다 붙일 기업이 달라서 미리 줄 세워 두는 자리.
        #
        # **대상 수는 저장된 값이 아니라 지금 세어 본 값이다**(`deal_queue.rows`).
        # 그리고 그 수는 화면을 그린 순간의 것이라, [시작] 을 누를 때 또 달라질
        # 수 있다 — 그 차이는 서버가 확인창으로 말한다. 여기서 굳혀 두면 화면이
        # 어제의 수를 오늘의 수인 척 보여 준다.
        "queue_rows": deal_queue.rows(db, user),
        "queue_empty_label": deal_queue.EMPTY_GROUP_LABEL,
        "sourcing_contacts": sourcing_contacts,
        "sourcing_held": sourcing_held,
        "sourcing_invite_only": sourcing_invite_only,
        "sourcing_buckets": sourcing_buckets,
        "sourcing_bucket_of": sourcing_bucket_of,
        "sourcing_assignees": sourcing_assignees,
        "sourcing_assignee": sourcing_assignee,
        "sourcing_received": sourcing_received,
        "sourcing_month_label": f"{int(sourcing_month[5:])}월",
        "sourcing_linked": sourcing_linked,
        # ── 딜 소싱 제안 › [Series A 딜 공유] ──
        # 기업 고르개(IR 기업 현황 › `Series A 이상 딜 소싱` 탭의 줄 — 같은 차례) ·
        # 이 글을 받는 하나뿐인 갈래(`series_a_share.BUCKET` — 다른 갈래 카드는
        # 이 글에서 고를 수 없다).
        "series_a_rows": series_a_pick_rows(db),
        "share_bucket": share_key,
        "sourcing_split": sourcing_split,
        "share_topic": series_a_share.KIND,
        "share_label": series_a_share.LABEL,
        # 사람당 보낼 기업 수(기본 · 한도)와 그 옆 안내 — 화면이 칸을 바꾸면 같은
        # 식으로 고쳐 쓴다(`deals.js` 의 `perPersonHint`).
        "share_per_person": series_a_share.PER_PERSON_DEFAULT,
        "share_per_person_max": series_a_share.PER_PERSON_MAX,
        "share_per_person_hint": series_a_share.per_person_hint(),
        "no_reaction_ids": no_reaction_ids,
        "no_reaction_cleared": no_reaction_cleared,
        # [반응 없는 담당자만] 단추에 처음부터 적는 수(#211) — 대시보드의 `반응 없는 분
        # N명`(#213)과 같은 한 벌이다. 걸러 보면 `deals.js` 가 조건 안의 수로 고쳐 적는다.
        "no_reaction_count": len(no_reaction_ids),
        # 메일 채널은 설정이 있어야 고를 수 있다.
        # 고를 수 있는데 나가지 않는 것이 제일 나쁘다.
        "mail": mailer.status(),
        "blocked_reasons": {c.id: company_blocked_reason(c)
                            for c in companies if not c.introducible},
        # 자료 첨부 안내창 — IR 관리에서 [자료 보내기] 로 넘어왔을 때만.
        #
        # **자동 첨부를 켠 계정에는 뜨지 않는다.** 그 계정에서는 발송기가 파일을
        # 붙여 보내므로, "PC 에서 첨부하세요" 는 틀린 말이다 — 그대로 두면 자료가
        # 두 번 나간다(사람이 붙인 것 + 발송기가 붙인 것). 판단은 발송 목록을
        # 만드는 자리와 **같은 한 곳**에서 온다(`services/ir_attach.py`).
        "ir_attach_guide": bool(attach) and not ir_attach.auto_attach_enabled(db, user),
        "ir_attach_dismiss": _drop_query(request, "attach"),
        # [보낼 자료] 목록의 말이 이 값으로 갈린다 — 발송기가 붙이는가,
        # 사람이 붙이는가. 안내창과 **같은 판단**을 읽는다.
        "ir_auto_attach": ir_attach.auto_attach_enabled(db, user),
        # 스타트업 월간 발송으로 가는 링크를 보일지. **정해진 한 계정만**이다.
        # 판정은 라우터를 막는 것과 같은 함수를 지난다
        # (`services/startup_send.may_send`) — 목록을 따로 두었더니 메뉴는
        # 걸러졌는데 주소를 직접 치면 열리던 자리가 이 저장소에 있었다.
        "startup_send_on": startup_send_on,
        "startup_send_label": startup_send.LABEL,
        # 그 링크에 적는 **이번 달 대상 수.** 링크가 여는 표와 [대기 목록
        # 만들기] 를 막는 자리가 읽는 **같은 함수**에서 센다
        # (`startup_send.sendable_ids`) — 여기서 거르기를 한 벌 더 적으면 버튼의
        # 수와 표의 수가 갈린다. 달도 표가 여는 달과 같은 자리에서 온다.
        # 메뉴가 안 보이는 계정에서는 세지 않는다(그 계정에는 없는 자리다).
        "startup_send_month": startup_send_month,
        "startup_send_count": (len(startup_send.sendable_ids(db, startup_send_month))
                               if startup_send_on else 0),
        # 예약 발송으로 고를 수 있는 시각의 폭. **서버가 정한 값을 화면에
        # 실어 준다** — 화면에 숫자를 적어 두면 서버와 두 벌이 되어, 막는 자리와
        # 안내하는 자리가 다른 말을 하는 날이 온다(`services/scheduled_send.py`).
        "send_earliest_hour": send_window.earliest(),
        "send_latest_hour": send_window.latest(),
        # [LLM 에 물어보기] 자료에 **몇 곳이 담기는지**. 화면이 아무 말도 안 하던
        # 동안 관리자 계정에서는 677곳이 담기고 실제로 보낼 수 있는 곳은 114곳이라
        # 사람이 헤맸다 — 수가 갈렸다는 것을 화면에서 먼저 알아야 한다.
        #
        # **문장을 여기서 짓지 않는다.** 자료의 `scope` 칸과 같은 함수가 짓는다
        # (`services/llm_brief.scope`) — 화면과 자료가 각자 적으면 갈린다.
        "llm_scope": llm_brief.scope(db, user),
        # 붙여넣기 칸의 **예시 한 줄**. 화면에 직접 적어 두면 시킬 말이 적어 준
        # 모양과 갈리고, 그러면 사람이 보는 예시와 LLM 이 받은 지시가 달라진다
        # — 그 차이는 [번호 → 이름 찾기] 가 못 읽는 답으로 돌아온다.
        "llm_answer_example": llm_brief.ANSWER_EXAMPLE,
        # 이번 몫이 **몇 주차라 많아야 몇 곳**인지(`이번 주는 3주차 — 그룹마다
        # 많아야 5곳`). 주차를 여기서 세지 않는다 — 자료의 `pick` 칸과 같은
        # 함수가 짓는다(`services/llm_brief.pick_plan`). '보낼 날' 칸의 처음
        # 값도 이것의 `date`(오늘)다.
        "llm_pick": llm_brief.pick_plan(),
        # ── 손으로 보낸 것 적기 ────────────────────────────────────────────
        #
        # **말도 날짜도 서버가 실어 준다.** 화면에 글자를 박아 두면 규칙이
        # 바뀌는 날 화면만 옛말을 한다 — 예약 시각 폭(`send_earliest_hour`)을
        # 서버가 실어 주는 것과 같은 이유다. 특히 `manual_remind_note` 는
        # **리마인드를 세울지 가르는 그 함수와 같은 곳**에서 온다
        # (`manual_send.REMIND_NOTE` · `sets_reminder`).
        "manual_kinds": manual_send.KIND_LABELS,
        "manual_kinds_with_companies": list(manual_send.KINDS_WITH_COMPANIES),
        "manual_remind_note": manual_send.REMIND_NOTE,
        "manual_today": clock.today().isoformat(),
    })
    return templates.TemplateResponse(request, "deals.html", ctx)


# ── 명단을 보여 주는 화면 ───────────────────────────────────────────────────
#
# 화면이 **둘**이다: 투자사 관리 현황과 스타트업. 둘 다 명단별 탭 ·
# 명단이 정한 표 · 달마다 늘어나는 칸 · 감춘 줄 · 인라인 수정 · 필터 · 수정창을
# 그대로 쓴다.
#
# **그래서 그리는 코드도 화면(`contacts.html`)도 하나다.** 새 화면에 표를 다시
# 짜면 딸려 오는 것들이 한 벌씩 더 생기고, 그중 하나만 고쳐지는 날 "화면은
# 뜨는데 고칠 수가 없다" 가 된다 — 이 저장소가 반복해 당한 부류다(투자사
# 117명·123명, 좌측 메뉴 목록과 라우터 목록, 참고 자료 질의가 화면마다 갈린 일).
#
# 화면끼리 **정말로 다른 것만** 아래 값으로 둔다. 값이 아니라 조건문으로 두면
# 화면이 하나 더 늘 때 또 심어야 한다.


@dataclass(frozen=True)
class ListPage:
    """명단 화면 하나. 두 화면의 **차이가 여기 전부** 적혀 있다."""

    key: str            # 좌측 메뉴 key — 제목이 여기서 나온다(`ui.menu_label`)
    page: str           # 주소 조각. `RefSheet.page` · `Layout.page` 와 같은 값
    # 이 화면이 **투자사를 다루는가.** 딜소개 발송·방 연결·명함 업로드는 투자사
    # 이야기라 스타트업 화면에 서면 안 된다 — 거기 있는 사람은 딜을 받는 쪽이
    # 아니라 우리가 챙기는 쪽이다. 눌러도 아무 일이 없는 단추가 더 나쁘다.
    investors: bool
    row_label: str      # 세는 것의 이름. 투자사 화면은 사람, 스타트업은 기업이다
    # 세는 단위 — 사람은 `명`, 기업은 `곳`. 머리말 수·탭 수·필터 수가 같이 읽는다.
    # 단위를 화면에 `명` 으로 박아 두면 기업 화면에 `기업 11 / 11명` 이 뜬다.
    row_unit: str
    # 아무 명단도 안 골랐을 때의 표. 명단이 하나도 없는 화면에서만 쓰인다 —
    # 없으면 스타트업 화면이 투자사 명함 표를 그린다.
    default_layout: str
    # 이 화면에서 뽑아 주는 문서. 없는 화면에는 단추가 서지 않는다.
    #
    # 화면(`contacts.html`)에 `if page.key == 'startup'` 을 심지 않는다 —
    # 심으면 화면이 하나 늘 때마다 또 심어야 하고, 심는 것을 잊은 화면만
    # 조용히 단추가 빈다. 두 화면의 **차이는 이 dataclass 에 전부** 적힌다.
    doc_href: str = ""
    doc_label: str = ""
    # 이 화면의 줄에 [방 연결 확인] 을 걸 수 있는가 — 툴바의 단추와 수정창의
    # [이 방만 확인]. 투자사 화면은 딜소개를 보낼 방이라, 스타트업 화면은 안내
    # 카톡을 보낼 방이라 확인한다. 어느 줄을 받아 주는지는 서버가 정한다
    # (`sheet_owner.room_checkable`) — 단추만 서고 서버가 거절하면 눌러도
    # 아무 일이 없는 단추가 된다.
    room_check: bool = False
    # 이 화면의 줄에 **고른 문구를 보내는 자리**. 없는 화면에는 단추가 서지 않는다.
    msg_href: str = ""
    msg_label: str = ""
    # 이 화면의 줄을 **회사명으로 카톡에서 찾아 후보를 고르는 자리**
    # (`routers/startup_outreach.py` 의 방 매칭). 있으면 툴바에 [카톡방 찾기·확인]
    # **하나**가, 수정창에 [이 줄 카톡방 찾기·확인] 이 선다 — [방 연결 확인] 대신
    # 이다(11/11 — 적어 둔 이름 대조도 그 단추가 한다). 투자사 화면에는 없다 —
    # 그쪽 방 이름은 규칙으로 짓고 [방 연결 확인] 으로 대조한다.
    rooms_href: str = ""
    # 이 화면의 줄을 **IR 기업 현황의 기업에 잇는 자리**(`routers/ir_link.py`).
    # 있으면 툴바에 [IR 기업 연결] 이, 수정창에 `IR 기업: ○○ (연결됨)` 표시가
    # 선다. 투자사 화면에는 없다 — 그쪽 `firm` 은 투자사라 IR 기업이 아니다.
    ir_link_href: str = ""
    # 표 위 `⚙ 명단·칸 설정` 을 **펴 둔 채로** 여는가(`contacts.html` 의 `sheet-fold`).
    # 투자사 화면은 펴 둔다(10/25 사용자 요청 — 설정이 안 보였다). 스타트업 화면은
    # 표 자리를 돌려 달라는 요청으로 접었던 그대로 둔다. 어느 쪽이든 눌러 여닫는다.
    settings_open: bool = False

    @property
    def href(self) -> str:
        return f"/{self.page}"


CONTACTS_PAGE = ListPage(key="vc", page=contact_columns.PAGE_CONTACTS,
                         investors=True, row_label="심사역", row_unit="명",
                         default_layout=contact_columns.DEFAULT,
                         room_check=True, settings_open=True)
STARTUP_PAGE = ListPage(key="startup", page=contact_columns.PAGE_STARTUP,
                        investors=False, row_label="기업", row_unit="곳",
                        default_layout=contact_columns.STARTUP,
                        # 스타트업 대표에게 줄 문서(`routers/startup.py`).
                        # 업무 보고가 아니다 — 그 화면은 팀원 단위로 잘리는데
                        # 이 문서는 스타트업 **한 곳** 단위다.
                        doc_href="/startup/ir-report",
                        doc_label="IR 요청 문서",
                        # 각자 맡은 스타트업에 안내 카톡(투자유치 문의 · 견적서
                        # 안내 · 무료 투자유치 제안)을 보낸다
                        # (`routers/startup_outreach.py`). 보낼 방을 확인하는
                        # 단추도 함께 선다.
                        room_check=True,
                        msg_href="/startup/msg",
                        msg_label="안내 카톡 보내기",
                        # 보낼 방을 회사명으로 카톡에서 찾아 고른다 — 이 명단
                        # 줄에는 방 이름이 거의 없다(`services/startup_room_pick.py`).
                        rooms_href="/startup/rooms",
                        # 명단 줄을 IR 기업 현황의 기업에 잇는다 — 사람이 고른다.
                        ir_link_href="/ir-link?tab=startup")


def list_page(
    request: Request,
    db: Session,
    user: User,
    page: ListPage,
    *,
    sheet: str = "",
    ref: str = "",
    contact: int = 0,
    months: str = "",
    hidden: int = 0,
    msg: str = "",
    q: str = "",
):
    """명단 화면을 그린다 — 투자사 관리 현황과 스타트업 화면이 같이 쓴다.

    명단(시트)별로 탭을 나눈다. 333명을 한 표에 쏟으면 시트를 쓰던 사람이
    자기 명단을 못 찾는다 — 시트가 나뉘어 있던 구분을 그대로 살린다.

    **명단마다 표가 다르다.** 어느 명단이 어떤 칸을 쓰는지는 화면이 아니라
    그 명단의 설정(`SheetOwner.layout`)이 정한다 — 탭 이름을 화면에 심으면
    성격이 다른 명단이 하나 더 들어올 때마다 또 심어야 한다.

    **어느 명단이 이 화면에 서는지도 같은 값이 정한다**(`Layout.page`). 그래서
    명단을 옮기는 데 이름을 적을 자리가 없다 — 배치를 바꾸면 화면이 따라온다.
    """
    # 관리자는 팀 전체를 본다 — 누가 어떤 투자사를 맡고 있는지 알아야 한다.
    # 여기 뜬 줄은 그대로 고칠 수도 있어야 한다. **그래서 판정을 여기 적지 않고**
    # 라우터(`_owned`)와 같은 함수를 읽는다 — 화면이 `role == "admin"` 을 따로
    # 들고 있던 동안, 뜬 줄을 눌러 고치면 404 가 났다.
    # 발송 대상 고르기는 여전히 본인 담당분만이다(/deals 참고).
    team_wide = may_manage_team_contacts(user)
    # 이 화면 하나만 감춘 것까지 받아 온다 — 감추기는 지우기가 아니라서
    # 그 명단 탭에서는 그대로 보여야 하고, 되돌릴 자리도 여기에 있어야 한다.
    all_rows = contact_rows(db, user, team_wide=team_wide, include_hidden=True)
    # 담당은 명단(시트) 단위다 — "내 이름으로 된 탭만 내 담당 투자사".
    # 탭은 **감춘 것까지** 세어야 한다(감추기는 지우기가 아니라, 그 명단 탭에서는
    # 그대로 보여야 한다). 누구를 가져올지는 여기서 정하지 않는다 — 위의
    # `all_rows` 와 딜 제안 관리가 지나는 그 판정을 그대로 지난다.
    contacts = sheet_owner.managed(db, user, team_wide=team_wide,
                                   include_hidden=True)
    # **이 화면에 사는 명단만** 탭으로 세운다. 무엇이 여기 사는지는 그 명단의
    # 배치가 정한다(`SheetOwner.layout` → `Layout.page`) — 거르는 조건은
    # `sheet_owner.sheet_rows` 한 곳에 있어서 두 화면이 같이 움직인다.
    # 줄이 아직 없는 명단도 그 담당자에게는 서야 한다 — 새 팀원의 탭은 처음엔
    # 비어 있고, 탭이 없으면 줄을 넣을 자리도 없다(`sheet_rows` 의 `empty_for`).
    tabs = sheet_owner.sheet_rows(
        db, contacts, page=page.page,
        empty_for=sheet_owner.tab_owner_ids(db, user, team_wide=team_wide))
    page_keys = {t["key"] for t in tabs}

    # 아무 것도 고르지 않았으면 **내가 담당인 명단**을 먼저 연다.
    # 전체(333명)를 먼저 보여주면 매번 자기 명단을 다시 골라야 한다.
    # `sheet=all` 은 일부러 전체를 본다는 뜻이다.
    #
    # 투자사로 세지 않기로 한 명단은 **기본으로 열지 않는다.** 투자사 관리
    # 현황을 열자마자 투자사가 아닌 명단이 떠 있으면 그것이 내 담당 투자사인
    # 줄 읽는다. 눌러서 들어가는 길은 그대로 있다.
    #
    # **투자사를 다루지 않는 화면(스타트업)은 고르지 않았을 때 늘 탭 하나를
    # 연다.** 투자사 화면처럼 `전체` 로 떨어뜨리지 않는다 — 매일 보는 것은 내
    # 명단이고, 여러 명단을 섞은 표에는 달 칸이 안 선다(아래 `list_view`).
    #
    # 그 화면에도 `전체` 는 **일부러 누르면** 열린다(#22). 다만 뜻이 다르다 —
    # 투자사 전체가 아니라(그 화면의 명단은 투자사로 세지 않아 늘 0명이다)
    # **이 화면의 명단 전부**다. 누가 어느 명단까지 보는지는 탭을 세운 그 판정
    # (`managed` 의 `team_wide`)을 그대로 지난다: 팀원은 자기 명단 전부,
    # 관리자는 팀 전체 — 투자사 관리 현황의 `전체` 와 같은 범위다. 명단이 하나도
    # 없으면 모을 것이 없어 지금처럼 빈 화면이다.
    all_view = sheet == "all" and (page.investors or bool(tabs))
    if all_view:
        selected = ""
    elif any(t["key"] == sheet for t in tabs):
        selected = sheet
    else:
        mine = [t for t in tabs if t["owner_id"] == user.id]
        # 감추지 않은 내 명단이 먼저. 내 명단이 전부 감춘 것뿐이면 그거라도
        # 연다 — 담당이 있는데 빈 화면이 뜨면 무엇을 봐야 할지 알 수 없다.
        selected = next((t["key"] for t in mine if not t["is_hidden"]),
                        next((t["key"] for t in mine), ""))
        # 투자사 화면에서는 담당이 없으면 `전체` 로 떨어진다(지금까지 그랬다).
        # 그쪽에는 없는 화면은 **아무 탭이라도** 연다 — 명단이 버젓이 있는데
        # 빈 표가 뜨면 옮겨 오다 만 것으로 읽힌다.
        if not selected and not page.investors and tabs:
            selected = tabs[0]["key"]
    if selected:
        rows = [r for r in all_rows if selected in r["sheets"]]
    elif page.investors:
        # `전체` 는 **투자사 전체**다. 투자사로 세지 않기로 한 명단을 여기 섞으면
        # 위의 인원 수가 그만큼 부풀어, 대시보드와 다른 수가 나온다.
        hidden_sheets = sheet_owner.hidden_labels(db)
        rows = [r for r in all_rows
                if not r["is_hidden"]
                and any(s not in hidden_sheets for s in r["sheets"])]
        # 줄도 **탭 차례대로** 묶는다(#181). 같은 명단 안은 `그룹 → 이름` 그대로다
        # (`managed` 가 그 차례로 주고 `sort` 는 같은 값끼리 차례를 안 바꾼다).
        rank = {t["key"]: i for i, t in enumerate(tabs)}
        rows.sort(key=lambda r: min(rank.get(s, len(rank)) for s in r["sheets"]))
    elif all_view:
        # 스타트업의 `전체` — **이 화면 탭에 선 명단**의 줄 전부. 남의 화면
        # (투자사 명단) 줄은 끌어오지 않는다. 한 줄이 두 명단에 있어도 한 번만
        # 선다(줄이 곧 기업 하나다). 감춘 줄은 탭과 같이 아래에서 뺀다.
        rows = [r for r in all_rows if any(s in page_keys for s in r["sheets"])]
    else:
        # 이 화면에 명단이 하나도 없다. 남의 화면 줄을 끌어오지 않는다 —
        # 여기 뜬 줄은 여기서 고칠 수 있어야 하는데, 탭이 없으면 어느 명단의
        # 줄인지도 화면에 안 적힌다.
        rows = []

    # 감춘 줄은 기본으로 빼고, **몇 줄을 감췄는지는 적는다.** 그냥 안 보이면
    # 원본 시트에서 그랬듯 "없는 기업" 으로 읽힌다(`?hidden=1` 이 되돌리는 길).
    hidden_rows = [r for r in rows if r["is_hidden"]]
    if not hidden:
        rows = [r for r in rows if not r["is_hidden"]]
    # 탭에 적는 `총원 / 확인`(11/13) — **그 탭의 표에 뜨는 줄**로 센다. 감춘 줄은
    # 빠지되, [감춘 줄도 보기](`?hidden=1`)로 연 탭은 표에 그 줄도 뜨니 같이 센다
    # (다른 탭 링크는 `hidden` 을 안 실어서 누르면 감춘 줄이 빠진 표가 뜬다).
    for t in tabs:
        with_hidden = bool(hidden) and t["key"] == selected
        t["shown"] = t["count"] + (t["hidden_rows"] if with_hidden else 0)
        t["shown_confirmed"] = (t["confirmed"]
                                + (t["hidden_confirmed"] if with_hidden else 0))

    # 이 명단이 쓰는 표 배치. 정해 두지 않은 명단은 지금까지의 투자사 명함 표다.
    # 아무 명단도 안 골랐으면 **이 화면의 기본 표**다 — 그냥 `DEFAULT` 로 두면
    # 명단이 하나도 없는 스타트업 화면이 투자사 명함 표를 그린다.
    layout = contact_columns.layout_of(
        sheet_owner.layout_of(db, selected) if selected else page.default_layout)
    # 달마다 늘어나는 칸이 있는지는 **명단이 정한다** — 그 명단에 `ContactColumn`
    # 줄이 있느냐다. 배치로 가르면 안 된다: 표에 그 칸을 안 세우는 배치(투자사
    # 명함)를 쓰면서 달마다의 기록은 가진 명단이 있고, 배치로 걸러 버리면 그
    # 기록이 **화면 어디에도 안 뜬다**(지워지지 않았는데 사라진 것처럼 보인다).
    # 칸이 없는 명단에서는 이 호출이 빈 목록이라 값이 드는 데가 없다
    # (`monthly_columns.plan` 이 본뜰 칸이 없으면 아무것도 안 만든다).
    # 이번 달 칸을 **탭을 열지 않아도** 세운다. 지금 고른 탭 하나만 챙기면
    # 그 달에 아무도 안 연 명단은 칸이 안 서고, 그 달 기록이 지난달 칸에 섞여
    # 들어간다(투자컨설턴트 현황이 같은 이유로 보이는 표를 전부 돈다 —
    # `routers/consulting.py`). **어느 명단을 훑을지는 배치가 정한다** — 화면이
    # 여기서 고르지 않는다(`contact_columns.ensure_months` 참고).
    contact_columns.ensure_months(db, [t["key"] for t in tabs])
    # 숨긴 칸은 **표에서 빠지되 값은 남는다**(`ContactColumn.is_hidden`).
    # 접기(`split_months`)보다 **먼저** 걸러야 한다 — 안 그러면 안 쓰기로 한
    # 옛 칸이 펴 둘 한 달치 자리를 먹어, 정작 이번 달 칸이 접힌다.
    all_months, hidden_months = contact_columns.split_hidden(
        contact_columns.month_columns(db, selected) if selected else [])
    shown_months, folded_months = contact_columns.split_months(
        all_months, show_all=(months == "all"))
    # 표에 세울 칸. 명단 하나면 그 명단의 배치 + 달 칸이고, 스타트업의 `전체`
    # (여러 명단을 한 표로)면 **고정 칸 + `명단`** 이다 — 달 칸은 명단마다
    # 달라 한 표에 못 세운다(`contact_columns.all_view_columns`). 머리글 필터
    # 선언과 행이 싣는 값도 **이 목록 하나**에서 나온다(아래 `header_filters`).
    list_view = all_view and not page.investors
    if list_view:
        table_cols = contact_columns.all_view_columns(layout)
        for r in rows:
            r["list_label"] = " · ".join(s for s in r["sheets"] if s in page_keys)
    else:
        table_cols = contact_columns.table_columns(layout, shown_months)

    # 참고 시트 — 스크립트·가이드처럼 매번 구글 시트를 열어 보던 자료.
    # 지울 수 있게 두었으므로 살아 있는 것만 가져온다. 질의는
    # `services/ref_panel.py` 한 곳에 있다(투자컨설턴트·스타트업 화면이
    # 같은 패널을 쓴다) — 화면마다 적어 두면 조건 하나가 조용히 갈린다.
    ref_ctx = ref_panel.panel_ctx(db, page.page, ref)

    # 투자사 화면 `전체` 탭이 세는 사람 — 아래 `total_count` · `total_confirmed`.
    everyone = sheet_owner.investors(db, contacts) if page.investors else []

    stages = Counter(r["connect_stage"] for r in rows)
    # 깔때기는 **지금 탭에 보이는 사람들** 기준이다. 탭이 곧 명단이라,
    # 전체 기준으로 세면 내 명단을 보고 있는데 숫자만 남의 것이 섞인다.
    stage_funnel = deal_stage.funnel(
        {r["id"]: r["deal_stage"] for r in rows})
    ctx = _base_ctx(request, db, user, page.key)
    ctx.update({
        # 화면끼리 다른 것 전부. 화면(`contacts.html`)이 이 값 하나만 읽으면
        # 조건을 화면에 흩뿌리지 않아도 된다.
        "page": page,
        "rows": rows,
        "team_wide": team_wide,
        "tabs": tabs,
        "selected_sheet": selected,
        "members": ([{"id": u.id, "name": u.name} for u in
                     db.execute(select(User).order_by(User.id)).scalars().all()]
                    if team_wide else []),
        # 풀에서 고른 사람을 어느 명단으로 할당할지 — 내 명단만 고를 수 있다.
        "my_sheets": [t for t in tabs if t["owner_id"] == user.id],
        # 줄 하나를 넘길 곳 — **탭을 그대로 쓰지 않는다.** 탭은 지금 보이는
        # 사람들로 세어 만들어서 팀원에게는 자기 명단만 뜬다. 정작 넘겨 줄
        # 상대의 명단이 목록에 없으면 이관 자체를 할 수가 없다.
        "transfer_targets": sheet_owner.transfer_targets(db, page=page.page),
        # 풀 탭에서는 골라서 내 명단으로 할당할 수 있다.
        "pool_view": any(t["key"] == selected and t["kind"] == "pool" for t in tabs),
        # ── 줄 하나를 **새로** 넣는 자리 ──
        #
        # 없으면(`None`) 단추가 안 선다. **눌러도 아무 일이 없는 단추가 더
        # 나쁘다**(`ListPage.investors` 주석과 같은 말) — 못 넣는 명단인데
        # 단추만 서 있으면 눌러 보고 403 을 받고서야 안다.
        #
        # 누가 넣을 수 있는지는 여기서 가르지 않는다. **서버가 보는 그 판정
        # 하나**를 읽는다(`sheet_owner.may_add_row` — `routers/contacts.py` 의
        # `create_contact` 이 같은 것을 본다). 화면이 따로 적어 두면 한쪽만
        # 고쳐지는 날 단추와 서버가 갈린다.
        #
        # 안에 실리는 것은 **화면마다 다른 것 전부**다. 화면(`contacts.html`)
        # 이나 부품(`contacts.js`)에 `if 스타트업이면` 을 심지 않는 이유는
        # 늘 같다 — 화면이 하나 늘 때 또 심어야 하고, 심는 것을 잊은 쪽만
        # 조용히 옛 말을 쓴다.
        #
        # **명단을 안 고른 자리는 투자사 화면에서만 뜻이 있다.** 거기서 넣은
        # 줄은 `직접 추가` 로 가고 `전체` 탭에 그대로 선다. 그 탭이 없는
        # 화면에서는 같은 줄이 **어느 탭에도 안 뜬다** — 넣어 놓고도 안 들어간
        # 줄 아는, 이 일에서 고치고 있는 바로 그 증상이다. 그래서 명단이 하나도
        # 안 잡히는 화면에는 단추를 세우지 않는다.
        "add_row": ({
            # 지금 보고 있는 탭. 새 줄이 여기로 들어간다(`VcContact.
            # source_sheet`) — 안 실으면 `직접 추가` 로 밀려 어느 탭에도
            # 안 뜬다.
            "sheet": selected,
            # 세는 것의 이름 — 투자사 화면은 `담당자`, 스타트업은 `기업`.
            "label": page.row_label,
            # 반드시 있어야 하는 칸과 그 칸을 부르는 말. 배치가 정한다.
            "required": layout.required,
            "required_label": layout.required_label,
            # 넣고 나서 적어 줄 안내. **투자사 명단에만 뜻이 있다** — 카톡방
            # 이름은 딜소개를 보낼 방이라 그 화면에서만 지어진다.
            "hint": ("투자사명을 넣으면 카톡방 이름이 자동 생성됩니다(비워둘 경우)."
                     if page.investors else ""),
        } if ((selected or page.investors)
              and sheet_owner.may_add_row(db, user, selected)) else None),
        # `전체` 탭에 적히는 수. **투자사로 세는 사람만** — 여기가 부풀면
        # 대시보드와 다른 수가 나온다(예전에 117명 · 123명으로 갈렸다).
        # `전체` 탭에 적히는 수도 **딜 제안 관리와 같은 판정**을 지난다 —
        # 여기서 조건을 손으로 다시 적어 두면 두 화면이 또 갈린다.
        #
        # 스타트업의 `전체` 는 투자사가 아니라 **이 화면 명단의 줄 수**다 — 탭과
        # 같이 감춘 줄은 뺀다(탭 숫자를 더한 것과 다를 수 있다: 두 명단에 같이
        # 있는 줄은 한 번만 센다).
        #
        # 투자사 화면은 위에서 받아 둔 줄(`contacts` — 같은 `managed` 에 감춘 것만
        # 더 실은 것)을 `investors` 로 걸러 센다. `managed(include_hidden=False)`
        # 가 하는 일과 같아서 수는 그대로고, 질의를 한 번 더 안 한다.
        "total_count": (len(everyone) if page.investors else
                        sum(1 for r in all_rows
                            if not r["is_hidden"]
                            and any(s in page_keys for s in r["sheets"]))),
        # `전체` 탭의 `/ 확인 N` — 위 `total_count` 사람 중 카톡방 확인이 끝난 수
        # (탭의 `confirmed` 와 같은 판정). 투자사 화면에만 적는다.
        "total_confirmed": sum(1 for c in everyone if dashboard.room_confirmed(c)),
        # 팀원 화면의 `전체` 에 **함께 적는** 팀 전체 투자사 수(#29). 팀원의
        # `전체` 는 자기 명단이라(위 `total_count`) 팀 전체 인원을 볼 자리가
        # 없었다 — 사용자는 거기서 팀 전체 수를 기대했다. 표의 줄은 그대로다.
        # 관리자는 위 수가 이미 팀 전체라 따로 적지 않는다(`None`). 판정은
        # 관리자가 보는 수와 같은 몸통이다(`sheet_owner.team_total`).
        "team_total": (sheet_owner.team_total(db)
                       if page.investors and not team_wide else None),
        # 명단을 안 고르고 **여러 명단을 한 표로** 보는 중인가(스타트업 `전체`).
        "list_view": list_view,
        # 링크가 실어 보낼 `sheet` — `전체` 를 보고 있으면 `all` 이다. 빈 값을
        # 실으면 다음 화면이 `내 명단` 을 열어, [감춘 줄도 보기] 를 누른 것뿐인데
        # 보던 `전체` 에서 튕겨 나간다.
        "sheet_q": selected or ("all" if all_view else ""),
        # 주소로 받은 검색어(`?q=`). 탭에서 친 검색어를 **`전체` 로 들고 가는**
        # 자리다 — 검색은 그려진 줄만 거르므로, 다른 명단의 기업은 `전체` 에서
        # 찾아야 한다(`contacts.js` 의 [전체 명단에서 찾기]).
        "search_q": (q or "").strip(),
        # ── 명단이 정한 표 배치 ──
        "layout": layout,
        "table_columns": table_cols,
        # 이어진 IR 기업의 읽기 전용 칸(#85 — `contact_columns.Layout.ir_after`) 값과,
        # `기업명` 칸에 띄울 IR 기업 후보 이름(`static/js/ir_company_hint.js`). 칸이 안
        # 서는 표에서는 둘 다 비어 아무것도 안 그린다.
        **({"ir_values": ir_readonly.values(db, [r["ir_company_id"] for r in rows]),
            "ir_names": sorted({n for (n,) in db.execute(select(IrCompany.name)) if n})}
           if any(c.source == "ir" for c in table_cols) else {"ir_values": {}, "ir_names": []}),
        # ── 머리글 필터 ──
        #
        # 어느 칸을 거를 수 있는지는 **배치가 정한다**(`Column.filterable`).
        # 화면에서 `if 이 칸이면` 으로 고르면 칸이 하나 늘 때마다 또 적어야
        # 하고, 적는 것을 잊은 칸만 조용히 필터가 빠진다 — 값은 보이는데
        # 거를 수가 없는, 아무도 눈치 못 채는 부류다.
        #
        # 선언(`header_filters`)과 행이 싣는 값(`filter_columns`)은 **같은
        # 판정 하나**에서 나온다. 둘을 따로 적으면 한쪽만 고쳐지는 날 필터가
        # 말없이 빈 목록을 준다(`tests/test_filter_columns.py`).
        "header_filters": contact_columns.header_filters_of(table_cols),
        "filter_columns": contact_columns.filters_of(table_cols),
        "panel_columns": contact_columns.panel_columns(layout, all_months),
        "month_columns": shown_months,
        # **접었다는 것을 사람이 알아야 한다** — 그냥 안 보이면 지워진 줄 안다.
        "folded_months": folded_months,
        # 숨긴 칸 — 표에는 없지만 **되돌릴 자리는 화면에 있어야 한다.**
        # 감춰 놓고 켜는 단추까지 감추면 DB 를 직접 고쳐야 한다(명단 숨김과
        # 같은 말 — `routers/contacts.py` 의 `toggle_sheet_hidden`).
        "hidden_months": hidden_months,
        # [딜소개·IR 메모 → 활동 이력](#52) — `딜소개` 또는 `IR 요청` 달 칸이 있는
        # 탭의 주인 · 관리자에게만 선다. 서버가 보는 판정
        # (`routers/contacts.memo_intro_apply`)과 같다.
        "memo_intro": bool(selected and memo_intro.memo_columns(all_months)
                           and sheet_owner.may_add_row(db, user, selected)),
        # [이름 저장] — 탭 주인 · 관리자에게만 선다. 서버가 보는 판정
        # (`routers/contacts.rename_list_sheet`)과 같다.
        "rename_sheet": bool(selected and sheet_owner.may_add_row(db, user, selected)),
        "show_all_months": months == "all",
        # 감춘 줄 — 몇 줄인지와, 되돌리러 갈 자리.
        "hidden_count": len(hidden_rows),
        "show_hidden": bool(hidden),
        # 감춘 줄을 골라 **정말로 지우는** 자리를 세울까.
        #
        # 두 가지를 함께 본다.
        #   ① `hidden`(= [감춘 줄도 보기] 로 들어왔다) — **평소 화면에는 체크상자도
        #      [선택 삭제] 도 없다.** 감춘 것이 기본으로 섞여 나오면 감춘 뜻이
        #      없고, 지우는 단추가 늘 떠 있으면 감추기라는 한 걸음이 무의미해진다.
        #   ② `page.investors` — 이 길은 **투자사 관리 현황 하나만** 쓴다.
        #      시트를 새로 올리며 감춘 줄을 정리하는 것이 그 화면의 일이고,
        #      다른 화면에 삭제를 붙이는 것은 이번에 하는 일이 아니다.
        #
        # 지울 수 있는 사람인지는 여기서 가르지 않는다 — 이 표에 뜨는 줄이 곧
        # 이 사람이 고칠 수 있는 줄이고(`contact_rows` 의 `team_wide`), 서버가
        # 같은 판정을 한 번 더 본다(`routers/contacts.py` 의 `_owned`).
        "delete_view": bool(hidden) and bool(hidden_rows) and page.investors,
        "msg": msg,
        "funnel": stage_funnel,
        # 대시보드의 '내 투자사 선호'에서 눌러 오면 그 사람 상세를 바로 연다 —
        # 무엇을 좋아하는지(선호 분야·라운드) 보려고 누른 것이다.
        "open_contact": contact or 0,
        **ref_ctx,
        # [수정] 창의 `연결 상태` 보기. **말을 화면에 적지 않는다** — 임포트가
        # 정한 라벨을 그대로 넘긴다. 화면에 다시 적으면 필터 값·대시보드 타일과
        # 갈려서, 골라 저장해도 어느 쪽에도 안 걸린다.
        "connect_stages": [
            {"key": key, "label": label, "count": stages.get(key, 0)}
            for key, label in sheet_import.CONNECT_LABELS.items()
        ],
        # 메일 칸에 띄울 **도메인 후보**. 세는 자리는 한 곳이다
        # (`services/email_domains.py`) — 화면 둘이 그 함수 하나를 지난다.
        #
        # 재료를 표가 아니라 `rows` 에서 잡는 이유: 배치에 따라 메일 칸이 표에
        # 안 서는 명단이 있다(`contact_columns` 의 `in_table=False`). 표에서
        # 모으면 그 명단에서 연 수정창만 후보가 비어, 어느 명단으로 들어왔느냐에
        # 따라 화면이 달라진다.
        "email_domains": email_domains.domain_options(r["email"] for r in rows),
        # 같은 이유로 `상태` 도 말을 실어 준다. 이 값은 **발송 대상 판정이 읽는
        # 값**이라(`sheet_owner.can_send_to`), 화면이 이름을 따로 적어 두면
        # 판정과 화면이 서로 다른 것을 가리키게 된다 — 딜 제안 관리의 안내가
        # 없는 상태를 찾아 헤매게 만드는 그 부류다.
        "contact_statuses": [
            {"key": key, "label": label}
            for key, label in sheet_owner.STATUS_LABELS.items()
        ],
        # `그룹` 칸에서 **고를 거리**. `연결 상태`·`상태` 와 같은 규칙이다 —
        # 세는 곳의 목록을 그대로 넘기고 화면에는 글자를 안 적는다.
        #
        # 왜 필요했나: 이 화면의 표·수정창은 배치(`contact_columns.Layout`)를
        # 안 지나고 `contacts.html` 에 손으로 적혀 있어서, 보기가 **둘 다 빠져
        # 있었다.** 그래서 같은 칸인데 어디서 고치느냐에 따라 값이 갈렸다 —
        # `A` 옆에 `A그룹`, `Series B 이상` 옆에 `시리즈B`. 갈린 값은 딜 제안
        # 관리의 그룹 칩(`sheet_owner.group_rows`)과 그룹 발송 대상
        # (`deal_queue.targets` → `sheet_owner.in_group`, 글자가 같아야 한다)에서
        # **다른 그룹**이 된다 — 그룹을 넣었는데 그룹으로 안 잡히는 그 모습이다.
        #
        # 목록은 `고정 갈래 + 지금 이 화면이 쓰고 있는 값`이다
        # (`group_name.options`). 사용자는 새 이름을 쓴다 — 이름이 늘 때마다
        # 코드를 고쳐야 하면 어제 자기가 적은 말이 오늘 목록에 없다.
        #
        # 재료를 표가 아니라 `rows` 에서 잡는 이유는 **메일 도메인과 같다**(위):
        # 배치에 따라 그룹 칸이 표에 안 서는 명단이 있어서, 표에서 모으면 그
        # 명단에서 연 수정창만 보기가 비어 버린다.
        "group_choices": group_name.options(r["group_name"] for r in rows),
        # `선호 투자분야` 를 **고를 거리** — 관리자가 정한 분야 기준 목록(#2).
        # 표 칸과 수정창이 이 한 벌을 읽는다(`sector_picker.js`). 숨긴 줄은 안
        # 실린다 — 고르는 자리에 숨긴 이름이 서면 숨긴 뜻이 없다.
        "sector_tree": taxonomy.picker_tree(db),
        # `펀드 종류` 칸이 고를 말 — 서버 한 곳(`investor_firms.FUND_TYPES`).
        "fund_type_choices": investor_firms.FUND_TYPES,
        # `딜 소싱` 칸 · 수정창이 고를 갈래(짧은 이름) — 서버 한 곳(`sourcing_sync.BRANCHES`).
        "sourcing_branch_labels": [label for label, _b in sourcing_sync.BRANCHES],
    })
    # 고른 줄 여러 개를 한 번에 넘기는 체크 칸 — **투자사 관리 현황만.** 누가
    # 넘길 수 있는지는 여기서 가르지 않는다: 이 표에 뜨는 줄이 곧 넘길 수 있는
    # 줄이고(`contact_rows` 의 `team_wide`), 서버가 줄 하나 넘기기와 같은 판정
    # (`routers/contacts.py` 의 `_owned`)을 한 번 더 본다. 넘길 곳이 없으면 안
    # 세운다. 앞 체크 칸은 한 번에 하나라 풀 할당 · 감춘 줄 지우기 자리에서는
    # 그쪽이 선다.
    ctx["bulk_transfer"] = bool(page.investors and ctx["transfer_targets"]
                                and not ctx["pool_view"] and not ctx["delete_view"])
    # 관리자가 붙인 추가 칸 — **스타트업 화면의 명단 표에만**(#7). 명단(탭)을
    # 가리지 않고 같은 칸이다. 투자사 관리 현황에는 붙이지 않는다(요청 범위 밖).
    if page.key == STARTUP_PAGE.key:
        ctx.update(custom_columns.view(db, "startup", "vc_contacts"))
    return templates.TemplateResponse(request, "contacts.html", ctx)


@router.get("/contacts", response_class=HTMLResponse)
def contacts_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    sheet: str = "",
    ref: str = "",
    contact: int = 0,
    months: str = "",
    hidden: int = 0,
    msg: str = "",
    q: str = "",
):
    """내 투자사 (FEATURE_SPEC §3). 표는 SSR, 필터는 브라우저에서 즉시 반응."""
    return list_page(request, db, user, CONTACTS_PAGE, sheet=sheet, ref=ref,
                     contact=contact, months=months, hidden=hidden, msg=msg, q=q)


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(
    job_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = db.get(SendJob, job_id)
    # 관리자는 팀 현황에서 넘어와 **누구에게 보냈는지** 조회한다 — 본인 것이
    # 아니어도 읽기는 되어야 한다. 재시도·취소 같은 조작은 API 쪽에서
    # 여전히 본인 것만 허용한다(jobs.py 의 _job_or_404).
    # IR 기업현황 탭의 안내 카톡은 **세운 사람**도 본다 — 회차는 보내는 계정 것이다
    # (`ir_outreach.made_by` · `routers/jobs._job_or_404` 와 같은 판정).
    made = job is not None and ir_outreach.made_by(db, job, user)
    # IR 기업 방 찾기 회차는 발송하는 팀원 누구나 본다(11/13 — 회차는 보내는 계정 것이라
    # 누른 팀원이 이 화면을 못 봤다). 판정은 2초 폴링과 같은 함수다(`ir_outreach.may_view`).
    can_view = ir_outreach.may_view(db, job, user)
    verify = can_view and job.kind == "verify_room"
    # 스타트업 안내 카톡 회차는 [스타트업] 안에서 세운 것이다 — 메뉴도 거기
    # 켜지고, `새 발송` 도 그 화면으로 돌아간다(딜 제안 관리가 아니다).
    outreach = can_view and job.kind == STARTUP_MSG_KIND
    # IR 기업 줄의 안내 카톡 · 카톡방 찾기·확인 — IR 기업 현황에서 세운 것이다(11/11).
    # 월간 발송(`startup_ir`)은 그대로 딜 제안 관리다.
    ir_job = (can_view and (verify or outreach)
              and any(i.ir_company_id for i in job.items))
    # 스타트업 명단 줄의 [카톡방 찾기·확인] 도 [스타트업] 안에서 세운 것이다.
    # 찾은 제목은 후보로만 담기므로, 끝나면 갈 곳은 [방 매칭] 화면이다 — IR 기업
    # 줄이면 「대표 카톡방 맞추기」다.
    room_search = verify and (job.topic == ROOM_SEARCH_TOPIC or ir_job)
    ctx = _base_ctx(request, db, user,
                    "su" if ir_job
                    else STARTUP_PAGE.key if (outreach or room_search)
                    else "vc" if verify else "deal")
    ctx.update({"job_id": job_id, "job_exists": can_view, "verify": verify,
                "room_search": room_search,
                # IR 기업 줄이면 **이 회차의 기업들**로 연다(계약 안 한 기업도 선다).
                "rooms_href": (f"{ir_outreach.ROOMS_HREF}?ids="
                               + ",".join(str(i.ir_company_id) for i in job.items
                                          if i.ir_company_id)
                               if ir_job else STARTUP_PAGE.rooms_href),
                # 회차 주인이 아닌 사람이 다루는 회차(IR 기업현황 탭의 안내 카톡) —
                # **어느 계정 PC 에서 나가는지** 적는다.
                "pc_note": (f"{db.get(User, job.user_id).name} 계정 PC 의 카톡에서 "
                            + ("찾습니다" if verify else "나갑니다")
                            if can_view and job.user_id != user.id and ir_job
                            and db.get(User, job.user_id) is not None else ""),
                # 찾은 후보를 보고 확정하는 화면의 이름 — 진행 화면 링크 · 끝날 때 묻는 창.
                "rooms_label": "대표 카톡방 맞추기" if ir_job else "카톡방 매칭",
                # 엑셀은 회차 주인 · 세운 사람만 받는다(`data_io.export_job`) — 못 받는 사람
                # 앞에 단추를 세우지 않는다(누르면 없는 회차라고 나온다).
                "export_ok": can_view and (job.user_id == user.id or made),
                # IR 기업 줄 회차는 「스타트업으로 카톡보내기」 탭(그 칸을 펴 둔 IR 기업현황)으로.
                "again_href": (ir_outreach.TAB_HREF if ir_job and outreach
                               else f"{STARTUP_PAGE.msg_href}?topic={job.topic or ''}"
                               if outreach else "/deals"),
                # 다루는 사람(`ir_outreach.may_operate` — 단추를 받는 자리와 같은 판정)이 아니면 보기만.
                "readonly": can_view and not ir_outreach.may_operate(db, job, user),
                # 보기만 하는 까닭 — 관리자가 남의 회차를 보는 것과, 팀원이 보내는 계정의
                # IR 기업 방 찾기를 보는 것(`ir_outreach.may_view`)은 말이 다르다.
                "readonly_why": ("보내는 계정의 회차라 [중단] · 다시 확인은 그 계정과 "
                                 "관리자만 합니다. 찾기가 끝나면 이 화면이 알려 줍니다"
                                 if verify and ir_job and user.role != "admin"
                                 else "관리자로서 보고 있는 다른 사람의 회차입니다"),
                # 팀원 화면으로 보는 중에도 단추를 여는 회차(`deps.proxy_job`).
                "proxy_job": can_view and proxy_job(db, job)})
    if can_view:
        # **2단계 자동화 회차**면 무엇을 왜 뺐나(중복 방지 · 조건)와 건 사이 간격.
        from ..services import automation_runner

        ctx["automation"] = automation_runner.job_notes(db, job)
    return templates.TemplateResponse(request, "progress.html", ctx)


@router.get("/{placeholder}", response_class=HTMLResponse)
def placeholder_page(
    placeholder: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """아직 만들지 않은 메뉴의 안내 화면."""
    item = next((m for m in MENU if m["href"] == f"/{placeholder}"), None)
    if item is None:
        # Let unknown paths 404 naturally via a minimal response.
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Not Found")
    ctx = _base_ctx(request, db, user, item["key"])
    ctx.update({"title": item["label"]})
    return templates.TemplateResponse(request, "placeholder.html", ctx)
