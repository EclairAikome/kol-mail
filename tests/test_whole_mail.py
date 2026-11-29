"""mailserver.py reads a mail whole (kolmail_get_email): every file by index, so three pictures called image.png are
three files; the address fields one by one; the HTML body; and the delivery details. Built like Gmail builds a reply
that quotes our signature: multipart/mixed(related(alternative(text, html), pictures), attachment)."""
import sys
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.parser import BytesParser
from email.policy import default
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mailserver  # noqa: E402

classic = pytest.importorskip("mcp_email_server.emails.classic")
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20


def picture(data: bytes, name: str, cid: str | None, disposition: str | None = "inline"):
    part = MIMEImage(data, "png")
    if name:
        part.add_header("Content-Disposition", disposition or "inline", filename=name)
    if cid:
        part.add_header("Content-ID", f"<{cid}>")
    return part


def gmail_reply() -> bytes:
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText("Hola\n[image: image.png]\n[image: image.png]\n[image: image.png]\n> Jordan", "plain"))
    alt.attach(MIMEText('<p>Hola</p><img src="cid:ii_1"><img src="cid:ii_2"><img src="cid:ii_3">'
                        '<blockquote><img src="cid:sig@x"></blockquote>', "html"))
    related = MIMEMultipart("related")
    related.attach(alt)
    for i in (1, 2, 3):
        related.attach(picture(PNG + bytes([i]), "image.png", f"ii_{i}"))
    related.attach(picture(PNG, "signature-name.png", "sig@x"))
    related.attach(picture(PNG + b"nameless", "", "noname@x"))
    mixed = MIMEMultipart("mixed")
    mixed.attach(related)
    pdf = MIMEApplication(b"%PDF-1.4 x", "pdf")
    pdf.add_header("Content-Disposition", "attachment", filename="report.pdf")
    mixed.attach(pdf)
    mixed["From"] = "Gustavo <g@example.org>"
    mixed["To"] = "Jordan <jordan@x.com>, a@x.com"
    mixed["Cc"] = '"Amy, JS" <amy@example.org>'
    mixed["Bcc"] = "hidden@x.com"
    mixed["Reply-To"] = "r@example.org"
    mixed["Subject"] = "Re: Skyforge"
    mixed["Return-Path"] = "<bounce@example.net>"
    mixed["DKIM-Signature"] = "v=1; a=rsa-sha256; d=example.net; s=x; b=abc"
    mixed["DKIM-Signature"] = "v=1; a=rsa-sha256; d=example.org; s=y; b=def"
    mixed["Received"] = "from mail-x.google.com by mx.x.com with ESMTPS id 1"
    mixed["Received"] = "from inner by mail-x.google.com with SMTP id 2"
    mixed["Authentication-Results"] = "mx.x.com; spf=pass smtp.mailfrom=example.net; dkim=pass; dmarc=pass"
    return mixed.as_bytes()


@pytest.fixture(scope="module")
def client():
    assert mailserver.patch()
    return object.__new__(classic.EmailClient)


def test_every_file_has_its_own_index(client):
    msg = BytesParser(policy=default).parsebytes(gmail_reply())
    extras = mailserver.mail_extras(classic, client, msg)
    parts = extras["parts"]
    assert [p["name"] for p in parts] == ["image.png", "image.png", "image.png", "signature-name.png", "part5.png",
                                          "report.pdf"]
    assert [p["cid"] for p in parts[:5]] == ["ii_1", "ii_2", "ii_3", "sig@x", "noname@x"]
    assert parts[5]["disposition"] == "attachment" and parts[5]["type"] == "application/pdf"
    assert parts[0]["size"] == len(PNG) + 1
    for i in (0, 1, 2):  # the same name, three different files
        found = client._find_attachment_part(msg, f"kolmail-part:{i}:image.png")
        assert found.get_payload(decode=True) == PNG + bytes([i + 1])
    assert client._find_attachment_part(msg, "kolmail-part:4:part5.png").get_payload(decode=True) == PNG + b"nameless"


