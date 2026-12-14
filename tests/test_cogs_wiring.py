import asyncio
import importlib
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

GUILD_ID = 111


@pytest.fixture
def test_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    import db
    importlib.reload(db)
    db.init_db()
    db.ensure_guild_settings(GUILD_ID)
    with db.get_db() as conn:
        conn.execute("UPDATE guild_settings SET automod_enabled = 1, anti_invite = 1, log_channel = 999 WHERE guild_id = ?", (GUILD_ID,))
        conn.execute("INSERT INTO banned_words (guild_id, word, match_mode) VALUES (?, 'badword', 'contains')", (GUILD_ID,))
        conn.execute("INSERT INTO banned_words (guild_id, word, match_mode) VALUES (?, 'spam', 'exact')", (GUILD_ID,))
        conn.execute("INSERT INTO automod_links (guild_id, link, list_type) VALUES (?, 'evil.com', 'blacklist')", (GUILD_ID,))
        conn.execute("INSERT INTO automod_links (guild_id, link, list_type) VALUES (?, 'youtube.com', 'whitelist')", (GUILD_ID,))
    return db


def _embed(**kw):
    return SimpleNamespace(
        title=kw.get("title"), description=kw.get("description"), url=kw.get("url"),
        author=SimpleNamespace(name=None, url=None), footer=SimpleNamespace(text=None),
        fields=[SimpleNamespace(name=n, value=v) for n, v in kw.get("fields", [])],
        image=SimpleNamespace(url=kw.get("image"), proxy_url=kw.get("image_proxy")),
        thumbnail=SimpleNamespace(url=kw.get("thumbnail"), proxy_url=kw.get("thumbnail_proxy")),
        to_dict=lambda kw=kw: dict(kw),
    )


def _member():
    member = MagicMock(spec=discord.Member)
    member.id = 5
    member.bot = False
    member.mention = "<@5>"
    member.roles = []
    member.guild_permissions = discord.Permissions.none()
    return member


def _message(content="", embeds=(), attachments=(), snapshots=(), author=None):
    return SimpleNamespace(
        id=1, content=content, embeds=list(embeds), attachments=list(attachments), stickers=[],
        message_snapshots=list(snapshots), mentions=[], role_mentions=[], mention_everyone=False,
        guild=SimpleNamespace(id=GUILD_ID, get_member=lambda i: None),
        channel=SimpleNamespace(id=7, send=AsyncMock(), mention="#c"),
        author=author or _member(), delete=AsyncMock(),
    )


def _snapshot(content="", embeds=(), attachments=()):
    return SimpleNamespace(content=content, embeds=list(embeds), attachments=list(attachments), stickers=[])


def _att(name, **kw):
    return SimpleNamespace(filename=name, description=None, id=kw.get("id", 1), size=kw.get("size", 10),
                           content_type=kw.get("content_type"),
                           url=kw.get("url", "https://evil.example/direct.png"),
                           proxy_url=kw.get("proxy_url", f"https://media.discordapp.net/attachments/1/{kw.get('id', 1)}/x.png"))


@pytest.fixture
def automod(test_db):
    from cogs.automod import Automod
    return Automod(MagicMock())


def _removed(message):
    return message.delete.await_count == 1


def _with_poll(message, question, answers):
    message.poll = SimpleNamespace(question=question, answers=[SimpleNamespace(text=a) for a in answers])
    return message


