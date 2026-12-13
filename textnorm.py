import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import unquote

from confusables_data import CONFUSABLES

SQUASH_MIN_LEN = 4

_BLANK_CHARS = frozenset("\u2800\u3164\u115f\u1160\uffa0\u180e")
_WORD_RE = re.compile(r"[^\W_]+")


def _strip_invisible(text: str) -> str:
    out = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat == "Cf" or ch in _BLANK_CHARS:
            continue
        if cat in ("Zs", "Zl", "Zp") or ch in "\t\n\r\x0b\x0c":
            out.append(" ")
        elif cat == "Cc":
            continue
        else:
            out.append(ch)
    return "".join(out)


def _drop_marks(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", text)
        if unicodedata.category(c) not in ("Mn", "Me")
    )


def _fold(text: str, table: dict) -> str:
    s = _drop_marks(_strip_invisible(text))
    if table:
        s = "".join(table.get(c, c) for c in s)
    s = _drop_marks(s.casefold())
    return re.sub(r"\s+", " ", s).strip()


def normalize_text(text: str) -> str:
    return _fold(text, CONFUSABLES)


def _merged_runs(words: list[str]) -> list[str]:
    runs, run = [], []
    for w in words + [""]:
        if len(w) == 1:
            run.append(w)
        else:
            if len(run) > 1:
                runs.append("".join(run))
            run = []
    return runs


@lru_cache(maxsize=4096)
def _prep_word(word: str):
    norm = normalize_text(word)
    words = _WORD_RE.findall(norm)
    return norm, "".join(words), " ".join(words), len(words)


_SEPARATOR_SPLIT = re.compile(r"((?:[^\w@$!|+]|_)+)")
_LEET_CHARS = re.compile(r"[01345789@$!|+]")
_LEET_BASE = {"0": "o", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "9": "g", "@": "a", "$": "s", "+": "t"}
_LEET_AMBIGUOUS = frozenset("1!|")
_LEET_INNER_ONLY = frozenset("!|+")
_LEET_SHORT_UNIT = 4


def _fold_unit(unit: str, variant: str) -> str:
    out, subs, letters = [], 0, 0
    last = len(unit) - 1
    for i, ch in enumerate(unit):
        mapped = variant if ch in _LEET_AMBIGUOUS else _LEET_BASE.get(ch)
        if mapped is not None and ch in _LEET_INNER_ONLY:
            inside = 0 < i < last and unit[i - 1].isalnum() and unit[i + 1].isalnum()
            if not inside:
                mapped = None
        if mapped is None:
            out.append(ch)
            letters += ch.isalpha()
        else:
            out.append(mapped)
            subs += 1
    if letters >= 1 and (subs <= letters or len(unit) <= _LEET_SHORT_UNIT):
        return "".join(out)
    return unit


def _fold_leet(text: str, variant: str) -> str:
    if not _LEET_CHARS.search(text):
        return text
    parts = _SEPARATOR_SPLIT.split(text)
    i, n = 0, len(parts)
    while i < n:
        if len(parts[i]) > 1:
            parts[i] = _fold_unit(parts[i], variant)
            i += 2
            continue
        run, j = [], i
        while j < n and len(parts[j]) == 1:
            run.append(j)
            j += 2
        if len(run) >= 2:
            folded = _fold_unit("".join(parts[k] for k in run), variant)
            for k, ch in zip(run, folded):
                parts[k] = ch
        i = j if j > i else i + 2
    return "".join(parts)


def _text_forms(norm: str) -> list[str]:
    forms = [norm]
    for variant in ("i", "l"):
        folded = _fold_leet(norm, variant)
        if folded not in forms:
            forms.append(folded)
    return forms


def _context(norm: str):
    words = _WORD_RE.findall(norm)
    return norm, "".join(words), f" {' '.join(words)} ", set(words) | set(_merged_runs(words))


def _matches(ctx, prepared, mode: str) -> bool:
    norm, squashed, padded, tokens = ctx
    w_norm, w_squash, w_phrase, w_count = prepared
    if not w_squash:
        return mode == "contains" and bool(w_norm) and w_norm in norm
    if mode == "exact":
        if w_count == 1:
            return w_squash in tokens
        return f" {w_phrase} " in padded
    if w_norm in norm:
        return True
    return len(w_squash) >= SQUASH_MIN_LEN and w_squash in squashed


