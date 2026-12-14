import asyncio
import importlib
import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import utils


@pytest.fixture
def test_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    import db
    importlib.reload(db)
    db.init_db()
    return db


class TestMuteStorage:
    def test_roundtrip_and_replace(self, test_db):
        test_db.set_mute(1, 2, 30, 1000)
        assert test_db.get_mute(1, 2)["expires_at"] == 1000
        test_db.set_mute(1, 2, 30, None)
        assert test_db.get_mute(1, 2)["expires_at"] is None
        assert len(test_db.all_mutes()) == 1

    def test_timeout_mutes_have_no_role(self, test_db):
        test_db.set_mute(1, 2, None, 1000)
        assert test_db.get_mute(1, 2)["role_id"] is None

    def test_clear(self, test_db):
        test_db.set_mute(1, 2, 30, 1000)
        test_db.clear_mute(1, 2)
        assert test_db.get_mute(1, 2) is None

    def test_legacy_timed_mutes_are_migrated(self, test_db):
        with test_db.get_db() as conn:
            conn.execute("INSERT INTO timed_mutes (guild_id, user_id, role_id, expires_at) VALUES (5, 6, 7, 999)")
        test_db.init_db()
        row = test_db.get_mute(5, 6)
        assert (row["role_id"], row["expires_at"]) == (7, 999)
        with test_db.get_db() as conn:
            assert conn.execute("SELECT COUNT(*) FROM timed_mutes").fetchone()[0] == 0


def _bot(role_removed):
    member = SimpleNamespace(remove_roles=role_removed)
    role = SimpleNamespace(id=30)
    guild = SimpleNamespace(
        get_role=lambda rid: role if rid == 30 else None,
        get_member=lambda uid: member,
        fetch_member=AsyncMock(return_value=member),
    )
    return SimpleNamespace(get_guild=lambda gid: guild)


class TestUnmuteAfter:
    def test_expiry_removes_role_and_clears_row(self, test_db):
        removed = AsyncMock()
        test_db.set_mute(1, 2, 30, 500)
        asyncio.run(utils.unmute_after(_bot(removed), 1, 2, 0, 500))
        removed.assert_awaited_once()
        assert test_db.get_mute(1, 2) is None

    def test_upgrade_to_permanent_survives_old_timer(self, test_db):
        removed = AsyncMock()
        test_db.set_mute(1, 2, 30, 500)
        test_db.set_mute(1, 2, 30, None)
        asyncio.run(utils.unmute_after(_bot(removed), 1, 2, 0, 500))
        removed.assert_not_awaited()
        assert test_db.get_mute(1, 2) is not None

    def test_extension_survives_old_timer(self, test_db):
        removed = AsyncMock()
        test_db.set_mute(1, 2, 30, 500)
        test_db.set_mute(1, 2, 30, 900)
        asyncio.run(utils.unmute_after(_bot(removed), 1, 2, 0, 500))
        removed.assert_not_awaited()
        assert test_db.get_mute(1, 2)["expires_at"] == 900

    def test_manual_unmute_cancels_timer(self, test_db):
        removed = AsyncMock()
        test_db.set_mute(1, 2, 30, 500)
        test_db.clear_mute(1, 2)
        asyncio.run(utils.unmute_after(_bot(removed), 1, 2, 0, 500))
        removed.assert_not_awaited()


class _Channel:
    def __init__(self, overwrite=None, target=None):
        self._overwrite = overwrite
        self.overwrites = {target: overwrite} if overwrite is not None else {}
        self.set_permissions = AsyncMock()

    def overwrites_for(self, target):
        return self._overwrite or discord.PermissionOverwrite()


