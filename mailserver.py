"""mcp-email-server, run with one change to how it builds a mail: replies that carry pictures in their signature.

KOL Mail sends HTML replies whose signature shows a banner and a handwritten name (signature.py). mcp-email-server
1.13.1 only attaches files, so a picture would arrive as an attachment the HTML cannot show. Started as
`python mailserver.py stdio` instead of `mcp-email-server stdio` (app.mail_params), this module patches
EmailClient._create_message_with_attachments before the server starts:
- attachments named kolmail-inline-<name>.<ext> become inline parts with Content-ID <name@kolmail>, which the HTML
  shows as <img src="cid:name@kolmail"> (the signature's name and banner, and body<N>: a picture inside the text);
- an HTML body that starts with <!--kolmail-text:<base64>--> gets that text as its plain-text alternative.
The mail is then multipart/mixed( multipart/related( multipart/alternative(text, html), pictures ), attachments ),
the layout mail programs expect for a signature with pictures. Everything else (plain mails, forwards, the copy in
Sent, which is built by the same function) stays exactly as mcp-email-server makes it.

create_mailbox gets a second way to learn the hierarchy delimiter, which Alibaba Mail needs (see create_mailbox).

It also adds two tools mcp-email-server lacks, for the folder menu (app.py): kolmail_rename_mailbox (also moves a
folder under another one) and kolmail_delete_mailbox, which deletes an EMPTY folder without subfolders only (KOL Mail
moves the mails to Deleted Items first, so nothing is lost on the way). Both need the "organize" permission, like
create_mailbox, and go through the server's own account and permission checks.

Only for the pinned mcp-email-server version (requirements.txt): with another one the patch is left out, KOL Mail
sees that in its startup check (supported()) and sends plain text as before."""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextvars
import mimetypes
import os
import re
import sys
import time
from email.message import Message
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

INLINE_PREFIX = "kolmail-inline-"
SHOWN_PREFIX = "signature-"  # the file name a signature picture carries in the mail (KOL Mail hides it in Sent)
BODY_PICTURE = re.compile(r"body([0-9]{1,2})")  # an inline file kolmail-inline-body<N>.<ext>: a picture inside the text
CID_DOMAIN = "kolmail"
TEXT_MARK = re.compile(r"\A<!--kolmail-text:([A-Za-z0-9+/=]*)-->")
PINNED = "1.13.1"


def is_signature_picture(name) -> bool:
    """An attachment name that is one of our own signature pictures, not a file the owner attached."""
    return isinstance(name, str) and bool(re.fullmatch(re.escape(SHOWN_PREFIX) + r"(name|banner)\.(png|jpe?g)", name,
                                                       re.IGNORECASE))


def cid(name: str) -> str:
    """The Content-ID the HTML refers to for an inline file named kolmail-inline-<name>.<ext>."""
    return f"{name}@{CID_DOMAIN}"


def inline_name(path: str | Path) -> str | None:
    stem, name = Path(path).stem, Path(path).name
    return stem[len(INLINE_PREFIX):] if name.startswith(INLINE_PREFIX) and stem[len(INLINE_PREFIX):] else None


def text_mark(text: str) -> str:
    """The comment that carries the plain-text version in front of an HTML body."""
    return "<!--kolmail-text:" + base64.b64encode(text.encode("utf-8")).decode("ascii") + "-->"


