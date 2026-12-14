import asyncio
import io
import os
from collections import OrderedDict

import aiohttp
import discord
from discord.ext import commands

import db
from utils import all_attachments, download_discord_file, poll_texts

_FALLBACK_LOG_CHANNEL = int(os.getenv("LOG_CHANNEL_ID", 0))

CACHE_MAX_MESSAGES = 500
CACHE_MAX_BYTES = 128 * 1024 * 1024
ATTACHMENT_MAX_BYTES = 8 * 1024 * 1024
MESSAGE_MAX_BYTES = 24 * 1024 * 1024
DOWNLOAD_CONCURRENCY = 4
DESCRIPTION_MAX = 4000
FIELD_MAX = 1024
MAX_FILES = 10

ACTION_COLORS = {
    "kick":             discord.Color.orange(),
    "ban":              discord.Color.red(),
    "unban":            discord.Color.green(),
    "mute":             discord.Color.dark_orange(),
    "unmute":           discord.Color.teal(),
    "warn":             discord.Color.yellow(),
    "softban":          discord.Color.dark_red(),
    "lock":             discord.Color.dark_gray(),
    "unlock":           discord.Color.light_gray(),
    "purge":            discord.Color.greyple(),
    "lockdown_enable":  discord.Color.red(),
    "lockdown_disable": discord.Color.green(),
}



