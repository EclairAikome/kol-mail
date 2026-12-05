// 待办: what a to-do tool of the user's own says is still owed (app.py /api/todo*; settings "todo"). Without such a
// tool this adds nothing to the page. Everything it says goes into the page as textContent, never as HTML.
(() => {
  "use strict";
  const $t = (sel, root = document) => root.querySelector(sel);
  // replaceChildren would print a null or false as text: the conditional parts drop out here
  const put = (node, ...a) => node.replaceChildren(...a.flat().filter(k => k !== null && k !== undefined && k !== false && k !== ""));
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false)
      n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return n;
  };
  // The tool writes its material and summaries in Markdown. They are drawn here as headings, lists, tables, bold
  // words and links, every piece of text still a text node: nothing it says is ever parsed as HTML, and a link is
  // only made for an http(s) address.
  const LINK = /https?:\/\/[^\s<>"'`）)】\]|，。；！？]+/g;
  function inline(s) {
    const out = [];
    const re = /\*\*(.+?)\*\*|`([^`]+)`|(【[^】]{1,40}】)/g;
    let at = 0, m;
    const plain = t => {  // a run of plain words, its web addresses made into links
      let i = 0, l;
      LINK.lastIndex = 0;
      while ((l = LINK.exec(t))) {
        if (l.index > i) out.push(t.slice(i, l.index));
        const url = l[0].replace(/[.,;:!?]+$/, "");
        out.push(el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text: url }));
        i = l.index + url.length;
        LINK.lastIndex = i;
      }
      if (i < t.length) out.push(t.slice(i));
    };
    while ((m = re.exec(s))) {
      if (m.index > at) plain(s.slice(at, m.index));
      if (m[1] !== undefined) out.push(el("strong", {}, ...inline(m[1])));
      else if (m[2] !== undefined) out.push(el("code", { text: m[2] }));
      else out.push(el("span", { class: "hold", text: m[3] }));
      at = m.index + m[0].length;
    }
    if (at < s.length) plain(s.slice(at));
    return out;
  }
  const cells = line => line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(c => c.trim());
  function md(text) {
    const box = document.createDocumentFragment();
    const lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
    for (let i = 0; i < lines.length;) {
      const line = lines[i], t = line.trim();
      if (!t) { i++; continue; }
      let m;
      if ((m = /^(#{1,4})\s+(.*)$/.exec(t))) {
        box.append(el(m[1].length <= 2 ? "h3" : "h4", {}, ...inline(m[2]))); i++; continue;
      }
      if ((m = /^\*\*([^*]+)\*\*\s*[:：]?\s*$/.exec(t))) {  // a line that is only bold words: a small heading
        box.append(el("h4", {}, ...inline(m[1]))); i++; continue;
      }
      if (t.startsWith("|")) {
        const rows = [];
        while (i < lines.length && lines[i].trim().startsWith("|")) rows.push(lines[i++]);
        const body = rows.filter(r => !/^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(r.trim()));
        const head = rows.length > 1 && body.length < rows.length ? body.shift() : null;
        box.append(el("div", { class: "tbl" }, el("table", {},
          head && el("thead", {}, el("tr", {}, cells(head).map(c => el("th", {}, ...inline(c))))),
          el("tbody", {}, body.map(r => el("tr", {}, cells(r).map(c => el("td", {}, ...inline(c)))))))));
        continue;
      }
      if (/^([-*•]|\d+[.、)])\s+/.test(t)) {
        const ordered = /^\d/.test(t), items = [];
        while (i < lines.length && /^\s*([-*•]|\d+[.、)])\s+/.test(lines[i]) && /^\d/.test(lines[i].trim()) === ordered) {
          items.push(el("li", {}, ...inline(lines[i].trim().replace(/^([-*•]|\d+[.、)])\s+/, ""))));
          i++;
          while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !/^\s*([-*•]|\d+[.、)])\s+/.test(lines[i])) {
            items[items.length - 1].append(el("br"), ...inline(lines[i].trim()));  // a list item's own next line
            i++;
          }
        }
        box.append(el(ordered ? "ol" : "ul", {}, items));
        continue;
      }
      const para = el("p");
      while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|\||([-*•]|\d+[.、)])\s)/.test(lines[i].trim())
             && !/^\*\*[^*]+\*\*\s*[:：]?\s*$/.test(lines[i].trim())) {
        if (para.childNodes.length) para.append(el("br"));
        para.append(...inline(lines[i].trim()));
        i++;
      }
      box.append(para);
    }
    return box;
  }

  async function call(path, body) {
    const init = { headers: { "X-KOL-Mail": "1" } };
    if (body !== undefined) {
      init.method = "POST"; init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json";
    }
    const r = await fetch(path, init);
    const data = await r.json().catch(() => ({ error: "响应无法解析" }));
    if (!r.ok) throw new Error(data.error || r.statusText);
    return data;
  }

  document.head.append(el("style", { text: `
    #todoBtn .n { margin-left: 4px; font-size: 11px; font-weight: 600; color: var(--on-accent); background: var(--accent);
      border-radius: 9px; padding: 0 6px; }
    #todoView { position: fixed; top: var(--header-h, 44px); left: 0; right: 0; bottom: 0; z-index: 5; display: grid;
      grid-template-columns: 380px 1fr; background: var(--bg); }
    #todoView[hidden] { display: none; }
    #todoView .side { border-right: 1px solid var(--line); overflow: auto; background: var(--surface); padding-bottom: 30px; }
    #todoView .pane { overflow: auto; padding: 16px 22px 40px; }
    #todoView .jot { display: flex; gap: 6px; padding: 10px 12px; border-bottom: 1px solid var(--line); }
    #todoView .jot input { flex: 1; font: inherit; padding: 5px 9px; border: 1px solid var(--line); border-radius: 6px;
      background: var(--bg); color: var(--text); }
    #todoView .grp { padding: 10px 12px 4px; font-size: 12px; font-weight: 600; color: var(--muted); }
    #todoView .it { display: block; width: 100%; text-align: left; border: 0; border-bottom: 1px solid var(--line);
      background: none; color: var(--text); font: inherit; padding: 8px 12px; cursor: pointer; }
    #todoView .it:hover { background: var(--panel); }
    #todoView .it.on { background: var(--accent-soft); }
    #todoView .it .who { font-size: 12px; color: var(--muted); display: flex; gap: 8px; margin-top: 2px; flex-wrap: wrap; }
    #todoView .it .late { color: var(--warn); font-weight: 600; }
    #todoView .it .prep { color: var(--ok); }
    #todoView .pane h2 { margin: 0 0 6px; }
    #todoView .meta { color: var(--muted); font-size: 13px; display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
    #todoView .why { border-left: 3px solid var(--line); padding: 2px 10px; margin: 10px 0; white-space: pre-wrap;
      color: var(--muted); }
    #todoView .acts { display: flex; gap: 8px; flex-wrap: wrap; margin: 12px 0; align-items: center; }
    #todoView .material { word-break: break-word; border: 1px solid var(--line); border-radius: 8px;
      padding: 6px 18px 10px; background: var(--card); margin-top: 6px; line-height: 1.65; max-width: 920px; }
    #todoView .digest { border: 1px solid var(--line); border-radius: 8px; padding: 12px 18px; background: var(--card);
      margin-bottom: 14px; line-height: 1.65; max-width: 920px; }
    #todoView .digest > h3:first-child { margin: 0 0 6px; }
    #todoView .md p { margin: 8px 0; }
    #todoView .md h3 { font-size: 15px; margin: 16px 0 6px; }
    #todoView .md h4 { font-size: 14px; margin: 14px 0 4px; color: var(--text); }
    #todoView .md ul, #todoView .md ol { margin: 6px 0; padding-left: 22px; }
    #todoView .md li { margin: 3px 0; }
    #todoView .md code { font-family: ui-monospace, Consolas, monospace; font-size: 12.5px; background: var(--panel);
      border-radius: 4px; padding: 1px 5px; }
    #todoView .md a { color: var(--accent); word-break: break-all; }
    #todoView .md .hold { color: var(--warn); font-weight: 600; white-space: nowrap; }
    #todoView .md .tbl { overflow-x: auto; margin: 8px 0; }
    #todoView .md table { border-collapse: collapse; font-size: 13px; }
    #todoView .md th, #todoView .md td { border: 1px solid var(--line); padding: 5px 10px; text-align: left;
      vertical-align: top; }
    #todoView .md th { background: var(--panel); font-weight: 600; white-space: nowrap; }
    #todoView .note { color: var(--muted); font-size: 12px; }
    #todoView .note.err { color: var(--warn); }
    @media (max-width: 800px) {
      #todoView { grid-template-columns: 1fr; grid-template-rows: minmax(140px, 40vh) 1fr; }
      #todoView .side { border-right: 0; border-bottom: 1px solid var(--line); }
    }
  ` }));

  const st = { data: null, sel: null, sum: null, timer: null, busy: false };
  const btn = el("button", { class: "act", id: "todoBtn", type: "button", hidden: true,
                             title: "答应过达人的事、谈成之后还没办的事" }, "待办", el("span", { class: "n", hidden: true }));
  const anchor = $t("#chatBtn") || $t("#composeBtn");
  if (anchor) anchor.after(btn); else ($t("header") || document.body).append(btn);
  // the jotting box is made once and stays: redrawing the list every half minute never takes a half-typed line away
  const jot = el("input", { type: "text", placeholder: "记一下，例如：周三前给 leader 交方案", maxlength: 300 });
  const jotAdd = el("button", { class: "act", type: "button" }, "记下");
  const list = el("div");
  const side = el("div", { class: "side" }, el("div", { class: "jot" }, jot, jotAdd), list);
  const pane = el("div", { class: "pane" });
  const view = el("div", { id: "todoView", hidden: true }, side, pane);
  document.body.append(view);

  const GROUPS = [
    ["现在该做", i => i.owner === "me" && i.confidence === "sure" && i.when === "due" && !i.snoozed],
    ["等对方，该跟进了", i => i.owner === "them" && i.when === "due" && !i.snoozed],
    ["推后了", i => i.snoozed],
    ["之后要做", i => i.owner === "me" && i.confidence === "sure" && i.when !== "due"],
    ["等对方", i => i.owner === "them" && i.when !== "due"],
    ["拿不准，看一眼", i => i.confidence !== "sure"],
  ];
  // what needs no doing right now starts folded away: a long list is not what one opens this view for
  const folded = new Set(["等对方", "拿不准，看一眼", "最近了结的", "小结"]);
  function group(name, rows) {
    const shut = folded.has(name) && !rows.some(r => r.classList.contains("on"));
    const head = el("button", { class: "it grp", type: "button", onclick: () => {
      if (folded.has(name)) folded.delete(name); else folded.add(name);
      draw();
    } }, `${shut ? "▸" : "▾"} ${name}（${rows.length}）`);
    return shut ? [head] : [head, ...rows];
  }

  function badge(b) {
    const n = $t(".n", btn), due = b && b.due || 0;
    n.textContent = due; n.hidden = !due;
  }

  async function load() {
    const data = await call("/api/todo");
    btn.hidden = !data.enabled;
    if (!data.enabled) { show(false); return; }
    st.data = data;
    badge(data.badge);
    if (!view.hidden) draw();
  }

  function show(on) {
    if (on && view.hidden) {  // one view at a time: an open 私信 view closes first, by its own button
      const chat = $t("#chatView"), chatBtn = $t("#chatBtn");
      if (chat && !chat.hidden && chatBtn) chatBtn.click();
    }
    view.hidden = !on;
    btn.classList.toggle("primary", on);
    clearInterval(st.timer); st.timer = null;
    if (on) { load().catch(fail); st.timer = setInterval(() => load().catch(() => {}), 30000); }
    else if (location.hash.startsWith("#todo")) history.replaceState(null, "", location.pathname + location.search);
  }

  function fail(e) {
    pane.replaceChildren(el("div", { class: "note err", text: e.message || String(e) }));
  }

  function row(i) {
    const late = i.overdue_days > 0 && i.when === "due";
    return el("button", { class: "it" + (st.sel === i.id ? " on" : ""), type: "button", onclick: () => pick(i.id) },
      el("div", { text: i.title }),
      el("div", { class: "who" },
        i.kol && el("span", { text: i.kol }),
        el("span", { text: i.kind_name }),
        i.due && el("span", { class: late ? "late" : "", text: late ? `拖了 ${i.overdue_days} 天` : `截止 ${i.due.slice(5)}` }),
        i.snoozed && el("span", { text: `推到 ${i.snooze_until.slice(5)}` }),
        i.prep_state === "ready" && el("span", { class: "prep", text: "料备好了" }),
        i.prep_state === "stale" && el("span", { class: "late", text: "料可能过时" }),
        i.prep_state === "wanted" && el("span", { text: "正在备料" })));
  }

  // the opening and closing summaries and weekly look backs of the last two weeks (the tool's list "summaries"):
  // one that popped up and was clicked away can be read again here any time
  function sumRow(s) {
    return el("button", { class: "it" + (st.sum === s.id ? " on" : ""), type: "button", onclick: () => pickSum(s.id) },
      el("div", { text: `${s.day.slice(5)} ${s.title}` }));
  }

  function pickSum(id) {
    st.sum = id; st.sel = null;
    if (location.hash !== "#todo") history.replaceState(null, "", "#todo");
    draw();
  }

  function draw() {
    const d = st.data || {}, items = d.items || [], rest = new Set(items);
    const parts = [];
    const sums = d.summaries || [];
    if (sums.length) parts.push(...group("小结", sums.map(sumRow)));
    for (const [name, test] of GROUPS) {
      const mine = items.filter(i => rest.has(i) && test(i));
      mine.forEach(i => rest.delete(i));
      if (mine.length) parts.push(...group(name, mine.map(row)));
    }
    const closed = d.closed_today || [];
    if (closed.length) parts.push(...group("最近了结的", closed.map(row)));
    if (!items.length && !closed.length) parts.push(el("div", { class: "grp", text: "账上没有欠着的事" }));
    const keep = side.scrollTop;
    list.replaceChildren(...parts);
    side.scrollTop = keep;
    detail();
  }

  async function add() {
    const text = jot.value.trim();
    if (!text || st.busy) return;
    st.busy = true;
    try { const r = await call("/api/todo/add", { text }); jot.value = ""; st.sel = r.item && r.item.id; await load(); }
    catch (e) { fail(e); } finally { st.busy = false; }
  }
  jot.addEventListener("keydown", e => { if (e.key === "Enter") add(); });
  jotAdd.addEventListener("click", add);

  function pick(id) {
    st.sel = id; st.sum = null;
    const want = "#todo=" + id;
    if (location.hash !== want) history.replaceState(null, "", want);
    draw();
  }

  async function act(id, action, arg) {
    if (st.busy) return;
    st.busy = true;
    try { await call("/api/todo/act", { id, action, arg }); await load(); }
    catch (e) { fail(e); } finally { st.busy = false; }
  }

  function digests() {
    const d = (st.data || {}).digests || {}, out = [];
    for (const [key, name] of [["evening", "收工小结"], ["morning", "开工小结"]]) {
      if (!d[key]) continue;
      out.push(el("div", { class: "digest" }, el("h3", { text: `${name} · ${d[key].headline || ""}` }),
        el("div", { class: "md" }, md(d[key].body || "")), d[key].note && el("div", { class: "note", text: d[key].note })));
    }
    return out;
  }

  // The newest mail of this KOL's conversation, or their private chat. Found nothing (or an agency address several
  // KOLs share): the mail search runs on their name instead, so nothing is guessed.
  async function goTo(i, where) {
    const note = $t("#todoGoNote");
    if (note) note.textContent = "在找…";
    let r;
    try {
      const res = await fetch("/api/kol/locate?kol_id=" + encodeURIComponent(i.kol_id), { headers: { "X-KOL-Mail": "1" } });
      r = await res.json();
      if (!res.ok) throw new Error(r.error || res.statusText);
    } catch (e) { if (note) note.textContent = "没找到：" + e.message; return; }
    if (where === "chat" && (r.chats || []).length) {
      show(false); location.hash = "#chat=" + r.chats[0]; return;
    }
    if (where === "mail" && r.mail) {
      show(false); location.hash = `#open=${encodeURIComponent(r.mail.mailbox)}/${r.mail.email_id}/${r.mail.account}`; return;
    }
    const name = r.kol || i.kol || "";
    if (note) note.textContent = r.shared ? "这个邮箱对应好几位达人，搜一下让你挑" : `没找到这位达人的${where === "chat" ? "私信" : "邮件"}，搜一下名字`;
    if (!name) return;
    show(false);
    const box = document.querySelector('input[type="search"]');
    if (box) { box.value = r.shared && r.kol ? r.kol : name; box.form ? box.form.requestSubmit() : null; }
  }

  function detail() {
    const d = st.data || {};
    const all = [...(d.items || []), ...(d.closed_today || [])];
    const i = all.find(x => x.id === st.sel);
    const s = !i && st.sum && (d.summaries || []).find(x => x.id === st.sum);
    if (s) {
      put(pane, el("div", { class: "digest" }, el("h3", { text: `${s.day} ${s.title}` }), el("div", { class: "md" }, md(s.body))),
        el("div", { class: "acts" }, el("button", { class: "act", type: "button", onclick: () => pickSum(null) }, "回到总览")));
      return;
    }
    if (!i) {
      const w = d.work || {};
      put(pane, ...digests(),
        el("div", { class: "note", text: d.focus_until ? `专注中，${d.focus_until.slice(11)} 之前不提醒` : "" }),
        el("div", { class: "acts" },
          d.focus_until ? el("button", { class: "act", type: "button", onclick: () => act(null, "unfocus") }, "结束专注")
                        : el("button", { class: "act", type: "button", onclick: () => act(null, "focus", "60") }, "专注一小时，先别提醒")),
        el("div", { class: "note", text: (d.working ? "正在复查和备料…" : w.at ? `上次复查 ${w.at}` : "") }),
        (w.errors || []).length ? el("div", { class: "note err", text: w.errors.join("\n") }) : null,
        (d.config_errors || []).length ? el("div", { class: "note err", text: "设置里有没用上的：\n" + d.config_errors.join("\n") }) : null,
        d.error ? el("div", { class: "note err", text: d.error }) : null);
      return;
    }
    const open = i.status === "open";
    const late = i.overdue_days > 0 && i.when === "due";
    const tune = i.kind === "tune";  // a change the tool proposes to its own rules: hers to take or leave
    put(pane,
      el("h2", { text: i.title }),
      el("div", { class: "meta" },
        i.kol && el("span", { text: `${i.kol}${i.kol_id ? "（" + i.kol_id + "）" : ""}` }),
        el("span", { text: i.kind_name }),
        el("span", { text: i.owner === "me" ? "我欠的" : "对方欠的" }),
        i.due && el("span", { text: late ? `截止 ${i.due}，拖了 ${i.overdue_days} 天` : `截止 ${i.due}` }),
        i.nags ? el("span", { text: `提醒过 ${i.nags} 次` }) : null,
        !open && el("span", { text: i.status === "done" ? `已了结 ${i.closed}` : `不用做 ${i.closed}` })),
      i.detail && el("div", { class: "why", text: i.detail }),
      i.kol_id && el("div", { class: "acts" },  // v1.2: straight to where this KOL is talked to
        el("button", { class: "act", type: "button", onclick: () => goTo(i, "mail") }, "看邮件往来"),
        el("button", { class: "act", type: "button", onclick: () => goTo(i, "chat") }, "看私信"),
        el("span", { class: "note", id: "todoGoNote" })),
      open ? el("div", { class: "acts" },
        el("button", { class: "act primary", type: "button", onclick: () => act(i.id, "done") },
          tune ? "采纳" : i.owner === "me" ? "做完了" : "对方给了"),
        i.confidence !== "sure" &&
          el("button", { class: "act", type: "button", onclick: () => act(i.id, "confirm") }, "确实还没做"),
        el("button", { class: "act", type: "button", onclick: () => act(i.id, "snooze") }, "稍后"),
        el("button", { class: "act", type: "button", onclick: () => act(i.id, "snooze", "tomorrow") }, "明天"),
        el("button", { class: "act", type: "button", onclick: () => act(i.id, "snooze", "nextweek") }, "下周一"),
        i.prep_state !== "ready" && i.prep_state !== "wanted" &&
          el("button", { class: "act", type: "button", onclick: () => act(i.id, "help") }, i.owner === "me" ? "帮我备料" : "帮我起草跟进"),
        el("button", { class: "act", type: "button", onclick: () => act(i.id, "drop") }, tune ? "不要" : "不用做"))
      : el("div", { class: "acts" },
        el("button", { class: "act", type: "button", onclick: () => act(i.id, "reopen") }, "其实还没完，重新挂上")),
      // "提醒错了": why, for the weekly look back ("已经做了" also closes it)
      open && !tune && el("div", { class: "acts" },
        el("span", { class: "note", text: "提醒错了：" }),
        ...["已经做了", "不该我做", "时机不对", "太烦", "料不能用"].map(r =>
          el("button", { class: "act", type: "button", onclick: () => act(i.id, "wrong", r) }, r))),
      i.prep_state === "wanted" && el("div", { class: "note", text: "正在备料，十分钟内备好，备好了会显示在这里。" }),
      i.prep_state === "failed" && el("div", { class: "note err",
        text: (i.prep || "").startsWith("没备成") ? `${i.prep}。可以再点一次“帮我备料”。` : "这次没备成，可以再点一次“帮我备料”。" }),
      i.prep_state === "stale" && el("div", { class: "note err", text: "对方有新消息，这份料可能过时了。点“帮我备料”重备一份。" }),
      (i.prep_state === "ready" || i.prep_state === "stale") && el("div", {},
        el("div", { class: "acts" },
          el("strong", { text: "备好的料" }),
          // only the words meant for the other side are copied, never the notes around them
          i.prep_draft && el("button", { class: "act", type: "button",
            onclick: e => navigator.clipboard.writeText(i.prep_draft).then(() => { e.target.textContent = "已复制"; }) }, "复制草稿"),
          el("span", { class: "note", text: `${i.prep_at} 备的，发之前自己过目` })),
        el("div", { class: "material md" }, md(i.prep)),
        i.prep_zh && el("div", { class: "acts" }, el("strong", { text: "草稿的中文意思" })),
        i.prep_zh && el("div", { class: "material md" }, md(i.prep_zh))));
  }

  function fromHash() {
    const m = /^#todo(?:=([A-Za-z0-9_-]{1,40}))?$/.exec(location.hash);
    if (!m) { if (!view.hidden) show(false); return; }
    st.sel = m[1] && /^\d+$/.test(m[1]) ? Number(m[1]) : null;
    st.sum = null;
    show(true);
  }

  btn.addEventListener("click", () => {
    if (view.hidden) { history.replaceState(null, "", "#todo"); st.sel = null; show(true); } else show(false);
  });
  window.addEventListener("hashchange", fromHash);
  // another view of the page (mail, 私信) opened: this one steps aside
  document.addEventListener("click", e => {
    const other = e.target.closest && e.target.closest("#chatBtn, #composeBtn");
    if (other && !view.hidden) show(false);
  }, true);

  load().then(() => {
    if (!st.data) return;  // no to-do tool here: nothing more is ever asked
    if (location.hash.startsWith("#todo")) fromHash();
    setInterval(() => { if (view.hidden) load().catch(() => {}); }, 60000);
  }).catch(() => {});
})();
