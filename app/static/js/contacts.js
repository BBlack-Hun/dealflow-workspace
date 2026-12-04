// 내 투자사 — 상세 패널 · CRUD · 방 연결 확인 (FEATURE_SPEC §3, ROADMAP 2.2/2.5)
(function () {
  "use strict";

  var FIELDS = ["name", "title", "firm", "group_name", "kakao_room_name", "invited_status",
    "status", "stages", "sectors", "round_size", "email", "phone", "memo",
    // 시트에 있는데 표에는 안 넣은 값들 — 표에 다 넣으면 20칸이 되어
    // 정작 매일 보는 칸이 눌린다. 가끔 찾는 값은 상세에서 본다.
    // 표에는 있는데 이 목록에 없으면 **상세 창에서 적을 수가 없다** —
    // 칸을 그려 놔도 값이 안 채워지고 저장도 안 된다.
    "kakao_joined", "sourcing_note", "tips_note",
    // `투자사 대표`(`O` · `X`) — 표 칸과 수정창이 같은 값을 쓴다.
    "is_firm_ceo",
    // `딜 소싱` — 고른 갈래 `Series A, M&A`(숨은 칸 — 갈래마다 체크 상자가 채운다,
    // `branchBoxes`). 이 줄에 저장되지 않고 딜 소싱 줄을 잇거나 만들고, 푼 갈래는
    // `불참여` 로 둔다(`services/sourcing_sync.py`). 고칠 때는 **사람이 이 칸을
    // 바꿨을 때만** 보낸다(`save` 의 `openedBranches`).
    "sourcing_branches",
    // `챗GPT 조사 소유펀드` · `펀드 종류` · `소분류` — **회사 단위 값**이다
    // (`services/investor_firms.py` · 아래 `FIRM_FIELDS`). 이 줄이 아니라 이 줄의
    // 회사에 적히므로 `딜 소싱` 처럼 **바꿨을 때만** 보낸다(`save` 의 `openedFirm`)
    // — 회사명을 고치는 저장에 옛 회사의 값이 딸려 가 새 회사에 적히면 안 된다.
    "owned_funds", "fund_types", "sub_sectors",
    "assignee_name", "department", "office_phone", "office_fax",
    "address", "card_registered_at", "interest_level",
    // 연결 상태. `<select>` 라 값 읽기·쓰기는 다른 칸과 같다.
    // 이 목록에서 빠지면 창은 멀쩡히 그려지는데 값이 안 채워지고 저장도
    // 안 된다 — 스키마·저장 목록·되읽기 응답·화면 넷 중 하나만 빠져도
    // 증상이 똑같이 조용하다(예전에 `kakao_joined` 가 그랬다).
    "connect_stage"];
  var CHECKS = ["channel_kakao", "channel_email", "channel_sms"];
  // 회사 단위 칸 → [행의 필터 키, 응답에서 나눈 값(필터 값)의 이름] — 서버
  // `routers/contacts.FIRM_LISTS` · `contacts.html` 의 `data-f-*` 와 같은 이름이다.
  var FIRM_FIELDS = {
    owned_funds: ["fund", "owned_fund_list"],
    fund_types: ["fund_type", "fund_type_list"],
    sub_sectors: ["sub_sector", "sub_sector_list"]
  };
  var KIND_KO = {
    deal_intro: "딜소개", ir_request: "IR 요청",
    // 시트에서 옮겨 온 미팅은 **갈래가 넷**이다
    // (`app/services/meeting_kind.py` — 이름도 판정도 그 한 곳이다).
    // `meeting` 은 아직 안 가른 옛 줄이라 그냥 `미팅` 이라고만 적는다.
    meeting: "미팅", meeting_request: "미팅 요청",
    meeting_set: "미팅 확정", meeting_done: "미팅 완료",
    // 자료를 보낸 뒤의 미팅 요청을 **사람이 카톡에서 직접 보내고 표시한** 줄
    // (`services/pipeline.MEETING_ASK_KIND`). 여기 없으면 이력에 코드값
    // `meeting_ask` 가 그대로 찍힌다.
    memo: "메모", ir_delivery: "IR 전달", meeting_ask: "미팅 요청",
    // 자료를 보낸 뒤 **IR 자료 검토 요청**을 손으로 보냈다고 표시한 줄(#79 ·
    // `services/pipeline.IR_REVIEW_KIND`).
    ir_review_request: "IR 자료 검토 요청",
    // 스타트업 안내 카톡(`services/startup_outreach.py`). 어느 문구였는지는
    // 줄의 본문이 적는다(`안내 카톡 · 견적서 공유 안내`).
    startup_msg: "안내 카톡",
    // 딜 소싱 화면에서 이어진 소싱 줄로 나간 것(`contacts._SEND_LABELS` 와 같은 이름).
    sourcing_intro: "딜 소싱(검토 가능 심사역 참여 안내)", sourcing_remind: "딜 소싱(참여 심사역 딜 발송 요청)",
    sourcing_deal_share: "딜 소싱(Series A 딜 공유)"
  };

  var panel = document.getElementById("detail-panel");
  var table = document.getElementById("contacts-table");
  var msg = document.getElementById("detail-msg");
  var current = null;   // null = 새 담당자 추가 모드
  // 창을 열 때 읽은 `딜 소싱` 값. 이 칸은 저장할 때마다 딜 소싱 줄을 잇거나
  // 참여/불참여를 바꾸므로(`apply_branches`), 안 바꿨는데 다시 보내면 창을 연
  // 사이 딜 소싱에서 일어난 일(불참여로 바꿈 · 줄 삭제 · 저절로 이어짐)을
  // 되돌리거나 400 으로 다른 칸 수정까지 버린다(PR #284 리뷰).
  var openedBranches = null;
  // 창을 열 때 읽은 회사 단위 칸 값들(위 FIELDS 의 그 칸 주석).
  var openedFirm = {};
  var filters = null;

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (m) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m];
    });
  }
  function el(id) { return document.getElementById(id); }
  // **없는 단추에 손을 대도 나머지가 죽지 않게 한다.**
  //
  // 이 파일은 화면 둘이 같이 쓴다(투자사 관리 현황 · 스타트업). 뒤쪽
  // 화면에는 투자사 전용 단추가 없는데(방 연결 확인 · 담당자 추가 · 현황 업로드),
  // `el("verify-btn").addEventListener(...)` 처럼 바로 붙이면 그 줄에서 예외가
  // 나면서 **그 아래가 통째로 안 걸린다** — 필터도 검색도 안 붙는데 표는 멀쩡히
  // 그려져서, 화면만 보고는 무엇이 고장인지 알 수가 없다(실제로 그랬다).
  function on(id, event, fn) {
    var node = el(id);
    if (node) node.addEventListener(event, fn);
    return node;
  }
  function setMsg(text, isError) {
    msg.textContent = text || "";
    msg.className = "hint" + (isError ? " error" : "");
  }

  // ── 다시 그릴 때 **표가 서 있던 자리를 잃지 않는다** ──────────────────
  //
  // 수정창에서 [저장]·[삭제]·[이관]·[감추기] 를 누르면 화면을 통째로 다시
  // 받는다. 그 까닭은 그대로다 — **표에 선 값 중에 서버가 만드는 것이 있다.**
  // 최근 딜소개·반응 같은 집계, 방 상태(`room-badge`), 연결 상태, 그리고
  // 서버가 저 혼자 바꾸는 값(방 이름을 지우면 따라 바뀌는 연결 상태 ·
  // `room_verified` 가 `unverified` 로 돌아가는 것 — `services/room_joined`).
  // 저장 응답에는 그것들이 다 실려 오지 않으므로, 화면에서 그 줄만 고쳐
  // 그리면 **서버가 바꾼 값이 옛것으로 남는다.** 그래서 되그리기를 없애지
  // 않았다. 그 값들이 맞게 보이는 유일한 길이 다시 받는 것이다.
  // (표에서 칸 하나를 고치는 길은 다시 받지 않는다 — 거기서 따라 바뀌는
  // `카톡방` 칸은 응답이 실어 와서 `syncRoomCells` 가 고쳐 그린다.)
  //
  // 없앤 것은 **자리 잃음**이다. 여든 줄짜리 명단의 예순째 줄을 고칠 때마다
  // 표가 (0,0) 으로 돌아가서, 고칠 때마다 그 줄을 처음부터 다시 찾아야 했다.
  // 가로로도 1,900px 넘게 밀어 둔 표라 두 방향 다 잃는다.
  //
  // 기억은 `sessionStorage` 에 **이 주소 몫으로만** 둔다 — 명단마다 탭이
  // 다르고(`?sheet=…`), 남겨 두면 다음에 그 화면을 열 때 엉뚱한 자리로 간다.
  // 그래서 되돌린 즉시 지운다. 못 쓰는 환경(사생활 보호 모드)에서도 되그리기
  // 자체는 되어야 하므로 전부 `try` 로 감싼다 — 자리는 곁가지다.
  function scrollKey() {
    var at = window.location || {};
    return "dealflow:list-scroll:" + (at.pathname || "") + (at.search || "");
  }

  function tableWrap() {
    return table && table.closest ? table.closest(".table-wrap") : null;
  }

  function reload() {
    var wrap = tableWrap();
    try {
      if (wrap) {
        window.sessionStorage.setItem(scrollKey(), JSON.stringify({
          x: wrap.scrollLeft || 0, y: wrap.scrollTop || 0,
          page: window.pageYOffset || 0
        }));
      }
    } catch (err) { /* 자리는 곁가지다 — 못 적어도 다시 받는 것은 한다 */ }
    window.location.reload();
  }

  function restoreScroll() {
    var wrap = tableWrap();
    if (!wrap) return;
    var raw = null;
    try {
      raw = window.sessionStorage.getItem(scrollKey());
      window.sessionStorage.removeItem(scrollKey());
    } catch (err) {
      return;
    }
    if (!raw) return;
    var at;
    try { at = JSON.parse(raw); } catch (err) { return; }
    if (!at) return;

    function put() {
      wrap.scrollLeft = at.x || 0;
      wrap.scrollTop = at.y || 0;
      if (at.page) window.scrollTo(0, at.page);
    }
    put();
    // **한 번으로는 모자란다.** 표 키는 `table_fit.js` 가 감싸개의 실제 자리를
    // 재서 나중에 정하고(`--head`), 글꼴이 늦게 오면 한 번 더 바뀐다. 키가
    // 정해지기 전에 넣은 세로 자리는 브라우저가 0 으로 깎는다 — 그림이 다
    // 선 뒤에 한 번 더 넣는다.
    if (window.addEventListener) {
      window.addEventListener("load", put, { once: true });
    }
  }

  // 수정창을 **모달**로 세운다 — 뒷막 · Escape · 미저장 확인은 공통 부품이
  // 맡는다(`panel_modal.js`). 딜 기업 DB 도 같은 부품을 쓴다: 같은 판단이 두
  // 곳에 있으면 반드시 한쪽이 낡는다.
  //
  // **뒷막이 표를 덮는 것이 이 고침의 핵심이다.** 수정창이 열려 있는 동안에는
  // 표의 칸을 누를 수 없고, 그래서 칸 위에 뜨는 편집창(`.cell-pop`, z-60)이
  // 수정창(z-40) 위에 겹쳐 그려지는 일 자체가 없어진다. 같은 칸을 두 자리에서
  // 서로 다른 시점에 저장하다 값이 조용히 되돌아가던 것도 함께 막힌다.
  var modal = window.PanelModal.init({
    panel: "#detail-panel",
    backdrop: "#detail-backdrop",
    closers: ["#detail-close"],
    // 저장할 때 보내는 것과 **같은 것**을 읽는다. 화면 글자를 따로 긁어 모으면
    // 저장에는 가는데 기준선에는 없는 칸이 생겨 안 고쳐도 묻는 창이 된다.
    snapshot: function () { return JSON.stringify(readForm()); },
    // 활동 이력에서 한 줄을 되돌렸으면 **닫을 때 표를 다시 받는다.** 표의
    // `최근 딜소개`·진행 단계는 서버가 그 줄을 읽어 만든 값이라 옛것으로
    // 남는다(위 `reload` 의 까닭 그대로). 되돌린 즉시 다시 받지 않는 것은
    // 창이 닫혀 버려 줄이 빠진 것을 사람이 못 보기 때문이다.
    onClose: function () {
      // 명함을 올리거나 지웠어도 같다 — 표의 이름 옆 `명함` 링크는 서버가 그린다.
      if (!timelineChanged && !cardChanged) return;
      timelineChanged = false;
      cardChanged = false;
      reload();
    }
  });
  var timelineChanged = false;
  var cardChanged = false;

  // 다른 줄로 넘어갈 때 묻는 말. 닫을 때와 하는 일이 달라 문구도 다르다 —
  // "닫을까요" 라고 물어 놓고 다른 줄을 여는 창이면 무엇을 누른 건지 모른다.
  var ASK_SWITCH = "고친 내용이 아직 저장되지 않았습니다. 버리고 다른 줄을 열까요?\n\n" +
    "[취소] 를 누르면 지금 창에 그대로 남습니다 — 남기려면 [저장] 을 누르세요.";

  function openPanel(title) {
    el("detail-title").textContent = title;
    // 창을 세우면서 **지금 폼을 기준선으로 잡는다.** 부르는 자리들이 모두
    // 채운 다음에 이것을 부르므로(loadContact · [담당자 추가]) 기준선은 늘
    // "막 채워 넣은 그대로" 다.
    modal.open();
    showTab("info");
  }

  function showTab(name) {
    Array.prototype.forEach.call(document.querySelectorAll(".detail-tab"), function (b) {
      b.classList.toggle("active", b.getAttribute("data-tab") === name);
    });
    Array.prototype.forEach.call(document.querySelectorAll("[data-panel]"), function (p) {
      p.hidden = p.getAttribute("data-panel") !== name;
    });
    // 명함 이미지는 탭을 열 때만 받는다 — 줄을 열 때마다 받으면 안 볼 이미지를
    // 서버가 매번 풀어 보낸다.
    if (name === "card") cardShowImage();
  }

  // 그 명단에만 있는 칸들. **이름을 여기 적어 두지 않는다** — 서버가 그린
  // 칸에 붙은 `data-note` 를 그대로 읽는다. 손으로 적어 두면 칸이 하나 늘 때
  // 여기 넣는 것을 잊는 순간, 창은 멀쩡히 그려지는데 값이 안 채워지고 저장도
  // 안 된다(예전에 `kakao_joined` 가 그랬다).
  function noteInputs() {
    return Array.prototype.slice.call(panel.querySelectorAll("[data-note]"));
  }

  function fillForm(c) {
    FIELDS.forEach(function (f) { if (el("f-" + f)) el("f-" + f).value = c[f] || ""; });
    // 체크 상자는 숨은 칸 값(`Series A, M&A`)으로 세운다.
    var branches = (c.sourcing_branches || "").split(",").map(function (v) { return v.trim(); });
    branchBoxes().forEach(function (box) { box.checked = branches.indexOf(box.value) !== -1; });
    openedBranches = el("f-sourcing_branches") ? el("f-sourcing_branches").value.trim() : null;
    Object.keys(FIRM_FIELDS).forEach(function (f) {
      openedFirm[f] = el("f-" + f) ? el("f-" + f).value.trim() : null;
    });
    // 선호 투자분야 고르기 목록을 펼쳐 둔 채 줄을 바꾸면 앞 사람의 체크가 남아
    // 보인다 — 접어 두고, 다시 펼치면 이 줄의 값으로 세운다(`sector_picker.js`).
    if (window.DealflowSectorPicker) window.DealflowSectorPicker.closeAll();
    // 명단이 정한 칸만 그려지므로 없는 칸이 있다 — 없으면 건너뛴다.
    // 여기서 그냥 두면 스타트업 명단을 열자마자 창이 통째로 안 채워진다.
    CHECKS.forEach(function (f) { if (el("f-" + f)) el("f-" + f).checked = !!c[f]; });
    var notes = c.notes || {};
    noteInputs().forEach(function (input) {
      input.value = notes[input.getAttribute("data-note")] || "";
    });
    // 지금 감춰져 있는 줄인가. 단추 글자가 곧 되돌리는 길이다.
    var hide = el("hide-btn");
    if (hide) {
      hide.setAttribute("data-hidden", c.is_hidden ? "1" : "0");
      hide.textContent = c.is_hidden ? "이 줄 다시 보이기" : "이 줄 감추기";
    }
  }

  // 수정창의 `딜 소싱` 체크 상자(갈래마다 하나). 없는 화면(스타트업 명단)이면 빈 목록.
  function branchBoxes() {
    return panel ? Array.prototype.slice.call(panel.querySelectorAll(".f-branch")) : [];
  }

  function readForm() {
    // 체크 상자 → 숨은 `딜 소싱` 칸(`Series A, M&A`). 그 값을 아래에서 다른 칸처럼 읽는다.
    if (el("f-sourcing_branches")) {
      el("f-sourcing_branches").value = branchBoxes().filter(function (b) { return b.checked; })
        .map(function (b) { return b.value; }).join(", ");
    }
    var body = {};
    FIELDS.forEach(function (f) { if (el("f-" + f)) body[f] = el("f-" + f).value.trim(); });
    CHECKS.forEach(function (f) { if (el("f-" + f)) body[f] = el("f-" + f).checked ? 1 : 0; });
    var notes = {};
    noteInputs().forEach(function (input) {
      notes[input.getAttribute("data-note")] = input.value.trim();
    });
    if (noteInputs().length) body.notes = notes;
    return body;
  }

  // 활동 이력은 **월 단위로 묶어** 보여준다. 시트가 월별 컬럼이었기 때문에
  // 사용자의 머릿속 단위도 '8월에 뭘 보냈지'다. 회차는 '몇째 주·요일·몇 개사'로 읽힌다.
  function renderTimeline(items) {
    var list = el("timeline");
    if (!items.length) {
      list.innerHTML = '<li class="muted">기록이 없습니다.</li>';
      return;
    }
    items.sort(function (a, b) {
      var x = a.date || a.month || "", y = b.date || b.month || "";
      return x < y ? 1 : (x > y ? -1 : 0);
    });

    var html = "";
    var lastMonth = null;
    items.forEach(function (t) {
      var month = t.month || (t.date ? t.date.slice(0, 7) : "");
      if (month !== lastMonth) {
        lastMonth = month;
        html += '<li class="tl-month">' + esc(monthLabel(month)) + "</li>";
      }
      html += '<li class="tl-item tl-' + esc(t.kind) + '">' +
        '<span class="tl-date tabular">' + esc(dayLabel(t)) + "</span>" +
        '<span class="tl-kind">' + esc(KIND_KO[t.kind] || t.kind) + "</span>" +
        '<span class="tl-body">' + bodyHtml(t) + "</span>" +
        (t.source === "import" ? '<span class="tl-src">시트</span>' : "") +
        // 앱 발송은 **누가 보냈는지**가 남는다(`_send_view` 의 `sender`).
        (t.sender ? '<span class="tl-src">' + esc(t.sender) + "</span>" : "") +
        // 손으로 적은 줄만 되돌릴 수 있다 — 세울지는 서버가 정한다
        // (`manual_send.undoable`). 여기서 `source === "manual"` 을 다시 보면
        // 판정이 두 벌이 된다.
        (t.undoable ? '<button type="button" class="linkbtn tl-undo" data-send data-batch="' +
          esc(t.batch_key) + '">되돌리기</button>' : "") +
        "</li>";
    });
    list.innerHTML = html;
  }

  function monthLabel(month) {
    if (!month) return "날짜 미상";
    var parts = month.split("-");
    return parts.length > 1 ? parts[0] + "년 " + parseInt(parts[1], 10) + "월" : month;
  }

  function dayLabel(t) {
    if (!t.date) return "";
    var d = t.date.slice(5).replace("-", ".");
    return d + (t.weekday ? "(" + t.weekday + ")" : "");
  }

  function bodyHtml(t) {
    var head = "";
    if (t.week) head += '<span class="tl-week">' + t.week + "주차</span> ";
    if (t.company_count) head += "<b>" + t.company_count + "개사</b> ";
    if (t.companies && t.companies.length) {
      // 안 나간 발송(실패 · 취소 · 대기)은 기업 칩만 그리면 성공한 딜소개와
      // 똑같이 보인다 — 표시를 단다. 사유는 `content` 에 있다(`_send_summary`).
      // 기업이 없는 줄은 본문(`content`)이 이미 `딜소개 실패 — …` 라 안 단다.
      if (t.state) head = '<span class="tag warn" title="' + esc(t.content) + '">' + esc(t.state) + "</span> " + head;
      // 딜 기업 DB에 있는 기업은 표시만 다르게(없는 기업이 더 많아 오류로 다루지 않는다).
      return head + t.companies.map(function (c) {
        return '<span class="tl-co' + (c.known ? " known" : "") + '">' + esc(c.name) + "</span>";
      }).join(" ");
    }
    return head + esc(t.content);
  }

  function loadContact(id) {
    // **적어 둔 것을 확인 없이 덮지 않는다.** 예전에는 수정창에 타이핑만 해
    // 두고 표의 다른 줄을 누르면 fillForm 이 폼을 통째로 갈아 끼워, 적던 것이
    // 아무 말 없이 사라졌다. 안 고쳤으면 묻지 않는다(창이 닫혀 있을 때도 같다).
    if (!modal.allowLeave(ASK_SWITCH)) return;
    fetch("/api/contacts/" + id)
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d.contact) { setMsg("심사역을 불러오지 못했습니다", true); return; }
        current = d.contact.id;
        fillForm(d.contact);
        cardSet(d.contact.has_card);
        // IR 기업 연결 표시 — 그 칸이 있는 화면만(`ir_link_badge.js`).
        if (window.IrLinkBadge) window.IrLinkBadge.show(d.ir_link || null);
        renderTimeline(d.timeline || []);
        openPanel(d.contact.name + " " + (d.contact.title || "") + " · " + (d.contact.firm || ""));
        setMsg("");
      })
      .catch(function () { setMsg("조회 오류", true); });
  }

  // ── 활동 이력에서 **손으로 적은 한 줄** 되돌리기 ──────────────────────
  //
  // 사람은 잘못 적은 것을 담당자 이력을 보다가 알아챈다. 딜 제안 관리의
  // 묶음 목록으로 건너가 80줄 묶음을 찾아 통째로 되돌리게 하면, 맞게 적은
  // 79명까지 다시 적어야 한다.
  //
  // **길은 묶음 되돌리기와 같다**(`/api/deals/manual-sends/{묶음}/undo` 에
  // `contact_id`) — 권한도 확인창 두 걸음도 그쪽과 하나다. 리마인드를 함께
  // 거두는지도 서버가 세어 준다(`plan.sequences`).
  //
  // 단추는 `innerHTML` 로 그려지므로 목록에 한 번만 붙여 둔다.
  function postJson(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().then(function (d) { return { ok: r.ok, d: d || {} }; });
    });
  }

  function refreshTimeline(id) {
    return fetch("/api/contacts/" + id)
      .then(function (r) { return r.json(); })
      .then(function (d) {
        // 그 사이 다른 줄을 열었으면 덮지 않는다.
        if (current === id) renderTimeline((d && d.timeline) || []);
      });
  }

  function undoLine(btn) {
    var id = current;
    if (!id) return;
    var url = "/api/deals/manual-sends/" +
      encodeURIComponent(btn.getAttribute("data-batch") || "") + "/undo";
    btn.disabled = true;
    postJson(url, { contact_id: id, confirm: false }).then(function (res) {
      if (!res.ok) {
        alert(res.d.detail || "되돌릴 수 없습니다");
        btn.disabled = false;
        return;
      }
      var plan = res.d.plan || {};
      if (!confirm((plan.kind_label || "") + " · " + (plan.day || "") +
          " 로 직접 기록한 이 심사역 줄을 되돌립니다.\n\n" +
          "지우지 않고 숨깁니다 — 보고·진행 단계·이력 어디에서도 안 읽힙니다." +
          (plan.sequences ? "\n이 기록이 잡은 리마인드도 함께 거둡니다." : "") +
          "\n같은 날 함께 적은 다른 심사역 줄은 그대로 둡니다.\n\n되돌릴까요?")) {
        btn.disabled = false;
        return;
      }
      postJson(url, { contact_id: id, confirm: true }).then(function (out) {
        if (!out.ok) {
          alert(out.d.detail || "되돌리기 실패");
          btn.disabled = false;
          return;
        }
        timelineChanged = true;
        setMsg(out.d.note || "되돌렸습니다");
        refreshTimeline(id);
      }).catch(function () { alert("되돌리기 요청 오류"); btn.disabled = false; });
    }).catch(function () { alert("되돌리기 요청 오류"); btn.disabled = false; });
  }

  on("timeline", "click", function (e) {
    var t = e && e.target;
    var btn = t && t.closest ? t.closest(".tl-undo") : null;
    if (btn && !btn.disabled) undoLine(btn);
  });

  // ── 줄 하나를 **새로** 넣을 때 필요한 것 ────────────────────────────────
  //
  // 어느 명단에 넣는지 · 무엇이 반드시 있어야 하는지 · 뭐라고 부르는지를
  // **서버가 준다**(`routers/pages.py` 의 `add_row`). 이 파일은 화면 둘이
  // 같이 쓰는데(투자사 관리 현황 · 스타트업), 여기에 `if 스타트업이면 기업명`
  // 을 심으면 화면이 하나 늘 때 또 심어야 하고 심는 것을 잊은 화면만 조용히
  // 옛 말을 쓴다 — 이 저장소가 반복해 당한 부류다.
  //
  // 못 넣는 화면·명단에서는 `null` 이고, 그때는 [추가] 단추 자체가 안 선다.
  var ADD = window.DEALFLOW_ADD_ROW || null;

  function save() {
    var body = readForm();
    // 새로 넣을 때만 본다. 고칠 때는 칸 하나만 올라오는 일이 잦아(표에서 눌러
    // 고치기) 여기서 막으면 메모 한 줄 고치는 데 이름이 필요해진다.
    if (!current) {
      var need = ADD ? ADD.required : "name";
      var needLabel = ADD ? ADD.required_label : "심사역 이름";
      if (!body[need]) { setMsg(needLabel + "을 입력하세요", true); return; }
      // **지금 보고 있는 탭에 넣는다.** 안 실으면 그 줄은 `직접 추가` 로
      // 밀려나 방금 보던 화면 어느 탭에도 안 뜬다 — 넣어 놓고도 안 들어간
      // 줄 안다(`routers/contacts.py` 의 `ContactIn.sheet`).
      if (ADD && ADD.sheet) body.sheet = ADD.sheet;
    }
    // `딜 소싱` 은 **바꿨을 때만** 싣는다(위 `openedBranches`). 새로 넣는 줄은 고른
    // 갈래가 있을 때만. 다른 칸은 그대로 다 보낸다 — 줄에 저장되는 값이라 다시 적어도
    // 같은 값이다.
    if ("sourcing_branches" in body &&
        body.sourcing_branches === (current ? openedBranches : "")) {
      delete body.sourcing_branches;
    }
    // 회사 단위 칸도 **바꿨을 때만**(위 `openedFirm`). 새로 넣는 줄은 빈 칸에서
    // 시작하므로 적었으면 실린다.
    Object.keys(FIRM_FIELDS).forEach(function (f) {
      if (f in body && body[f] === (openedFirm[f] || "")) delete body[f];
    });
    var url = current ? "/api/contacts/" + current : "/api/contacts";
    fetch(url, {
      method: current ? "PATCH" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok) { setMsg(res.d.detail || "저장 실패", true); return; }
        // 서버가 저 혼자 바꾼 것이 있으면 **말해 준다.** 방 이름을 지우면
        // 연결 상태가 따라 바뀌는데, 그동안 아무 말이 없어서 대시보드에
        // `지금 연결 중` 으로 계속 뜨는 이유를 아무도 알 수 없었다.
        // 새로고침이 뒤따르므로 화면에 적어 두면 그대로 지나간다 — 멈춰 세운다.
        if (res.d.connect_note) alert(res.d.connect_note);
        // `딜 소싱` 갈래를 골라 딜 소싱에 새 줄이 생겼거나 있던 줄과 이어졌으면
        // (풀어서 `불참여` 가 됐으면) 그렇게 됐다고 말한다 — 다른 메뉴에서 일어난 일이다.
        if (res.d.sourcing_msg) alert(res.d.sourcing_msg);
        // 표의 집계값(최근 딜소개·반응)은 서버에서 만든다 → 다시 받는 것이
        // 가장 정확하다. **표가 서 있던 자리는 들고 간다**(위 `reload`).
        reload();
      })
      .catch(function () { setMsg("저장 오류", true); });
  }

  function remove() {
    // 새로 넣던 줄이면 지울 것이 없다 — 창만 닫는다. 사람이 [삭제] 를
    // 눌러 버리기로 정한 길이라 다시 묻지 않는다.
    if (!current) { modal.close(true); return; }
    if (!confirm("이 심사역을 삭제할까요? 활동 이력도 함께 지워집니다.\n" +
      "(이직·투자사 변경이면 삭제 대신 '검토중단' 을 권합니다 — 이력이 남습니다)")) return;
    // **서버가 준 사유를 그대로 띄운다.**
    //
    // 여기는 `.then(reload)` 한 줄이었다 — 응답이 409 든 500 이든 보지 않고
    // 화면만 다시 그렸다. 그래서 발송 기록·미팅이 걸린 줄을 지우려 하면
    // 아무 말 없이 새로 그려지고, 사람은 **지워진 줄 알았다가 그 줄이 그대로
    // 있는 것을 나중에 발견했다.** 왜 안 되는지 물을 자리조차 없었다.
    //
    // 그래서 실패하면 멈춰 세우고(`alert`) 창에도 남긴다(`setMsg`). 둘 다
    // 하는 이유는, 확인창은 누르면 사라져서 무엇이 몇 건 걸렸는지 다시 볼 수
    // 없기 때문이다 — 수정창에 남아 있으면 [이 줄 감추기] 를 누르기 전에
    // 다시 읽을 수 있다.
    fetch("/api/contacts/" + current, { method: "DELETE" })
      .then(function (r) {
        // 사유가 본문에 없을 수도 있다(502 · 빈 응답) — 그때도 성공으로
        // 넘어가지 않게 `ok` 는 응답에서 읽는다.
        return r.json().then(
          function (d) { return { ok: r.ok, d: d || {} }; },
          function () { return { ok: r.ok, d: {} }; });
      })
      .then(function (res) {
        if (!res.ok) {
          var why = res.d.detail || "삭제하지 못했습니다 (사유를 받지 못했습니다)";
          setMsg(why, true);
          alert(why);
          return;
        }
        reload();
      })
      .catch(function () { setMsg("삭제 오류", true); });
  }

  // 줄 하나를 다른 담당자에게 넘기기(이관).
  //
  // 확인창에 **누구를 누구에게** 넘기는지 적는다 — 딜 소싱의 삭제 확인창과
  // 같은 방식이다(`sourcing.html`). 되돌리기 번거로운 조작에서 사람이 마지막에
  // 보는 것이 이 한 줄이라, 여기에 이름이 없으면 엉뚱한 줄을 넘겨도 모른다.
  //
  // **월별 기록 이야기를 반드시 함께 적는다.** 달마다 늘어나는 칸은 명단마다
  // 따로라(`ContactColumn.sheet`), 넘기고 나면 옛 명단에 적어 둔 월별 기록이
  // 새 명단의 수정창에 안 보인다. 지워지는 것은 아니지만 **사람 눈에는 사라진
  // 것과 같다** — 말해 주지 않으면 기록이 날아간 줄 알고 다시 적는다.
  // 값을 옮기려 들지는 않는다. 칸이 서로 짝이 안 맞아 어느 칸에 넣어야 할지
  // 정할 근거가 없다.
  function transfer() {
    var pick = el("transfer-target");
    if (!current) { setMsg("먼저 줄을 고르세요", true); return; }
    var label = pick.value;
    if (!label) { setMsg("넘길 명단을 고르세요", true); return; }
    var opt = pick.options[pick.selectedIndex];
    var owner = (opt && opt.getAttribute("data-owner")) || "";
    var who = (el("f-name") && el("f-name").value.trim()) ||
              el("detail-title").textContent.trim();
    if (!confirm(
      "'" + who + "' 님을 '" + owner + "' 님의 명단 '" + label + "' 로 넘길까요?\n\n" +
      "· 지금 명단에서 빠지고 " + owner + " 님의 담당이 됩니다 — " +
      "이 줄은 " + owner + " 님의 대시보드와 딜 소개 발송 대상으로 옮겨 갑니다.\n" +
      "· 월별 기록은 명단마다 열이 따로라, 지금까지 적어 둔 월별 기록은 " +
      "새 명단의 수정창에 보이지 않습니다. 지워지지는 않고, 도로 넘기면 다시 보입니다.")) return;
    var btn = el("transfer-btn");
    btn.disabled = true;
    fetch("/api/contacts/" + current + "/transfer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label: label })
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok) { setMsg(res.d.detail || "이관 실패", true); btn.disabled = false; return; }
        // **어디서 어디로 갔는지 멈춰 세우고 알린다.** 되돌리려면 옛 명단
        // 이름을 알아야 하는데, 뒤이어 새로고침이 오므로 화면에 적어 두면
        // 그대로 지나간다(저장 뒤 `connect_note` 를 알리는 것과 같은 이유다).
        alert("'" + who + "' 님을 넘겼습니다.\n" + (res.d.moved || "") +
              "\n\n되돌리려면 " + owner + " 님이(또는 관리자가) 같은 자리에서 도로 넘기면 됩니다.");
        // 명단별 인원(탭)·전체 수·필터의 `N / M명` 은 모두 서버가 그린다 —
        // 줄만 지우면 숫자가 옛것으로 남는다.
        reload();
      })
      .catch(function () { setMsg("이관 요청 오류", true); btn.disabled = false; });
  }

  function visibleIds() {
    return Array.prototype.slice.call(table.querySelectorAll("tbody tr.data-row"))
      .filter(function (tr) { return !tr.hidden; })
      .map(function (tr) { return parseInt(tr.getAttribute("data-id"), 10); });
  }

  function verify(ids, label) {
    if (!ids.length) { alert("확인할 심사역이 없습니다."); return; }
    // 찾는 순서는 서버가 정한다(`services/vc_room_search` — 적어 둔 방 이름 → 이름+직급
    // → 이름). 여기서는 무엇이 일어나는지만 적는다.
    if (!confirm(label + " " + ids.length + "명의 카톡방을 확인합니다.\n" +
      "· 방 이름이 적힌 분 — 그 이름 그대로 확인하고, 못 찾으면 이름+직급 → 이름으로 다시 찾아" +
      " 이 분 방이 분명하면 찾은 제목으로 방 이름을 바꿉니다\n" +
      "· 방 이름이 없는 분 — 이름+직급 → 이름으로 찾아, 이 분 방이 분명하면 방 이름을 채웁니다\n" +
      "카카오톡이 켜져 있어야 하며, 확인 중에는 PC 조작을 멈춰주세요.\n" +
      "(문구는 전송하지 않습니다)")) return;
    fetch("/api/contacts/verify-rooms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ contact_ids: ids })
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok) { alert(res.d.detail || "확인 요청 실패"); return; }
        window.location.href = "/jobs/" + res.d.job_id;
      })
      .catch(function () { alert("확인 요청 오류"); });
  }

  // [카톡방 찾기·확인] — 스타트업 화면의 **방 단추 하나**(11/11). 줄마다 할 일은
  // 서버가 고른다(`startup_room_pick.task_of` — 적어 둔 이름은 그대로 대조, 없는
  // 곳은 회사명으로 찾아 **후보만**). 여기서는 지금 보고 있는 줄을 보낼 뿐이다.
  function checkRooms(ids, label) {
    if (!ids.length) { alert("찾을 줄이 없습니다."); return; }
    if (!confirm(label + " " + ids.length + "줄 중 카톡방이 확인 안 된 내 줄을 찾고 확인합니다.\n" +
      "· 방 이름이 적힌 곳 — 그 이름 그대로 카톡에서 확인\n" +
      "· 방 이름이 없는 곳 — 회사명으로 찾아 후보만 모음([카톡방 매칭] 에서 골라 확정)\n" +
      "카카오톡이 켜져 있어야 하며, 찾는 중에는 PC 조작을 멈춰주세요.\n" +
      "(문구는 전송하지 않습니다)")) return;
    fetch("/api/startup-rooms/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ contact_ids: ids })
    })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        if (!res.ok) { alert(res.d.detail || "찾기 요청 실패"); return; }
        window.location.href = res.d.href || ("/jobs/" + res.d.job_id);
      })
      .catch(function () { alert("찾기 요청 오류"); });
  }

  // ── 이벤트 ────────────────────────────────────────────────────────────────
  if (table) {
    table.addEventListener("click", function (e) {
      var tr = e.target.closest ? e.target.closest("tr.data-row") : null;
      if (!tr) return;
      if (e.target.tagName === "A") return;      // 바로가기 링크는 그대로
      // 맨 앞 체크 칸(풀 할당 · 감춘 줄 지우기 · 고른 줄 이관)은 줄을 **고르는**
      // 자리다 — 고를 때마다 수정창이 튀어나오면 여러 줄을 고를 수가 없다.
      if (e.target.closest(".stick-lead")) return;
      // 눌러서 바로 고치는 칸(메모·방 이름)은 상세 패널을 열지 않는다 —
      // 고치려고 누를 때마다 패널이 튀어나오면 고칠 수가 없다.
      if (e.target.closest(".cell[data-field]")) return;
      // 그 칸을 감싼 td 의 빈 자리도 칸이다 — 편집기가 연다(`inline_edit.js`, #97).
      if (e.target.tagName === "TD" && e.target.querySelector(".cell[data-field]")) return;
      if (e.target.classList.contains("cell-input")) return;
      loadContact(parseInt(tr.getAttribute("data-id"), 10));
    });
  }

  // [닫기 ✕] · 뒷막 · Escape 는 모두 공통 부품이 맡는다(`closers`) — 닫는 길이
  // 셋인데 미저장 확인이 그중 하나에만 걸려 있으면 나머지 둘로 값이 샌다.
  on("save-btn", "click", save);
  on("delete-btn", "click", remove);
  // 줄 감추기 — **지우기가 아니다.** 표에서 안 보이게 하고 발송 대상에서 뺀다.
  // 같은 단추가 감춘 줄에서는 [다시 보이기] 가 된다(fillForm 참고).
  var hideBtn = el("hide-btn");
  if (hideBtn) {
    hideBtn.addEventListener("click", function () {
      if (!current) { setMsg("먼저 줄을 고르세요", true); return; }
      var next = hideBtn.getAttribute("data-hidden") === "1" ? 0 : 1;
      fetch("/api/contacts/" + current, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_hidden: next })
      })
        .then(function (r) {
          if (!r.ok) throw new Error();
          reload();
        })
        .catch(function () { setMsg("감추지 못했습니다", true); });
    });
  }
  on("transfer-btn", "click", transfer);
  on("verify-one-btn", "click", function () {
    if (current) verify([current], "선택한 심사역");
  });
  on("verify-btn", "click", function () {
    verify(visibleIds(), "현재 목록의");
  });
  on("room-check-one-btn", "click", function () {
    if (current) checkRooms([current], "선택한");
  });
  on("room-check-btn", "click", function () {
    checkRooms(visibleIds(), "현재 목록");
  });
  on("add-btn", "click", function () {
    // 고치던 줄을 두고 새 줄로 넘어가는 것도 폼을 갈아 끼우는 일이다 —
    // 다른 줄을 누를 때와 같은 확인을 거친다.
    if (!modal.allowLeave(ASK_SWITCH)) return;
    current = null;
    cardSet(null);   // 아직 없는 줄에는 명함을 붙일 곳이 없다
    // 연결 상태는 **비워 두지 않는다.** `<select>` 를 빈 값으로 두면 아무
    // 보기도 안 골라진 채로 서서, 새로 넣는 사람마다 값이 제각각이 된다.
    // 그 칸이 없는 명단에서는 `fillForm` 이 건너뛴다(스타트업 표에는 없다).
    fillForm({ status: "active", channel_kakao: 1, connect_stage: "not_started" });
    // 아직 없는 줄에는 이을 것이 없다.
    if (window.IrLinkBadge) window.IrLinkBadge.show(null);
    if (el("f-channel_kakao")) el("f-channel_kakao").checked = true;
    // 창 제목도 안내도 **서버가 준 말**이다. 여기 적어 두면 스타트업 화면에서
    // 기업을 넣는데 창에는 `담당자 추가` 라고 뜬다.
    openPanel((ADD ? ADD.label : "심사역") + " 추가");
    setMsg(ADD ? ADD.hint : "");
  });
  Array.prototype.forEach.call(document.querySelectorAll(".detail-tab"), function (b) {
    b.addEventListener("click", function () { showTab(b.getAttribute("data-tab")); });
  });

  // ── 명함 탭 — 올리면 바로 저장한다 ──────────────────────────────────────
  //
  // [저장] 을 기다리지 않는다. 명함은 줄의 칸이 아니라 따로 둔 이미지라
  // (`contact_card`), 폼의 미저장 확인(`readForm`)에 섞이면 안 고쳐도 묻는 창이 된다.
  //
  // **큰 사진은 여기서 줄인다.** 폰 사진은 수 MB 라 서버 한도(3MB)를 넘고, 넘지
  // 않아도 매일 백업마다 같이 실린다. 그림을 `data:` 주소로 읽는 까닭: 화면의
  // CSP 가 `blob:` 그림을 막는다(`main.CONTENT_SECURITY_POLICY` 의 img-src).
  // 아이폰 HEIC 는 사파리만 열 수 있다 — 못 열면 그렇게 말한다.
  var CARD_KEEP_BYTES = 1024 * 1024;   // 이보다 작은 PNG·JPEG 는 손대지 않고 보낸다
  var CARD_MAX_SIDE = 1600;            // 줄일 때 긴 변(px) — 명함 글씨가 읽히는 크기
  var cardHas = false;

  function cardMsg(text, isError) {
    var m = el("card-msg");
    if (!m) return;
    m.textContent = text || "";
    m.className = "hint" + (isError ? " error" : "");
  }

  // 줄을 열 때 부른다. `has` 가 null 이면 새 줄 추가 — 탭을 감춘다.
  function cardSet(has) {
    var tab = el("card-tab");
    if (!tab) return;                    // 스타트업 화면에는 명함 탭이 없다
    tab.hidden = has === null;
    cardHas = !!has;
    cardMsg("");
    var img = el("card-img");
    img.hidden = true;
    img.removeAttribute("src");
    el("card-empty").hidden = cardHas;
    el("card-delete").hidden = !cardHas;
    el("card-pick").textContent = cardHas ? "명함 바꾸기" : "명함 올리기";
  }

  function cardShowImage() {
    var img = el("card-img");
    if (!img || !cardHas || !current) return;
    img.hidden = false;
    // 바꿔 올린 직후에도 새 그림이 오게 주소를 매번 다르게 한다(응답은 no-store 지만
    // 같은 주소면 화면이 다시 받지 않는다).
    img.src = "/api/contacts/" + current + "/card?t=" + Date.now();
  }

  function cardReadDataUrl(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () { resolve(reader.result); };
      reader.onerror = function () { reject(new Error("파일을 읽지 못했습니다")); };
      reader.readAsDataURL(file);
    });
  }

  // 그대로 보낼 것은 그대로, 아니면 긴 변 1600px 의 JPEG 로 다시 그린다.
  function cardPrepare(file) {
    if (/^image\/(png|jpeg)$/.test(file.type) && file.size <= CARD_KEEP_BYTES) {
      return Promise.resolve(file);
    }
    return cardReadDataUrl(file).then(function (url) {
      return new Promise(function (resolve, reject) {
        var pic = new Image();
        pic.onload = function () {
          var w = pic.naturalWidth, h = pic.naturalHeight;
          var scale = Math.min(1, CARD_MAX_SIDE / Math.max(w, h));
          var canvas = document.createElement("canvas");
          canvas.width = Math.max(1, Math.round(w * scale));
          canvas.height = Math.max(1, Math.round(h * scale));
          var ctx = canvas.getContext("2d");
          ctx.fillStyle = "#fff";        // 투명한 PNG 가 JPEG 에서 검게 되지 않게
          ctx.fillRect(0, 0, canvas.width, canvas.height);
          ctx.drawImage(pic, 0, 0, canvas.width, canvas.height);
          canvas.toBlob(function (blob) {
            if (blob) resolve(blob);
            else reject(new Error("이미지를 줄이지 못했습니다"));
          }, "image/jpeg", 0.88);
        };
        pic.onerror = function () {
          reject(new Error("이 브라우저가 열 수 없는 이미지입니다 — JPG·PNG 로 바꿔 올려 주세요" +
                           "(아이폰 사진은 사파리에서 올리면 됩니다)"));
        };
        pic.src = url;
      });
    });
  }

  function cardUpload(file) {
    var id = current;                    // 올리는 사이 다른 줄을 열어도 이 줄에 붙인다
    if (!id) return;
    var looksImage = /^image\//.test(file.type || "") || /\.(heic|heif)$/i.test(file.name || "");
    if (!looksImage) { cardMsg("이미지 파일만 올릴 수 있습니다", true); return; }
    cardMsg("올리는 중…");
    cardPrepare(file).then(function (blob) {
      var form = new FormData();
      form.append("file", blob, "card");
      return fetch("/api/contacts/" + id + "/card", { method: "PUT", body: form });
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) throw new Error(d.detail || "명함을 올리지 못했습니다");
      });
    }).then(function () {
      // 끝나기 전에 창을 닫았으면 `onClose` 의 다시 받기가 이미 지나갔다 — 여기서
      // 받는다. 안 그러면 표의 이름 옆 `명함` 링크가 옛 상태로 남는다.
      if (!modal.isOpen()) { reload(); return; }
      cardChanged = true;
      if (current !== id) return;
      cardSet(true);
      cardShowImage();
      cardMsg("명함을 저장했습니다");
    }).catch(function (err) {
      var text = err.message || "명함을 올리지 못했습니다";
      // 닫힌 창에 적으면 아무도 못 본다.
      if (!modal.isOpen()) { window.alert(text); return; }
      if (current === id) cardMsg(text, true);
    });
  }

  on("card-pick", "click", function () { el("card-file").click(); });
  on("card-file", "change", function () {
    var input = el("card-file");
    var file = input.files && input.files[0];
    input.value = "";                    // 같은 파일을 다시 골라도 바뀐 것으로 잡히게
    if (file) cardUpload(file);
  });
  on("card-delete", "click", function () {
    var id = current;
    if (!id || !window.confirm("이 명함을 지울까요? 되돌릴 수 없습니다.")) return;
    fetch("/api/contacts/" + id + "/card", { method: "DELETE" })
      .then(function (r) {
        if (!r.ok && r.status !== 404) throw new Error("명함을 지우지 못했습니다");
        if (!modal.isOpen()) { reload(); return; }   // 올리기와 같은 까닭
        cardChanged = true;
        if (current !== id) return;
        cardSet(false);
        cardMsg("명함을 지웠습니다");
      })
      .catch(function (err) {
        if (!modal.isOpen()) { window.alert(err.message); return; }
        if (current === id) cardMsg(err.message, true);
      });
  });
  // 붙여넣기는 **명함 탭이 열려 있을 때만** 받는다. 다른 탭의 글자 칸에 붙여넣는
  // 것을 가로채지 않는다.
  document.addEventListener("paste", function (e) {
    var body = document.querySelector('[data-panel="card"]');
    if (!body || body.hidden || panel.hidden || !current) return;
    var items = (e.clipboardData && e.clipboardData.items) || [];
    for (var i = 0; i < items.length; i += 1) {
      if (items[i].kind === "file" && /^image\//.test(items[i].type)) {
        var file = items[i].getAsFile();
        if (file) { e.preventDefault(); cardUpload(file); }
        return;
      }
    }
  });
  var density = el("density-toggle");
  if (density) {
    density.addEventListener("change", function () {
      table.classList.toggle("dense", density.checked);
    });
  }

  // ── 서버가 따라 바꾼 **옆 칸** 을 그 자리에서 고쳐 그린다 ─────────────
  //
  // `카톡방`(확인됨) 과 `카톡방 참여여부` 는 서로 따라 움직인다 — 참여여부를
  // `X` 로 고치면 `확인됨` 이 풀린다(`services/room_joined`). 표에서 칸 하나를
  // 고치는 길은 화면을 다시 받지 않으므로(`inline_edit.js`), 응답이 실어 온
  // 두 칸을 여기서 고쳐 그리지 않으면 새로고침 전까지 **옛 `확인됨` 이 그대로**
  // 서 있다 — 맞춘 것이 화면에서는 안 맞은 것처럼 보인다.
  //
  // (투자사 표에서는 `카톡방 참여여부` 칸을 뺐다 — 거기서는 `카톡방` 칸만 있고,
  // 참여여부 칸은 스타트업 배치의 표(`카톡 연결 여부`)에만 선다. 응답은 두 값을
  // 그대로 실어 오므로 **있는 칸만** 고쳐 그린다.)
  //
  // 행에 실린 거를 값(`data-f-room`)도 함께 고친다. 안 고치면 칸은 `미확인` 인데
  // `확인됨` 으로 거르면 그 줄이 걸린다.
  //
  // **필터를 다시 읽는 손보다 먼저 건다**(바로 아래). 이벤트 손은 건 차례대로
  // 불리므로, 뒤에 걸면 필터가 옛 값으로 목록을 만든 다음에 값이 바뀐다.
  function syncRoomCells(e) {
    var detail = (e && e.detail) || {};
    var data = detail.data || {};
    var row = detail.row;
    if (!row) return;
    if ("send_label" in data) {
      var cell = row.querySelector("td.room-cell");
      var badge = cell && cell.querySelector(".room-badge");
      if (badge) {
        badge.className = "room-badge " + (data.send_class || "");
        badge.textContent = data.send_label;
        cell.setAttribute("title", data.send_label);
      }
      if (row.hasAttribute("data-f-room")) row.setAttribute("data-f-room", data.send_label);
    }
    if ("kakao_joined" in data) {
      var joined = row.querySelector('.cell[data-field="kakao_joined"]');
      // 방금 사람이 고친 칸이면 손대지 않는다 — 그 칸은 `inline_edit.js` 가 이미
      // 그렸고, 여기서 또 그리면 고치던 자리와 다투게 된다.
      if (joined && joined !== detail.cell) joined.textContent = data.kakao_joined;
    }
    // `투자사 대표` — 저장된 값(`O` · 빈칸)으로 칸 · 필터 값 · 이름 옆 배지를 함께 맞춘다.
    // 방금 고친 칸이어도 그린다 — `X` 를 고르면 저장값은 빈칸이다.
    if ("is_firm_ceo" in data) {
      var ceoCell = row.querySelector('.cell[data-field="is_firm_ceo"]');
      if (ceoCell) ceoCell.textContent = data.is_firm_ceo;
      if (row.hasAttribute("data-f-ceo")) row.setAttribute("data-f-ceo", data.is_firm_ceo);
      var ceoBadge = row.querySelector(".ceo-badge");
      if (ceoBadge) ceoBadge.hidden = !data.is_firm_ceo;
    }
    // `투자라운드` — 서버가 일곱 단계로 맞춘 값(`시리즈A` → `Series A`, #162)으로 다시 그린다.
    // 방금 고친 칸이어도 그린다 — 친 글자를 두면 칸 · 필터가 저장된 값과 갈린다.
    if ("company_kind" in data) {
      var kind = row.querySelector('.cell[data-field="company_kind"]');
      if (kind) {
        kind.textContent = data.company_kind;
        kind.parentNode.setAttribute("title", data.company_kind);
      }
      if (row.hasAttribute("data-f-company_kind")) row.setAttribute("data-f-company_kind", data.company_kind);
    }
    // 기업명으로 IR 기업에 새로 이어진 순간 채워진 칸(대표자명 · 분야 · 투자라운드 …) —
    // 응답의 `linked`(`routers/contacts.update_contact` · i126)로 그 자리에서 적는다.
    if (data.linked) {
      Object.keys(data.linked.fields || {}).forEach(function (f) {
        var box = row.querySelector('.cell[data-field="' + f + '"]');
        var v = data.linked.fields[f];
        if (box && box !== detail.cell) {
          box.textContent = v;
          (box.tagName === "TD" ? box : box.parentNode).setAttribute("title", v);
        }
        if (row.hasAttribute("data-f-" + f)) row.setAttribute("data-f-" + f, v);
      });
    }
    // `딜 소싱` 은 **방금 고친 칸이어도 서버 값으로 다시 그린다**(갈래마다 딱지 —
    // `drawSourcing`). 저장된 글자가 아니라 이어진 딜 소싱 줄들에서 읽은 값이라,
    // 고른 그대로 두면 칸과 필터가 서버와 다른 말을 한다(`M&A` 를 골랐어도 같은
    // 분일 수도 있는 줄이 있으면 막힌다). 딜 소싱 쪽에서 일어난 일(새 줄 · 이어짐 ·
    // 불참여)은 칸의 풍선말로 남긴다.
    if ("sourcing_chips" in data) {
      var sourcing = row.querySelector('.cell[data-field="sourcing_branches"]');
      if (sourcing) {
        drawSourcing(sourcing, data.sourcing_chips);
        sourcing.setAttribute("data-value", data.sourcing_branches || "");
        if (data.sourcing_msg) sourcing.setAttribute("title", data.sourcing_msg);
      }
      if (row.hasAttribute("data-f-sourcing")) row.setAttribute("data-f-sourcing", data.sourcing_filter || "");
    }
    // `참여 요청일` — 읽기만 하는 칸이라 사람이 고칠 일은 없지만, O 로
    // 새 줄이 생기거나 이어지면 그 줄의 날짜가 선다. 서버가 읽은 값 그대로(#28).
    if ("sourcing_requested_at" in data) {
      var requested = row.querySelector("td.sourcing-requested");
      if (requested) {
        requested.textContent = data.sourcing_requested_at;
        requested.setAttribute("title", data.sourcing_requested_at);
      }
      if (row.hasAttribute("data-f-sourcing_date")) {
        row.setAttribute("data-f-sourcing_date", data.sourcing_requested_at);
      }
      // 세울 값도 — 정렬기가 이 뒤 `inline-saved` 에서 다시 읽는다(아래 `sort.refresh`).
      if ("sourcing_requested_sort" in data) {
        row.setAttribute("data-s-sourcing_date", data.sourcing_requested_sort);
      }
    }
  }
  if (table) table.addEventListener("inline-saved", syncRoomCells);

  // `딜 소싱` 칸의 딱지 — 서버가 그리는 것(`contacts.html`)과 같은 모양이다.
  // 값 · 갈래(`kind`) · 고른 것인지(`on`)는 서버가 정해 보낸다(`sourcing_sync.cells`).
  function drawSourcing(cell, chips) {
    // 옛 딱지를 걷는다(글자 노드까지 — 서버가 그린 칸은 딱지만 들고 있다).
    Array.prototype.slice.call(cell.children).forEach(function (kid) { cell.removeChild(kid); });
    cell.textContent = "";
    (chips || []).forEach(function (chip) {
      var tag = document.createElement("span");
      tag.className = "branch-chip " + (chip.kind || "") + (chip.on ? "" : " off");
      tag.textContent = chip.text;
      tag.setAttribute("title", chip.text + (chip.requested ? " · 참여 요청일 " + chip.requested : ""));
      cell.appendChild(tag);
    });
  }

  // 회사 단위 칸(`FIRM_FIELDS`) — **같은 회사의 다른 줄도 그 자리에서** 바꾼다(#1).
  //
  // 값은 회사 단위라(`services/investor_firms.py`) 한 줄에서 고치면 같은 회사의
  // 모든 줄이 같은 값이다. 새로고침해야 옆 줄이 바뀌면 그 사이 표가 서로 다른
  // 말을 한다. 같은 회사인지는 서버가 지은 열쇠(`data-firm-key`)로 가른다 —
  // 화면에서 회사명을 다시 정규화하면 규칙이 두 벌이 된다.
  function syncFirmFunds(e) {
    var data = (e && e.detail && e.detail.data) || {};
    if (!data.firm_key || !table) return;
    Object.keys(FIRM_FIELDS).forEach(function (field) {
      if (!(field in data)) return;
      var fkey = "data-f-" + FIRM_FIELDS[field][0];
      table.querySelectorAll("tr[data-firm-key]").forEach(function (tr) {
        if (tr.getAttribute("data-firm-key") !== data.firm_key) return;
        // 필터 값도 서버가 나눈 그대로(`investor_firms.split_funds`) — 화면에서 다시 나누면 규칙이 두 벌이다.
        if (tr.hasAttribute(fkey)) {
          tr.setAttribute(fkey, (data[FIRM_FIELDS[field][1]] || []).join("|"));
        }
        var cell = tr.querySelector('.cell[data-field="' + field + '"]');
        if (!cell) return;
        cell.textContent = data[field];
        if (cell.parentNode && cell.parentNode.tagName === "TD") {
          cell.parentNode.setAttribute("title", data[field]);
        }
      });
    });
  }
  if (table) table.addEventListener("inline-saved", syncFirmFunds);

  if (window.DealflowFilters && table) {
    // 검색은 컬럼 필터와 **AND** 로 묶는다 — 둘이 서로 tr.hidden 을 덮어쓰면
    // 검색과 필터가 번갈아 서로를 지운다(딜 소싱 표와 같은 규칙).
    var box = document.getElementById("vc-search");
    var countBox = document.querySelector("[data-filter-count]");
    filters = window.DealflowFilters.init({
      table: "#contacts-table",
      // 세는 단위는 화면이 정한다(`ListPage.row_unit` — 사람은 명, 기업은 곳).
      // 안 넘기면 공용 부품의 기본값 `명` 이 붙어 기업 화면에 `11 / 11명` 이 뜬다.
      unit: (countBox && countBox.getAttribute("data-unit")) || "명",
      extra: function (tr) {
        var q = ((box && box.value) || "").trim().toLowerCase();
        return !q || (tr.getAttribute("data-search") || "").indexOf(q) !== -1;
      }
    });
    if (box) box.addEventListener("input", function () {
      filters && filters.apply();
      searchAll();
    });
    // 주소로 검색어를 들고 왔으면(`?q=` — 아래 [전체 명단에서 찾기]) 그 자리에서
    // 걸러 둔다. 칸에만 적혀 있고 표가 안 걸러져 있으면, 찾은 것인지 아닌지
    // 화면이 서로 다른 말을 한다.
    if (box && box.value.trim() && filters) filters.apply();
    // 칸을 고치면 그 값도 필터에 나와야 한다 — 값은 있는데 필터에는 없는
    // 상태가 되면, 있는 줄 알고 골랐다가 아무것도 안 나온다.
    table.addEventListener("inline-saved", function () {
      if (filters && filters.refresh) filters.refresh();
    });
  }

  // ── [전체 명단에서 찾기] ─────────────────────────────────────────────
  //
  // 검색은 **그려진 줄만** 거른다 — 명단 탭에서 치면 그 명단 안에서만 찾는다.
  // 다른 명단의 기업은 `전체` 에서 찾아야 하는데, 그걸 모르면 "없는 기업" 으로
  // 읽힌다(#22). 그래서 무언가를 치는 동안 **그 검색어를 들고 `전체` 로 가는**
  // 링크를 세운다. 서버가 전부를 내려보내 거르는 길은 만들지 않는다 — `전체`
  // 탭이 이미 그 표이고, 거르는 손은 이 검색 하나다(두 벌이면 한쪽이 낡는다).
  //
  // 링크는 서버가 `전체` 가 있는 화면 · 명단 탭에서만 세운다(`contacts.html`).
  function searchAll() {
    var link = document.getElementById("search-all");
    var input = document.getElementById("vc-search");
    if (!link || !input) return;
    var q = (input.value || "").trim();
    link.hidden = !q;
    link.setAttribute("href", link.getAttribute("data-base")
      + (q ? "&q=" + encodeURIComponent(q) : ""));
  }
  searchAll();

  // 대시보드의 '내 투자사 선호'에서 눌러 오면 그 사람 상세를 바로 연다.
  // 목록만 띄우면 333명 중에서 다시 찾아야 한다 — 무엇을 좋아하는지 보려고
  // 누른 것이므로 선호 분야·라운드 사이즈가 바로 보여야 한다.
  //
  // 이 블록이 **상세 패널과 같은 IIFE 안**에 있어야 하는 이유:
  // loadContact 은 panel·current·msg 처럼 이 안에서만 사는 상태를 닫아 쥐고 있다.
  // 예전에는 이 몇 줄만 파일 끝의 다른 IIFE 로 떨어져 있었고, 그쪽에서는
  // loadContact 이라는 이름 자체가 없어 ReferenceError 로 죽었다 — 화면에는
  // 아무 일도 안 일어난 것처럼 보여서(오류는 콘솔에만) 오래 눈에 안 띄었다.
  // window 로 내보내 부르는 방법도 있지만, 부르는 곳이 여기 한 군데뿐인 함수를
  // 페이지 전역에 올려 두면 다음 사람은 어디서 불러도 되는 함수로 읽는다.
  if (window.DEALFLOW_OPEN_CONTACT) loadContact(window.DEALFLOW_OPEN_CONTACT);

  // 방금 [저장]·[삭제]·[이관]·[감추기] 로 다시 받은 화면이면 그 자리로.
  restoreScroll();
})();

