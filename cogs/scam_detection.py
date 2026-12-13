import asyncio
import hashlib
import io
import os
import re
import traceback
from collections import OrderedDict
from datetime import timedelta
from urllib.parse import urlsplit

import aiohttp
import discord
import pytesseract
from Levenshtein import distance
from PIL import Image
from discord.ext import commands

import db
from safefetch import SafeFetcher
from utils import all_attachments, message_sources

SCAM_WORDS = "withdraw claim reward casino crypto mrbeast promo special cryptocurrency vip bonus redeem receive coin deleted wallet celebrate register transferred promotion chance money winner successful block explorer deposit".split()
TRIGGER_LEVEL = 120
HASH_FILE = os.path.join(os.path.dirname(os.path.abspath(os.getenv("DB_PATH", "bot.db"))), "scam_hashes.txt")

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")
URL_RE = re.compile(r"https?://[^\s<>\"'`)\]]+", re.IGNORECASE)
MAX_SOURCES = 8
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 40_000_000
OCR_CACHE_MAX = 512

known_hashes: set[str] = set()


def _load_hashes():
    try:
        with open(HASH_FILE) as f: return set(f.read().splitlines())
    except FileNotFoundError: return set()


def _save_hashes(new: set[str]):
    known_hashes.update(new)
    with open(HASH_FILE, "a") as f:
        for h in new: f.write(h + "\n")