class TestAutomodScan:
    @pytest.mark.parametrize("build", [
        lambda: _message("hello badword"),
        lambda: _message("b a d w o r d"),
        lambda: _message("", embeds=[_embed(fields=[("x", "contains badword here")])]),
        lambda: _message("", attachments=[_att("badword.png")]),
        lambda: _message("", snapshots=[_snapshot("forwarded badword")]),
        lambda: _message("", snapshots=[_snapshot("", embeds=[_embed(description="badword")])]),
        lambda: _message("", snapshots=[_snapshot("", attachments=[_att("badword.exe")])]),
        lambda: _message("join https://discord.gg:443/abc"),
        lambda: _message("join discord.gg./abc"),
        lambda: _message("join https://%64iscord.gg/abc"),
        lambda: _message("go https://youtube.com@evil.com/x"),
        lambda: _message("go https://evil.com/youtube.com"),
        lambda: _message("SPAM!"),
        lambda: _message("b4dw0rd"),
        lambda: _message("5 p 4 m"),
        lambda: _with_poll(_message(""), "is badword allowed?", ["yes", "no"]),
        lambda: _with_poll(_message(""), "fine question", ["yes", "b4dw0rd"]),
        lambda: _message("join https://discord.com/../invite/abc"),
        lambda: _message("join discord.com/./invite/abc"),
        lambda: _message("join discord.com/%2e%2e/invite/abc"),
    ])
    def test_violations_are_removed(self, automod, build):
        message = build()
        asyncio.run(automod._scan(message, check_spam=False))
        assert _removed(message)

    @pytest.mark.parametrize("build", [
        lambda: _message("hello there"),
        lambda: _message("watch https://www.youtube.com/watch?v=1"),
        lambda: _message("spammer is a username"),
        lambda: _message("", attachments=[_att("cat.png")]),
        lambda: _message("I got 5 hits for 455 total!!!"),
    ])
    def test_clean_messages_are_kept(self, automod, build):
        message = build()
        asyncio.run(automod._scan(message, check_spam=False))
        assert not _removed(message)

    def test_edit_to_banned_word_is_removed(self, automod):
        before, after = _message("hello"), _message("hello badword")
        asyncio.run(automod.on_message_edit(before, after))
        assert _removed(after)

    def test_unchanged_edit_is_skipped(self, automod):
        before, after = _message("hello"), _message("hello")
        asyncio.run(automod.on_message_edit(before, after))
        assert not _removed(after)

    def test_embed_added_later_is_scanned(self, automod):
        before = _message("https://example.com")
        after = _message("https://example.com", embeds=[_embed(title="badword page")])
        asyncio.run(automod.on_message_edit(before, after))
        assert _removed(after)

    def test_staff_are_skipped(self, automod):
        message = _message("badword")
        message.author.guild_permissions = discord.Permissions(manage_messages=True)
        asyncio.run(automod._scan(message, check_spam=False))
        assert not _removed(message)

    def test_notice_only_pings_the_author(self, automod):
        message = _message("badword")
        asyncio.run(automod._scan(message, check_spam=False))
        allowed = message.channel.send.await_args.kwargs["allowed_mentions"].to_dict()
        assert allowed["users"] == [5] and allowed["parse"] == []


def _channel_for(log_channel):
    guild = SimpleNamespace(id=GUILD_ID, filesize_limit=10 * 1024 * 1024, get_channel=lambda i: log_channel)
    return guild


def _logged_message(content="", attachments=(), snapshots=()):
    return SimpleNamespace(
        id=1, content=content, attachments=list(attachments), message_snapshots=list(snapshots),
        author=SimpleNamespace(id=5, bot=False), channel=SimpleNamespace(mention="#c"), guild=None,
    )