def find_banned(text: str, rules) -> str | None:
    contexts = [_context(form) for form in _text_forms(normalize_text(text))]
    for word, mode in rules:
        prepared = _prep_word(word)
        if any(_matches(ctx, prepared, mode) for ctx in contexts):
            return word
    return None


_URL_CHAR_MAP = str.maketrans({
    "\\": "/",
    "\u3002": ".", "\uff61": ".", "\u2024": ".", "\ufe52": ".",
    "\u2215": "/", "\u2044": "/", "\u29f8": "/", "\u2571": "/",
    "\ua789": ":", "\u2236": ":",
})
_OBFUSCATED_DOT = re.compile(r"\s*[\(\[\{<]\s*(?:\.|dot)\s*[\)\]\}>]\s*")
_SPOKEN_DOT = re.compile(r"(?<=[a-z0-9])\s+dot\s+(?=[a-z0-9])")
_DOT_SPACES = re.compile(r"\s*\.\s*")
_URL_RE = re.compile(
    r"(?:[a-z][a-z0-9+.\-]*:)?/{0,3}"
    r"(?:[^\s/?#@<>\"'`]*@)?"
    r"(?P<host>[a-z0-9\-]+(?:\.[a-z0-9\-]+)+)\.?"
    r"(?::\d{1,5})?"
    r"(?P<path>[/?#][^\s<>\"'`]*)?"
)


@dataclass(frozen=True)
class Url:
    host: str
    path: str


def _prepare_urls(text: str) -> str:
    s = normalize_text(text)
    for _ in range(3):
        decoded = unquote(s)
        if decoded == s:
            break
        s = normalize_text(decoded)
    s = s.translate(_URL_CHAR_MAP)
    s = _OBFUSCATED_DOT.sub(".", s)
    s = _SPOKEN_DOT.sub(".", s)
    return _DOT_SPACES.sub(".", s)


def extract_urls(text: str) -> list[Url]:
    urls = []
    for m in _URL_RE.finditer(_prepare_urls(text)):
        urls.append(Url(m.group("host").strip("."), m.group("path") or ""))
    return urls


_INVITE_HOSTS = {
    "discord.gg": None,
    "discord.me": None,
    "discord.io": None,
    "discord.li": None,
    "dsc.gg": None,
    "invite.gg": None,
    "t.me": None,
    "telegram.me": None,
    "telegram.dog": None,
    "discord.com": "/invite",
    "discordapp.com": "/invite",
}


def _host_is(url_host: str, host: str) -> bool:
    return url_host == host or url_host.endswith("." + host)


def has_invite(text: str) -> bool:
    for url in extract_urls(text):
        for host, prefix in _INVITE_HOSTS.items():
            if not _host_is(url.host, host):
                continue
            if prefix is None:
                if url.path.strip("/"):
                    return True
            elif url.path.startswith(prefix):
                return True
    return False


def parse_entry(entry: str) -> tuple[str, str]:
    urls = extract_urls(entry)
    if urls:
        return urls[0].host, urls[0].path
    s = normalize_text(entry).strip("/ ")
    host, _, rest = s.partition("/")
    return host, ("/" + rest if rest else "")


def _match_rank(url: Url, host: str, path: str):
    if not host or not _host_is(url.host, host):
        return None
    if path:
        p = path.rstrip("/")
        if not url.path.startswith(p):
            return None
        tail = url.path[len(p):]
        if tail and tail[0] not in "/?#":
            return None
    return (host.count(".") + 1, len(path))


def _best_rank(url: Url, entries):
    ranks = [r for r in (_match_rank(url, h, p) for h, p in entries) if r is not None]
    return max(ranks) if ranks else None


def blocked_link(text: str, blacklist, whitelist) -> Url | None:
    if not blacklist:
        return None
    blacks = [parse_entry(e) for e in blacklist]
    whites = [parse_entry(e) for e in whitelist]
    for url in extract_urls(text):
        black = _best_rank(url, blacks)
        if black is None:
            continue
        white = _best_rank(url, whites)
        if white is None or black >= white:
            return url
    return None