def _lev_threshold(word: str) -> int:
    return max(0, (len(word) - 4) // 3)


def _ocr_sync(data: bytes) -> str:
    img = Image.open(io.BytesIO(data))
    if img.width * img.height > MAX_PIXELS:
        return ""
    return pytesseract.image_to_string(img).strip()


def _is_image_url(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == "cdn.discordapp.com" or host.endswith(".discordapp.net"):
        return True
    return parts.path.lower().endswith(IMAGE_EXTENSIONS)


def collect_sources(message) -> list[tuple[tuple, str, object]]:
    sources, seen = [], set()

    def add(key, kind, ref):
        if key not in seen and len(sources) < MAX_SOURCES:
            seen.add(key)
            sources.append((key, kind, ref))

    for att in all_attachments(message):
        if att.content_type and att.content_type.startswith("image/") and att.size <= MAX_ATTACHMENT_BYTES:
            add(("a", att.id), "attachment", att)

    for src in message_sources(message):
        text_urls = set()
        for url in URL_RE.findall(src.content or ""):
            url = url.rstrip(".,;:!?")
            text_urls.add(url)
            if _is_image_url(url):
                add(("u", url), "url", url)
        for embed in src.embeds:
            if embed.url and embed.url in text_urls and _is_image_url(embed.url):
                continue
            for part in (embed.image, embed.thumbnail):
                proxy = getattr(part, "url", None)
                if proxy:
                    add(("u", proxy), "url", proxy)
    return sources


class ScamDetection(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.session: aiohttp.ClientSession | None = None
        self.fetcher: SafeFetcher | None = None
        self._ocr_cache: OrderedDict[str, str] = OrderedDict()

    async def cog_load(self):
        global known_hashes
        known_hashes = _load_hashes()
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        self.fetcher = SafeFetcher()
        await self.fetcher.start()
        print(f"[scam] loaded {len(known_hashes)} known hashes | hash file: {HASH_FILE}")

    async def cog_unload(self):
        if self.session:
            await self.session.close()
        if self.fetcher:
            await self.fetcher.close()

    def _log_channel(self, guild_id):
        settings = db.get_guild_settings(guild_id)
        channel_id = (settings and settings["log_channel"]) or int(os.getenv("LOG_CHANNEL_ID", 0))
        return self.bot.get_channel(channel_id) if channel_id else None

    async def _fetch_source(self, kind: str, ref) -> bytes | None:
        if kind == "url":
            return await self.fetcher.fetch_image(ref)
        try:
            async with self.session.get(ref.url) as resp:
                if resp.status != 200:
                    return None
                return await resp.read()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None

    async def _download_all(self, sources) -> list[bytes]:
        results = await asyncio.gather(*(self._fetch_source(kind, ref) for _, kind, ref in sources))
        return [data for data in results if data]

    async def _ocr_text(self, digest: str, data: bytes) -> str:
        cached = self._ocr_cache.get(digest)
        if cached is not None:
            self._ocr_cache.move_to_end(digest)
            return cached
        text = await asyncio.to_thread(_ocr_sync, data)
        self._ocr_cache[digest] = text
        if len(self._ocr_cache) > OCR_CACHE_MAX:
            self._ocr_cache.popitem(last=False)
        return text

    async def _run_ocr(self, message, image_data: list[bytes]):
        image_hashes, matches, all_text, scam_images = [], {}, "", set()

        for i, data in enumerate(image_data):
            h = hashlib.sha256(data).hexdigest()
            image_hashes.append(h)

            if h in known_hashes:
                embed = discord.Embed(title="Recognized Scam Hash", color=0xd42c03)
                embed.description = f"Deleted message in {message.channel.mention} by {message.author.mention}"
                return True, embed, i + 1, scam_images

            try:
                text = await self._ocr_text(h, data)
            except pytesseract.TesseractNotFoundError:
                print("[scam] tesseract-ocr not installed")
                return False, None, len(image_data), set()
            except Exception:
                continue
            if not text: continue

            all_text += text + " "

            img_matches = {}
            for sw in SCAM_WORDS:
                c = sum(1 for w in text.lower().split() if distance(w, sw) <= _lev_threshold(sw))
                if c: img_matches[sw] = c
            if len(img_matches) >= 3:
                scam_images.add(h)

            matches = {}
            for sw in SCAM_WORDS:
                c = sum(1 for w in all_text.lower().split() if distance(w, sw) <= _lev_threshold(sw))
                if c: matches[sw] = c
            if len(matches) < 3: continue

            confidence = len(matches) * sum(matches.values())
            if confidence >= TRIGGER_LEVEL:
                _save_hashes({h for h in scam_images if h not in known_hashes})
                match_list = ", ".join(f"{w} (x{c})" for w, c in matches.items())
                embed = discord.Embed(title="Scam Message Detected", color=0xf7b200)
                embed.description = f"Deleted message in {message.channel.mention} by {message.author.mention}"
                embed.add_field(name="Likelihood coefficient", value=f"{confidence} after {i + 1} image{'s' if i else ''}", inline=True)
                embed.add_field(name="Matches", value=match_list, inline=False)
                return True, embed, i + 1, scam_images

        return False, None, len(image_data), set()

    async def _cache_remaining(self, image_data: list[bytes], start_idx: int, scam_images: set[str]):
        for data in image_data[start_idx:]:
            h = hashlib.sha256(data).hexdigest()
            if h in known_hashes: continue
            try:
                text = await self._ocr_text(h, data)
            except Exception:
                continue
            if not text: continue
            img_matches = {}
            for sw in SCAM_WORDS:
                c = sum(1 for w in text.lower().split() if distance(w, sw) <= _lev_threshold(sw))
                if c: img_matches[sw] = c
            if len(img_matches) >= 3:
                scam_images.add(h)
        _save_hashes({h for h in scam_images if h not in known_hashes})

    async def _scan(self, message, skip_keys=frozenset()):
        try:
            if message.author.bot or not message.guild: return
            sources = [s for s in collect_sources(message) if s[0] not in skip_keys]
            if not sources: return

            image_data = await self._download_all(sources)
            if not image_data: return
            is_scam, embed, processed_count, scam_images = await self._run_ocr(message, image_data)
            if not is_scam: return

            member = message.author
            if not isinstance(member, discord.Member):
                member = message.guild.get_member(member.id)
            if member is not None:
                try: await member.timeout(timedelta(seconds=60), reason="Blocking scam")
                except: pass

            log_channel = self._log_channel(message.guild.id)

            try: await message.forward(log_channel)
            except: pass

            try: await message.delete()
            except: pass

            processing_time = int((discord.utils.utcnow() - message.created_at).total_seconds() * 1000)
            embed.set_footer(text=f"Processing time: {processing_time}ms")
            if log_channel:
                await log_channel.send(embed=embed)

            if processed_count < len(image_data):
                asyncio.create_task(self._cache_remaining(image_data, processed_count, scam_images))

        except Exception:
            print(f"[scam] error:\n{traceback.format_exc()}")

    @commands.Cog.listener()
    async def on_message(self, message):
        await self._scan(message)

    @commands.Cog.listener()
    async def on_message_edit(self, before, after):
        await self._scan(after, skip_keys={s[0] for s in collect_sources(before)})


async def setup(bot):
    await bot.add_cog(ScamDetection(bot))