// NO 는 **보이는 것** 기준으로 1부터. 걸러낸 뒤 몇 명인지 그 자리에서 세기 위해서다
// (시트에서 옮겨 온 번호는 중간이 비어 있어 셀 수가 없다).
//
// 이 블록만 따로 떼어 둔 것은 위 상세 패널의 무엇도 쓰지 않기 때문이다 — 표만 있으면 돈다.
// 반대로 위 코드의 함수가 필요한 것을 여기에 적으면 이름이 안 닿아 ReferenceError 로 죽는다.
//
// **이름 정렬도 여기 있다.** 세우는 일과 번호를 다시 매기는 일이 한 짝이기
// 때문이다 — 줄 차례가 바뀌면 `NO` 는 반드시 다시 매겨져야 한다(보이는 것
// 기준의 1,2,3… 이라 차례가 곧 번호다). 정렬을 화면(`contacts.html`)에서
// 따로 걸면 그 짝이 두 파일로 갈라져, 다음 사람이 정렬만 옮겨 붙이는 날
// 번호가 조용히 옛 자리에 남는다.
(function () {
  var table = document.getElementById("contacts-table");
  if (!table) return;

  function renumber() {
    var n = 0;
    table.querySelectorAll("tbody tr.data-row").forEach(function (tr) {
      var cell = tr.querySelector(".rowno");
      if (!cell) return;
      if (tr.hidden) { cell.textContent = ""; return; }
      cell.textContent = ++n;
    });
  }

  renumber();
  // 필터가 행을 숨기면 번호를 다시 매긴다.
  new MutationObserver(renumber).observe(table.querySelector("tbody"), {
    attributes: true, attributeFilter: ["hidden"], subtree: true
  });

  // 이름 머리글을 눌러 오름/내림/끔. **주간 업무가 쓰는 그 부품 그대로다**
  // (`table_sort.js`) — 화면마다 정렬기를 새로 만들면 "빈 값은 어디로 가나",
  // "같은 값끼리는 무슨 차례인가" 같은 판단이 두 벌이 되어 한쪽만 낡는다.
  //
  // 여기서 정하는 것은 **어느 칸을 세우는가**뿐이고(화면의 `data-sort`),
  // 나머지는 그 부품이 이미 정해 둔 대로다:
  //   · 빈 이름은 **방향과 상관없이 늘 끝** — 내림차순에서 이름 없는 줄이
  //     맨 위로 올라오면 목록의 머리가 빈칸이 된다.
  //   · 같은 이름끼리는 **처음 차례를 지킨다**(서버가 그려 준 차례).
  //   · 한 번 더 누르면 끔 — 서버가 그려 준 차례로 돌아온다.
  //   · `?sort=name` 으로 주소에 남아 새로고침해도 살아 있다. 필터 쿼리
  //     (`?room=…`)는 서로 건드리지 않는다 — 두 부품 다 남의 쿼리를 남긴다.
  //
  // 거르는 일(`filters.js`)과 싸우지 않는다: 필터는 줄을 `hidden` 으로
  // 감출 뿐 차례를 안 보고, 정렬은 감춘 줄까지 함께 옮기므로 세우고 나서도
  // 걸려 있던 조건이 그대로 남는다.
  var sort = window.DealflowSort &&
    window.DealflowSort.init({ table: "#contacts-table", onChange: renumber });

  // 이름을 눌러 고치면(`inline_edit.js`) 세울 값도 다시 읽는다. 안 읽으면
  // 화면에는 새 이름이 떠 있는데 머리글을 누르면 옛 이름 자리에 선다.
  if (sort) {
    table.addEventListener("inline-saved", function () {
      sort.refresh();
    });
  }
})();

