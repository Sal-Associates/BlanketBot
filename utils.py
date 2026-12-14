import asyncio
import re
from datetime import timedelta
from urllib.parse import urlsplit

import aiohttp
import discord

MAX_SCAN_CHARS = 16000
MAX_REDIRECTS = 3

MENTION_RE = re.compile(r"^<@!?(\d+)>$")
SNOWFLAKE_RE = re.compile(r"^\d{17,20}$")



def error_embed(message: str) -> discord.Embed:
    return discord.Embed(description=message, color=discord.Color.red())


_DURATION_RE = re.compile(
    r"^(\d+)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)$",
    re.IGNORECASE,
)


def parse_duration(s: str | None) -> timedelta | None:
    if not s:
        return None
    match = _DURATION_RE.match(s.strip())
    if not match:
        return None
    value, unit = int(match.group(1)), match.group(2).lower()
    if unit.startswith("s"):
        return timedelta(seconds=value)
    if unit.startswith("m"):
        return timedelta(minutes=value)
    if unit.startswith("h"):
        return timedelta(hours=value)
    return timedelta(days=value)


def format_duration(td: timedelta) -> str:
    total = int(td.total_seconds())
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds and not days:
        parts.append(f"{seconds}s")
    return " ".join(parts) or "0s"


def success(msg: str) -> str:
    return f"✅ {msg}"


def error(msg: str) -> str:
    return f"❌ {msg}"


def resolve_member(guild: discord.Guild, value: str | None) -> discord.Member | None:
    if not value:
        return None
    mention = MENTION_RE.match(value.strip())
    if mention:
        return guild.get_member(int(mention.group(1)))
    if SNOWFLAKE_RE.match(value.strip()):
        return guild.get_member(int(value.strip()))
    lowered = value.lower()
    for member in guild.members:
        if member.display_name.lower() == lowered or member.name.lower() == lowered:
            return member
    return None


def role_check(actor: discord.Member, member: discord.Member) -> bool:
    if actor.guild_permissions.administrator:
        return True
    return actor.top_role > member.top_role


async def unmute_after(bot, guild_id: int, user_id: int, delay: float, expires_at: int):
    import asyncio
    import db
    await asyncio.sleep(delay)
    row = db.get_mute(guild_id, user_id)
    if not row or row["expires_at"] != expires_at:
        return
    db.clear_mute(guild_id, user_id)
    guild = bot.get_guild(guild_id)
    if guild is None or not row["role_id"]:
        return
    role = guild.get_role(row["role_id"])
    if role is None:
        return
    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return
    try:
        await member.remove_roles(role, reason="Mute expired")
    except discord.HTTPException:
        pass


async def set_send_messages(channel, target, value, reason: str | None = None):
    overwrite = channel.overwrites_for(target)
    overwrite.send_messages = value
    if overwrite.is_empty():
        if target in channel.overwrites:
            await channel.set_permissions(target, overwrite=None, reason=reason)
        return
    await channel.set_permissions(target, overwrite=overwrite, reason=reason)


def message_sources(message) -> list:
    return [message, *getattr(message, "message_snapshots", [])]


def all_attachments(message) -> list:
    return [a for src in message_sources(message) for a in src.attachments]


def _embed_texts(embed) -> list[str]:
    parts = [embed.title, embed.description, embed.url]
    parts += [getattr(embed.author, "name", None), getattr(embed.author, "url", None)]
    parts += [getattr(embed.footer, "text", None)]
    for field in embed.fields:
        parts += [field.name, field.value]
    return [p for p in parts if p]


def poll_texts(message) -> list[str]:
    poll = getattr(message, "poll", None)
    if poll is None:
        return []
    parts = [poll.question, *(answer.text for answer in poll.answers)]
    return [p for p in parts if p]


def collect_text(message) -> str:
    parts = poll_texts(message)
    for src in message_sources(message):
        if src.content:
            parts.append(src.content)
        for embed in src.embeds:
            parts += _embed_texts(embed)
        for att in src.attachments:
            parts.append(att.filename)
            if att.description:
                parts.append(att.description)
        for sticker in getattr(src, "stickers", []):
            parts.append(sticker.name)
    return "\n".join(parts)[:MAX_SCAN_CHARS]


def content_text(message) -> str:
    return "\n".join(src.content for src in message_sources(message) if src.content)


def is_discord_media_url(url: str | None) -> bool:
    if not url:
        return False
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443):
        return False
    return host == "cdn.discordapp.com" or host.endswith(".discordapp.net") or host == "discordapp.net"


async def download_discord_file(session: aiohttp.ClientSession, url: str | None, max_bytes: int, slots: asyncio.Semaphore | None = None) -> bytes | None:
    if not is_discord_media_url(url):
        return None

    async def fetch():
        async with session.get(url, max_redirects=MAX_REDIRECTS) as resp:
            if resp.status != 200 or not is_discord_media_url(str(resp.url)):
                return None
            if resp.content_length is not None and resp.content_length > max_bytes:
                return None
            data = bytearray()
            async for chunk in resp.content.iter_chunked(65536):
                data += chunk
                if len(data) > max_bytes:
                    return None
            return bytes(data)

    try:
        if slots is None:
            return await fetch()
        async with slots:
            return await fetch()
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return None