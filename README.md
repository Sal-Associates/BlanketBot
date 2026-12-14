# BlanketBot

A Discord moderation and logging bot

---

## Requirements

- Python 3.12+
- discord.py 2.7.1+
- python-dotenv 1.2.2+
- aiohttp, Pillow, pytesseract, python-Levenshtein (scam detection)
- Tesseract OCR installed on the host (`apt install tesseract-ocr`), not needed with Docker
- A Working Computer

```
pip install -r requirements.txt
```

---
## Setup (Docker)

1. Create a bot at [discord.com/developers/applications](https://discord.com/developers/applications)
2. Under **Bot**, enable: **Server Members Intent**, **Message Content Intent**
3. Under **OAuth2 → URL Generator**, select scopes: `bot`, `applications.commands`
4. Select permissions: Manage Roles, Manage Channels, Kick Members, Ban Members, Moderate Members, Manage Messages, Pin Messages, Read Message History, Attach Files, View Audit Log
5. Copy `.env.example` to `.env` and fill in your token
6. Run: `docker compose up -d`

The image includes Tesseract. The project folder is mounted at `/data`, so `bot.db` and `scam_hashes.txt` are created in the project folder and survive rebuilds. After pulling code or dependency changes, rebuild with `docker compose up -d --build`. View logs with `docker compose logs -f bot`.

## Setup

1. Create a bot at [discord.com/developers/applications](https://discord.com/developers/applications)
2. Under **Bot**, enable: **Server Members Intent**, **Message Content Intent**
3. Under **OAuth2 → URL Generator**, select scopes: `bot`, `applications.commands`
4. Select permissions: Manage Roles, Manage Channels, Kick Members, Ban Members, Moderate Members, Manage Messages, Pin Messages, Read Message History, Attach Files, View Audit Log
5. Copy `.env.example` to `.env` and fill in your token
6. Install Tesseract OCR with your package manager
7. Run: `python3 bot.py`

---

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `DISCORD_TOKEN` | Yes | Your bot token |
| `LOG_CHANNEL_ID` | No | Fallback log channel ID if a guild hasn't run `?settings logchannel` |
| `DB_PATH` | No | Path to the SQLite database. Defaults to `bot.db`. Docker sets `/data/bot.db`. The scam hash file is stored in the same folder. |

---

## First-Time Setup

Run these after inviting the bot.

```
?settings logchannel #mod-log        set log channel
?muterole create                     create the Muted role
?memberrole set @Member              choose the role given by ?memberrole give
?staff mod add @Moderator            give a role access to mod commands
?staff admin add @Admin              give a role access to admin commands
?lockdown channel add #general       add channels to the lockdown list (repeat as needed)
?automod on                          enable automod (off by default)
```

---

## Command Reference

Prefix: `?`  
Moderation commands also have `/` slash equivalents. Staff roles work with both.  
Admin commands are prefix-only.

---

### Moderation

| Command | Description |
|---|---|
| `?kick @user [reason]` | Kick a member |
| `?ban @user\|<user_id> [reason]` | Ban a member, or any user by ID including users who have left. Deletes the last 12 hours of their messages and sends them a DM with the reason. |
| `?unban <user_id> [reason]` | Unban a user by ID |
| `?softban @user [reason]` | Ban + immediately unban (deletes 7 days of messages) |
| `?mute @user [duration] [reason]` | Mute using the mute role. Duration is optional. Mutes are stored in the database, so they survive bot restarts and are reapplied if the member leaves and rejoins. Muting again replaces the previous mute, which lets you upgrade a timed mute to a permanent one. Without a mute role, a duration is required and a Discord timeout is used. |
| `?unmute @user` | Remove mute role (and clear timeout if present) |
| `?warn @user <reason>` | Issue a warning |
| `?warndel <#id>` | Delete a warning by its ID |
| `?warnings @user` | View all warnings for a member |
| `?clearwarnings @user` | Clear all warnings (admin only) |
| `?memberrole give @user` | Give a member the configured member role |

Duration format: `10s`, `5m`, `2h`, `1d`, `1day`, `30mins`, etc.

Slash equivalents: `/kick`, `/ban`, `/unban`, `/mute`, `/unmute`, `/softban`, `/warn`, `/warndel`, `/warnings`, `/clearwarnings`, `/memberrole`.

---

### Notes & Tools

| Command | Description |
|---|---|
| `?note add @user <text>` | Add a staff note |
| `?note list @user` | List notes for a member |
| `?note edit <#id> <text>` | Edit a note |
| `?note del <#id>` | Delete a note |
| `?purge [filter] [args]` | Bulk delete messages (see filters below) |
| `?channel lock [#channel]` | Lock a channel (deny @everyone send messages) |
| `?channel unlock [#channel]` | Unlock a channel, restoring its previous permission state |
| `?channel slowmode <seconds> [#channel]` | Set slowmode (0 to disable) |
| `?pin [message link or ID]` | Pin a message. Reply to a message with `?pin` to pin it. An ID is looked up in the current channel. |

**Purge filters:** `user @user`, `match <text>`, `not <text>`, `startswith <text>`, `endswith <text>`, `links`, `invites`, `images`, `mentions`, `embeds`, `bots`, `humans`, `text`  
Default (no filter): deletes up to 100 recent messages. Messages older than 14 days are skipped.

Slash equivalents: `/note`, `/notes`, `/notedel`, `/purge`, `/lock`, `/unlock`, `/slowmode`, `/pin`.

---

### Case History

| Command | Description |
|---|---|
| `?modlogs @user\|<user_id>` | View mod history for a user, including users who have left |
| `?modstats [@mod]` | Mod action stats. Omit mod for server-wide stats. |
| `?case <number>` | Look up a specific case by number |
| `?whois [@user]` | User profile: roles, join date, warning count, recent cases |

Slash equivalents: `/modlogs`, `/modstats`, `/case`, `/whois`.

Case numbers are assigned per server from an atomic counter. Every moderation action, including purge, lock, unlock and lockdown, is written to the case history and posted to the log channel.

---

### Info

| Command | Description |
|---|---|
| `?info server` | Server info (member count, roles, boost level, creation date) |
| `?info channel [#channel]` | Channel info |
| `?help` | Command list |
| `?about` | Bot info |

---

### Admin - Settings

| Command | Description |
|---|---|
| `?settings` | View current guild settings |
| `?settings logchannel #channel` | Set the mod log channel |
| `?settings logchannel off` | Clear the mod log channel |

---

### Admin - Mute Role

| Command | Description |
|---|---|
| `?muterole` | View current mute role |
| `?muterole create` | Create a Muted role and apply deny permissions to all text channels |
| `?muterole set @role` | Use an existing role as the mute role |
| `?muterole off` | Clear mute role (mutes fall back to Discord timeout) |

The mute role must sit below the bot's highest role.

---

### Admin - Member Role

| Command | Description |
|---|---|
| `?memberrole` | View the current member role |
| `?memberrole set @role` | Use an existing role as the member role |
| `?memberrole off` | Clear the member role |
| `?memberrole give @user` | Give a member the member role (moderator) |
| `/memberrole @user` | Slash equivalent of `give` |

The member role must sit below the bot's highest role. Moderators can only assign it if it is below their own highest role. Admins and the server owner are exempt from that check.

---

### Admin - Staff Roles

Staff roles grant members access to mod/admin commands even without the corresponding Discord permission.

| Command | Description |
|---|---|
| `?staff mod add @role` | Add a moderator role |
| `?staff mod del @role` | Remove a moderator role |
| `?staff mod list` | List moderator roles |
| `?staff admin add @role` | Add an admin role |
| `?staff admin del @role` | Remove an admin role |
| `?staff admin list` | List admin roles |

---

### Admin - Automod

Automod is disabled by default. Enable it with `?automod on`. Members with a moderator or admin role, and members or channels on the ignore lists, are skipped.

| Command | Description |
|---|---|
| `?automod` | View automod status |
| `?automod on / off` | Enable or disable automod |
| `?automod antispam on/off` | Toggle spam detection |
| `?automod anticaps on/off` | Toggle caps filter |
| `?automod antiinvite on/off` | Toggle invite blocking (Discord invites and Telegram links) |
| `?automod antimention on/off` | Toggle mass mention protection |
| `?automod word add contains\|exact <word,...>` | Add banned words (comma-separated) |
| `?automod word del <#id or text>` | Remove a banned word by ID or value |
| `?automod word list` | List banned words |
| `?automod blacklist add <entry,...>` | Block links. An entry is a domain (`evil.com`, also blocks subdomains), a TLD (`.xyz`), a keyword that appears in the host (`casino`) or a `*` pattern (`*promo*.com`). |
| `?automod blacklist remove <domain>` | Remove a blacklisted domain |
| `?automod blacklist list` | List blacklisted domains |
| `?automod whitelist add <domain,...>` | Whitelist domains (bypass blacklist) |
| `?automod whitelist remove <domain>` | Remove a whitelisted domain |
| `?automod whitelist list` | List whitelisted domains |
| `?automod ignore channel add #channel` | Exclude a channel from automod |
| `?automod ignore channel remove #channel` | Re-include a channel |
| `?automod ignore channel list` | List ignored channels |
| `?automod ignore role add @role` | Exclude a role from automod |
| `?automod ignore role remove @role` | Re-include a role |
| `?automod ignore role list` | List ignored roles |
| `?automod ignored` | View all ignored channels and roles |
| `?automod threshold show` | View current thresholds |
| `?automod threshold reset caps\|spam\|mentions\|all` | Reset thresholds to defaults |
| `?automod threshold spam-count <n>` | Messages before spam trigger (3–20) |
| `?automod threshold spam-window <s>` | Spam detection window in seconds (1–60) |
| `?automod threshold caps <n>` | Caps percentage to trigger filter (50–100) |
| `?automod threshold mentions <n>` | Mention count to trigger filter (2–50) |

Links are allowed by default. Add domains to the blacklist to block them. The whitelist exempts a domain from the blacklist. Invite blocking is separate and does not depend on the blacklist.

**What automod scans:** the message text, poll questions and answers, embed titles, descriptions, fields, footers and URLs, attachment file names and descriptions, sticker names, and the same fields of forwarded messages. At most 16,000 characters per message are scanned. Edited messages are scanned again with every check except spam. Embeds that Discord adds after posting (link previews) are scanned when they appear.

**How text is compared:** before matching, text is normalized. Zero-width and other invisible characters are removed, accents and combining marks are stripped, case is folded, and lookalike characters from other scripts (for example Cyrillic `а` or fullwidth `ｄ`) are mapped to their Latin equivalents. The lookalike table is generated from the Unicode confusables data by `scripts/gen_confusables.py`.

**Banned words:** `contains` words also match when spaces or punctuation are inserted (`b a d w o r d`). To limit false positives, words shorter than 4 characters only match across spaces when every letter is separated by a single space. `exact` words match whole words, including spaced-out single letters.

**Leetspeak:** digits and symbols are read as letters (`0 3 4 5 7 8 9 @ $` and `1 ! |` for `i` or `l`, `+` for `t`) so `b4dw0rd`, `$p@m` and `sh!t` match. To avoid false positives this only happens inside a word that contains real letters, and only when the substitutions do not outnumber the letters (short words of up to 4 characters are exempt). Plain numbers are untouched, so `455` is not `ass` and `5 hits` is not `shit`. The characters `!`, `|` and `+` only count inside a word, so `lol!!!` is not `loli`. Where a character could be either letter, both readings are tried. Digits in a banned word you add are taken literally. Not covered: multi-character substitutions (`|<`, `\/\/`, `ph`), the digits `2` and `6`, and words written entirely in symbols such as `@$$`. Hash-like strings can occasionally trip very short `contains` words.

**Links and invites:** URLs are parsed rather than pattern-matched, so ports (`discord.gg:443`), trailing dots, backslashes, percent-encoding (`%64iscord.gg`), user-info tricks (`youtube.com@evil.com`), scheme variants and bracket obfuscation (`discord[.]gg`) all resolve to the real host. Dot segments in paths are resolved before matching (`discord.com/../invite/x`, `discord.com/./invite/x` and `discord.com/%2e%2e/invite/x` are all invites). Entries match the host, so `evil.com/youtube.com` is not treated as `youtube.com`. Invite blocking covers Discord invites and Telegram links.

**Blacklist entry types:** a domain entry (`evil.com`) matches that host and its subdomains and can include a path (`evil.com/promo`). A TLD entry (`.xyz`) matches every host ending in it. A keyword (at least 3 characters, no dot) matches any host containing it. A `*` pattern (at most 4 wildcards, at least 3 literal characters) is matched against the host. Keywords and patterns match the host only, not the path.

**Blacklist and whitelist conflicts:** the more specific entry wins. Domain entries beat TLD entries, which beat patterns, which beat keywords, so whitelisting `good.xyz` overrides blacklisting `.xyz`. Within a type, the longer host or path wins (`evil.com/safe` on the whitelist overrides `evil.com` on the blacklist, and the reverse). On a tie the blacklist wins. Adding an entry that is already on the other list is rejected.

Removed messages get a generic notice. The matched word is not shown to the user.

---

### Admin - Lockdown

| Command | Description |
|---|---|
| `?lockdown enable [reason]` | Deny @everyone send messages in all configured channels |
| `?lockdown disable [reason]` | Restore each channel's previous send messages setting |
| `?lockdown status` | Show locked/unlocked state per channel |
| `?lockdown channel add #channel` | Add a channel to the lockdown list |
| `?lockdown channel remove #channel` | Remove a channel from the lockdown list |
| `?lockdown channel list` | List all lockdown channels |

The previous permission state is saved when a channel is locked and restored on unlock. Locking a channel that is already locked does not overwrite the saved state. Only the send messages permission is changed, so other overwrites on the channel, including hidden channels (view channel denied for @everyone), are left untouched.

---

## Scam Image Detection

Every image from a non-bot user is downloaded and scanned with Tesseract OCR. Sources are image attachments, images in forwarded messages, and images in embeds, including link previews, which are scanned when Discord adds them or the message is edited. Up to 8 images are scanned per message. A corrupt or unreadable image is skipped and the remaining images are still scanned. The recognized text is compared against a list of scam keywords using fuzzy matching. When enough keywords match, the bot:

1. Times the user out for 60 seconds
2. Forwards the original message to the log channel
3. Deletes the message
4. Posts an analysis embed with the matched words and score

Images from detected scam messages are hashed with SHA-256 and saved to `scam_hashes.txt`, next to the database. A later message containing an image with a known hash is removed immediately without running OCR. The hash list is loaded into memory at startup.

Scam detection needs no configuration. Alerts go to the server's log channel.

The bot only downloads from Discord's own media hosts, using each attachment's `proxy_url` and each embed image's `proxy_url`. It never contacts a host named in a message. That means a linked image is fetched by Discord, not by the bot, so the poster cannot log the bot's IP address or serve the bot a different image than users see (the proxy copy is what Discord shows everyone). Links that never produce an embed are not scanned. Downloads are limited to 20 MB per attachment, 4 MB per embed image and 48 MB per message, with 4 downloads and 2 OCR jobs running at once.

---

## Logging

The log channel receives mod action cases, member joins and leaves, message edits and message deletions. Deleted messages are logged with their attachments re-uploaded, including non-image files and files from forwarded messages. Files are downloaded from Discord's proxy URLs and cached in memory (up to 8 MB each, 24 MB per message, 128 MB in total, 500 messages), so attachments from before a bot restart cannot be recovered. Attachments that are too large or could not be downloaded are still listed by name and size, marked "not saved". Poll questions and answers are included in the logged text.

Long messages are never dropped from the log. Text that does not fit in an embed is clipped and the full text is attached as a file (`message.txt`, or `before.txt` and `after.txt` for edits). If an upload fails, the entry is posted without the files.

---

## Importing Dyno Cases

`scripts/import_dyno.py` imports a Dyno moderation case export into the database. Warn cases are also written to the warnings table.

```
python scripts/import_dyno.py --guild-id <id> --json dyno-cases.json --dry-run
python scripts/import_dyno.py --guild-id <id> --json dyno-cases.json --mod-map scripts/mod_id_map.json
```

Dyno exports moderator names, not IDs. Fill in `scripts/mod_id_map.json` with Discord user IDs to link imported cases to real accounts. Names left as `null` are imported with the display name only. Use `--db <path>` to target a database other than the default.

---

## Tests

```
pip install pytest
python -m pytest tests/
```

---

## Permissions Required

| Permission | Used for |
|---|---|
| Manage Roles | Mute role and member role assignment |
| Manage Channels | Channel lock, lockdown, slowmode, mute role setup |
| Kick Members | Kick |
| Ban Members | Ban, unban, softban |
| Moderate Members | Discord timeout (scam detection, mute fallback) |
| Manage Messages | Purge, automod and scam message deletion |
| Pin Messages | Pin |
| Read Message History | Purge |
| Attach Files | Deleted image logs |
| View Audit Log | (optional) Audit log features |

---

# Credits

- **K1ngblanket**
- **LaiZBoi**
- **Tilley8**