class TestSetSendMessages:
    def test_lock_keeps_hidden_channel_hidden(self):
        target = object()
        channel = _Channel(discord.PermissionOverwrite(view_channel=False), target)
        asyncio.run(utils.set_send_messages(channel, target, False))
        overwrite = channel.set_permissions.await_args.kwargs["overwrite"]
        assert overwrite.view_channel is False
        assert overwrite.send_messages is False

    def test_restore_does_not_reveal_channel(self):
        target = object()
        channel = _Channel(discord.PermissionOverwrite(view_channel=False, send_messages=False), target)
        asyncio.run(utils.set_send_messages(channel, target, None))
        overwrite = channel.set_permissions.await_args.kwargs["overwrite"]
        assert overwrite.view_channel is False
        assert overwrite.send_messages is None

    def test_empty_overwrite_is_deleted(self):
        target = object()
        channel = _Channel(discord.PermissionOverwrite(send_messages=False), target)
        asyncio.run(utils.set_send_messages(channel, target, None))
        assert channel.set_permissions.await_args.kwargs["overwrite"] is None

    def test_nothing_to_delete_makes_no_call(self):
        channel = _Channel()
        asyncio.run(utils.set_send_messages(channel, object(), None))
        channel.set_permissions.assert_not_awaited()


def _embed(**kw):
    return SimpleNamespace(
        title=kw.get("title"), description=kw.get("description"), url=kw.get("url"),
        author=SimpleNamespace(name=kw.get("author"), url=None), footer=SimpleNamespace(text=kw.get("footer")),
        fields=[SimpleNamespace(name=n, value=v) for n, v in kw.get("fields", [])],
    )


def _src(content="", embeds=(), attachments=(), stickers=()):
    return SimpleNamespace(content=content, embeds=list(embeds), attachments=list(attachments), stickers=list(stickers))


class TestCollectText:
    def test_includes_embeds_filenames_and_forwards(self):
        att = SimpleNamespace(filename="badword.png", description="alt text")
        forwarded = _src(content="forwarded words", embeds=[_embed(title="fwd title")],
                         attachments=[SimpleNamespace(filename="fwd.exe", description=None)])
        message = _src(content="hello", embeds=[_embed(description="embed body", fields=[("n", "field value")], footer="foot")],
                       attachments=[att], stickers=[SimpleNamespace(name="stickername")])
        message.message_snapshots = [forwarded]
        text = utils.collect_text(message)
        for expected in ["hello", "embed body", "field value", "foot", "badword.png", "alt text",
                         "stickername", "forwarded words", "fwd title", "fwd.exe"]:
            assert expected in text

    def test_content_text_includes_forward_but_not_embeds(self):
        message = _src(content="a", embeds=[_embed(description="embed only")])
        message.message_snapshots = [_src(content="b")]
        assert utils.content_text(message) == "a\nb"

    def test_all_attachments_includes_forwards(self):
        message = _src(attachments=["one"])
        message.message_snapshots = [_src(attachments=["two"])]
        assert utils.all_attachments(message) == ["one", "two"]


class _Role:
    def __init__(self, position):
        self.id = 30
        self.position = position

    def __ge__(self, other):
        return self.position >= other.position

    def __hash__(self):
        return hash(self.id)


def _guild(mute_role=None):
    return SimpleNamespace(
        id=1,
        me=SimpleNamespace(top_role=_Role(100)),
        get_role=lambda rid: mute_role if mute_role is not None and rid == mute_role.id else None,
    )


def _member(user_id=2):
    return SimpleNamespace(
        id=user_id, add_roles=AsyncMock(), timeout=AsyncMock(), timed_out_until=None, roles=[],
        guild=None, __str__=lambda self: "member",
    )


