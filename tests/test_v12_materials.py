"""v1.2 phase 1: our own pictures quoted back by a KOL are not their materials (the "banner" notice), and a mail's
attachment is read once per mail position, not downloaded again for every draft."""

import asyncio
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import materials as mt  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 8000  # above SMALL_IMAGE, like a real screenshot
BANNER = b"\x89PNG\r\n\x1a\n" + b"\x02" * 9000  # our banner as it leaves in a signature


@pytest.fixture
def world(tmp_path, monkeypatch):
    """app's gatherer with the AI reading faked, no network, and every attachment downloaded as a file whose
    bytes the test chooses by name."""
    read, asked = [], []

    async def visual(path):
        read.append(path.read_bytes())
        return {"what_zh": "数据截图", "transcript": "Avg views 12,345"}

    async def clean(name, path):
        return None, ""
    g = mt.Gatherer(mt.Cache(tmp_path / "m.sqlite3"), visual, clean, tmp_path,
                    client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    monkeypatch.setattr(app, "gatherer", g)
    monkeypatch.setattr(app, "attachment_verdict", clean)
    content = {}

    async def checked(box, email_id, name):
        asked.append((box, email_id, name))
        path = tmp_path / "dl" / f"{box}-{email_id}-{len(asked)}" / ("file" + Path(name).suffix.lower())
        path.parent.mkdir(parents=True)
        path.write_bytes(content.get(name, PNG + name.encode()))
        return path, None, "ok"
    monkeypatch.setattr(app, "checked_attachment", checked)
    own = tmp_path / "own-banner.png"
    own.write_bytes(BANNER)
    monkeypatch.setattr(app, "our_picture_files", lambda: [own])
    return {"read": read, "asked": asked, "content": content}


def mail(uid, names, mid=None, box="INBOX"):
    return {"mailbox": box, "email_id": str(uid), "message_id": mid or f"<{uid}@kol.example>",
            "date": "2026-12-01T08:00:00Z", "attachments": names, "body": "see attached"}


def whats(found):
    """What the owner may be told about (notify); the quiet line for the model about our pictures is apart."""
    return [m["what"] for m in found if m["notify"]]


def quiet(found):
    return [m for m in found if not m["notify"]]


def test_our_signature_pictures_are_neither_downloaded_nor_listed_nor_counted(world):
    names = ["signature-banner.png", "signature-name.png"] + [f"shot{i}.png" for i in range(8)]
    found = asyncio.run(app.email_materials([mail(1, names)]))
    assert all("signature" not in w for w in whats(found))
    assert all("signature" not in n for _, _, n in world["asked"])
    assert [m["status"] for m in found if m["notify"]] == [mt.READ] * 8  # all eight fit: no "一次最多读 8 个"
    assert not any("一次最多读" in m["reason"] for m in found)
    [line] = quiet(found)  # the model still learns they were there, and not to ask for them
    assert line["status"] == mt.LISTED and line["what"].startswith("2 张")
    assert not mt.owner_notes(found)  # nothing for 需要你确认


def test_a_renamed_copy_of_our_banner_is_dropped_quietly_after_download(world):
    world["content"]["image001.png"] = BANNER
    found = asyncio.run(app.email_materials([mail(1, ["image001.png", "rates.png"])]))
    assert whats(found) == ["附件「rates.png」"]
    assert BANNER not in world["read"]  # never shown to the AI


def test_an_image_we_sent_in_this_conversation_comes_back_as_ours_but_a_document_does_not(world):
    ours = [{"attachments": ["deck.png", "contract.pdf", "signature-banner.png"]}]
    world["content"]["contract.pdf"] = b"%PDF-1.4 signed"
    found = asyncio.run(app.email_materials([mail(1, ["deck.png", "contract.pdf", "stats.png"])], ours=ours))
    assert "附件「deck.png」" not in whats(found)
    assert "附件「contract.pdf」" in whats(found) and "附件「stats.png」" in whats(found)


def test_a_real_attachment_that_cannot_be_read_is_still_reported(world, monkeypatch):
    async def refused(box, email_id, name):
        return None, "文件类型不允许", ""
    monkeypatch.setattr(app, "checked_attachment", refused)
    found = asyncio.run(app.email_materials([mail(1, ["setup.exe", "signature-banner.png"])]))
    assert whats(found) == ["附件「setup.exe」"] and found[0]["status"] == mt.UNREAD


def test_an_attachment_read_once_is_not_downloaded_again(world):
    asyncio.run(app.email_materials([mail(1, ["rates.png"])]))
    asyncio.run(app.email_materials([mail(1, ["rates.png"])]))
    assert world["asked"] == [("INBOX", "1", "rates.png")]


def test_another_mail_at_the_same_position_is_read_afresh(world):
    """A UID can be reused after a folder is rebuilt: the Message-ID is part of the key."""
    asyncio.run(app.email_materials([mail(1, ["rates.png"], mid="<a@x>")]))
    asyncio.run(app.email_materials([mail(1, ["rates.png"], mid="<b@x>")]))
    assert len(world["asked"]) == 2


def test_our_picture_files_are_the_owners_own_and_the_team_banner():
    import signature
    files = app.our_picture_files()
    assert signature.DEFAULT_BANNER in files and all(p.is_file() for p in files)


def test_a_generic_picture_name_we_also_used_is_judged_by_content_not_name(world):
    """We sent image.png; the KOL's own image.png (Apple Mail names every picture so) is theirs unless its bytes
    are our banner."""
    ours = [{"attachments": ["image.png", "Screenshot 2026-12-01 at 10.00.00.png"]}]
    found = asyncio.run(app.email_materials([mail(1, ["image.png", "Screenshot 2026-12-01 at 10.00.00.png"])],
                                            ours=ours))
    assert whats(found) == ["附件「image.png」", "附件「Screenshot 2026-12-01 at 10.00.00.png」"]
    assert len(world["asked"]) == 2


def test_a_file_once_found_to_be_ours_is_not_downloaded_again_nor_takes_a_slot(world):
    world["content"]["image001.png"] = BANNER
    names = ["image001.png"] + [f"shot{i}.png" for i in range(8)]
    asyncio.run(app.email_materials([mail(1, ["image001.png"])]))
    found = asyncio.run(app.email_materials([mail(1, names)]))
    assert [n for _, _, n in world["asked"]].count("image001.png") == 1
    assert [m["status"] for m in found if m["notify"]] == [mt.READ] * 8
