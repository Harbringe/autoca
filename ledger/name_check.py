"""Whether an English-letter name says what the Devanagari the page wrote says.

The reader transliterates a name into English letters and copies the original beside it. A wrong sound (आदित्य read as
"atiya") would file the bill under a party that does not exist, so the two are compared by their consonants, which survive
the many ways a name is spelled in English; vowels, aspiration and doubled letters are ignored. It only flags: nothing is
rewritten. Other scripts are not judged.
"""

from __future__ import annotations

import re

#: Words that differ freely between the two writings (प्रायवेट is "Private"), so they are not compared.
_SKIPPED = frozenset(
    "private pvt limited ltd llp company co corporation and sons brothers traders trading enterprises enterprise stores store "
    "agency agencies shri shree sri ms mr mrs m s".split()
)
_DEVANAGARI = {
    "क": "k", "ख": "k", "ग": "g", "घ": "g", "ङ": "n", "च": "c", "छ": "c", "ज": "j", "झ": "j", "ञ": "n", "ट": "t", "ठ": "t",
    "ड": "d", "ढ": "d", "ण": "n", "त": "t", "थ": "t", "द": "d", "ध": "d", "न": "n", "प": "p", "फ": "f", "ब": "b", "भ": "b",
    "म": "m", "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v", "श": "s", "ष": "s", "स": "s", "ह": "h", "ऋ": "r", "ृ": "r",
    "ं": "n", "ँ": "n",
}


def _squeeze(sounds: str) -> str:
    """Nasals made one, the letters English drops or swaps removed, and doubles collapsed."""
    sounds = sounds.replace("m", "n").replace("y", "").replace("h", "")
    return re.sub(r"(.)\1+", r"\1", sounds)


def _from_english(word: str) -> str:
    word = word.lower()
    for written, sound in (("x", "ks"), ("ph", "f"), ("ch", "C"), ("sh", "s"), ("ck", "k"), ("c", "k"), ("q", "k"),
                           ("w", "v"), ("z", "j"), ("C", "c")):
        word = word.replace(written, sound)
    # ज्ञ is written "dny" or "gy"; it reads as "jn" letter by letter.
    word = word.replace("dny", "jn").replace("gy", "jn")
    return _squeeze(re.sub(r"[aeiou]", "", word))


def _from_devanagari(word: str) -> str:
    return _squeeze("".join(_DEVANAGARI.get(ch, "") for ch in word))


def _close(one: str, other: str) -> bool:
    # "s" for an English plural or a soft "c" is allowed to be there or not at the end.
    return one == other or one.rstrip("s") == other.rstrip("s")


def spelling_differs(english: str, original: str) -> bool:
    """True when some word of the English name has no word in the Devanagari original that sounds like it."""
    written = [w for w in (_from_devanagari(w) for w in re.findall(r"[ऀ-ॿ]+", original or "")) if w]
    if not written:
        return False
    for word in re.findall(r"[A-Za-z]+", english or ""):
        if word.lower() in _SKIPPED or len(word) < 3:
            continue
        sound = _from_english(word)
        if sound and not any(_close(sound, other) for other in written):
            return True
    return False


def sounds_of(name: str) -> tuple[str, ...]:
    """Each word of a name as the consonants it is said with, from either script: Najeer, Nazir and नजीर are all ``njr``.

    The kind of shop and the form of the firm are kept, in one spelling each, so a name still has all its words.
    """
    words = re.findall(r"[A-Za-z]+|[\u0900-\u097f]+", str(name or ""))
    said = (_from_devanagari(w) if w > "\u08ff" else _from_english(w) for w in words)
    return tuple(s for s in said if s)