class TestModLog:
    def _cog(self):
        from cogs.mod_log import ModLog
        return ModLog(MagicMock())

    def test_long_delete_is_logged_with_full_text_attached(self, test_db):
        cog = self._cog()
        channel = SimpleNamespace(send=AsyncMock())
        message = _logged_message("x" * 4900)
        message.guild = _channel_for(channel)
        asyncio.run(cog.on_message_delete(message))
        kwargs = channel.send.await_args.kwargs
        assert len(kwargs["embed"].description) <= 4000
        assert [f.filename for f in kwargs["files"]] == ["message.txt"]

    def test_long_edit_fields_fit_and_files_attached(self, test_db):
        cog = self._cog()
        channel = SimpleNamespace(send=AsyncMock())
        guild = _channel_for(channel)
        before, after = _logged_message("a" * 3000), _logged_message("b" * 3000)
        before.guild = after.guild = guild
        asyncio.run(cog.on_message_edit(before, after))
        kwargs = channel.send.await_args.kwargs
        assert all(len(f.value) <= 1024 for f in kwargs["embed"].fields)
        assert sorted(f.filename for f in kwargs["files"]) == ["after.txt", "before.txt"]

    def test_unsaved_attachment_is_listed(self, test_db):
        cog = self._cog()
        channel = SimpleNamespace(send=AsyncMock())
        message = _logged_message("", attachments=[_att("huge.zip", size=50_000_000)])
        message.guild = _channel_for(channel)
        asyncio.run(cog.on_message_delete(message))
        fields = {f.name: f.value for f in channel.send.await_args.kwargs["embed"].fields}
        assert "huge.zip" in fields["Attachments"] and "not saved" in fields["Attachments"]

    def test_cached_files_are_reuploaded_and_marked_saved(self, test_db):
        cog = self._cog()
        channel = SimpleNamespace(send=AsyncMock())
        message = _logged_message("", attachments=[_att("a.txt", size=3)])
        message.guild = _channel_for(channel)
        cog._cache_put(1, [(b"abc", "a.txt")])
        asyncio.run(cog.on_message_delete(message))
        kwargs = channel.send.await_args.kwargs
        assert [f.filename for f in kwargs["files"]] == ["a.txt"]
        assert "not saved" not in {f.name: f.value for f in kwargs["embed"].fields}["Attachments"]

    def test_upload_failure_falls_back_to_embed_only(self, test_db):
        cog = self._cog()
        error = discord.HTTPException(SimpleNamespace(status=413, reason="too large"), "too large")
        channel = SimpleNamespace(send=AsyncMock(side_effect=[error, None]))
        message = _logged_message("hi", attachments=[_att("a.txt", size=3)])
        message.guild = _channel_for(channel)
        cog._cache_put(1, [(b"abc", "a.txt")])
        asyncio.run(cog.on_message_delete(message))
        assert channel.send.await_count == 2
        assert "files" not in channel.send.await_args.kwargs or not channel.send.await_args.kwargs.get("files")

    def test_cache_is_bounded_by_bytes(self, test_db, monkeypatch):
        import cogs.mod_log as mod_log
        monkeypatch.setattr(mod_log, "CACHE_MAX_BYTES", 10)
        cog = self._cog()
        cog._cache_put(1, [(b"x" * 6, "a")])
        cog._cache_put(2, [(b"x" * 6, "b")])
        assert 1 not in cog._files and 2 in cog._files and cog._cached_bytes == 6

    def test_forwarded_text_is_logged(self, test_db):
        cog = self._cog()
        channel = SimpleNamespace(send=AsyncMock())
        message = _logged_message("", snapshots=[_snapshot("secret forwarded words")])
        message.guild = _channel_for(channel)
        asyncio.run(cog.on_message_delete(message))
        assert "secret forwarded words" in channel.send.await_args.kwargs["embed"].description