class TestMuteLifecycle:
    def _cog(self):
        from cogs.moderation import Moderation
        return Moderation(MagicMock())

    def _setup(self, test_db):
        test_db.ensure_guild_settings(1)
        with test_db.get_db() as conn:
            conn.execute("UPDATE guild_settings SET mute_role_id = 30 WHERE guild_id = 1")

    def test_timed_mute_is_recorded_then_upgraded_to_permanent(self, test_db):
        self._setup(test_db)
        cog, guild, member = self._cog(), _guild(_Role(10)), _member()

        async def run():
            ok, _ = await cog._mute(SimpleNamespace(), member, "1h", None, guild)
            assert ok
            timed = test_db.get_mute(1, 2)["expires_at"]
            ok, _ = await cog._mute(SimpleNamespace(), member, None, None, guild)
            assert ok
            return timed

        timed = asyncio.run(run())
        assert isinstance(timed, int)
        assert test_db.get_mute(1, 2)["expires_at"] is None

    def test_timeout_fallback_is_recorded_without_a_role(self, test_db):
        test_db.ensure_guild_settings(1)
        cog, guild, member = self._cog(), _guild(None), _member()
        ok, _ = asyncio.run(cog._mute(SimpleNamespace(), member, "30m", None, guild))
        assert ok
        member.timeout.assert_awaited_once()
        row = test_db.get_mute(1, 2)
        assert row["role_id"] is None and row["expires_at"] is not None

    def test_rejoin_restores_permanent_role_mute(self, test_db):
        cog, role = self._cog(), _Role(10)
        test_db.set_mute(1, 2, 30, None)
        member = _member()
        member.guild = _guild(role)
        asyncio.run(cog.on_member_join(member))
        member.add_roles.assert_awaited_once()

    def test_rejoin_restores_unexpired_timed_mute(self, test_db):
        cog, role = self._cog(), _Role(10)
        test_db.set_mute(1, 2, 30, int(time.time()) + 600)
        member = _member()
        member.guild = _guild(role)
        asyncio.run(cog.on_member_join(member))
        member.add_roles.assert_awaited_once()

    def test_rejoin_after_expiry_does_not_mute_and_clears_record(self, test_db):
        cog, role = self._cog(), _Role(10)
        test_db.set_mute(1, 2, 30, int(time.time()) - 5)
        member = _member()
        member.guild = _guild(role)
        asyncio.run(cog.on_member_join(member))
        member.add_roles.assert_not_awaited()
        assert test_db.get_mute(1, 2) is None

    def test_rejoin_reapplies_remaining_timeout(self, test_db):
        cog = self._cog()
        test_db.set_mute(1, 2, None, int(time.time()) + 600)
        member = _member()
        member.guild = _guild(None)
        asyncio.run(cog.on_member_join(member))
        member.timeout.assert_awaited_once()
        assert 500 < member.timeout.await_args.args[0].total_seconds() <= 600

    def test_unmuted_member_is_not_remuted_on_rejoin(self, test_db):
        cog = self._cog()
        member = _member()
        member.guild = _guild(_Role(10))
        asyncio.run(cog.on_member_join(member))
        member.add_roles.assert_not_awaited()


class TestPollsAndLimits:
    def test_poll_question_and_answers_are_scanned(self):
        message = _src(content="hi")
        message.message_snapshots = []
        message.poll = SimpleNamespace(question="slur question", answers=[SimpleNamespace(text="slur answer"), SimpleNamespace(text=None)])
        text = utils.collect_text(message)
        assert "slur question" in text and "slur answer" in text

    def test_scanned_text_is_capped(self):
        message = _src(content="x" * 40000)
        message.message_snapshots = []
        assert len(utils.collect_text(message)) == utils.MAX_SCAN_CHARS


class TestDiscordMediaHosts:
    @pytest.mark.parametrize("url", [
        "https://cdn.discordapp.com/attachments/1/2/a.png?ex=1&is=2&hm=3",
        "https://media.discordapp.net/attachments/1/2/a.png",
        "https://images-ext-1.discordapp.net/external/x/a.png",
    ])
    def test_discord_hosts_allowed(self, url):
        assert utils.is_discord_media_url(url)

    @pytest.mark.parametrize("url", [
        "http://cdn.discordapp.com/a.png", "https://discordapp.net.evil.com/a.png", "https://evil.com/cdn.discordapp.com/a.png",
        "https://cdn.discordapp.com.evil.com/a", "https://cdn.discordapp.com@evil.com/a", "https://cdn.discordapp.com:8443/a",
        "https://evil.com/?u=cdn.discordapp.net", "https://attacker.example/pic.png", "", None,
    ])
    def test_everything_else_refused(self, url):
        assert not utils.is_discord_media_url(url)

    def test_other_hosts_are_never_contacted(self):
        class Exploding:
            def get(self, *a, **k):
                raise AssertionError("must not contact the network")

        assert asyncio.run(utils.download_discord_file(Exploding(), "https://attacker.example/pic.png", 1000)) is None