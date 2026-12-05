"""What the search box counts as a hit.

A plain substring match made "Ark" find every mail we ever sent: the signature says "Marketing Manager", and the
KOL's answer quotes it back. So a query of Latin letters and digits matches where a word starts, the way a person
reads it: "Ark" finds ArkRiverTCG and Arknights, not Marketing or dark. A capital after a small letter starts a
word too (MrPuzzle has Puzzle), so does a capital that ends a run of capitals before small letters (TCGArk has Ark),
and so does a change between letters and digits (Kova777z has 777). Case is ignored. Words of the query may be split
by any white space in the text ("Red  Fern" across a line break).

A query in a script that puts no spaces between words (Chinese, Japanese, Korean, Thai, Lao, Khmer, Burmese) keeps
the substring match: there is no word start to look for.
"""

from __future__ import annotations

import re
from typing import Callable

_NO_SPACES = re.compile(
    "[฀-໿"          # Thai, Lao
    "က-႟"           # Myanmar
    "ក-៿"           # Khmer
    "　-ㇿ"           # CJK punctuation, kana, Bopomofo, Hangul compatibility jamo
    "㐀-䶿一-鿿가-힯豈-﫿＀-￯"
    "\U00020000-\U0003134f]")  # CJK extensions B and later


def by_words(q: str) -> bool:
    """True when the query is matched at word starts, False when it is matched anywhere."""
    return not _NO_SPACES.search(q)


def _starts_word(text: str, i: int) -> bool:
    if i == 0:
        return True
    before, here = text[i - 1], text[i]
    if not before.isalnum():
        return True
    if here.isupper() and (before.islower() or (before.isupper() and text[i + 1:i + 2].islower())):
        return True
    return before.isdigit() != here.isdigit()


def find(q: str, text: str) -> int:
    """Where in text the query first matches by the rule of matcher(q) (a word start for Latin letters and
    digits; anywhere for a script without spaces): the index of that place, or -1."""
    if not text:
        return -1
    if not by_words(q):
        low = text.casefold()
        return low.find(q.casefold()) if len(low) == len(text) else text.lower().find(q.lower())
    words = q.split()
    phrase = re.compile(r"\s+".join(re.escape(w) for w in words), re.IGNORECASE)
    edge = q[:1].isalnum()
    pos = 0
    while m := phrase.search(text, pos):
        if not edge or _starts_word(text, m.start()):
            return m.start()
        pos = m.start() + 1
    return -1


def matcher(q: str) -> Callable[[str], bool]:
    """A test of one text against the query (already stripped and with single spaces). Its .needle is the query as
    a plain substring search sees it (casefolded), the way the server's IMAP TEXT search matched."""
    needle = q.casefold()
    if not by_words(q):
        def anywhere(text: str) -> bool:
            return needle in (text or "").casefold()
        anywhere.needle = needle
        return anywhere
    words = q.split()
    first = words[0].lower()
    phrase = re.compile(r"\s+".join(re.escape(w) for w in words), re.IGNORECASE)
    edge = q[:1].isalnum()  # "@gmail.com" or "#123" needs no word start before it

    def test(text: str) -> bool:
        if not text:
            return False
        low = text.lower()
        i = low.find(first)  # a plain find first: most texts (30 KB bodies) end here, as fast as the old search
        if i < 0:
            return False
        if len(words) == 1 and len(low) == len(text):  # lower() kept every position: check the finds themselves
            while i >= 0:
                if not edge or _starts_word(text, i):
                    return True
                i = low.find(first, i + 1)
            return False
        pos = 0
        while m := phrase.search(text, pos):  # every start, overlapping ones too ("ana" in "banana ana")
            if not edge or _starts_word(text, m.start()):
                return True
            pos = m.start() + 1
        return False
    test.needle = needle
    return test