class TestScamSources:
    def test_collects_attachments_forwards_and_embed_proxies(self):
        from cogs.scam_detection import collect_sources
        message = _message(
            "look https://i.example.com/pic.png",
            attachments=[_att("a.png", id=1, content_type="image/png")],
            embeds=[_embed(url="https://i.example.com/pic.png",
                           thumbnail="https://i.example.com/pic.png",
                           thumbnail_proxy="https://images-ext-1.discordapp.net/external/abc/pic.png")],
            snapshots=[_snapshot("", attachments=[_att("b.png", id=2, content_type="image/png")])],
        )
        sources = collect_sources(message)
        keys = [s[0] for s in sources]
        assert ("a", 1) in keys and ("a", 2) in keys
        assert ("u", "https://images-ext-1.discordapp.net/external/abc/pic.png") in keys
        urls = [s[1] for s in sources]
        assert all("evil.example" not in u and "i.example.com" not in u for u in urls)

    def test_attachments_are_downloaded_from_the_proxy_not_the_direct_url(self):
        from cogs.scam_detection import collect_sources
        att = _att("a.png", id=1, content_type="image/png",
                   url="https://cdn.discordapp.com/attachments/1/1/a.png",
                   proxy_url="https://media.discordapp.net/attachments/1/1/a.png")
        (source,) = collect_sources(_message(attachments=[att]))
        assert source[1] == "https://media.discordapp.net/attachments/1/1/a.png"

    def test_attacker_hosts_are_never_collected(self):
        from cogs.scam_detection import collect_sources
        message = _message(
            "https://evil.example/scam.png",
            attachments=[_att("a.png", id=1, content_type="image/png", proxy_url="https://evil.example/a.png")],
            embeds=[_embed(image="https://evil.example/e.png", image_proxy=None,
                           thumbnail="https://evil.example/t.png", thumbnail_proxy="https://evil.example/t.png")],
        )
        assert collect_sources(message) == []

    def test_text_links_are_not_fetched(self):
        from cogs.scam_detection import collect_sources
        assert collect_sources(_message("https://evil.example/scam.png https://cdn.discordapp.com/attachments/1/2/x.png")) == []

    def test_non_image_attachments_and_oversized_are_skipped(self):
        from cogs.scam_detection import collect_sources
        message = _message(attachments=[
            _att("a.zip", id=1, content_type="application/zip"),
            _att("big.png", id=2, content_type="image/png", size=50_000_000),
        ])
        assert collect_sources(message) == []

    def test_source_count_is_capped(self):
        from cogs.scam_detection import MAX_SOURCES, collect_sources
        message = _message(attachments=[_att(f"{i}.png", id=i, content_type="image/png") for i in range(30)])
        assert len(collect_sources(message)) == MAX_SOURCES

    def test_total_download_budget_is_capped(self):
        from cogs.scam_detection import MAX_ATTACHMENT_BYTES, MAX_MESSAGE_BYTES, collect_sources
        count = MAX_MESSAGE_BYTES // MAX_ATTACHMENT_BYTES + 3
        message = _message(attachments=[
            _att(f"{i}.png", id=i, content_type="image/png", size=MAX_ATTACHMENT_BYTES) for i in range(count)
        ])
        total = sum(limit for _, _, limit in collect_sources(message))
        assert total <= MAX_MESSAGE_BYTES


class TestScamOcrRobustness:
    def test_corrupt_image_does_not_stop_the_scan(self, test_db, tmp_path, monkeypatch):
        import cogs.scam_detection as scam
        from cogs.scam_detection import ScamDetection
        monkeypatch.setattr(scam, "HASH_FILE", str(tmp_path / "scam_hashes.txt"))
        monkeypatch.setattr(scam, "known_hashes", set())
        cog = ScamDetection(MagicMock())
        calls = []

        async def fake_ocr(digest, data):
            calls.append(data)
            if data == b"corrupt":
                raise OSError("cannot identify image file")
            return "withdraw claim reward casino crypto bonus winner wallet " * 3

        cog._ocr_text = fake_ocr
        message = SimpleNamespace(channel=SimpleNamespace(mention="#c"), author=SimpleNamespace(mention="@u"))
        is_scam, embed, processed, scam_images = asyncio.run(cog._run_ocr(message, [b"corrupt", b"real-scam-image"]))
        assert is_scam is True
        assert calls == [b"corrupt", b"real-scam-image"]


