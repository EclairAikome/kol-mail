// The reader as a mail program shows it, and the list's multi-select. Loaded after index.html's own script and
// sharing its globals (st, $, field, api, post, safe, kolHeaders, toast, moveMails, setFlags, ...). Loaded BEFORE
// that script, so nothing here may touch them at load time: the list bar is set up the first time it is needed.
//
// A mail read whole (app.py reader_view, m.whole) brings its To/Cc/Bcc one by one, its delivery details, its HTML
// (already sanitized by mailhtml.py), the pictures that HTML shows (m.inline) and its files (m.files), each by its
// index in the mail: two files called image.png are two files. Without the patched mail server the reader falls back
// to the text and the attachment names, as before.

// ---------------------------------------------------------------- people
function personParts(s) {
  const text = String(s || "").trim();
  const m = /^"?([^"<]*?)"?\s*<([^<>\s]+)>\s*$/.exec(text);
  if (m) return { name: m[1].trim() || m[2], addr: m[2].toLowerCase() };
  return { name: text, addr: text.toLowerCase() };
}

function initials(name) {
  const words = String(name || "").replace(/[^\p{L}\p{N}\s]/gu, " ").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  // a name written in Chinese, Japanese or Korean (even mixed with Latin, "Game老湿_商務合作"): its first character
  if (/[぀-ヿ㐀-鿿가-힯]/.test(words.join(""))) return words[0][0].toUpperCase();
  return (words[0][0] + (words.length > 1 ? words[words.length - 1][0] : "")).toUpperCase();
}

function avatarColor(key) {
  let h = 0;
  for (const c of String(key || "")) h = (h * 31 + c.codePointAt(0)) >>> 0;
  return `hsl(${h % 360} 42% 50%)`;
}

function paintAvatar(el, name, key, own) {
  el.textContent = initials(name);
  el.classList.toggle("own", !!own);
  el.style.background = own ? "" : avatarColor(key || name);
}

// Names, each with its address on hover; our own address says 我.
function fillPeople(el, list, ctx) {
  el.textContent = "";
  (list || []).forEach((raw, i) => {
    const p = personParts(raw);
    const span = document.createElement("span"); span.className = "person";
    span.textContent = ctx && ctx.me && p.addr === ctx.me ? "我" : p.name;
    span.title = p.addr;
    if (i) el.append("; ");
    el.append(span);
  });
}

const WEEKDAYS = "日一二三四五六";
function fullDate(s) {
  const d = new Date(s); if (isNaN(d)) return "";
  return `周${WEEKDAYS[d.getDay()]} ${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()} ${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;
}

// ---------------------------------------------------------------- the header of a mail in the conversation
function fillHeader(ctx, card) {
  const m = card.msg, from = personParts(m.sender);
  paintAvatar(field(card, "avatar"), from.name, from.addr, m.own);
  field(card, "fromName").textContent = from.name || "(没有发件人)";
  field(card, "fromAddr").textContent = from.addr && from.addr !== from.name.toLowerCase() ? from.addr : "";
  fillPeople(field(card, "to"), m.whole ? m.to : m.recipients, ctx);
  const cc = m.whole ? m.cc || [] : [], bcc = m.whole ? m.bcc || [] : [];
  field(card, "ccLine").hidden = !cc.length; fillPeople(field(card, "cc"), cc, ctx);
  field(card, "bccLine").hidden = !bcc.length; fillPeople(field(card, "bcc"), bcc, ctx);
  field(card, "date").textContent = fullDate(m.date);
  const one = field(card, "replyOne"), all = field(card, "replyAll"), fwd = field(card, "forward");
  if (m.own) {
    one.title = "接着我方这封写：收件人是它的所有收件人";
    all.title = "接着我方这封写：收件人和抄送照它原来的样子";
  }
  fwd.disabled = false;
  const btn = field(card, "detailsBtn"), panel = field(card, "details");
  btn.onclick = ev => {
    ev.preventDefault();
    panel.hidden = !panel.hidden;
    btn.setAttribute("aria-expanded", String(!panel.hidden));
    if (!panel.hidden) fillDetails(ctx, card);
  };
  if (!panel.hidden) fillDetails(ctx, card);
}

function fillDetails(ctx, card) {
  const m = card.msg, d = m.details || {}, panel = field(card, "details");
  panel.textContent = "";
  const row = (label, value, cls = "") => {
    if (!value) return;
    const k = document.createElement("span"); k.className = "k"; k.textContent = label;
    const v = document.createElement("span"); v.className = "v " + cls;
    if (value instanceof Node) v.append(value); else v.textContent = value;
    panel.append(k, v);
  };
  const join = list => (list || []).join(", ");
  row("发件人", d.from || m.sender);
  row("收件人", join(m.whole ? m.to : m.recipients));
  if (m.whole) { row("抄送", join(m.cc)); row("密送", join(m.bcc)); }
  const replyTo = (m.reply_to || []).filter(r => personParts(r).addr !== personParts(m.sender).addr);
  row("回复至", join(replyTo));
  const when = new Date(m.date);
  row("日期", isNaN(when) ? d.date : when.toLocaleString("zh-CN", { dateStyle: "full", timeStyle: "short" }));
  row("主题", m.subject || d.subject);
  row("邮送域", d.mailed_by);
  row("署域", (d.signed_by || []).join(", "));
  if (d.tls === true) row("安全性", "🔒 标准加密 (TLS)");
  else if (d.tls === false) row("安全性", "⚠ 最后一段传输没有加密", "warn");
  const auth = d.auth || {};
  const checks = ["spf", "dkim", "dmarc"].filter(k => auth[k]).map(k => `${k.toUpperCase()} ${auth[k] === "pass" ? "通过" : auth[k]}`);
  row("发件验证", checks.join(" · "), checks.some(c => !c.endsWith("通过")) ? "warn" : "");
  if (!m.whole && !m.stub) row("说明", "这台电脑的邮件组件不是配套版本，只能显示这些；重新运行安装命令后能看到抄送、密送和发送服务器", "muted");
  if (m.stub) row("说明", "点开这封邮件载入后能看到完整信息", "muted");
}

// ---------------------------------------------------------------- the body: the sender's HTML in a sandbox
// allow-same-origin without allow-scripts: nothing in the mail can run (the frame's own policy says so too), and the
// page can measure the frame and put the mail's own pictures (cid:) in from blob URLs. Pictures from the web load
// only after 显示外部图片 (a remote picture tells the sender the mail was opened).
const FRAME_CSS = "html{height:auto}body{margin:0;padding:4px 2px;font:14px/1.55 'Segoe UI','Microsoft YaHei',system-ui,sans-serif;"
  + "color:#1d2228;background:#fff;overflow-wrap:anywhere;overflow-x:auto}img{max-width:100%;height:auto}"
  + "blockquote{margin:0 0 0 .6ex;padding-left:1ex;border-left:2px solid #ccc}pre{white-space:pre-wrap}a{color:#2f6fde}";

function mailDoc(markup, remote) {
  const web = remote ? " https: http:" : "";
  const csp = `default-src 'none'; style-src 'unsafe-inline'; img-src blob: data:${web}; font-src data:${web}; form-action 'none'`;
  return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${csp}">`
    + `<meta name="referrer" content="no-referrer"><style>${FRAME_CSS}</style></head><body>${markup}</body></html>`;
}

