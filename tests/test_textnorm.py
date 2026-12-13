import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from textnorm import blocked_link, extract_urls, find_banned, has_invite, normalize_text

INVITES = [
    "https://discord.gg/salc1",
    "https://discord.gg:443/salc1",
    "discord.gg./salc1",
    "https://discord.gg\\salc1",
    "https://%64iscord.gg/salc1",
    "https://%2564iscord.gg/salc1",
    "https://\u0501\u0456\u0455\u0441\u043e\u0433\u0501.gg/salc1",
    "\uff44\uff49\uff53\uff43\uff4f\uff52\uff44\uff0e\uff47\uff47/salc1",
    "dis\u200bcord.gg/salc1",
    "discord\u3002gg/salc1",
    "hxxps://discord[.]gg/salc1",
    "DISCORD.GG/salc1",
    "https://youtube.com@discord.gg/salc1",
    "||discord.gg/salc1||",
    "t.me/scammer",
    "https://discord.com/invite/abc",
    "https://www.discordapp.com/invite/abc",
]

NOT_INVITES = [
    "https://discord.gg",
    "https://discord.com/channels/1/2/3",
    "https://youtube.com/watch?v=x",
    "hello world. gg ez",
    "xdiscord.gg/abc",
    "discord.gg.evil.com",
]


@pytest.mark.parametrize("text", INVITES)
def test_invite_variants_are_detected(text):
    assert has_invite(text)


@pytest.mark.parametrize("text", NOT_INVITES)
def test_normal_links_are_not_invites(text):
    assert not has_invite(text)


class TestHostExtraction:
    def test_userinfo_does_not_hide_real_host(self):
        assert [u.host for u in extract_urls("https://youtube.com@evil.com")] == ["evil.com"]

    def test_backslash_ends_the_host(self):
        assert extract_urls("https://evil.com\\@youtube.com")[0].host == "evil.com"

    def test_subdomain_spoof_keeps_real_host(self):
        assert extract_urls("https://youtube.com.evil.com/x")[0].host == "youtube.com.evil.com"

    def test_trusted_name_in_path_is_not_the_host(self):
        assert extract_urls("https://evil.com/youtube.com")[0].host == "evil.com"

    def test_port_and_trailing_dot_removed(self):
        url = extract_urls("https://Evil.COM.:8443/Path")[0]
        assert url.host == "evil.com"
        assert url.path == "/path"


class TestLinkLists:
    BLACK = ["evil.com"]
    WHITE = ["youtube.com"]

    def test_whitelist_cannot_be_spoofed_with_userinfo(self):
        assert blocked_link("https://youtube.com@evil.com", self.BLACK, self.WHITE)

    def test_whitelist_cannot_be_spoofed_with_path(self):
        assert blocked_link("https://evil.com/youtube.com", self.BLACK, self.WHITE)

    def test_real_whitelisted_host_passes(self):
        assert not blocked_link("https://www.youtube.com/watch?v=1", self.BLACK, self.WHITE)

    def test_empty_blacklist_allows_everything(self):
        assert not blocked_link("https://evil.com", [], self.WHITE)

    def test_more_specific_whitelist_wins(self):
        assert not blocked_link("https://evil.com/safe/page", ["evil.com"], ["evil.com/safe"])

    def test_more_specific_blacklist_wins(self):
        assert blocked_link("https://evil.com/bad", ["evil.com/bad"], ["evil.com"])

    def test_tie_goes_to_blacklist(self):
        assert blocked_link("https://evil.com", ["evil.com"], ["evil.com"])

    def test_path_boundary_respected(self):
        assert blocked_link("https://evil.com/safety", ["evil.com"], ["evil.com/safe"])

    def test_obfuscated_blacklisted_host(self):
        assert blocked_link("https://%65vil.com", self.BLACK, self.WHITE)


RULES = [("badword", "contains"), ("spam", "exact")]