// 수정한 날짜 — **고친 그 자리에서 바뀐다.** (스타트업 표의 `수정한 날짜` 칸)
//
// 이 칸이 답하는 물음은 "방금 고친 것이 실제로 저장됐나 / 이 줄이 최근 것인가"
// 하나다. 새로고침해야 값이 바뀌면 그 물음에 답하지 못한다 — 고치고 나서 칸을
// 보면 **고치기 전 시각**이 그대로 앉아 있어, 오히려 저장이 안 된 것처럼 보인다.
//
// 수정창에서 고치는 길은 이것이 필요 없다 — 저장하고 표를 통째로 다시 받는다
// (위 `save` 의 `reload`). 여기는 **표에서 칸을 눌러 고치는 길**이다.
//
// 값은 **응답이 준 것**을 쓴다(`routers/contacts.update_contact`). 여기서
// `new Date()` 로 지어내면 브라우저 시계와 서버 시계가 다른 만큼 어긋나고,
// 새로고침하는 순간 다른 시각으로 바뀐다. 자르는 자리도 서버 한 곳이다
// (`clock.stamp_text`) — 여기서 다시 자르면 같은 값이 두 꼴로 보인다.
//
// **옅은 글씨를 걷어낸다.** 그 표시는 "만든 뒤로 고친 적이 없다" 는 뜻인데,
// 방금 고쳤으니 더는 참이 아니다(짚어서 뜨는 말도 함께 바꾼다).
//
// IR 기업 현황의 같은 칸이 먼저 그렇게 섰다(#200 · `companies.js`).
(function () {
  var table = document.getElementById("contacts-table");
  if (!table) return;

  table.addEventListener("inline-saved", function (e) {
    // `detail` 이 없을 수도 있다 — 이 이벤트를 **응답 없이** 쏘는 자리가 있다
    // (정렬 다시 읽기 · 필터 새로 고침). 그때 터지면 그 자리들이 같이 죽는다.
    var detail = (e && e.detail) || {};
    var data = detail.data || {};
    if (!("updated_at" in data)) return;
    var row = detail.row;
    // 이어진 IR 기업의 읽기 전용 칸(#85 · `_ir_cols.html`) — 기업명을 고쳐 새로 이어지면
    // 응답의 값(`ir_values`)으로 그 자리에서 다시 채운다.
    if (row && data.ir_values) {
      Array.prototype.forEach.call(row.querySelectorAll("td[data-ir]"), function (td) {
        var v = data.ir_values[td.getAttribute("data-ir")] || "";
        td.title = v;
        if (td.firstElementChild) td.firstElementChild.textContent = v;
      });
    }
    var cell = row && row.querySelector("td.updated-at");
    if (!cell) return;
    cell.textContent = data.updated_at;
    cell.classList.remove("muted");
    cell.title = "마지막으로 고친 시각";
  });
})();