def test_a_part_index_with_another_name_finds_nothing(client):
    msg = BytesParser(policy=default).parsebytes(gmail_reply())
    assert client._find_attachment_part(msg, "kolmail-part:1:report.pdf") is None
    assert client._find_attachment_part(msg, "kolmail-part:99:image.png") is None
    assert client._find_attachment_part(msg, "image.png") is not None  # plain names work as before


def test_addresses_html_and_details(client):
    msg = BytesParser(policy=default).parsebytes(gmail_reply())
    extras = mailserver.mail_extras(classic, client, msg)
    assert extras["to"] == ["Jordan <jordan@x.com>", "a@x.com"]
    assert extras["cc"] == ['"Amy, JS" <amy@example.org>']
    assert extras["bcc"] == ["hidden@x.com"] and extras["reply_to"] == ["r@example.org"]
    assert 'src="cid:ii_2"' in extras["html"]
    d = extras["details"]
    assert d["mailed_by"] == "example.net"
    assert d["signed_by"] == ["example.org", "example.net"]  # the sender's own domain first
    assert d["tls"] is True
    assert d["auth"] == {"spf": "pass", "dkim": "pass", "dmarc": "pass"}


def test_extras_only_when_asked(client):
    raw = gmail_reply()
    assert "kolmail" not in client._parse_email_data(raw, "7")
    token = mailserver.WANT_EXTRAS.set(True)
    try:
        data = client._parse_email_data(raw, "7")
    finally:
        mailserver.WANT_EXTRAS.reset(token)
    assert len(data["kolmail"]["parts"]) == 6
    assert data["attachments"][:3] == ["image.png"] * 3  # the server's own list is unchanged


def test_no_received_header_means_tls_unknown(client):
    msg = BytesParser(policy=default).parsebytes(b"From: a@x.com\r\nTo: b@x.com\r\nSubject: s\r\n\r\nhi")
    assert mailserver.mail_details(msg)["tls"] is None
    extras = mailserver.mail_extras(classic, client, msg)
    assert extras["parts"] == [] and extras["html"] == "" and extras["cc"] == []


def test_alibaba_received_line_says_nothing_about_tls():
    """Alibaba Mail's own Received line names the envelope sender but not how the mail came: TLS is unknown then,
    never "not encrypted", and the mailed-by domain comes from its mailfrom."""
    raw = (b"Received: from mail-qt1-f179.example.org(mailfrom:kol@example.org ip:192.0.2.7)\r\n"
           b"          by mx1.aliyun-inc.com;          Sat, 28 Nov 2026 20:04:08 +0800\r\n"
           b"Received: by mail-qt1-f179.example.org with SMTP id d75a\r\n"
           b"From: a@example.org\r\nTo: b@x.com\r\nSubject: s\r\n\r\nhi")
    d = mailserver.mail_details(BytesParser(policy=default).parsebytes(raw))
    assert d["tls"] is None and d["mailed_by"] == "example.org"
    plain = BytesParser(policy=default).parsebytes(b"Received: from x by mx.y.com with ESMTP id 1\r\n\r\nhi")
    assert mailserver.mail_details(plain)["tls"] is False


def test_the_whole_mail_tools_are_registered():
    import asyncio

    from mcp_email_server import app
    assert mailserver.patch()
    names = {t.name for t in asyncio.run(app.mcp.list_tools())}
    assert {"kolmail_get_email", "kolmail_save_parts"} <= names


def test_all_parts_capture_hands_over_the_parsed_mail(client):
    msg = BytesParser(policy=default).parsebytes(gmail_reply())
    holder = {}
    token = mailserver.CAPTURE.set(holder)
    try:
        first = client._find_attachment_part(msg, mailserver.ALL_PARTS)
    finally:
        mailserver.CAPTURE.reset(token)
    assert holder["message"] is msg and first.get_filename() == "image.png"
    assert client._find_attachment_part(msg, mailserver.ALL_PARTS) is None  # outside the tool: no such file