def _clip(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[: limit - 1] + "\u2026", True


def _size(num: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024


def _log_text(message: discord.Message) -> str:
    parts = []
    if message.content:
        parts.append(message.content)
    for snapshot in getattr(message, "message_snapshots", []):
        parts.append(f"[Forwarded] {snapshot.content}" if snapshot.content else "[Forwarded message]")
    poll = poll_texts(message)
    if poll:
        parts.append("[Poll] " + " | ".join(poll))
    return "\n\n".join(parts)


class ModLog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.session: aiohttp.ClientSession | None = None
        self._files: OrderedDict[int, list[tuple[bytes, str]]] = OrderedDict()
        self._cached_bytes = 0
        self._download_slots = asyncio.Semaphore(DOWNLOAD_CONCURRENCY)

    async def cog_load(self):
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))

    async def cog_unload(self):
        if self.session:
            await self.session.close()

    def _cache_put(self, message_id: int, files: list[tuple[bytes, str]]):
        self._cache_pop(message_id)
        self._files[message_id] = files
        self._cached_bytes += sum(len(data) for data, _ in files)
        while self._files and (len(self._files) > CACHE_MAX_MESSAGES or self._cached_bytes > CACHE_MAX_BYTES):
            _, evicted = self._files.popitem(last=False)
            self._cached_bytes -= sum(len(data) for data, _ in evicted)

    def _cache_pop(self, message_id: int) -> list[tuple[bytes, str]]:
        files = self._files.pop(message_id, [])
        self._cached_bytes -= sum(len(data) for data, _ in files)
        return files

    async def _download(self, attachment: discord.Attachment) -> bytes | None:
        return await download_discord_file(
            self.session, attachment.proxy_url, ATTACHMENT_MAX_BYTES, self._download_slots
        )

    def _log_channel_id(self, guild_id: int) -> int:
        settings = db.get_guild_settings(guild_id)
        if settings and settings["log_channel"]:
            return settings["log_channel"]
        return _FALLBACK_LOG_CHANNEL

    async def post(self, guild: discord.Guild, embed: discord.Embed, files: list = None):
        channel_id = self._log_channel_id(guild.id)
        if not channel_id:
            return
        channel = guild.get_channel(channel_id)
        if channel is None:
            return
        try:
            await channel.send(embed=embed, files=files or [])
        except discord.HTTPException:
            if not files:
                return
            embed.add_field(name="Note", value="Attachments could not be uploaded to this channel.", inline=False)
            try:
                await channel.send(embed=embed)
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_mod_action(self, action: str, moderator, target, reason: str | None, guild: discord.Guild, duration: str = None):
        with db.get_db() as conn:
            case_number = db.next_case_number(conn, guild.id)
            conn.execute(
                "INSERT INTO mod_actions (guild_id, case_number, action, target_id, moderator_id, moderator_display, reason, duration) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (guild.id, case_number, action, target.id, moderator.id, None, reason, duration)
            )

        embed = discord.Embed(
            title=f"Case #{case_number} \u2014 {action.replace('_', ' ').capitalize()}",
            color=ACTION_COLORS.get(action, discord.Color.blurple()),
            timestamp=discord.utils.utcnow()
        )

        if isinstance(target, (discord.Member, discord.User)):
            embed.add_field(name="User", value=f"{target} ({target.id})", inline=True)
        elif isinstance(target, discord.abc.GuildChannel):
            embed.add_field(name="Channel", value=f"{target.mention} ({target.id})", inline=True)
        elif isinstance(target, discord.Guild):
            embed.add_field(name="Server", value=f"{target.name} ({target.id})", inline=True)
        else:
            embed.add_field(name="Target", value=f"{target}", inline=True)

        embed.add_field(name="Moderator", value=f"{moderator} ({moderator.id})", inline=True)
        if duration:
            embed.add_field(name="Duration", value=duration, inline=True)
        if reason:
            embed.add_field(name="Reason", value=reason, inline=False)

        await self.post(guild, embed)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild or self.session is None:
            return
        attachments, budget = [], MESSAGE_MAX_BYTES
        for a in all_attachments(message):
            if a.size <= ATTACHMENT_MAX_BYTES and a.size <= budget:
                attachments.append(a)
                budget -= a.size
        if not attachments:
            return
        results = await asyncio.gather(*(self._download(a) for a in attachments))
        files = [(data, a.filename) for a, data in zip(attachments, results) if data is not None]
        if files:
            self._cache_put(message.id, files)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        embed = discord.Embed(
            title="Member joined",
            description=f"{member.mention} ({member})",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow()
        )
        embed.add_field(name="Account age", value=discord.utils.format_dt(member.created_at, "R"))
        embed.set_thumbnail(url=member.display_avatar.url)
        await self.post(member.guild, embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        embed = discord.Embed(
            title="Member left",
            description=f"{member} ({member.id})",
            color=discord.Color.dark_gray(),
            timestamp=discord.utils.utcnow()
        )
        await self.post(member.guild, embed)

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        cached = self._cache_pop(message.id)
        text = _log_text(message)
        files = []
        if text.strip():
            description, clipped = _clip(text, DESCRIPTION_MAX)
            if clipped:
                files.append(discord.File(io.BytesIO(text.encode("utf-8")), filename="message.txt"))
        else:
            description = "*[no text content]*"
        embed = discord.Embed(
            title="Message deleted",
            description=description,
            color=discord.Color.dark_red(),
            timestamp=discord.utils.utcnow()
        )
        embed.add_field(name="Author", value=f"{message.author} ({message.author.id})", inline=True)
        embed.add_field(name="Channel", value=message.channel.mention, inline=True)

        budget = message.guild.filesize_limit - sum(f.fp.getbuffer().nbytes for f in files)
        saved = set()
        for data, name in cached:
            if len(files) >= MAX_FILES:
                break
            if len(data) <= budget:
                files.append(discord.File(io.BytesIO(data), filename=name))
                saved.add((name, len(data)))
                budget -= len(data)

        attachments = all_attachments(message)
        if attachments:
            lines = []
            for a in attachments:
                note = "" if (a.filename, a.size) in saved else " (not saved)"
                lines.append(f"`{a.filename.replace(chr(96), chr(39))}` {_size(a.size)}{note}")
            value, _ = _clip("\n".join(lines), FIELD_MAX)
            embed.add_field(name="Attachments", value=value, inline=False)
        await self.post(message.guild, embed, files=files)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if before.author.bot or not before.guild:
            return
        old, new = _log_text(before), _log_text(after)
        if old == new:
            return
        embed = discord.Embed(
            title="Message edited",
            color=discord.Color.blue(),
            timestamp=discord.utils.utcnow()
        )
        files = []
        for label, text, filename in (("Before", old, "before.txt"), ("After", new, "after.txt")):
            if text.strip():
                value, clipped = _clip(text, FIELD_MAX)
                if clipped:
                    files.append(discord.File(io.BytesIO(text.encode("utf-8")), filename=filename))
            else:
                value = "*empty*"
            embed.add_field(name=label, value=value, inline=False)
        embed.add_field(name="Author", value=f"{before.author} ({before.author.id})", inline=True)
        embed.add_field(name="Channel", value=before.channel.mention, inline=True)
        await self.post(before.guild, embed, files=files)


async def setup(bot):
    await bot.add_cog(ModLog(bot))