function renderMailBody(ctx, card) {
  const m = card.msg, body = field(card, "body"), remote = field(card, "remoteBtn");
  body.textContent = ""; remote.hidden = true;
  if (!m.html) { body.className = "body"; body.textContent = m.body || ""; return; }
  body.className = "body htmlbody";
  const frame = document.createElement("iframe");
  frame.className = "mailframe"; frame.title = "邮件正文";
  frame.setAttribute("sandbox", "allow-same-origin allow-popups allow-popups-to-escape-sandbox");
  frame.setAttribute("referrerpolicy", "no-referrer");
  frame.addEventListener("load", () => fitFrame(ctx, card, frame));
  frame.srcdoc = mailDoc(m.html, !!m.showRemote);
  body.append(frame);
  if (m.remote_images && !m.showRemote) {
    remote.hidden = false;
    remote.onclick = ev => { ev.preventDefault(); m.showRemote = true; renderMailBody(ctx, card); };
  }
}

function fitFrame(ctx, card, frame) {
  const doc = frame.contentDocument;
  if (!doc || !doc.body) return;
  fillCids(ctx, card.msg, doc);
  const fit = () => { if (frame.isConnected) frame.style.height = Math.max(32, doc.documentElement.offsetHeight + 2) + "px"; };
  fit();
  if (window.ResizeObserver) new ResizeObserver(fit).observe(doc.body);
  doc.querySelectorAll("img").forEach(i => i.addEventListener("load", fit));
  // a click on a link opens it outside (mailhtml.py gave every link target=_blank); a click elsewhere is no toggle
  doc.addEventListener("click", ev => ev.stopPropagation());
}

// The mail's own pictures (mailhtml.py turned cid:x into data-cid="x") from blob URLs; the web's pictures (data-src)
// only once the owner asked for them.
function fillCids(ctx, m, doc) {
  for (const img of doc.querySelectorAll("img[data-cid]")) {
    let cid = img.dataset.cid || "";
    try { cid = decodeURIComponent(cid); } catch { /* as it is */ }
    cid = cid.trim().replace(/^<|>$/g, "").toLowerCase();
    const p = (m.inline || []).find(x => x.cid === cid);
    if (!p) continue;
    img.alt = img.alt || p.name;
    img.style.cursor = "zoom-in";
    img.addEventListener("click", ev => { ev.preventDefault(); openPreview(ctx, m, [p], 0); });
    partUrl(ctx, m, p).then(url => { img.src = url; }).catch(() => { img.alt = `[图片 ${p.name} 载入失败]`; });
  }
  if (m.showRemote) for (const img of doc.querySelectorAll("img[data-src]")) img.src = img.dataset.src;
}

// ---------------------------------------------------------------- files of a mail
// Fetched with the API header (a plain <img src> could not send it) and shown from blob URLs, kept per conversation
// (ctx.urls are revoked when another one is opened).
function partQuery(m, p) {
  return `mailbox=${encodeURIComponent(m.mailbox)}&id=${m.email_id}&name=${encodeURIComponent(p.name)}`
    + (p.index !== null && p.index !== undefined ? `&part=${p.index}` : "");
}

function partUrl(ctx, m, p) {
  ctx.parts = ctx.parts || new Map();
  const key = `${m.mailbox}\n${m.email_id}\n${p.index}\n${p.name}`;
  if (!ctx.parts.has(key)) {
    const job = (async () => {
      const r = await fetch(`/api/attachment?${partQuery(m, p)}`, { headers: kolHeaders() });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        const err = new Error(d.error || r.statusText); err.blocked = !!d.blocked; throw err;
      }
      const url = URL.createObjectURL(await r.blob());
      if (st.current !== ctx) { URL.revokeObjectURL(url); throw new Error("已切换到别的会话"); }
      ctx.urls.push(url);
      return url;
    })();
    job.catch(() => ctx.parts.delete(key));  // a failed fetch can be tried again
    ctx.parts.set(key, job);
  }
  return ctx.parts.get(key);
}

// The sender chooses the file name: drop bidi/control characters (which can disguise "fdp.exe" as ".pdf").
function safeName(name) {
  return (name || "附件").replace(/[\u0000-\u001f\u007f​-‏‪-‮⁦-⁩﻿]/g, "").trim() || "附件";
}