def split_body(html: str) -> tuple[str, str | None]:
    """(the HTML without the mark, the plain text it carried or None)."""
    m = TEXT_MARK.match(html or "")
    if not m:
        return html, None
    try:
        text = base64.b64decode(m.group(1), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return html[m.end():], None
    return html[m.end():], text


def build(client, body: str, html: bool, attachments: list[str] | None, extra_parts: list[Message] | None,
          original, html_to_text) -> MIMEMultipart:
    """EmailClient._create_message_with_attachments with inline pictures and a plain-text alternative."""
    inline = [p for p in attachments or [] if inline_name(p)]
    if not html or not inline:  # its text part comes from text_part, which makes a marked one an alternative
        return original(client, body, html, attachments, extra_parts)
    files = [p for p in attachments or [] if not inline_name(p)]
    markup, text = split_body(body)
    alternative = MIMEMultipart("alternative")
    alternative.attach(MIMEText(text if text is not None else html_to_text(markup), "plain", "utf-8"))
    alternative.attach(MIMEText(markup, "html", "utf-8"))
    related = MIMEMultipart("related", type="multipart/alternative")  # RFC 2387: the type of its root part
    related.attach(alternative)
    total = 0
    for file_path in inline:
        path = client._validate_attachment(file_path)
        data = client._read_attachment(path)
        total += len(data)
        client._validate_total_attachment_bytes(total)
        subtype = path.suffix.lower().lstrip(".").replace("jpg", "jpeg") or "png"
        name = inline_name(path)
        in_text = BODY_PICTURE.fullmatch(name)  # a picture the owner put into the text: it is shown as image<N>
        shown = f"image{in_text.group(1)}{path.suffix.lower()}" if in_text else f"{SHOWN_PREFIX}{name}{path.suffix.lower()}"
        # The headers Gmail itself writes for a picture in a mail: Gmail on the web shows a part without a file
        # name as an attachment called inline.txt and leaves the picture blank (seen 2026-10-27).
        part = MIMEImage(data, _subtype=subtype, name=shown)
        part.add_header("Content-Disposition", "inline", filename=shown)
        part.add_header("Content-ID", f"<{cid(name)}>")
        part.add_header("X-Attachment-Id", cid(name))
        related.attach(part)
    if not files and not extra_parts:
        return related
    mixed = MIMEMultipart("mixed")
    mixed.attach(related)
    rest: MIMEBase | MIMEMultipart = original(client, "", False, files, extra_parts)
    for part in rest.get_payload()[1:]:  # mcp-email-server's own attachment parts, after its empty text part
        mixed.attach(part)
    if rest["Content-Transfer-Encoding"]:
        mixed["Content-Transfer-Encoding"] = rest["Content-Transfer-Encoding"]
    return mixed


def patch() -> bool:
    """Patch the installed mcp-email-server; False (nothing changed) when it is not the version this was made for."""
    import importlib.metadata

    from mcp_email_server.emails import classic

    if not supported():
        return False
    original = classic.EmailClient._create_message_with_attachments
    if getattr(original, "kolmail", False):
        return True

    def create(self, body, html, attachments, extra_parts=None):
        return build(self, body, html, attachments, extra_parts, original, classic._html_to_text)

    create.kolmail = True
    classic.EmailClient._create_message_with_attachments = create
    classic.MIMEText = text_part  # compose_message builds a mail without attachments from it directly

    async def make_folder(self, mailbox):
        return await create_mailbox(classic, self, mailbox)
    classic.EmailClient.create_mailbox = make_folder
    try:
        add_folder_tools()
    except Exception as e:  # noqa: BLE001  sending and reading must work without them (the folder menu then fails)
        print(f"kol-mail: folder tools not added: {e!r}", file=sys.stderr)
    try:
        patch_search(classic)
    except Exception as e:  # noqa: BLE001  sending must work without it (searching by sender then fails on Alibaba)
        print(f"kol-mail: header search fallback not added: {e!r}", file=sys.stderr)
    try:
        patch_whole_mail(classic)
    except Exception as e:  # noqa: BLE001  reading must work without it (the reader then shows the text only)
        print(f"kol-mail: whole-mail reading not added: {e!r}", file=sys.stderr)
    return True


# ---------------------------------------------------------------- searching a server without text search

# Alibaba Mail (imap.us.alibabacloud.com) answers every UID SEARCH with FROM,
# TO, SUBJECT, TEXT or BODY in it with "BAD invalid command or parameters", and HEADER <field> with an empty OK. Date
# and flag searches work. So a search by sender, recipient or subject (list_emails_metadata from_address, to_address,
# subject, text; KOL Mail's search box) failed there as "provider_failure". When the server says BAD to such a
# search, it runs again without those keys and the headers of what it finds are matched here instead, the way IMAP
# would: a case-insensitive substring of the decoded, unfolded From, To, Subject. TEXT is matched against From, To,
# Cc and Subject only (not the body). Searches that also carry BODY, HEADER, KEYWORD, OR or NOT cannot be answered
# from these headers and keep the server's refusal. A server that does text search (Gmail...) never gets here.
HEADER_KEYS = {"FROM": ("from",), "TO": ("to",), "SUBJECT": ("subject",), "TEXT": ("from", "to", "cc", "subject")}
# Search keys that take one value (RFC 3501): the value must not be read as a key. Those that make the search
# unanswerable from headers are refused outright.
VALUE_KEYS = {"BCC", "BEFORE", "CC", "LARGER", "ON", "SENTBEFORE", "SENTON", "SENTSINCE", "SINCE", "SMALLER", "UID"}
UNANSWERABLE = {"BODY", "HEADER", "KEYWORD", "UNKEYWORD", "OR", "NOT"}
SEARCH_FETCH_CHUNK = 200
text_search_refused: set[str] = set()  # hosts whose text search was refused and answered by the fallback


def _search_value(token) -> str | None:
    """The text of one search value token: an atom, a quoted string, or a UTF-8 literal (classic._ImapSearchLiteral)."""
    data = getattr(token, "data", None)
    if isinstance(data, bytes):
        return data.decode("utf-8", "replace")
    if not isinstance(token, str):
        return None
    if len(token) >= 2 and token[0] == token[-1] == '"':
        return re.sub(r"\\(.)", r"\1", token[1:-1])
    return token


def split_header_keys(criteria) -> tuple[list, list[tuple[str, str]]] | None:
    """(the criteria without FROM/TO/SUBJECT/TEXT and their values, those keys with their text), or None when the
    search cannot be answered from headers: no such key, or a key from UNANSWERABLE. Tokens are read key by key, so
    a value that happens to be "not" or "to" (SUBJECT not) is a value, not a key."""
    rest, keys, items, i = [], [], list(criteria), 0
    while i < len(items):
        token = items[i]
        key = token.upper() if isinstance(token, str) else None
        if key in UNANSWERABLE:
            return None
        if key in HEADER_KEYS:
            value = _search_value(items[i + 1]) if i + 1 < len(items) else None
            if value is None:
                return None
            keys.append((key, value))
            i += 2
            continue
        width = 2 if key in VALUE_KEYS else 1
        rest += items[i:i + width]
        i += width
    return (rest, keys) if keys else None


def _plain(text: str) -> str:
    """Folded lines joined and runs of white space made one space, for comparing."""
    return re.sub(r"\s+", " ", text).strip().casefold()


def header_match(headers, keys: list[tuple[str, str]]) -> bool:
    """IMAP's own rule for FROM/TO/SUBJECT: every key's text is a substring of its field, ignoring case. headers come
    from email.policy.default, which decodes encoded words and raw UTF-8 and unfolds long lines."""
    for key, text in keys:
        wanted = _plain(text)
        fields = [_plain(str(v)) for name in HEADER_KEYS[key] for v in (headers.get_all(name) or [])]
        if not any(wanted in f for f in fields):
            return False
    return True


def parse_headers(raw: bytes):
    import email.policy
    from email.parser import BytesHeaderParser
    try:
        return BytesHeaderParser(policy=email.policy.default).parsebytes(raw)
    except Exception:  # noqa: BLE001  a header the modern parser rejects: the lenient one still gives its text
        return BytesHeaderParser().parsebytes(raw)


def _fetched_headers(data) -> dict[str, bytes]:
    """{uid: raw header block} from one UID FETCH answer (aioimaplib: the line with UID, then the literal; some
    servers put the UID after the literal)."""
    found: dict[str, bytes] = {}
    for i, item in enumerate(data):
        if not isinstance(item, bytes | bytearray) or i + 1 >= len(data) or not isinstance(data[i + 1], bytearray):
            continue
        if b"FETCH" not in item:
            continue
        uid = re.search(rb"UID (\d+)", item)
        if not uid and i + 2 < len(data) and isinstance(data[i + 2], bytes | bytearray):
            uid = re.search(rb"UID (\d+)", data[i + 2])
        if uid:
            found[uid.group(1).decode()] = bytes(data[i + 1])
    return found


async def header_search(classic, original, imap, criteria, keys):
    """The fallback: search without the header keys, then keep the mails whose headers match them. Every candidate
    is read (the server's own search caps candidates at classic.MAX_METADATA_CANDIDATES); a FETCH that leaves one
    out raises, as the library does for missing metadata, instead of returning fewer matches."""
    response = await original(imap, criteria or ["ALL"])
    if classic._imap_status(response) != "OK":
        return response
    uids = sorted(classic._normalize_search_uids(response[1]), key=int)
    kept = []
    for start in range(0, len(uids), SEARCH_FETCH_CHUNK):
        chunk = uids[start:start + SEARCH_FETCH_CHUNK]
        fetched = await imap.uid("fetch", ",".join(chunk), "BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT)]")
        classic._raise_for_imap_command_failure(fetched, f"FETCH headers for {len(chunk)} UIDs")
        found = _fetched_headers(fetched[1])
        missing = set(chunk) - set(found)
        if missing:
            raise classic.MetadataProviderObservationError(
                f"Provider returned incomplete header metadata for {len(missing)} UIDs")
        kept += [uid for uid in chunk if header_match(parse_headers(found[uid]), keys)]
    return classic.aioimaplib.Response("OK", [" ".join(kept).encode("ascii"), b"SEARCH completed"])


def patch_search(classic) -> None:
    original = classic._uid_search
    if getattr(original, "kolmail", False):
        return

    async def search(imap, criteria):
        split = split_header_keys(criteria)
        host = str(getattr(imap, "host", "") or "")
        if split and host and host in text_search_refused:
            return await header_search(classic, original, imap, *split)
        response = await original(imap, criteria)
        status = classic._imap_status(response)
        if split and status in ("BAD", "NO"):
            answer = await header_search(classic, original, imap, *split)
            # Only a BAD that the same search without the header keys got past counts as "no text search here". A
            # BAD for another reason (a date) fails the fallback too, and a NO (busy, or a charset the server did not
            # take) is answered this once but marks nothing. Nor does a BAD for a search with non-ASCII text: a
            # server that only stumbles over the UTF-8 literal (a Chinese subject) still searches English text and
            # bodies itself, and marking it would answer every later TEXT search from the headers alone.
            if host and status == "BAD" and classic._imap_status(answer) == "OK" \
                    and all(text.isascii() for _, text in split[1]):
                text_search_refused.add(host)
            return answer if classic._imap_status(answer) == "OK" else response
        return response

    search.kolmail = True
    classic._uid_search = search


# ---------------------------------------------------------------- renaming and deleting folders

FOLDER_TIMEOUT = 120  # seconds for one rename or delete, login included
# The count in the attribute list that ends a STATUS line: * STATUS "name" (MESSAGES 3). Never inside the name,
# which a folder called "x (MESSAGES 0)" would otherwise answer for.
STATUS_ITEMS = re.compile(rb"\(([^()]*)\)\s*$")
MESSAGES = re.compile(rb"\bMESSAGES\s+(\d+)", re.IGNORECASE)


async def _folders(classic, imap) -> list:
    response = await imap.list('""', '"*"')
    classic._raise_for_imap_error(response, "LIST mailboxes")
    return classic._parse_list_responses(response[1])


def _selectable(info) -> bool:
    return not any(f.casefold() in ("\\noselect", "\\nonexistent") for f in info.flags)


def _same(a: str, b: str) -> bool:
    return a == b or a.casefold() == "inbox" == b.casefold()


async def create_mailbox(classic, client, mailbox: str) -> str:
    """EmailClient.create_mailbox as 1.13.1 has it, except where it learns the hierarchy delimiter: it asks
    LIST "<new name>" "", which Alibaba Mail answers with nothing for a folder that does not exist yet, and the
    folder was never made (seen 2026-11-02). Then the root is asked, LIST "" "", as RFC 3501 6.3.8 allows."""
    imap = await client._connect_imap()
    try:
        await classic._imap_login(imap, client.email_server.user_name, client.email_server.password.get_secret_value())
        await classic._send_imap_id(imap)
        quoted = classic._quote_mailbox(mailbox)
        roots = []
        for reference in (quoted, '""'):
            hierarchy = await imap.list(reference, '""')
            classic._raise_for_imap_error(hierarchy, "LIST mailbox hierarchy before CREATE")
            roots = classic._parse_list_responses(hierarchy[1])
            if len(roots) == 1:
                break
        if len(roots) != 1:
            raise RuntimeError("LIST mailbox hierarchy returned no unique delimiter")
        delimiter = roots[0].delimiter
        if delimiter and mailbox.endswith(delimiter):
            raise ValueError("mailbox must not end with the server's hierarchy delimiter")
        response = await imap.list('""', quoted)
        classic._raise_for_imap_error(response, "LIST mailbox before CREATE")
        if any(_selectable(f) and _same(f.name, mailbox) for f in classic._parse_list_responses(response[1])):
            return "already_exists"
        client._check_mutation_authority()
        try:
            created = await imap.create(quoted)
        except Exception:  # noqa: BLE001  the CREATE may have reached the server: never replayed
            return "unknown"
        status = classic._imap_effect_status(created)
        if status == "succeeded":
            return "created"
        if status == "failed":
            if classic._has_already_exists_code(created):
                return "already_exists"
            raise RuntimeError(f"CREATE mailbox failed ({classic._imap_status(created)})")
        return "unknown"
    finally:
        await classic._best_effort_imap_logout(imap)


async def rename_mailbox(classic, client, old: str, new: str) -> str:
    """renamed, missing (no such folder), exists (the new name is taken) or unknown (the answer was lost)."""
    imap = await client._connect_imap()
    try:
        await classic._imap_login(imap, client.email_server.user_name, client.email_server.password.get_secret_value())
        await classic._send_imap_id(imap)
        folders = await _folders(classic, imap)
        if not any(_same(f.name, old) and _selectable(f) for f in folders):
            return "missing"
        if any(_same(f.name, new) for f in folders):
            return "exists"
        client._check_mutation_authority()
        try:
            response = await imap.rename(classic._quote_mailbox(old), classic._quote_mailbox(new))
        except Exception:  # noqa: BLE001  the RENAME may have reached the server: never replayed
            return "unknown"
        status = classic._imap_effect_status(response)
        if status == "failed":
            raise RuntimeError(f"RENAME mailbox failed ({classic._imap_status(response)})")
        return "renamed" if status == "succeeded" else "unknown"
    finally:
        await classic._best_effort_imap_logout(imap)


async def delete_mailbox(classic, client, name: str) -> str:
    """deleted, missing, has_children (a subfolder is in it), not_empty (mails are in it) or unknown."""
    imap = await client._connect_imap()
    try:
        await classic._imap_login(imap, client.email_server.user_name, client.email_server.password.get_secret_value())
        await classic._send_imap_id(imap)
        folders = await _folders(classic, imap)
        mine = next((f for f in folders if _same(f.name, name) and _selectable(f)), None)
        if mine is None:
            return "missing"
        if mine.delimiter and any(f.name.startswith(name + mine.delimiter) for f in folders):
            return "has_children"
        response = await imap.status(classic._quote_mailbox(name), "(MESSAGES)")
        classic._raise_for_imap_error(response, "STATUS mailbox")
        counts = [int(m.group(1)) for line in response[1] if isinstance(line, (bytes, bytearray))
                  for items in [STATUS_ITEMS.search(bytes(line))] if items
                  for m in [MESSAGES.search(items.group(1))] if m]
        if not counts:
            raise RuntimeError("STATUS mailbox gave no message count")
        if counts[0]:
            return "not_empty"
        client._check_mutation_authority()
        try:
            response = await imap.delete(classic._quote_mailbox(name))
        except Exception:  # noqa: BLE001
            return "unknown"
        status = classic._imap_effect_status(response)
        if status == "failed":
            raise RuntimeError(f"DELETE mailbox failed ({classic._imap_status(response)})")
        return "deleted" if status == "succeeded" else "unknown"
    finally:
        await classic._best_effort_imap_logout(imap)


FOLDER_TOOLS: list = []  # registered once per process, however often patch() runs


def add_folder_tools():
    """Registers kolmail_rename_mailbox and kolmail_delete_mailbox on the server about to start."""
    if FOLDER_TOOLS:
        return
    from mcp_email_server import app as server
    from mcp_email_server.application.mutation_policy import require_mutation
    from mcp_email_server.application.mutations import CreateMailboxCommand
    from mcp_email_server.emails import classic
    from mcp_email_server.runtime import get_application_runtime

    def opened(account_name: str):
        """The account's IMAP client with the organize permission checked, as create_mailbox does it."""
        service = get_application_runtime().mutations.create_mailbox
        account = service._resolve(account_name)
        require_mutation(account.allowed_mutations, "organize")
        access = service._open(account)
        provider = access.provider
        handler = getattr(provider, "_handler", None)
        if handler is None or not hasattr(provider, "_guard"):
            raise RuntimeError("this account type cannot rename or delete folders")
        provider._guard(access.account, "organize")
        return service, access.account, handler.incoming_client

    @server.mcp.tool(
        description="KOL Mail: rename one mailbox/folder, or move it under another one by giving the full new name "
                    "with the server's hierarchy delimiter. Its subfolders and mails go along. Status: renamed, "
                    "missing, exists or unknown (never retried automatically).",
        annotations=server._IDEMPOTENT_REMOTE_MUTATION,
    )
    async def kolmail_rename_mailbox(account_name: str, mailbox: str, new_name: str) -> dict:
        CreateMailboxCommand(account_name, new_name).validate()
        if "inbox" in (mailbox.casefold(), new_name.casefold()):
            raise ValueError("INBOX cannot be renamed here")
        service, account, client = opened(account_name)
        status = await asyncio.wait_for(rename_mailbox(classic, client, mailbox, new_name), FOLDER_TIMEOUT)
        await service._invalidate(account, (mailbox, new_name))
        return {"mailbox": mailbox, "new_name": new_name, "status": status}

    @server.mcp.tool(
        description="KOL Mail: delete one EMPTY mailbox/folder that has no subfolders. Status: deleted, missing, "
                    "has_children, not_empty or unknown (never retried automatically).",
        annotations=server._DESTRUCTIVE_REMOTE_MUTATION,
    )
    async def kolmail_delete_mailbox(account_name: str, mailbox: str) -> dict:
        CreateMailboxCommand(account_name, mailbox).validate()
        if mailbox.casefold() == "inbox":
            raise ValueError("INBOX cannot be deleted")
        service, account, client = opened(account_name)
        status = await asyncio.wait_for(delete_mailbox(classic, client, mailbox), FOLDER_TIMEOUT)
        await service._invalidate(account, (mailbox,))
        return {"mailbox": mailbox, "status": status}

    FOLDER_TOOLS.extend([kolmail_rename_mailbox, kolmail_delete_mailbox])


# ---------------------------------------------------------------- reading a mail whole
# get_emails_content gives the text, From, To+Cc in one list and the attachment NAMES, and download_attachment fetches
# the first file of a name: of three pictures called image.png only the first could ever be shown. The reader needs
# more, so kolmail_get_email reads the same mail (same IMAP fetch, same sender allowlist) and adds "kolmail":
#   to, cc, bcc, reply_to   the address fields one by one
#   html                    the HTML body as the sender wrote it (KOL Mail sanitizes it before the page sees it)
#   parts                   every file of the mail in order, {index, name, type, size, cid, disposition}
#   details                 where it came from: mailed-by, signed-by, TLS on the last hop, SPF/DKIM/DMARC
# A file is then downloaded by its index with the attachment name "kolmail-part:<index>:<name>" through the
# server's own download_attachment (patched _find_attachment_part), so its checks and limits stay as they are.
PART_NAME = re.compile(r"\Akolmail-part:([0-9]{1,4}):(.*)\Z", re.S)
BODY_TYPES = ("text/plain", "text/html")
HTML_MAX = 500_000  # characters; a bigger HTML body is left out and the reader shows the text
READ_TIMEOUT = 120
WANT_EXTRAS: contextvars.ContextVar[bool] = contextvars.ContextVar("kolmail_extras", default=False)
CAPTURE: contextvars.ContextVar[dict | None] = contextvars.ContextVar("kolmail_capture", default=None)
ALL_PARTS = "kolmail-all-parts"
SAVE_MAX_PARTS = 60
WHOLE_TOOLS: list = []


def mail_parts(client, message: Message) -> list[Message]:
    """Every file of a mail, in order: mcp-email-server's attachment roots, and the leaves that are neither the text
    nor the HTML (a picture without a file name that the HTML shows by its Content-ID). The index into this list
    names one file, whatever it is called."""
    out = []
    for part, is_attachment in client._iter_content_parts(message):
        if is_attachment or (part.get_content_type() not in BODY_TYPES and part.get_content_maintype() != "multipart"):
            out.append(part)
    return out


def part_label(part: Message, index: int) -> str:
    """The file name a part is shown under: its own, or one made up from its type."""
    name = part.get_filename()
    if isinstance(name, str) and name.strip():
        return name
    ext = mimetypes.guess_extension(part.get_content_type() or "") or ".bin"
    return f"part{index + 1}{'.jpg' if ext == '.jpe' else ext}"


def _header(message: Message, name: str) -> str:
    try:
        return str(message.get(name) or "").strip()
    except Exception:  # noqa: BLE001  a malformed header says nothing rather than failing the read
        return ""


def _all_headers(message: Message, name: str) -> list[str]:
    try:
        return [str(h) for h in message.get_all(name) or []]
    except Exception:  # noqa: BLE001
        return []


def _domain(address: str) -> str:
    m = re.search(r"@([A-Za-z0-9.-]+)", address or "")
    return m.group(1).lower().rstrip(".") if m else ""


def mail_details(message: Message) -> dict:
    """What a mail program shows behind its "details" button: who handed the mail over and who signed it."""
    sender_domain = _domain(_header(message, "From"))
    signed = []
    for sig in _all_headers(message, "DKIM-Signature"):
        m = re.search(r"(?:^|;)\s*d\s*=\s*([A-Za-z0-9.-]+)", sig)
        if m and m.group(1).lower() not in signed:
            signed.append(m.group(1).lower())
    # the one that matches the sender's domain first, as Gmail shows it
    signed.sort(key=lambda d: not (sender_domain and (sender_domain == d or sender_domain.endswith("." + d))))
    received = _all_headers(message, "Received")
    tls = None  # unknown unless the hop into our own mail server (the topmost Received) says how it came
    top = received[0] if received else ""
    if re.search(r"\bTLS|\bSSL\b|\bversion=TLS", top, re.I):
        tls = True
    elif m := re.search(r"\bwith\s+([A-Za-z]+)", top):
        tls = m.group(1).upper() in ("ESMTPS", "ESMTPSA", "SMTPS", "LMTPS", "UTF8SMTPS", "UTF8SMTPSA")
    # the envelope sender: Return-Path, or what Alibaba Mail writes into its Received line ("mailfrom:a@b.c")
    envelope = _header(message, "Return-Path")
    if not envelope and (m := re.search(r"\b(?:mailfrom|envelope-from)[:=]\s*<?([^\s>;]+@[^\s>;]+)", top, re.I)):
        envelope = m.group(1)
    auth = {}
    for results in _all_headers(message, "Authentication-Results")[:1]:
        for key in ("spf", "dkim", "dmarc"):
            m = re.search(rf"\b{key}\s*=\s*([a-z]+)", results, re.I)
            if m:
                auth[key] = m.group(1).lower()
    return {"from": _header(message, "From"), "date": _header(message, "Date"),
            "subject": _header(message, "Subject"), "message_id": _header(message, "Message-ID"),
            "mailed_by": _domain(envelope), "signed_by": signed, "tls": tls, "auth": auth}


def mail_extras(classic, client, message: Message) -> dict:
    def addresses(field: str) -> list[str]:
        try:
            return [str(a) for a in classic._addresses_for_header(message, field)]
        except Exception:  # noqa: BLE001
            return []
    files = []
    for i, part in enumerate(mail_parts(client, message)):
        try:
            size = len(client._attachment_content(part) or b"")
        except Exception:  # noqa: BLE001
            size = 0
        files.append({"index": i, "name": part_label(part, i), "type": part.get_content_type(), "size": size,
                      "cid": _header(part, "Content-ID").strip("<> \t"),
                      "disposition": (part.get_content_disposition() or "").lower()})
    html = ""
    for part, is_attachment in client._iter_content_parts(message):
        if not is_attachment and part.get_content_type() == "text/html":
            html += client._decode_text_part(part)
            if len(html) > HTML_MAX:
                html = ""
                break
    return {"to": addresses("To"), "cc": addresses("Cc"), "bcc": addresses("Bcc"), "reply_to": addresses("Reply-To"),
            "html": html, "parts": files, "details": mail_details(message)}


def patch_whole_mail(classic) -> None:
    """kolmail_get_email, and attachments named by their index (see above)."""
    from email.parser import BytesParser
    from email.policy import default

    client_class = classic.EmailClient
    if getattr(client_class._parse_email_data, "kolmail", False):
        return
    parse_original = client_class._parse_email_data
    find_original = client_class._find_attachment_part

    def parse(self, raw_email, email_id=None, body_offset=0, max_body_length=classic.MAX_BODY_LENGTH, parsed=None):
        if not WANT_EXTRAS.get():
            return parse_original(self, raw_email, email_id, body_offset, max_body_length, parsed)
        parsed = parsed if parsed is not None else BytesParser(policy=default).parsebytes(raw_email)
        data = parse_original(self, raw_email, email_id, body_offset, max_body_length, parsed)
        try:
            data["kolmail"] = mail_extras(classic, self, parsed)
        except Exception as e:  # noqa: BLE001  the text is still worth showing
            print(f"kol-mail: whole-mail details failed: {e!r}", file=sys.stderr)
        return data

    def find(self, message, name):
        holder = CAPTURE.get()
        if holder is not None and name == ALL_PARTS:  # kolmail_save_parts: the whole parsed mail, read once
            holder["message"] = message
            parts = mail_parts(self, message)
            return parts[0] if parts else None
        m = PART_NAME.match(name or "")
        if not m:
            return find_original(self, message, name)
        parts = mail_parts(self, message)
        index = int(m.group(1))
        # the name must match too: a mail that changed under the same UID never hands out another file
        return parts[index] if index < len(parts) and part_label(parts[index], index) == m.group(2) else None

    parse.kolmail = True
    client_class._parse_email_data = parse
    client_class._find_attachment_part = find
    add_whole_tool()


def add_whole_tool():
    if WHOLE_TOOLS:
        return
    from mcp_email_server import app as server
    from mcp_email_server.application.reads import GetEmailContentQuery
    from mcp_email_server.runtime import get_application_runtime
    from pydantic import TypeAdapter

    @server.mcp.tool(
        description="KOL Mail: one mail as get_emails_content gives it plus a 'kolmail' object: To/Cc/Bcc/Reply-To one "
                    "by one, the HTML body, every file with its index (download one with the attachment name "
                    "'kolmail-part:<index>:<name>') and delivery details. Never marks the mail read.",
        annotations=server._READ_ONLY_REMOTE,
    )
    async def kolmail_get_email(account_name: str, email_id: str, mailbox: str = "INBOX",
                                max_body_length: int = 30000) -> dict:
        GetEmailContentQuery(account_name=account_name, email_ids=(email_id,), mailbox=mailbox,
                             max_body_length=max_body_length).validate()
        service = get_application_runtime().reads.content
        account = service._accounts.resolve(account_name)
        access = service._providers.open(account.account_name, expected_mode=account.mode)
        handler = getattr(access.provider, "_handler", None)
        if handler is None:
            raise RuntimeError("this account type cannot be read whole")
        token = WANT_EXTRAS.set(True)
        try:
            data = await asyncio.wait_for(handler.incoming_client.get_email_body_by_id(
                email_id, mailbox, False, allowed_senders=list(access.account.allowed_senders),
                max_body_length=max_body_length), READ_TIMEOUT)
        finally:
            WANT_EXTRAS.reset(token)
        if not data:
            return {"emails": [], "failed_ids": [email_id]}
        email = {"email_id": data["email_id"], "message_id": data.get("message_id"),
                 "in_reply_to": data.get("in_reply_to"), "references": data.get("references"),
                 "subject": data.get("subject"), "sender": data.get("from"), "recipients": data.get("to") or [],
                 "date": TypeAdapter(type(data.get("date"))).dump_python(data.get("date"), mode="json")
                 if data.get("date") is not None else None,
                 "body": data.get("body") or "", "attachments": data.get("attachments") or [],
                 "kolmail": data.get("kolmail") or {}}
        return {"emails": [email], "failed_ids": []}

    WHOLE_TOOLS.append(kolmail_get_email)

    @server.mcp.tool(
        description="KOL Mail: save several files of one mail with ONE read of it: file <index> goes to "
                    "<folder>/<prefix>-<index>.part (folder must be a private directory, as for download_attachment). "
                    "Files bigger than max_bytes are skipped. Returns {saved: {index: bytes}, skipped: [index]}.",
        annotations=server._FILESYSTEM_WRITE,
    )
    async def kolmail_save_parts(account_name: str, email_id: str, folder: str, prefix: str, indexes: list[int],
                                 mailbox: str = "INBOX", max_bytes: int = 25 * 1024 * 1024,
                                 names: list[str] | None = None) -> dict:
        from mcp_email_server.application.reads import AttachmentPayload, DownloadAttachmentCommand

        DownloadAttachmentCommand(account_name=account_name, email_id=email_id, attachment_name=ALL_PARTS,
                                  save_path=folder, mailbox=mailbox).validate()
        if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", prefix or ""):
            raise ValueError("prefix: letters, digits and - only")
        wanted = list(dict.fromkeys(int(i) for i in indexes))
        if not wanted or len(wanted) > SAVE_MAX_PARTS or min(wanted) < 0:
            raise ValueError(f"indexes: 1 to {SAVE_MAX_PARTS} file numbers")
        service = get_application_runtime().reads.attachments
        account = service._accounts.resolve(account_name)
        if not account.enable_attachment_download:
            raise PermissionError("Attachment download is disabled.")
        access = service._providers.open(account.account_name, expected_mode=account.mode)
        handler = getattr(access.provider, "_handler", None)
        if handler is None or not access.account.enable_attachment_download:
            raise PermissionError("this account cannot save attachments")
        client = handler.incoming_client
        holder: dict = {}
        token = CAPTURE.set(holder)
        try:
            await asyncio.wait_for(client.fetch_attachment(email_id, ALL_PARTS, mailbox,
                                                           allowed_senders=list(access.account.allowed_senders)),
                                   READ_TIMEOUT)
        except ValueError:
            if "message" not in holder:  # not found, or a sender outside the allowlist: nothing was read
                raise
            # read, but its first file cannot be exported on its own: the others still can
        finally:
            CAPTURE.reset(token)
        parts = mail_parts(client, holder["message"]) if "message" in holder else []
        saved, skipped = {}, []
        expected = dict(zip(wanted, names, strict=True)) if names and len(names) == len(wanted) else {}
        for index in wanted:
            if index >= len(parts) or (expected and part_label(parts[index], index) != expected.get(index)):
                skipped.append(index)  # a mail that changed under the same UID never fills another file's slot
                continue
            content = client._attachment_content(parts[index])
            if content is None or len(content) > max_bytes:
                skipped.append(index)
                continue
            name = f"{prefix}-{index}.part"
            target = await service._artifacts.preflight(str(Path(folder) / name), name)
            await service._artifacts.write(target, AttachmentPayload(
                email_id=email_id, attachment_name=part_label(parts[index], index),
                mime_type=parts[index].get_content_type(), content=content))
            saved[str(index)] = len(content)
        return {"saved": saved, "skipped": skipped}

    WHOLE_TOOLS.append(kolmail_save_parts)
    add_batch_tool()


# ---------------------------------------------------------------- several mails with one login (v1.2)
# Every call of mcp-email-server opens its own IMAP connection and logs in: 2.4 s (median, 2026-12) before any work,
# while reading one mail takes a few tenths. kolmail_get_emails reads several mails of one folder on ONE connection.
# The connection lives for this call only and is never handed on: after anything unexpected (an error, a timeout, an
# answer for another UID, a cancelled call) it is dropped at once, not logged out and not used again, so a late
# answer can never be taken for the next mail's. What was not read by then comes back in failed_ids, for the caller
# to read one by one. A mail bigger than BATCH_BIG_BYTES is left to that single read too (too_big_ids), so one big
# attachment cannot hold up the rest. Mails are never marked read.

BATCH_MAX = 30                      # UIDs per call
BATCH_BIG_BYTES = 2 * 1024 * 1024   # bigger mails are read one by one
BATCH_STEP_TIMEOUT = 60             # seconds for one IMAP command of a batch
BATCH_DEADLINE = 100                # seconds a batch may take: past it no new mail is asked for (the caller gives up
                                    # on the call at 150 s and reads the rest one by one; this must stop before that)
UID_ITEM = re.compile(rb"\bUID\s+(\d+)", re.IGNORECASE)
SIZE_ITEM = re.compile(rb"\bRFC822\.SIZE\s+(\d+)", re.IGNORECASE)
FETCH_LINE = re.compile(rb"^\s*(?:\*\s+)?\d+\s+FETCH\b", re.IGNORECASE)
BODY_MARK = re.compile(rb"BODY(?:\.PEEK)?\[\]|RFC822\b(?!\.)", re.IGNORECASE)
BATCH_NEEDS = ("_connect_imap", "_abort_imap_connection", "_extract_raw_email", "_parse_email_data",
               "_extract_message_flags", "_batch_fetch_senders")
BATCH_NEEDS_MODULE = ("_imap_login", "_send_imap_id", "_quote_mailbox", "_raise_for_imap_error", "sender_allowed",
                      "validate_imap_uid", "MAX_RAW_EMAIL_BYTES")


class BatchBroken(Exception):
    """The connection of a batch can no longer be trusted: it is dropped."""


def batch_supported(classic) -> list[str]:
    """What kolmail_get_emails needs of mcp-email-server and this version lacks ([] when it has everything)."""
    client = getattr(classic, "EmailClient", None)
    missing = [f"EmailClient.{n}" for n in BATCH_NEEDS if not hasattr(client, n)]
    return missing + [n for n in BATCH_NEEDS_MODULE if not hasattr(classic, n)]


def fetch_lines(data) -> list[bytes]:
    """The response lines of an answer that are FETCH lines. aioimaplib hands a literal (the mail itself) over as a
    bytearray and the lines as bytes: a mail whose text starts like "1 FETCH (UID 9" is never taken for a line."""
    return [x for x in data or [] if type(x) is bytes and FETCH_LINE.match(x)]


def batch_sizes(data) -> dict[str, int]:
    """{uid: size} from the answer of UID FETCH <uids> (UID RFC822.SIZE)."""
    out = {}
    for line in fetch_lines(data):
        uid, size = UID_ITEM.search(line), SIZE_ITEM.search(line)
        if uid and size:
            out[uid.group(1).decode()] = int(size.group(1))
    return out


def same_uid(data, uid: str) -> bool:
    """The answer is about this UID: the FETCH line that carries the mail (the line right before the literal, or
    the line right after it, where some servers put the UID) names this UID, and no FETCH line names another (an
    unsolicited FETCH of flags for another message names none, or this answer is not trusted)."""
    items = list(data or [])
    named = [m.group(1).decode() for line in fetch_lines(items) if (m := UID_ITEM.search(line))]
    if any(n != uid for n in named):
        return False
    for i, line in enumerate(items[:-1]):
        if type(line) is bytes and FETCH_LINE.match(line) and BODY_MARK.search(line) \
                and isinstance(items[i + 1], (bytes, bytearray)) and type(items[i + 1]) is not bytes:
            own = UID_ITEM.search(line)
            after = items[i + 2] if i + 2 < len(items) and type(items[i + 2]) is bytes else b""
            own = own or UID_ITEM.search(after)
            return bool(own) and own.group(1).decode() == uid
    return False


async def _step(coro, what: str):
    try:
        return await asyncio.wait_for(coro, BATCH_STEP_TIMEOUT)
    except asyncio.TimeoutError as e:
        raise BatchBroken(f"{what}: no answer in {BATCH_STEP_TIMEOUT} s") from e


async def batch_read(classic, client, mailbox: str, uids: list[str], allowed: list[str] | None,
                     max_body_length: int, big: int = BATCH_BIG_BYTES) -> dict:
    """{emails: [raw parsed dicts], failed_ids, too_big_ids, gone_ids} for these UIDs of one folder, on one
    connection (see above). An error before the first mail (login, select) is raised: nothing was read."""
    for uid in uids:
        classic.validate_imap_uid(uid)
    emails, too_big, gone = [], [], []
    done: set[str] = set()
    imap = await client._connect_imap()
    clean = False
    try:
        await _step(classic._imap_login(imap, client.email_server.user_name,
                                        client.email_server.password.get_secret_value()), "LOGIN")
        await _step(classic._send_imap_id(imap), "ID")
        response = await _step(imap.select(classic._quote_mailbox(mailbox)), "SELECT")
        classic._raise_for_imap_error(response, f"SELECT mailbox {mailbox}")
        response = await _step(imap.uid("fetch", ",".join(uids), "(UID RFC822.SIZE)"), "FETCH sizes")
        classic._raise_for_imap_error(response, "FETCH sizes")
        sizes = batch_sizes(response.lines)
        senders = await _step(client._batch_fetch_senders(imap, list(uids)), "FETCH senders") if allowed else {}
        started = time.monotonic()
        try:
            for uid in uids:
                if time.monotonic() - started > BATCH_DEADLINE:
                    break  # no command is pending: the rest goes back to the single reads, the connection is clean
                if uid not in sizes:
                    gone.append(uid)  # moved or deleted: no such UID in this folder now
                    done.add(uid)
                    continue
                if sizes[uid] > big:
                    too_big.append(uid)
                    done.add(uid)
                    continue
                if allowed and not classic.sender_allowed(senders.get(uid, ""), allowed):
                    gone.append(uid)  # as the single read: indistinguishable from a missing one
                    done.add(uid)
                    continue
                response = await _step(imap.uid("fetch", uid, "(UID FLAGS BODY.PEEK[])"), f"FETCH {uid}")
                classic._raise_for_imap_error(response, f"FETCH {uid}")
                if not same_uid(response.lines, uid):
                    raise BatchBroken(f"FETCH {uid}: the answer is about another message")
                raw = client._extract_raw_email(response.lines)
                if not raw or len(raw) > classic.MAX_RAW_EMAIL_BYTES:
                    raise BatchBroken(f"FETCH {uid}: no message in the answer")
                try:
                    data = client._parse_email_data(raw, uid, body_offset=0, max_body_length=max_body_length)
                except Exception:  # noqa: BLE001  this mail cannot be parsed, as the single read finds: not a broken
                    gone.append(uid)  # connection, so the batch goes on (the single read would return nothing too)
                    done.add(uid)
                    continue
                data["_flags"] = client._extract_message_flags(response.lines)
                emails.append(data)
                done.add(uid)
            clean = True
        except Exception as e:  # noqa: BLE001  what was read stays read; the rest goes back to single reads
            print(f"kol-mail: batch read stopped in {mailbox}: {type(e).__name__}", file=sys.stderr)
    finally:
        if clean:
            try:
                await asyncio.wait_for(imap.logout(), 10)
            except BaseException:  # the work is done; the connection is dropped (also when cancelled now)
                await client._abort_imap_connection(imap)
                raise
        else:
            await client._abort_imap_connection(imap)
    return {"emails": emails, "failed_ids": [u for u in uids if u not in done], "too_big_ids": too_big,
            "gone_ids": gone}


def add_batch_tool():
    from mcp_email_server import app as server
    from mcp_email_server.emails import classic
    from mcp_email_server.runtime import get_application_runtime
    from pydantic import TypeAdapter

    missing = batch_supported(classic)
    if missing:  # app.py then reads one by one, as before
        print(f"kol-mail: kolmail_get_emails off, mcp-email-server lacks {', '.join(missing)}", file=sys.stderr)
        return

    @server.mcp.tool(
        description="KOL Mail: several mails of one folder with ONE login, each as kolmail_get_email gives it. "
                    "Mails not read (an error stops the batch), bigger than 2 MB, or gone are listed in "
                    "failed_ids, too_big_ids and gone_ids. Never marks a mail read.",
        annotations=server._READ_ONLY_REMOTE,
    )
    async def kolmail_get_emails(account_name: str, email_ids: list[str], mailbox: str = "INBOX",
                                 max_body_length: int = 30000) -> dict:
        uids = list(dict.fromkeys(str(i) for i in email_ids))
        if not uids or len(uids) > BATCH_MAX:
            raise ValueError(f"email_ids: 1 to {BATCH_MAX} UIDs")
        service = get_application_runtime().reads.content
        account = service._accounts.resolve(account_name)
        access = service._providers.open(account.account_name, expected_mode=account.mode)
        handler = getattr(access.provider, "_handler", None)
        if handler is None:
            raise RuntimeError("this account type cannot be read whole")
        token = WANT_EXTRAS.set(True)
        try:
            got = await batch_read(classic, handler.incoming_client, mailbox, uids,
                                   list(access.account.allowed_senders), max_body_length)
        finally:
            WANT_EXTRAS.reset(token)

        def shaped(data):
            return {"email_id": data["email_id"], "message_id": data.get("message_id"),
                    "in_reply_to": data.get("in_reply_to"), "references": data.get("references"),
                    "subject": data.get("subject"), "sender": data.get("from"), "recipients": data.get("to") or [],
                    "date": TypeAdapter(type(data.get("date"))).dump_python(data.get("date"), mode="json")
                    if data.get("date") is not None else None,
                    "body": data.get("body") or "", "attachments": data.get("attachments") or [],
                    "kolmail": data.get("kolmail") or {}}
        return {**got, "emails": [shaped(d) for d in got["emails"]]}

    WHOLE_TOOLS.append(kolmail_get_emails)


# ---------------------------------------------------------------- catalog files a killed server left behind

def patch_catalog() -> bool:
    """Let an open of the settings catalog lock down the -wal/-shm files a killed server left, instead of refusing.

    SQLite creates them with inherited permissions and mcp-email-server makes them private right after. A server
    killed in between (KOL Mail drops a hung backend, e.g. after the computer woke from sleep, 2026-11-04) leaves
    them inherited, and every later open then refused with "Managed catalog sidecar does not satisfy the Windows
    private-file policy": the mail backend stayed down until someone fixed the files by hand. When that check fails
    (inside the server's own catalog lock), they get the server's own hardening and are checked again. Hardening
    still refuses a hard link or anything but a plain file, so those keep failing as before."""
    if os.name != "nt" or not supported():
        return False
    from mcp_email_server import managed

    original = managed._validate_sidecars
    if getattr(original, "kolmail", False):
        return True

    def validate(path):
        try:
            return original(path)
        except managed.ManagedCatalogSecurityError:
            managed._harden_windows_sidecars(path)
            return original(path)

    validate.kolmail = True
    managed._validate_sidecars = validate
    return True


def text_part(body, subtype="plain", charset=None, *, policy=None):
    """MIMEText, except that a marked HTML body becomes multipart/alternative with its plain text first."""
    if subtype == "html" and isinstance(body, str):
        markup, text = split_body(body)
        if text is not None:
            alternative = MIMEMultipart("alternative")
            alternative.attach(MIMEText(text, "plain", charset))
            alternative.attach(MIMEText(markup, "html", charset))
            return alternative
    return MIMEText(body, subtype, charset, policy=policy)


def supported() -> bool:
    """Whether pictures can go inline with this installation (checked by app.py without starting a server)."""
    try:
        import importlib.metadata
        return importlib.metadata.version("mcp-email-server") == PINNED
    except importlib.metadata.PackageNotFoundError:
        return False


def main():
    if sys.path and Path(sys.path[0] or ".").resolve() == Path(__file__).resolve().parent:
        sys.path.pop(0)  # KOL Mail's own modules (config, app, ...) must not stand in for the server's imports
    patch()
    patch_catalog()
    from mcp_email_server.cli import app
    sys.argv = ["mcp-email-server", *sys.argv[1:]]
    app()


if __name__ == "__main__":
    main()