class TestWordFilter:
    @pytest.mark.parametrize("text", [
        "badword", "bad word", "b a d w o r d", "b.a.d.w.o.r.d", "ba dwo rd",
        "B\u0430dw\u043erd", "\uff42\uff41\uff44\uff57\uff4f\uff52\uff44", "ba\u200bdword", "BADWORD",
        "b\u00e4dw\u00f6rd",
    ])
    def test_contains_word_variants(self, text):
        assert find_banned(text, RULES) == "badword"

    @pytest.mark.parametrize("text", ["SPAM!", "s p a m", "spam.", "s.p.a.m", "spam spam"])
    def test_exact_word_variants(self, text):
        assert find_banned(text, RULES) == "spam"

    @pytest.mark.parametrize("text", ["spammer", "this is fine", "was sad", ""])
    def test_clean_text(self, text):
        assert find_banned(text, RULES) is None

    def test_short_words_do_not_match_across_spaces(self):
        assert find_banned("was sad", [("ass", "contains")]) is None
        assert find_banned("you ass", [("ass", "contains")]) == "ass"

    def test_multi_word_exact_phrase(self):
        rules = [("free money", "exact")]
        assert find_banned("get FREE money now", rules)
        assert not find_banned("free moneyball", rules)

    def test_symbol_only_word_still_matches(self):
        assert find_banned("nice \U0001f346", [("\U0001f346", "contains")])


def test_lookalike_normalization():
    assert normalize_text("\u0501\u0456\u0455\u0441\u043e\u0433\u0501") == "discord"
    assert normalize_text("D\u0456scord") == "discord"


LEET_MATCHES = [
    ("b4dword", "badword", "contains"), ("b@dword", "badword", "contains"), ("8@dw0rd", "badword", "contains"),
    ("b4d w0rd", "badword", "contains"), ("b 4 d w 0 r d", "badword", "contains"),
    ("5p4m", "spam", "exact"), ("$p@m", "spam", "exact"), ("sp4m!", "spam", "exact"), ("5 p 4 m", "spam", "exact"),
    ("l1ke", "like", "contains"), ("he11o", "hello", "contains"), ("h3ll0", "hello", "contains"),
    ("sh!t", "shit", "contains"), ("sh|t", "shit", "contains"), ("5h1t", "shit", "contains"),
    ("s+op", "stop", "contains"), ("a55", "ass", "contains"), ("4ss", "ass", "contains"),
    ("@ss", "ass", "contains"), ("\uff14ss", "ass", "contains"), ("h4x0r", "haxor", "contains"),
]

LEET_CLEAN = [
    ("5 hits", "shit", "contains"), ("I got 5 hits", "shit", "contains"),
    ("lol!!!", "loli", "contains"), ("lol!", "loli", "contains"),
    ("455", "ass", "contains"), ("price: 455", "ass", "exact"), ("(um)", "cum", "contains"),
    ("1337", "leet", "contains"), ("wow!", "wowi", "contains"), ("100% sure", "ioo", "contains"),
    ("spam123", "spam", "exact"), ("was sad", "ass", "contains"), ("e3b0c44298fc1c14", "ass", "contains"),
]


class TestLeetspeak:
    @pytest.mark.parametrize("text,word,mode", LEET_MATCHES)
    def test_leet_forms_match(self, text, word, mode):
        assert find_banned(text, [(word, mode)]) == word

    @pytest.mark.parametrize("text,word,mode", LEET_CLEAN)
    def test_ordinary_numbers_and_punctuation_do_not_match(self, text, word, mode):
        assert find_banned(text, [(word, mode)]) is None

    def test_digits_in_a_rule_word_are_taken_literally(self):
        assert find_banned("1488", [("1488", "contains")])
        assert find_banned("i h8 you", [("h8", "contains")])
        assert find_banned("hbo", [("h8", "contains")]) is None

    def test_plain_matching_is_unchanged_by_leet_support(self):
        assert find_banned("badword", RULES) == "badword"
        assert find_banned("this is fine", RULES) is None