function fileExt(name) {
  const base = safeName(name).split(":")[0].replace(/[.\s　 ]+$/, "").toLowerCase();
  const i = base.lastIndexOf(".");
  return i > 0 ? base.slice(i + 1) : "";
}

// The same list as app.py BLOCKED_TYPES: the page only uses it to say "refused" without fetching anything.
const BLOCKED_EXT = new Set(("exe com scr pif bat cmd ps1 psm1 psd1 ps1xml vb vbs vbe js jse wsf wsh wsc hta msi msp mst "
  + "msix msixbundle appx appxbundle lnk url scf cpl jar reg inf dll sys ocx drv application gadget chm iso img vhd vhdx "
  + "docm dotm xlsm xltm xlam xll pptm potm ppam ppsm sldm app command sh pkg dmg apk library-ms settingcontent-ms "
  + "search-ms appref-ms diagcab mshxml msc website jnlp sct ws psc1 msh pyw pyz rdp iqy slk mde accde ade adp mht "
  + "mhtml one xlsb cab wim").split(" "));
const PICTURE_EXT = /^(png|jpe?g|gif|webp|bmp)$/;

function isPicture(p) { return (p.type || "").startsWith("image/") ? PICTURE_EXT.test(fileExt(p.name)) || !fileExt(p.name) : PICTURE_EXT.test(fileExt(p.name)); }

