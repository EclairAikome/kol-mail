"""A received mail's HTML made safe to show in the reader, the way a mail program shows it.

The page puts the result into an <iframe sandbox> without scripts and with its own Content-Security-Policy (no
script, no remote anything unless the owner asks for the mail's outside pictures), so this is the second wall, not
the only one: what is kept is an allowlist of tags and attributes. Everything else goes: scripts, frames, forms,
objects, SVG and MathML (with their contents), event handlers, javascript:/vbscript:/data: links, CSS expressions.

Pictures: an <img> keeps no src that loads by itself: cid:x becomes data-cid="x" (the page puts in the mail's own
file) and an http(s) picture becomes data-src (put back when the owner asks; CSS backgrounds from the web stay
blocked by the frame's policy until then). data:image stays. remote_images() says whether there is anything to ask
for, cids() which of the mail's files the HTML shows.
Links open outside the reader (target=_blank, no referrer)."""

from __future__ import annotations

# Bump whenever sanitize() changes what it keeps or removes: mails kept on disk (mailstore.py) sanitized by an older
# version are then read again instead of being shown as they were stored.
SANITIZER_VERSION = 1

import html
import re
from html.parser import HTMLParser

DROP_WITH_CONTENT = {"script", "noscript", "iframe", "frame", "frameset", "object", "embed", "applet", "svg", "math",
                     "template", "title", "select", "textarea", "button", "audio", "video", "canvas"}
DROP_TAG_ONLY = {"html", "head", "body", "meta", "link", "base", "form", "input", "option", "label", "fieldset",
                 "legend", "o:p", "xml"}
ALLOWED = {"a", "abbr", "address", "b", "bdi", "bdo", "big", "blockquote", "br", "caption", "center", "cite", "code",
           "col", "colgroup", "dd", "del", "dfn", "div", "dl", "dt", "em", "font", "h1", "h2", "h3", "h4", "h5", "h6",
           "hr", "i", "img", "ins", "kbd", "li", "mark", "ol", "p", "pre", "q", "s", "samp", "small", "span", "strike",
           "strong", "style", "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "tt", "u", "ul",
           "var", "wbr", "figure", "figcaption", "section", "article", "header", "footer", "main", "nav", "aside",
           "picture", "source"}
VOID = {"br", "hr", "img", "col", "wbr", "source"}
COMMON_ATTRS = {"style", "class", "id", "align", "valign", "width", "height", "bgcolor", "color", "border", "dir",
                "lang", "title", "face", "size", "cellpadding", "cellspacing", "colspan", "rowspan", "nowrap", "span",
                "start", "type", "reversed", "cite", "datetime", "summary", "role", "aria-label", "aria-hidden",
                "hspace", "vspace", "frame", "rules", "headers", "scope", "abbr", "axis", "char", "charoff", "clear",
                "background"}
TAG_ATTRS = {"a": {"href", "name", "target", "rel"}, "img": {"src", "alt", "data-cid", "data-src"}, "source": {"srcset", "media"},
             "font": set(), "td": set(), "th": set(), "table": set()}
URL_ATTRS = {"href", "src", "background", "srcset", "cite"}
LINK_SCHEMES = ("http:", "https:", "mailto:", "tel:")
PICTURE_SCHEMES = ("cid:", "http:", "https:")
DATA_IMAGE = re.compile(r"data:image/(png|jpe?g|gif|webp|bmp);base64,[A-Za-z0-9+/=\s]+\Z", re.I)
CSS_BAD = re.compile(r"expression\s*\(|javascript\s*:|vbscript\s*:|-moz-binding|behavior\s*:|@import|"
                     r"url\s*\(\s*['\"]?\s*(?!(https?:|cid:|data:image/))", re.I)
CSS_MAX = 100_000  # characters of one style attribute or <style> block; a bigger one is dropped
REMOTE = re.compile(r"""(?:data-src|background|srcset)\s*=\s*["']?\s*https?:|url\(\s*['"]?\s*https?:""", re.I)
MAX_DEPTH = 400
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean_url(value: str, picture: bool) -> str | None:
    raw = CONTROL.sub("", html.unescape(value or "")).strip()
    squeezed = re.sub(r"\s+", "", raw).lower()
    if picture and DATA_IMAGE.match(raw):
        return raw
    if squeezed.startswith(PICTURE_SCHEMES if picture else LINK_SCHEMES):
        return raw
    if not picture and (squeezed.startswith("#") or ":" not in squeezed.split("/")[0]):
        return raw  # an anchor or a relative link: harmless (it leads nowhere in the reader)
    return None


def _strip_comments(text: str) -> str:
    """CSS without its /* */ comments, in one pass (a regex took minutes on "/*a/*a/*a..."); an unclosed one ends
    the text, as it does for a browser."""
    out, i = [], 0
    while True:
        start = text.find("/*", i)
        if start < 0:
            out.append(text[i:])
            return "".join(out)
        out.append(text[i:start])
        end = text.find("*/", start + 2)
        if end < 0:
            return "".join(out)
        i = end + 2


