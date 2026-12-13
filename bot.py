import asyncio
import os
import time
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
import db
from utils import error_embed, unmute_after

load_dotenv()

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.moderation = True

bot = commands.Bot(command_prefix="?", intents=intents, help_command=None)


_mutes_restored = False


@bot.event
async def on_ready():
    global _mutes_restored
    await bot.tree.sync()
    if not _mutes_restored:
        _mutes_restored = True
        await _restore_mutes()
    print(f"logged in as {bot.user} ({bot.user.id})")


async def _restore_mutes():
    now = time.time()
    for row in db.all_mutes():
        expires_at = row["expires_at"]
        if expires_at is None:
            continue
        delay = expires_at - now
        if delay <= 0:
            await unmute_after(bot, row["guild_id"], row["user_id"], 0, expires_at)
        elif row["role_id"]:
            asyncio.create_task(unmute_after(bot, row["guild_id"], row["user_id"], delay, expires_at))


@bot.tree.error
async def on_tree_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.CheckFailure):
        msg = str(error) or "You don't have permission to use this command."
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    else:
        print(f"Unhandled tree error in {interaction.command}: {error}")
        try:
            await interaction.response.send_message("Something went wrong. Please try again.", ephemeral=True)
        except discord.HTTPException:
            pass


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CheckFailure):
        await ctx.send("You don't have permission to use this command.")
    elif isinstance(error, commands.CommandNotFound):
        pass
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"❌ Missing argument: `{error.param.name}`.")
    elif isinstance(error, commands.BadArgument):
        await ctx.send(embed=error_embed(f"❌ Bad argument: {error}"))
    else:
        raise error


async def main():
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN is not set. Copy .env.example to .env and fill in your token.")
    db.init_db()
    async with bot:
        for cog in [
            "cogs.general",
            "cogs.settings",
            "cogs.staff",
            "cogs.moderation",
            "cogs.muterole",
            "cogs.memberrole",
            "cogs.mod_log",
            "cogs.modlogs",
            "cogs.notes",
            "cogs.purge",
            "cogs.whois",
            "cogs.info",
            "cogs.channel",
            "cogs.scam_detection",
            "cogs.automod",
            "cogs.lockdown",
        ]:
            await bot.load_extension(cog)
        await bot.start(token)


asyncio.run(main())