function sizeText(n) {
  if (!n) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(n < 10 * 1024 * 1024 ? 1 : 0)} MB`;
}

const FILE_KINDS = [
  [/^pdf$/, "pdf"], [/^(docx?|rtf|odt|pages)$/, "doc"], [/^(xlsx?|csv|ods|numbers)$/, "xls"],
  [/^(pptx?|odp|key)$/, "ppt"], [/^(zip|rar|7z|tar|gz|tgz|bz2|xz)$/, "zip"], [/^(mp4|mov|m4v|avi|mkv|webm|wmv)$/, "vid"],
  [/^(mp3|wav|m4a|aac|flac|ogg)$/, "aud"], [/^(txt|md|log|json|xml|html?)$/, "txt"],
];
function fileIcon(name) {
  const ext = fileExt(name), kind = (FILE_KINDS.find(([re]) => re.test(ext)) || [null, "gen"])[1];
  const icon = document.createElement("span"); icon.className = "ficon " + kind;
  icon.textContent = (ext || "file").slice(0, 4).toUpperCase();
  return icon;
}

// The files of a mail: whole ones by index; an older mail server's by name (then only the first of a name).
function mailFiles(m) {
  if (m.whole) return m.files || [];
  return [...new Set(m.attachments || [])].map(name => ({ name, index: null, size: 0, type: "" }));
}

function renderAttachments(ctx, m, box) {
  if (box.dataset.loaded) return;
  const files = mailFiles(m);
  box.textContent = "";
  if (!files.length) return;
  box.dataset.loaded = "1";
  const pics = files.filter(p => isPicture(p) && !BLOCKED_EXT.has(fileExt(p.name)));
  const others = files.filter(p => !pics.includes(p));
  const total = files.reduce((n, p) => n + (p.size || 0), 0);
  const head = document.createElement("div"); head.className = "atthead";
  head.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M14.5 9.5 9 15a3.5 3.5 0 0 1-5-5l6.5-6.5a2.3 2.3 0 0 1 3.3 3.3L7.4 13.2a1.1 1.1 0 0 1-1.6-1.6L11.5 6"/></svg>';
  head.append(`${files.length} 个附件` + (total ? `（${sizeText(total)}）` : ""));
  box.append(head);
  if (pics.length) {
    const grid = document.createElement("div"); grid.className = "attpics";
    pics.forEach((p, i) => grid.append(pictureTile(ctx, m, pics, i)));
    box.append(grid);
  }
  if (others.length) {
    const list = document.createElement("div"); list.className = "attfiles";
    others.forEach(p => list.append(fileCard(ctx, m, p)));
    box.append(list);
  }
}

function pictureTile(ctx, m, pics, i) {
  const p = pics[i], name = safeName(p.name);
  const tile = document.createElement("button"); tile.type = "button"; tile.className = "attpic";
  tile.title = `${name}（点开预览，可下载、打印）`;
  const frame = document.createElement("span"); frame.className = "thumb loading";
  const cap = document.createElement("span"); cap.className = "cap";
  const nm = document.createElement("span"); nm.className = "nm"; nm.textContent = name;
  const sz = document.createElement("span"); sz.className = "sz"; sz.textContent = sizeText(p.size);
  cap.append(nm, sz);
  tile.append(frame, cap);
  partUrl(ctx, m, p).then(url => {
    const img = document.createElement("img"); img.src = url; img.alt = name;
    frame.classList.remove("loading"); frame.append(img);
  }).catch(e => {
    frame.classList.remove("loading"); frame.classList.add("failed");
    frame.textContent = e.blocked ? "已拦截" : "载入失败"; tile.title = `${name}：${e.message}`;
    if (e.blocked) tile.disabled = true;
  });
  tile.onclick = () => openPreview(ctx, m, pics, i);
  return tile;
}

function fileCard(ctx, m, p) {
  const name = safeName(p.name), blocked = BLOCKED_EXT.has(fileExt(p.name));
  const card = document.createElement("div"); card.className = "attfile" + (blocked ? " blocked" : "");
  const info = document.createElement("span"); info.className = "info";
  const nm = document.createElement("span"); nm.className = "nm"; nm.textContent = name; nm.title = name;
  const sz = document.createElement("span"); sz.className = "sz";
  sz.textContent = blocked ? "程序、脚本或带宏的文件，已拦截" : sizeText(p.size) || "";
  info.append(nm, sz);
  card.append(fileIcon(p.name), info);
  if (blocked) {
    card.title = "这类文件（程序、脚本、快捷方式、带宏的 Office、磁盘镜像）常被用来传病毒，不提供下载。确实需要的话请对方换成别的格式。";
    return card;
  }
  const dl = document.createElement("button"); dl.type = "button"; dl.className = "dl";
  dl.title = "保存到“下载”文件夹（会标记为来自互联网）";
  dl.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 3v10M5.5 8.5 10 13l4.5-4.5M4 16.5h12"/></svg>';
  const save = safe(() => saveFile(ctx, m, p, card, sz));
  dl.onclick = ev => { ev.stopPropagation(); save(); };
  card.onclick = save;
  card.tabIndex = 0;
  card.onkeydown = ev => { if (ev.key === "Enter") save(); };
  card.append(dl);
  return card;
}

async function saveFile(ctx, m, p, card, note) {
  if (card && card.classList.contains("busy")) return;
  const name = safeName(p.name);
  card && card.classList.add("busy");
  const was = note ? note.textContent : "";
  if (note) note.textContent = "正在下载…";
  try {
    const r = await post("/api/attachment/save", { mailbox: m.mailbox, email_id: m.email_id, name: p.name,
                                                   part: p.index ?? undefined });
    if (note) { note.textContent = `已保存到“下载”：${r.file}`; note.title = r.path; }
    toast(`已保存到“下载”文件夹：${r.file}`);
    return r;
  } catch (e) {
    if (note) note.textContent = was;
    if (e.data && e.data.blocked && card) { card.classList.add("blocked"); if (note) note.textContent = e.message; }
    throw new Error(`${name}：${e.message}`);
  } finally { card && card.classList.remove("busy"); }
}

// ---------------------------------------------------------------- picture preview: download, print, ← →
function openPreview(ctx, m, pics, start) {
  let wrap = $("#attPreview");
  if (!wrap) {
    wrap = document.createElement("div"); wrap.id = "attPreview"; wrap.setAttribute("role", "dialog"); wrap.setAttribute("aria-modal", "true");
    wrap.innerHTML = `<div class="pvbar"><span class="pvname"></span><span class="pvsize"></span><span class="pvpos"></span>
      <button type="button" data-a="download" title="保存到“下载”文件夹"><svg viewBox="0 0 20 20"><path d="M10 3v10M5.5 8.5 10 13l4.5-4.5M4 16.5h12"/></svg>下载</button>
      <button type="button" data-a="print" title="打印这张图片"><svg viewBox="0 0 20 20"><path d="M6 7V3h8v4M6 14H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1h12a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-2M6 11h8v6H6z"/></svg>打印</button>
      <button type="button" data-a="close" title="关闭（Esc）"><svg viewBox="0 0 20 20"><path d="M5 5l10 10M15 5 5 15"/></svg></button></div>
      <div class="pvstage"><button type="button" class="pvnav" data-a="prev" title="上一张（←）">‹</button><img alt=""><span class="pvmsg"></span>
      <button type="button" class="pvnav" data-a="next" title="下一张（→）">›</button></div>`;
    document.body.append(wrap);
    wrap.addEventListener("click", ev => {
      const a = ev.target.closest("[data-a]");
      if (!a && ev.target.classList.contains("pvstage")) return closePreview();
      if (!a) return;
      const s = wrap.state;
      if (a.dataset.a === "close") closePreview();
      else if (a.dataset.a === "prev") showPreview(s.i - 1);
      else if (a.dataset.a === "next") showPreview(s.i + 1);
      else if (a.dataset.a === "download") safe(saveFile)(s.ctx, s.m, s.pics[s.i]);
      else if (a.dataset.a === "print") safe(printPicture)(s.ctx, s.m, s.pics[s.i]);
    });
    document.addEventListener("keydown", ev => {
      if (wrap.hidden || !wrap.state) return;
      if (ev.key === "Escape") { ev.preventDefault(); closePreview(); }
      else if (ev.key === "ArrowLeft") showPreview(wrap.state.i - 1);
      else if (ev.key === "ArrowRight") showPreview(wrap.state.i + 1);
    });
  }
  wrap.setAttribute("aria-label", "图片预览");
  wrap.returnFocus = document.activeElement;
  wrap.state = { ctx, m, pics, i: start };
  wrap.hidden = false; document.body.classList.add("previewing");
  showPreview(start);
  wrap.querySelector('[data-a="close"]').focus();
}

function showPreview(i) {
  const wrap = $("#attPreview"), s = wrap.state;
  if (i < 0 || i >= s.pics.length) return;
  s.i = i;
  const p = s.pics[i], img = wrap.querySelector(".pvstage img"), msg = wrap.querySelector(".pvmsg");
  wrap.querySelector(".pvname").textContent = safeName(p.name);
  wrap.querySelector(".pvsize").textContent = sizeText(p.size);
  wrap.querySelector(".pvpos").textContent = s.pics.length > 1 ? `${i + 1} / ${s.pics.length}` : "";
  wrap.querySelector('[data-a="prev"]').hidden = i === 0;
  wrap.querySelector('[data-a="next"]').hidden = i === s.pics.length - 1;
  img.removeAttribute("src"); img.hidden = true; msg.textContent = "载入中…";
  partUrl(s.ctx, s.m, p).then(url => {
    if (s.i !== i || wrap.state !== s) return;
    img.src = url; img.alt = safeName(p.name); img.hidden = false; msg.textContent = "";
  }).catch(e => { if (s.i === i) msg.textContent = `载入失败：${e.message}`; });
}

function closePreview() {
  const wrap = $("#attPreview");
  if (wrap) {
    wrap.hidden = true; wrap.state = null;
    if (wrap.returnFocus && wrap.returnFocus.isConnected) wrap.returnFocus.focus({ preventScroll: true });
  }
  document.body.classList.remove("previewing");
}

async function printPicture(ctx, m, p) {
  const url = await partUrl(ctx, m, p);
  const f = document.createElement("iframe");
  f.className = "printframe"; f.setAttribute("aria-hidden", "true");
  const title = safeName(p.name).replace(/[<>&"]/g, "");
  f.srcdoc = `<!doctype html><html><head><meta charset="utf-8"><title>${title}</title><style>@page{margin:12mm}`
    + `html,body{margin:0;height:100%}body{display:flex;align-items:center;justify-content:center}`
    + `img{max-width:100%;max-height:100%;object-fit:contain}</style></head><body><img src="${url}"></body></html>`;
  f.onload = () => {
    const img = f.contentDocument && f.contentDocument.querySelector("img");
    const go = () => { f.contentWindow.focus(); f.contentWindow.print(); setTimeout(() => f.remove(), 60000); };
    if (!img || img.complete) go(); else { img.onload = go; img.onerror = () => { f.remove(); toast("图片载入失败，没能打印"); }; }
  };
  document.body.append(f);
}

// ---------------------------------------------------------------- 转发
// A form in the place of the reply box: the note is written freely (no playbook draft, no checks: the owner's own
// words), can be translated into the language picked, gets the signature when sent, and the original follows it
// as text. The files of the original go along unless unticked (our own signature's pictures never do).
const FORWARD_LANGS = () => (typeof LANGS !== "undefined" ? LANGS : [["English", "英语"]]).filter(([v]) => v !== "auto");

async function openForward(ctx, m) {
  if (st.current !== ctx) return;
  if (m.stub) {
    const card = [...ctx.view.querySelectorAll("details.msg")].find(c => c.msg === m);
    if (card) { card.open = true; await loadStub(ctx, card); }
    if (st.current !== ctx) return;
    if (m.stub) throw new Error("这封邮件还没载入，稍等再点转发");
  }
  if (ctx.forwarding && !closeForward(ctx)) return;
  const v = ctx.view, replybox = field(v, "replybox");
  const el = document.createElement("div"); el.className = "reply forward";
  el.innerHTML = `<h3>转发 <span class="note" data-f="fwdWhat"></span></h3>
    <div class="rcpt">
      <label>收件人</label><input type="text" data-f="fto" placeholder="多个用逗号隔开" autocomplete="off">
      <label>抄送</label><input type="text" data-f="fcc" placeholder="可以不填" autocomplete="off">
      <label>密送</label><input type="text" data-f="fbcc" placeholder="可以不填；其他收件人看不到密送的人" autocomplete="off">
      <label>主题</label><input type="text" data-f="fsubject" autocomplete="off">
    </div>
    <label class="fl">附言（想写什么就写什么，不经过手册和合规检查；发出时自动加上你的签名）</label>
    <textarea data-f="fnote" placeholder="比如：Hi, forwarding the stats Gustavo sent us. 也可以先用中文写，再点“翻译成”"></textarea>
    <div class="btns"><select data-f="flang" title="附言要翻译成的语言"></select>
      <button class="act" type="button" data-f="ftrans">翻译成这种语言</button><span class="note" data-f="ftransNote"></span></div>
    <div data-f="ffiles"></div>
    <details class="fquote"><summary>原邮件（附在附言下面一起发出）</summary><div class="body" data-f="fquote"></div></details>
    <div class="btns"><button class="act primary" type="button" data-f="fsend">发送</button>
      <button class="act" type="button" data-f="fcancel">取消</button><span class="note" data-f="fsendNote"></span></div>`;
  ctx.forwarding = { m, el };
  v.classList.add("forwarding");  // CSS hides the reply box; setTarget/restoreDraft may still set its hidden
  replybox.before(el);
  field(el, "fwdWhat").textContent = `${m.own ? "我方" : senderName(m.sender)} ${fmtDate(m.date)} 的邮件`;
  const subject = m.subject || "";
  field(el, "fsubject").value = /^\s*(fwd?|转发)\s*[:：]/i.test(subject) ? subject : `Fwd: ${subject}`;
  const lang = field(el, "flang");
  for (const [value, text] of FORWARD_LANGS()) lang.add(new Option(text, value));
  // the language of this mail, else the one the other side writes in (our own mails carry no translation)
  const langOf = x => x && x.translation && x.translation.language;
  const known = langOf(m) || langOf((ctx.msgs || []).slice().reverse().find(x => !x.own && langOf(x)));
  const match = FORWARD_LANGS().find(([, text]) => text === known);
  lang.value = match ? match[0] : "English";
  field(el, "fquote").textContent = forwardQuoteText(m);
  renderForwardFiles(el, m);
  field(el, "ftrans").onclick = safe(() => translateNote(ctx, el));
  field(el, "fcancel").onclick = () => closeForward(ctx);
  field(el, "fsend").onclick = safe(() => sendForward(ctx, el, m));
  el.scrollIntoView({ block: "start", behavior: "smooth" });
  field(el, "fto").focus({ preventScroll: true });
}

function forwardQuoteText(m) {
  const lines = ["---------- Forwarded message ---------", `From: ${m.sender || ""}`,
    `Date: ${(m.details && m.details.date) || fullDate(m.date)}`, `Subject: ${m.subject || ""}`,
    `To: ${((m.whole ? m.to : m.recipients) || []).join(", ")}`];
  if (m.whole && (m.cc || []).length) lines.push(`Cc: ${m.cc.join(", ")}`);
  return lines.join("\n") + "\n\n" + (m.body || "");
}

function renderForwardFiles(el, m) {
  const box = field(el, "ffiles"); box.textContent = "";
  // our own signature's pictures never go along: the note gets the signature anyway
  const ownSignature = p => /^signature-(name|banner)\.(png|jpe?g)$/i.test(p.name || "");
  const files = [...(m.whole ? m.files || [] : []),
    ...(m.whole ? (m.inline || []).filter(p => !ownSignature(p)).map(p => ({ ...p, picture: true })) : [])];
  if (!m.whole && (m.attachments || []).length) {
    const n = document.createElement("div"); n.className = "note";
    n.textContent = "这台电脑的邮件组件不是配套版本，原邮件的附件没法一起转发；重新运行安装命令后就可以";
    box.append(n); return;
  }
  if (!files.length) return;
  const label = document.createElement("label"); label.className = "fl"; label.textContent = "一起转发的附件（不要的取消勾选）";
  const list = document.createElement("div"); list.className = "fwdfiles";
  for (const p of files) {
    const blocked = BLOCKED_EXT.has(fileExt(p.name));
    const item = document.createElement("label"); item.className = "fwdfile" + (blocked ? " blocked" : "");
    const cb = document.createElement("input"); cb.type = "checkbox"; cb.value = p.index; cb.checked = !blocked; cb.disabled = blocked;
    const nm = document.createElement("span"); nm.className = "nm"; nm.textContent = safeName(p.name);
    const sz = document.createElement("span"); sz.className = "sz";
    sz.textContent = blocked ? "已拦截" : (p.picture ? "正文图片 · " : "") + sizeText(p.size);
    item.append(cb, fileIcon(p.name), nm, sz);
    list.append(item);
  }
  box.append(label, list);
}

async function translateNote(ctx, el) {
  const note = field(el, "fnote"), btn = field(el, "ftrans"), out = field(el, "ftransNote"), lang = field(el, "flang");
  if (!note.value.trim()) { out.className = "note err"; out.textContent = "先写好附言"; return; }
  btn.disabled = true; out.className = "note"; out.textContent = "翻译中…";
  try {
    const r = await post("/api/forward/translate", { text: note.value, language: lang.value });
    if (!el.isConnected) return;
    const before = note.value;
    note.value = r.text;
    out.textContent = `已翻译成${lang.options[lang.selectedIndex].text}，可以直接改`;
    const undo = document.createElement("button"); undo.type = "button"; undo.className = "act"; undo.textContent = "撤销翻译";
    undo.onclick = () => { note.value = before; out.textContent = ""; };
    out.append(" ", undo);
  } catch (e) { out.className = "note err"; out.textContent = e.message; }
  finally { btn.disabled = false; }
}

async function sendForward(ctx, el, m) {
  const val = f => field(el, f).value.trim();
  const out = field(el, "fsendNote"), btn = field(el, "fsend");
  const to = val("fto"), cc = val("fcc"), bcc = val("fbcc"), subject = val("fsubject"), note = field(el, "fnote").value;
  if (!to) { out.className = "note err"; out.textContent = "收件人要填"; return; }
  const parts = [...el.querySelectorAll(".fwdfile input:checked")].map(cb => Number(cb.value));
  const names = [...el.querySelectorAll(".fwdfile input:checked")].map(cb => cb.closest(".fwdfile").querySelector(".nm").textContent);
  const head = [`收件人：${to}`, cc && `抄送：${cc}`, bcc && `密送：${bcc}`, `主题：${subject}`,
    names.length && `附件：${names.join("、")}`].filter(Boolean);
  const text = note.trim() ? note.trim().slice(0, 300) : "（没有附言）";
  if (!confirm(`确认转发？发出后无法撤回。\n\n${head.join("\n")}\n\n${text}`)) return;
  btn.disabled = true; field(el, "fcancel").disabled = true;
  out.className = "note"; out.textContent = "发送中…";
  const f = ctx.forwarding;
  if (f) f.sending = true;
  try {
    const r = await post("/api/forward/send", { mailbox: m.mailbox, email_id: m.email_id, to, cc, bcc, subject, note, parts });
    out.textContent = `已转发给 ${[].concat(r.to).join("、")}` + (r.files ? `，带 ${r.files} 个附件` : "")
      + (r.warning ? `。${r.warning}。` : "，副本在“已发送”里。");
    toast("已转发");
    if (f) f.sent = true;
    field(el, "fcancel").disabled = false; field(el, "fcancel").textContent = "关闭";
  } catch (e) {
    out.className = "note err";
    if (e.data && e.data.uncertain) {
      out.textContent = `${e.message}。可能已经发出，先到“已发送”里确认，确实没有再重新转发`;
      if (f) f.sent = true;  // closing it loses nothing that could be sent again by accident
      field(el, "fcancel").disabled = false;
      return;  // the send button stays off: never twice by accident
    }
    out.textContent = e.message;
    btn.disabled = false; field(el, "fcancel").disabled = false;
  } finally { if (f) f.sending = false; }
}

// false when the form stays: a forward being sent (its outcome must be seen), or a note the owner does not want lost
function closeForward(ctx) {
  const f = ctx.forwarding;
  if (!f) return true;
  if (f.sending) { toast("转发正在发送，等它发完再操作"); return false; }
  if (!f.sent && field(f.el, "fnote").value.trim() && !confirm("关掉转发？写好的附言会丢掉。")) return false;
  f.el.remove();
  ctx.view.classList.remove("forwarding");
  ctx.forwarding = null;
  return true;
}

// ---------------------------------------------------------------- the list: pick several conversations
// The round avatar of a row turns into a check box on hover or once something is picked (the way Outlook does it);
// Ctrl/Shift-click picks too. What is picked survives the list being refreshed, not a change of folder or search.
// st.sel: the picked rows' thread keys; st.selLast: the last row picked, for Shift ranges
function picks() {
  if (!st.sel) { st.sel = new Set(); st.selLast = null; }
  return st.sel;
}

function rowLead(g, e, mailbox) {
  const lead = document.createElement("span"); lead.className = "lead";
  const who = mailbox === st.boxes.sent ? personParts((e.recipients || [])[0] || "") : personParts(e.sender);
  const av = document.createElement("span"); av.className = "avatar sm"; paintAvatar(av, who.name, who.addr);
  const cb = document.createElement("input"); cb.type = "checkbox"; cb.className = "pick"; cb.title = "选中这个会话（可多选）";
  cb.onclick = ev => { ev.stopPropagation(); pickRow(g, ev.shiftKey, cb.checked); };
  lead.append(av, cb);
  g.key = e.thread_key; g.pick = cb;
  if (picks().has(g.key)) { cb.checked = true; g.row.classList.add("picked"); }
  return lead;
}

function rowsInOrder() { return [...st.threads.values()].filter(g => g.row.isConnected); }

function pickRow(g, range, on = !picks().has(g.key)) {
  const set = (x, v) => { if (v) picks().add(x.key); else picks().delete(x.key); x.pick.checked = v; x.row.classList.toggle("picked", v); };
  if (range && st.selLast) {
    const rows = rowsInOrder(), a = rows.findIndex(x => x.key === st.selLast), b = rows.indexOf(g);
    if (a >= 0 && b >= 0) rows.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(x => set(x, on));
    else set(g, on);
  } else set(g, on);
  st.selLast = g.key;
  paintSelBar();
}

function clearPicks() {
  picks().clear(); st.selLast = null;
  for (const g of st.threads.values()) if (g.pick) { g.pick.checked = false; g.row.classList.remove("picked"); }
  paintSelBar();
}

function pickedGroups() { return rowsInOrder().filter(g => picks().has(g.key)); }

function paintSelBar() {
  setupPickBar();
  const listed = new Set(rowsInOrder().map(g => g.key));
  for (const key of [...picks()]) if (!listed.has(key)) picks().delete(key);
  const bar = $("#selBar"), picked = pickedGroups(), shown = rowsInOrder();
  document.body.classList.toggle("picking", picked.length > 0);
  const all = $("#pickAll");
  all.checked = shown.length > 0 && picked.length === shown.length;
  all.indeterminate = picked.length > 0 && picked.length < shown.length;
  bar.hidden = !picked.length;
  if (!picked.length) return;
  $("#selCount").textContent = `已选 ${picked.length} 个`;
  $("#selCount").title = `选中了 ${picked.length} 个会话`;
  const boxes = new Set(picked.flatMap(g => g.items.map(i => i.mailbox)));
  const trash = st.boxes.trash, junk = st.boxes.junk;
  $("#selDelete").hidden = boxes.has(trash);   // nothing is deleted for good from here
  $("#selJunk").hidden = !junk || !st.folders.names.includes(junk) || boxes.has(junk);
  $("#selNotJunk").hidden = !(boxes.size === 1 && boxes.has(junk));
  const flagged = picked.every(g => g.items.some(i => i.flagged));
  $("#selFlag").title = flagged ? "取消标记" : "标记，回头再处理";
  $("#selFlag").setAttribute("aria-label", $("#selFlag").title);
  $("#selFlag").classList.toggle("on", flagged);
  $("#selFlag").hidden = !picked.some(g => g.items.some(i => st.folders.flaggable.has(i.mailbox)));
  const sel = $("#selMove");
  while (sel.options.length > 1) sel.remove(1);
  for (const [f, depth] of folderOrder(st.folders.names.filter(n => fileable(n) && !HIDDEN_FOLDERS.has(n))))
    if (!(boxes.size === 1 && boxes.has(f))) sel.add(new Option("　".repeat(depth) + folderLabel(f), f));
}

// The picked conversations' mails, per folder: [mailbox, ids][]
function pickedByBox(filter = () => true) {
  const byBox = new Map();
  for (const g of pickedGroups()) for (const i of g.items) {
    if (!filter(i, g)) continue;
    if (!byBox.has(i.mailbox)) byBox.set(i.mailbox, []);
    byBox.get(i.mailbox).push(i.id);
  }
  return [...byBox];
}

async function movePicked(target) {
  const jobs = pickedByBox((i) => i.mailbox !== target && (fileable(i.mailbox) || i.mailbox === st.boxes.junk));
  if (!jobs.length) return;
  clearPicks();
  for (const [mailbox, ids] of jobs) await moveMails(mailbox, ids, target);
}

async function readPicked(unread) {
  const groups = pickedGroups();
  if (!groups.length) return;
  for (const [mailbox, ids] of pickedByBox()) await post("/api/read", { mailbox, email_ids: ids, unread, whole_thread: true });
  groups.forEach(g => g.row.classList.toggle("unread", unread));
  toast(`${groups.length} 个会话已标为${unread ? "未读" : "已读"}`);
  clearPicks();
  if (st.search) return;
  await loadList(false, "cached", true).catch(() => {});
}

async function flagPicked() {
  const groups = pickedGroups().filter(g => g.items.some(i => st.folders.flaggable.has(i.mailbox)));
  if (!groups.length) return;
  const on = !groups.every(g => g.items.some(i => i.flagged));
  // flag: the newest mail of each conversation, like the row's own flag; clear: every flagged mail of them
  const targets = groups.flatMap(g => on ? (g.items.some(i => i.flagged) ? [] : [g.items[0]]) : g.items.filter(i => i.flagged))
    .filter(i => st.folders.flaggable.has(i.mailbox));
  targets.forEach(i => { i.flagged = on; }); groups.forEach(paintRowFlag);
  try { await setFlags(targets, on); }
  catch (e) { (e.undo || targets).forEach(i => { i.flagged = !on; }); groups.forEach(paintRowFlag); throw e; }
  toast(`${groups.length} 个会话已${on ? "标记" : "取消标记"}`);
  clearPicks();
  if (st.mailbox === FLAGGED && !st.search) await loadFlagged(false, true);
}

function setupPickBar() {
  // the list bar: a select-all box in front, and the action bar over it while something is picked
  if ($("#selBar")) return;
  const bar = $(".listbar");
  const all = document.createElement("input"); all.type = "checkbox"; all.id = "pickAll"; all.title = "全选这里列出的会话";
  all.onclick = () => {
    const rows = rowsInOrder();
    if (all.checked) rows.forEach(g => { picks().add(g.key); g.pick.checked = true; g.row.classList.add("picked"); });
    else clearPicks();
    paintSelBar();
  };
  bar.prepend(all);
  const sel = document.createElement("div"); sel.id = "selBar"; sel.hidden = true;
  const icon = path => `<svg viewBox="0 0 20 20" aria-hidden="true">${path}</svg>`;
  sel.innerHTML = `<span id="selCount"></span>
    <button type="button" class="sb" id="selRead" title="标为已读" aria-label="标为已读">${icon('<path d="M3 8.5 10 4l7 4.5V16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/><path d="m3 8.5 7 4.5 7-4.5"/>')}</button>
    <button type="button" class="sb" id="selUnread" title="标为未读" aria-label="标为未读">${icon('<rect x="3" y="5" width="14" height="11" rx="1"/><path d="m3 6 7 5 7-5"/>')}</button>
    <button type="button" class="sb" id="selFlag">${icon(FOLDER_ICONS.flagged)}</button>
    <button type="button" class="sb" id="selJunk" title="放进垃圾邮件" aria-label="放进垃圾邮件">${icon(FOLDER_ICONS.junk)}</button>
    <button type="button" class="sb" id="selNotJunk" title="不是垃圾邮件，放回收件箱" aria-label="放回收件箱">${icon(FOLDER_ICONS.inbox)}</button>
    <button type="button" class="sb danger" id="selDelete" title="删除（移到“已删除”，需要的话还能从那里找回来）" aria-label="删除">${icon(FOLDER_ICONS.trash)}</button>
    <span class="sb movewrap" title="移动到别的文件夹">${icon('<path d="M2.5 15.5v-10a1 1 0 0 1 1-1h4l1.5 2h7a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1h-12.5a1 1 0 0 1-1-1z"/><path d="M8 11h6M11.5 8.5 14 11l-2.5 2.5"/>')}<select id="selMove" aria-label="移动到别的文件夹"><option value="">移动到…</option></select></span>
    <button type="button" class="sb x" id="selClear" title="取消选择（Esc）" aria-label="取消选择">${icon('<path d="M5 5l10 10M15 5 5 15"/>')}</button>`;
  bar.append(sel);
  $("#selRead").onclick = safe(() => readPicked(false));
  $("#selUnread").onclick = safe(() => readPicked(true));
  $("#selFlag").onclick = safe(flagPicked);
  $("#selMove").onchange = safe(async () => { const to = $("#selMove").value; $("#selMove").value = ""; if (to) await movePicked(to); });
  $("#selJunk").onclick = safe(() => movePicked(st.boxes.junk));
  $("#selNotJunk").onclick = safe(() => movePicked("INBOX"));
  $("#selDelete").onclick = safe(() => {
    const n = pickedGroups().length;
    if (n > 1 && !confirm(`把选中的 ${n} 个会话移到“已删除”？`)) return;
    return movePicked(st.boxes.trash);
  });
  $("#selClear").onclick = clearPicks;
  document.addEventListener("keydown", ev => {
    if (ev.key === "Escape" && picks().size && !(ev.target.closest && ev.target.closest("input:not([type=checkbox]), textarea, select, dialog"))
        && !($("#attPreview") && !$("#attPreview").hidden)) clearPicks();
  });
}

// ---------------------------------------------------------------- folder icons (system folders only)
const FOLDER_ICONS = {
  inbox: '<path d="M3 11.5 5 4.5h10l2 7v4a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/><path d="M3 11.5h4l1 2h4l1-2h4"/>',
  flagged: '<path d="M5 17.5V3.5M5 4h10l-2 3.5 2 3.5H5"/>',
  sent: '<path d="M3 9.5 17 3l-4.5 14-3-5.5z"/><path d="M9.5 11.5 17 3"/>',
  drafts: '<path d="M4 16l.6-3.2L13 4.4a1.6 1.6 0 0 1 2.3 0l.3.3a1.6 1.6 0 0 1 0 2.3L7.2 15.4z"/><path d="M12 5.5l2.5 2.5"/>',
  junk: '<circle cx="10" cy="10" r="7"/><path d="M5.1 5.1l9.8 9.8"/>',
  trash: '<path d="M4 6h12M8 6V4h4v2M5.5 6l.8 10.5a1 1 0 0 0 1 .9h5.4a1 1 0 0 0 1-.9L14.5 6M8.5 9v5M11.5 9v5"/>',
};

function folderIconKind(f) {
  if (f === "INBOX") return "inbox";
  if (f === FLAGGED) return "flagged";
  const b = st.boxes || {};
  return f === b.sent ? "sent" : f === b.drafts ? "drafts" : f === b.junk ? "junk" : f === b.trash ? "trash" : "";
}

function folderIcon(f) {
  const kind = folderIconKind(f);
  const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  icon.setAttribute("viewBox", "0 0 20 20"); icon.setAttribute("aria-hidden", "true");
  icon.classList.add("ico");
  if (kind) icon.innerHTML = FOLDER_ICONS[kind];
  else icon.classList.add("blank");  // the owner's folders have no icon; their names line up with the others
  return icon;
}
