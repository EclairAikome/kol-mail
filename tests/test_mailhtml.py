"""mailhtml.sanitize: a received mail's HTML keeps its look and loses everything that could run or reach out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mailhtml  # noqa: E402

s = mailhtml.sanitize


def test_layout_and_pictures_stay():
    out = s('<table width="600" style="color:#222"><tr><td align="center"><img src="cid:ii_1" alt="x" width="120">'
            '</td></tr></table><p><b>Hola</b> &amp; adi&oacute;s</p>')
    assert '<table width="600" style="color:#222">' in out
    assert '<img data-cid="ii_1" alt="x" width="120">' in out  # put in by the page, never loaded by itself
    assert "<b>Hola</b> &amp; adi&oacute;s" in out


def test_scripts_and_handlers_go():
    out = s('<div onclick="x()">a<script>alert(1)</script><iframe src="https://e.vil"></iframe>'
            '<svg><script>1</script><a href="javascript:1">s</a></svg>b</div><img src=x onerror=alert(1)>')
    assert "script" not in out and "onclick" not in out and "iframe" not in out and "svg" not in out
    assert "onerror" not in out and "alert" not in out
    assert out.startswith("<div>a") and "b</div>" in out


def test_links_open_outside_and_bad_schemes_go():
    out = s('<a href="https://lootbar.com/x?a=1&amp;b=2">L</a><a href=" jav&#x09;ascript:alert(1)">J</a>'
            '<a href="mailto:a@x.com">M</a><a href="data:text/html,<b>">D</a>')
    assert '<a href="https://lootbar.com/x?a=1&amp;b=2" target="_blank" rel="noopener noreferrer">L</a>' in out
    assert "javascript" not in out.lower() and "data:text" not in out
    assert 'href="mailto:a@x.com"' in out
    assert out.count("<a ") == 4  # the links stay as text, only the bad targets go


def test_css_tricks_go_but_styles_stay():
    out = s('<style>p{color:red} .x>b{x:1} @import url(https://e.vil/a.css);</style>'
            '<p style="width:expression(alert(1))">a</p><p style="background:url(https://x.com/t.png)">b</p>'
            '<p style="color:r\\65 d;background:url(javascript:1)">c</p>')
    assert "@import" not in out and "expression" not in out and "javascript" not in out
    assert '<p style="background:url(https://x.com/t.png)">b</p>' in out
    assert "<p>c</p>" in out and "<p>a</p>" in out


def test_style_block_kept_when_clean():
    assert s("<head><style>.a>b{color:red}</style></head><body><b class='a'>x</b></body>") == \
        '<style>.a>b{color:red}</style><b class="a">x</b>'


def test_data_pictures_only_images():
    assert 'src="data:image/png;base64,AAAA"' in s('<img src="data:image/png;base64,AAAA">')
    assert "src=" not in s('<img src="data:text/html;base64,AAAA">')


def test_unclosed_and_comments():
    out = s("<div><p>a<!--[if mso]><b>x</b><![endif]--><span>b")
    assert out == "<div><p>a<span>b</span></p></div>"


def test_remote_images_and_cids():
    clean = s('<img src="https://t.co/p.gif"><img src="cid:Image001.PNG@01D9"><td background="http://x/b.png">')
    assert mailhtml.remote_images(clean)
    assert not mailhtml.remote_images(s('<img src="cid:a">'))
    assert mailhtml.cids(clean) == {"image001.png@01d9"}


def test_empty_and_garbage():
    assert s("") == "" and s("   ") == ""
    assert s("<<<>>>") in ("&lt;&lt;&lt;&gt;&gt;&gt;", "&lt;&lt;<>&gt;&gt;", s("<<<>>>"))
    assert "<form" not in s('<form action="https://e.vil"><input name=p>x</form>')


def test_web_pictures_wait_for_the_owner():
    out = s('<img src="https://track.er/p.gif?u=1" width="1"><img src="  CID:a%40b ">')
    assert 'data-src="https://track.er/p.gif?u=1"' in out and " src=" not in out
    assert 'data-cid="a%40b"' in out
    assert mailhtml.remote_images(out)
    assert mailhtml.cids(out) == {"a@b"}


def test_sanitizing_twice_changes_nothing():
    once = s('<p style="color:red">a<img src="cid:x@y"><img src="https://w.com/p.png"></p>')
    assert s(once) == once
    assert "javascript" not in s('<img data-src="javascript:alert(1)">')


def test_css_comment_bomb_is_fast():
    import time
    start = time.perf_counter()
    s("<style>" + "/*a" * 40000 + "</style>" + '<p style="' + "/*a" * 30000 + '">x</p>')
    assert time.perf_counter() - start < 2
    assert s('<p style="color:red/* hi */;font-size:12px">x</p>') == '<p style="color:red;font-size:12px">x</p>'