class TestModLogDownloads:
    def test_attachments_are_downloaded_from_the_proxy_url(self, test_db, monkeypatch):
        import cogs.mod_log as mod_log
        from cogs.mod_log import ModLog
        calls = []

        async def fake_download(session, url, max_bytes, slots=None):
            calls.append(url)
            return b"data"

        monkeypatch.setattr(mod_log, "download_discord_file", fake_download)
        cog = ModLog(MagicMock())
        cog.session = object()
        message = _message(attachments=[_att("a.txt", id=1, size=4,
                                             url="https://cdn.discordapp.com/direct", proxy_url="https://media.discordapp.net/proxy")])
        asyncio.run(cog.on_message(message))
        assert calls == ["https://media.discordapp.net/proxy"]
        assert cog._files[1] == [(b"data", "a.txt")]

    def test_per_message_download_budget(self, test_db, monkeypatch):
        import cogs.mod_log as mod_log
        from cogs.mod_log import ModLog
        calls = []

        async def fake_download(session, url, max_bytes, slots=None):
            calls.append(url)
            return b"x"

        monkeypatch.setattr(mod_log, "download_discord_file", fake_download)
        size = mod_log.ATTACHMENT_MAX_BYTES
        count = mod_log.MESSAGE_MAX_BYTES // size + 4
        cog = ModLog(MagicMock())
        cog.session = object()
        message = _message(attachments=[_att(f"{i}.bin", id=i, size=size) for i in range(count)])
        asyncio.run(cog.on_message(message))
        assert len(calls) == mod_log.MESSAGE_MAX_BYTES // size

    def test_poll_text_is_logged(self, test_db):
        from cogs.mod_log import ModLog
        cog = ModLog(MagicMock())
        channel = SimpleNamespace(send=AsyncMock())
        message = _logged_message("")
        message.guild = _channel_for(channel)
        message.poll = SimpleNamespace(question="poll question", answers=[SimpleNamespace(text="answer one"), SimpleNamespace(text=None)])
        asyncio.run(cog.on_message_delete(message))
        description = channel.send.await_args.kwargs["embed"].description
        assert "poll question" in description and "answer one" in description


class TestAutomodPartialBlacklist:
    def _add(self, test_db, *entries):
        with test_db.get_db() as conn:
            for link, kind in entries:
                conn.execute("INSERT INTO automod_links (guild_id, link, list_type) VALUES (?, ?, ?)", (GUILD_ID, link, kind))

    @pytest.mark.parametrize("entry,url,blocked", [
        (".xyz", "https://anything.xyz/a", True),
        (".xyz", "https://xyz.com/a", False),
        ("casino", "https://bestcasino.net/a", True),
        ("casino", "https://example.com/casino", False),
        ("*promo*.com", "https://big-promo-deals.com", True),
        ("*promo*.com", "https://promo.org", False),
    ])
    def test_entry_kinds(self, test_db, automod, entry, url, blocked):
        self._add(test_db, (entry, "blacklist"))
        message = _message(f"look {url}")
        asyncio.run(automod._scan(message, check_spam=False))
        assert _removed(message) is blocked

    def test_whitelisted_domain_beats_blocked_tld(self, test_db, automod):
        self._add(test_db, (".xyz", "blacklist"), ("good.xyz", "whitelist"))
        good, bad = _message("https://good.xyz/page"), _message("https://bad.xyz/page")
        asyncio.run(automod._scan(good, check_spam=False))
        asyncio.run(automod._scan(bad, check_spam=False))
        assert not _removed(good) and _removed(bad)


class TestAutomodFloodResistance:
    def test_each_hostile_message_blocks_the_loop_only_briefly(self, test_db, automod):
        with test_db.get_db() as conn:
            for i in range(300):
                conn.execute("INSERT INTO banned_words (guild_id, word, match_mode) VALUES (?, ?, 'contains')", (GUILD_ID, f"banned{i:03d}word"))

        async def run():
            lags, stop = [], False

            async def heartbeat():
                loop = asyncio.get_running_loop()
                while not stop:
                    start = loop.time()
                    await asyncio.sleep(0.002)
                    lags.append(loop.time() - start - 0.002)

            beat = asyncio.create_task(heartbeat())
            hostile = ["a" * 4000, "a." * 2000, "\u0430" * 4000, "%41" * 1300, "4@$0" * 1000]
            for i in range(60):
                await automod._scan(_message(hostile[i % 5] + str(i)), check_spam=False)
                await asyncio.sleep(0)
            stop = True
            await beat
            return max(lags)

        assert asyncio.run(run()) < 0.1