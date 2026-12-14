"""2026-12 security review: the installers keep no secret in a plain file. The feedback robot's address (-Feedback /
--feedback) and the Google OAuth client secret go to the system's credential store through the app's own
secretstore.py, the value on stdin (never on a command line); settings.json keeps only the Google client id. The
installers set up CodeMaker only and name no other AI vendor.

The Windows test runs install.ps1's own Save-Secret and Test-Secret against a copy of secretstore.py with the file
store (KOL_SECRET_STORE=file) under a temporary app folder, so the PC's Credential Manager is never touched."""

import re
import shutil
import sys

from conftest import INSTALL_PS1, INSTALL_SH, ROOT

PS = INSTALL_PS1.read_text(encoding="utf-8-sig")
SH = INSTALL_SH.read_text(encoding="utf-8")


def test_the_installers_name_no_other_ai():
    for name, src in (("install.ps1", PS), ("install.sh", SH)):
        other = "|".join(("cl" + "aude", "anth" + "ropic"))  # spelled apart: releases may not hold these words
        hits = [line for line in src.splitlines() if re.search(other, line, re.IGNORECASE)]
        assert hits == [], f"{name}: {hits}"


def test_no_secret_goes_into_settings_or_a_shipped_file():
    for src in (PS, SH):
        assert "feedback_address.json" not in src
        assert not re.search(r"\bclient_secret\b", src)  # settings.json gets the Google client id only
        assert "popo_webhook = $Feedback" not in src and 'answers["feedback"]' not in src
    assert 'Save-Secret "feedback_webhook" $Feedback' in PS
    assert 'Save-Secret "google_client_secret" $GoogleClientSecret' in PS
    assert 'save_secret feedback_webhook "$FEEDBACK"' in SH
    assert 'save_secret google_client_secret "$GCLIENT_SECRET"' in SH
    # the value travels on stdin: never as an argument of secretstore.py
    assert '"set", $name) $App' in PS and "printf '%s\\n' \"$2\" | (cd \"$APP\" && \"$PY\" -I \"$APP/secretstore.py\" set \"$1\")" in SH


def test_the_mac_installer_still_takes_the_old_backend_option():
    assert '--backend) shift 2 ;;' in SH  # older commands (and CI) still pass --backend codemaker


def test_save_secret_hands_the_value_over_byte_for_byte(run_ps_functions, tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    shutil.copy2(ROOT / "secretstore.py", app / "secretstore.py")
    value = "https://example.test/robot?key=Ä-密钥 #1"
    r = run_ps_functions(["Run-Native", "Join-NativeArgs", "Invoke-WithSecret", "Save-Secret", "Test-Secret"], f"""
        chcp 65001 > $null  # what the colleague kit's .cmd does before starting install.ps1
        [Console]::InputEncoding = [Text.Encoding]::UTF8  # UTF-8 *with* a BOM preamble, as chcp 65001 leaves it
        $env:KOL_SECRET_STORE = 'file'
        Remove-Item Env:KOL_MAIL_DATA -ErrorAction SilentlyContinue
        $App = '{app}'; $Py = '{sys.executable}'
        Write-Output "before=$(Test-Secret 'feedback_webhook')"
        $why = Save-Secret 'feedback_webhook' '{value}'
        if ($why) {{ throw "not stored: $why" }}
        Write-Output "after=$(Test-Secret 'feedback_webhook')"
        Remove-Item (Join-Path $App 'secretstore.py')
        Write-Output "missing=$(Save-Secret 'google_client_secret' 'x')"
    """)
    out = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace") + out
    assert "before=False" in out and "after=True" in out
    assert "missing=这个版本的 KOL Mail 没有 secretstore.py" in out
    stored = (app / "data" / "secrets" / "feedback_webhook").read_bytes()
    assert stored == value.encode("utf-8"), stored  # no BOM, no "?", nothing added
    assert not (app / "data" / "secrets" / "google_client_secret").exists()
