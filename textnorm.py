import fnmatch
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import unquote

from confusables_data import CONFUSABLES

SQUASH_MIN_LEN = 4
MAX_HOST_LEN = 253
MAX_LABEL_LEN = 63
MAX_PATH_LEN = 2048
MAX_WILDCARDS = 4
MIN_KEYWORD_LEN = 3
MIN_GLOB_LITERALS = 3

_BLANK_CHARS = frozenset("\u2800\u3164\u115f\u1160\uffa0\u180e")
_WORD_RE = re.compile(r"[^\W_]+")
_ASCII_CONTROL = {c: (" " if chr(c) in "\t\n\r\x0b\x0c" else None) for c in (*range(32), 127)}
_NON_ASCII_RUN = re.compile(r"[^\x00-\x7f]+")


def _strip_invisible_run(run: str) -> str:
    out = []
    for ch in run:
        cat = unicodedata.category(ch)
        if cat == "Cf" or ch in _BLANK_CHARS:
            continue
        if cat in ("Zs", "Zl", "Zp"):
            out.append(" ")
        elif cat == "Cc":
            continue
        else:
            out.append(ch)
    return "".join(out)


def _strip_invisible(text: str) -> str:
    text = text.translate(_ASCII_CONTROL)
    if text.isascii():
        return text
    return _NON_ASCII_RUN.sub(lambda m: _strip_invisible_run(m.group()), text)


def _drop_marks(text: str) -> str:
    if text.isascii():
        return text
    return "".join(
        c for c in unicodedata.normalize("NFKD", text)
        if unicodedata.category(c) not in ("Mn", "Me")
    )


def _fold(text: str, table: dict) -> str:
    s = _drop_marks(_strip_invisible(text))
    if table and not s.isascii():
        s = "".join(table.get(c, c) for c in s)
    s = _drop_marks(s.casefold())
    return re.sub(r"\s+", " ", s).strip()


@lru_cache(maxsize=65536)
def _norm_char(ch: str) -> str:
    s = _drop_marks(_strip_invisible_run(ch))
    s = "".join(CONFUSABLES.get(c, c) for c in s)
    return _drop_marks(s.casefold())


@lru_cache(maxsize=512)
def normalize_text(text: str) -> str:
    text = text.translate(_ASCII_CONTROL)
    if text.isascii():
        s = text.casefold()
    else:
        s = "".join(c.casefold() if c < "\x80" else _norm_char(c) for c in text)
    return re.sub(r"\s+", " ", s).strip()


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
_HOST_RE = re.compile(r"(?<![a-z0-9\-.])[a-z0-9\-]++(?:\.[a-z0-9\-]++)++")
_PORT_RE = re.compile(r":[0-9]{1,5}(?![0-9])")
_PATH_RE = re.compile(r"[^\s<>\"'`|()\[\]{}*,;]*")
_QUERY_START = re.compile(r"[?#]")
_SCHEME_RE = re.compile(r"(?:[a-z][a-z0-9+.\-]{0,15}:/{1,3}|(?:https?|hxxps?|ftps?):/{0,3})")


@dataclass(frozen=True)
class Url:
    host: str
    path: str = ""

    @property
    def route(self) -> str:
        m = _QUERY_START.search(self.path)
        return self.path[: m.start()] if m else self.path


def _resolve_path(path: str) -> str:
    if not path:
        return ""
    m = _QUERY_START.search(path)
    base, tail = (path[: m.start()], path[m.start():]) if m else (path, "")
    segments = []
    for seg in base.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if segments:
                segments.pop()
            continue
        segments.append(seg)
    return "/" + "/".join(segments) + tail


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


@lru_cache(maxsize=256)
def extract_urls(text: str) -> tuple[Url, ...]:
    s = _prepare_urls(text)
    n, pos, urls = len(s), 0, []
    while True:
        m = _HOST_RE.search(s, pos)
        if m is None:
            break
        host, end = m.group(), m.end()
        pos = end
        if end < n and s[end] == "@":
            continue
        if s.startswith(".", end):
            end += 1
        port = _PORT_RE.match(s, end)
        if port:
            end = port.end()
        path = ""
        if end < n and s[end] in "/?#":
            raw = _PATH_RE.match(s, end)
            end = raw.end()
            path = _resolve_path(raw.group()[:MAX_PATH_LEN])
        pos = end
        if len(host) > MAX_HOST_LEN or any(len(label) > MAX_LABEL_LEN for label in host.split(".")):
            continue
        urls.append(Url(host, path))
    return tuple(urls)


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
        route = url.route
        for host, prefix in _INVITE_HOSTS.items():
            if not _host_is(url.host, host):
                continue
            if prefix is None:
                if route.strip("/"):
                    return True
            elif route == prefix or route.startswith(prefix + "/"):
                return True
    return False


@dataclass(frozen=True)
class Entry:
    kind: str
    host: str
    path: str = ""


@lru_cache(maxsize=2048)
def parse_entry(entry: str) -> Entry:
    s = _prepare_urls(entry)
    m = _SCHEME_RE.match(s)
    if m:
        s = s[m.end():]
    cut = len(s)
    for ch in "/?#":
        i = s.find(ch)
        if i != -1 and i < cut:
            cut = i
    host, rest = s[:cut], s[cut:]
    host = host.rpartition("@")[2]
    head, sep, port = host.rpartition(":")
    if sep and port.isdigit():
        host = head
    path = Url("", _resolve_path(rest[:MAX_PATH_LEN])).route
    if "*" in host:
        return Entry("glob", host, path)
    if host.startswith("."):
        return Entry("suffix", host.strip("."), path)
    host = host.strip(".")
    return Entry("domain" if "." in host else "keyword", host, path)


def validate_entry(entry: str) -> str | None:
    parsed = parse_entry(entry)
    if not parsed.host:
        return "enter a domain, a .tld, a keyword or a * pattern"
    if len(parsed.host) > MAX_HOST_LEN:
        return "entry is too long"
    if parsed.kind == "glob":
        if parsed.host.count("*") > MAX_WILDCARDS:
            return f"use at most {MAX_WILDCARDS} wildcards"
        if len(parsed.host.replace("*", "")) < MIN_GLOB_LITERALS:
            return f"wildcard patterns need at least {MIN_GLOB_LITERALS} literal characters"
    if parsed.kind == "keyword" and len(parsed.host) < MIN_KEYWORD_LEN:
        return f"keywords need at least {MIN_KEYWORD_LEN} characters"
    return None


def _path_ok(url: Url, path: str) -> bool:
    if not path:
        return True
    prefix = path.rstrip("/")
    route = url.route
    if not route.startswith(prefix):
        return False
    tail = route[len(prefix):]
    return not tail or tail.startswith("/")


def _match_rank(url: Url, entry: Entry):
    if not entry.host or not _path_ok(url, entry.path):
        return None
    if entry.kind == "domain":
        if _host_is(url.host, entry.host):
            return (4, entry.host.count(".") + 1, len(entry.path))
    elif entry.kind == "suffix":
        if url.host.endswith("." + entry.host):
            return (3, entry.host.count(".") + 1, len(entry.path))
    elif entry.kind == "glob":
        if fnmatch.fnmatchcase(url.host, entry.host):
            return (2, len(entry.host.replace("*", "")), len(entry.path))
    elif entry.host in url.host:
        return (1, len(entry.host), len(entry.path))
    return None


def _best_rank(url: Url, entries):
    ranks = [r for r in (_match_rank(url, e) for e in entries) if r is not None]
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