def _clean_css(value: str) -> str | None:
    if len(value or "") > CSS_MAX:
        return None
    text = _strip_comments(CONTROL.sub("", html.unescape(value or "")))
    text = re.sub(r"\\[0-9a-fA-F]{1,6}\s?|\\", "", text)  # CSS escapes would hide "expression" from the check
    return None if CSS_BAD.search(text) else text


def _clean_srcset(value: str) -> str | None:
    kept = []
    for item in (value or "").split(","):
        bits = item.strip().split()
        if bits and _clean_url(bits[0], True):
            kept.append(" ".join(bits))
    return ", ".join(kept) or None


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out: list[str] = []
        self.skip = 0          # inside a dropped element (its content goes too)
        self.skip_tag: list[str] = []
        self.open: list[str] = []
        self.in_style = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.skip:
            if tag == self.skip_tag[-1] and tag not in VOID:
                self.skip += 1
            return
        if tag in DROP_WITH_CONTENT:
            if tag not in VOID:
                self.skip, self.skip_tag = 1, [tag]
            return
        if tag not in ALLOWED or len(self.open) > MAX_DEPTH:
            return
        kept = []
        for name, value in attrs:
            name = (name or "").lower()
            if name.startswith("on") or (name not in COMMON_ATTRS and name not in TAG_ATTRS.get(tag, set())):
                continue
            value = value or ""
            if name == "style":
                value = _clean_css(value)
            elif name == "srcset":
                value = _clean_srcset(value)
            elif name in URL_ATTRS:
                value = _clean_url(value, picture=name != "href" and name != "cite")
            elif name == "data-src":  # our own output sanitized again: a web picture only
                value = _clean_url(value, picture=True)
                value = value if value and value.lower().startswith(("http:", "https:")) else None
            if value is None or name in ("target", "rel"):
                continue
            if tag == "img" and name == "src":
                # nothing loads by itself: the page puts the mail's own picture in (data-cid) or the web picture
                # once the owner asks (data-src)
                low = re.sub(r"\s+", "", value).lower()
                if low.startswith("cid:"):
                    name, value = "data-cid", value.strip()[4:]
                elif low.startswith(("http:", "https:")):
                    name = "data-src"
            kept.append(f' {name}="{html.escape(value, quote=True)}"')
        if tag == "a":
            kept.append(' target="_blank" rel="noopener noreferrer"')
        self.out.append(f"<{tag}{''.join(kept)}>")
        if tag == "style":
            self.in_style = True
        if tag not in VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        tag = tag.lower()
        if tag not in VOID and self.open and self.open[-1] == tag and not self.skip:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.skip:
            if tag == self.skip_tag[-1]:
                self.skip -= 1
            return
        if tag not in self.open:
            return
        while self.open:
            last = self.open.pop()
            self.out.append(f"</{last}>")
            if last == "style":
                self.in_style = False
            if last == tag:
                break

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_style:
            css = _clean_css(data)
            self.out.append(html.escape(css, quote=False).replace("&gt;", ">") if css is not None else "")
        else:
            self.out.append(html.escape(data, quote=False))

    def handle_entityref(self, name):
        if not self.skip:
            self.out.append(f"&{name};" if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,31}", name) else "")

    def handle_charref(self, name):
        if not self.skip:
            self.out.append(f"&#{name};" if re.fullmatch(r"x[0-9a-fA-F]{1,6}|[0-9]{1,7}", name) else "")

    def handle_comment(self, data):
        pass  # conditional comments (Outlook's <!--[if mso]>) included

    def handle_decl(self, decl):
        pass

    def unknown_decl(self, data):
        pass

    def handle_pi(self, data):
        pass


def sanitize(markup: str) -> str:
    """The mail's HTML with only what is safe to show kept; "" when nothing is left."""
    if not markup or not markup.strip():
        return ""
    cleaner = _Cleaner()
    try:
        cleaner.feed(markup)
        cleaner.close()
    except Exception:  # noqa: BLE001  html.parser is lenient; anything it chokes on is shown as text instead
        return ""
    while cleaner.open:
        cleaner.out.append(f"</{cleaner.open.pop()}>")
    return "".join(cleaner.out).strip()


def remote_images(markup: str) -> bool:
    """Whether the (sanitized) HTML would load pictures from the internet once allowed."""
    return bool(REMOTE.search(markup or ""))


def cids(markup: str) -> set[str]:
    """The Content-IDs the HTML shows, lower-case (cid: URLs are compared without case, RFC 2392)."""
    from urllib.parse import unquote
    found = re.findall(r'data-cid="([^"]*)"', markup or "") + re.findall(r"cid:([^\"'\s)>]+)", markup or "", re.I)
    return {unquote(html.unescape(m)).strip("<> ").lower() for m in found}
