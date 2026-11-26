import sys
import os
# Add the current directory to path so Python can find locally installed packages
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

import a2s
import html
import re
import requests
import time
import json

# Fallback map for dedicated server AppIDs that do not expose `common.parent` in SteamCMD info
DEDICATED_SERVER_PARENT_MAP = {
    90: 70,       # Half-Life Dedicated Server -> Half-Life (override with `news_app_id` for CS 1.6: 10, etc.)
    740: 730,     # CS2 / CS:GO Dedicated Server -> Counter-Strike 2
    4020: 4000,   # Garry's Mod Dedicated Server -> Garry's Mod
    17525: 17520, # Synergy Dedicated Server -> Synergy
    222840: 500,  # Left 4 Dead Dedicated Server -> Left 4 Dead
    222860: 550,  # Left 4 Dead 2 Dedicated Server -> Left 4 Dead 2
    232250: 440,  # Team Fortress 2 Dedicated Server -> Team Fortress 2
    232290: 240,  # Counter-Strike: Source Dedicated Server -> Counter-Strike: Source
    232330: 300,  # Day of Defeat: Source Dedicated Server -> Day of Defeat: Source
    232370: 320,  # Half-Life 2: Deathmatch Dedicated Server -> Half-Life 2: Deathmatch
}

def load_config():
    with open('config.json', 'r') as f:
        return json.load(f)

def send_telegram_alert(telegram_cfg, message):
    """Sends a notification message to Telegram chat/group"""
    if not telegram_cfg or not telegram_cfg.get('enabled', False):
        return

    bot_token = telegram_cfg.get('bot_token')
    chat_id = telegram_cfg.get('chat_id')

    if not bot_token or not chat_id or bot_token == "YOUR_TELEGRAM_BOT_TOKEN":
        return

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "HTML"
    }

    try:
        resp = requests.post(url, json=payload, timeout=10)
        if resp.status_code != 200:
            print(f"[Telegram Error] Failed to send message: {resp.status_code} - {resp.text}")
    except Exception as e:
        print(f"[Telegram Error] Network error sending alert: {e}")

def restart_server(server, reason="CRASH", first_signal="kill"):
    """Performs power action on the server via Pterodactyl API"""
    url = f"{server['ptero_url']}/api/client/servers/{server['server_id']}/power"
    headers = {
        "Authorization": f"Bearer {server['api_key']}",
        "Accept": "application/json",
        "Content-Type": "application/json"
    }
    
    try:
        if first_signal == "restart":
            # Pterodactyl handles STOP -> START internally when sending 'restart'
            print(f"[{server['name']}] Sending RESTART signal ({reason})...")
            resp = requests.post(url, json={"signal": "restart"}, headers=headers)
        else:
            print(f"[{server['name']}] Sending {first_signal.upper()} signal ({reason})...")
            requests.post(url, json={"signal": first_signal}, headers=headers)
            
            # Wait 10 seconds to ensure the Wings daemon processes the signal
            time.sleep(10)
            
            print(f"[{server['name']}] Sending START signal...")
            resp = requests.post(url, json={"signal": "start"}, headers=headers)
        
        if resp.status_code == 204:
            print(f"[{server['name']}] Power command successfully processed by panel.")
            return True
        else:
            print(f"[{server['name']}] API Error during start: {resp.status_code} - {resp.text}")
            return False
    except Exception as e:
        print(f"[{server['name']}] Network error during API request: {e}")
        return False

def get_parent_app_id(app_id):
    """Resolves parent game AppID for dedicated server tools via SteamCMD API or fallback map"""
    try:
        steamcmd_url = f"https://api.steamcmd.net/v1/info/{app_id}"
        info = requests.get(steamcmd_url, timeout=5).json()
        parent_app_id = info.get("data", {}).get(str(app_id), {}).get("common", {}).get("parent")
        if parent_app_id:
            return int(parent_app_id)
    except Exception:
        pass

    try:
        return DEDICATED_SERVER_PARENT_MAP.get(int(app_id))
    except (TypeError, ValueError):
        return None

def format_steam_changelog(raw_text, max_chars=2400):
    """Converts Steam News BBCode/HTML into clean monospace-friendly plain text"""
    if not raw_text:
        return ""

    text = html.unescape(raw_text).replace("\r\n", "\n").replace("\r", "\n")

    # Remove media blocks that cannot render inside a Telegram <pre> block
    text = re.sub(r"\[img[^\]]*\].*?\[/img\]", "", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"\[previewyoutube=[^\]]*\].*?\[/previewyoutube\]", "", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"\[video[^\]]*\].*?\[/video\]", "", text, flags=re.IGNORECASE | re.DOTALL)

    # Convert [url=...]Label[/url] into readable Label
    text = re.sub(r"\[url=[^\]]*\](.*?)\[/url\]", r"\1", text, flags=re.IGNORECASE | re.DOTALL)

    # Convert BBCode headings into clear section headers
    text = re.sub(r"\[h[1-6]\](.*?)\[/h[1-6]\]", r"\n\n== \1 ==\n", text, flags=re.IGNORECASE | re.DOTALL)

    # Convert paragraphs and common HTML breaks
    text = re.sub(r"\[/p\]\s*", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"\[p\]", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<p[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\[/\*\]", "", text, flags=re.IGNORECASE)

    # Format nested [list] / [*] items with indentation
    tokens = re.split(r"(\[/?(?:o?list)\]|\[\*\])", text, flags=re.IGNORECASE)
    out_parts = []
    list_depth = 0
    for token in tokens:
        low = token.lower()
        if low in ("[list]", "[olist]"):
            list_depth += 1
        elif low in ("[/list]", "[/olist]"):
            list_depth = max(0, list_depth - 1)
            if list_depth == 0:
                out_parts.append("\n")
        elif low == "[*]":
            indent = "  " * max(0, list_depth - 1)
            out_parts.append(f"\n{indent}- ")
        else:
            out_parts.append(token)
    text = "".join(out_parts)

    # Strip remaining BBCode and HTML tags
    text = re.sub(r"\[/?[a-zA-Z0-9_*]+(?:=[^\]]*)?\]", "", text)
    text = re.sub(r"<[^>]+>", "", text)

    # Clean up whitespace, normalize list spacing, and collapse excessive blank lines
    lines = [re.sub(r"^(\s*-)\s+", r"\1 ", line.rstrip()) for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"(\n\s*- [^\n]+)\n+(?=\s*- )", r"\1\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    if len(text) > max_chars:
        cutoff = text.rfind("\n", 0, max_chars)
        if cutoff < max_chars // 2:
            cutoff = text.rfind(" ", 0, max_chars)
        if cutoff <= 0:
            cutoff = max_chars
        text = text[:cutoff].rstrip() + "\n..."

    return text

def _is_patchnote_item(item):
    """Checks whether a Steam Community announcement item represents an actual update/patch"""
    tags = [t.lower() for t in (item.get("tags") or [])]
    if "patchnotes" in tags:
        return True

    title = (item.get("title") or "").lower()
    if re.search(r"\b(coming soon|preview|roadmap|progress update|status update|dev\s?blog|event|contest|tournament|sale|discount)\b", title):
        return False
    return bool(re.search(r"\b(update|patch|hotfix|changelog|release|fixes)\b", title))

def fetch_steam_changelog(app_id, news_app_id=None, max_age_hours=72):
    """Fetches the latest update changelog from Steam News API (single unified source)"""
    candidates = [int(news_app_id)] if news_app_id else [int(app_id)]
    tried = set()
    now = time.time()
    max_age_seconds = max_age_hours * 3600 if max_age_hours and max_age_hours > 0 else None
    last_target_id = candidates[0]

    while candidates:
        target_id = candidates.pop(0)
        if target_id in tried:
            continue
        tried.add(target_id)
        last_target_id = target_id

        try:
            url = (
                f"https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/"
                f"?appid={target_id}&count=10&feeds=steam_community_announcements"
            )
            resp = requests.get(url, timeout=5).json()
            items = resp.get("appnews", {}).get("newsitems", [])
            if not items:
                if not news_app_id and target_id == int(app_id):
                    parent_id = get_parent_app_id(app_id)
                    if parent_id and parent_id not in tried:
                        candidates.append(parent_id)
                continue

            recent_items = [
                item for item in items
                if max_age_seconds is None or (now - item.get("date", 0)) <= max_age_seconds
            ]

            # Pick the newest recent item that is tagged 'patchnotes' or looks like an update announcement
            selected = next((i for i in recent_items if _is_patchnote_item(i)), None)

            if selected:
                body = format_steam_changelog(selected.get("contents", ""))
                if body:
                    title = (selected.get("title") or "Update")[:200]
                    return {
                        "app_id": target_id,
                        "title": title,
                        "body": body,
                        "url": selected.get("url", f"https://store.steampowered.com/news/app/{target_id}"),
                    }

            return {"app_id": target_id, "title": None, "body": None, "url": f"https://store.steampowered.com/news/app/{target_id}"}
        except Exception as e:
            print(f"[Steam News Error] Failed to fetch changelog for AppID {target_id}: {e}")

    return {"app_id": last_target_id, "title": None, "body": None, "url": f"https://store.steampowered.com/news/app/{last_target_id}"}

def check_steam_update(app_id, current_version):
    """Checks Steam API to see if the current version is up to date"""
    # Try the original app_id first
    try:
        url = f"https://api.steampowered.com/ISteamApps/UpToDateCheck/v1/?appid={app_id}&version={current_version}"
        resp = requests.get(url, timeout=5).json()
        if resp.get("response", {}).get("success"):
            r = resp["response"]
            return not r.get("up_to_date", True), r.get("required_version", current_version)
    except Exception:
        pass

    # If it failed (e.g., dedicated server app_id), try getting the parent app_id
    try:
        parent_app_id = get_parent_app_id(app_id)
        if parent_app_id:
            url = f"https://api.steampowered.com/ISteamApps/UpToDateCheck/v1/?appid={parent_app_id}&version={current_version}"
            resp = requests.get(url, timeout=5).json()
            if resp.get("response", {}).get("success"):
                r = resp["response"]
                return not r.get("up_to_date", True), r.get("required_version", current_version)
    except Exception as e:
        print(f"[Steam API Error] Failed to check for updates: {e}")
    
    return False, current_version

def main():
    config = load_config()
    global_cfg = config['global']
    telegram_cfg = config.get('telegram', {})
    
    failures = {s['server_id']: 0 for s in config.get('servers', [])}
    last_restart = {s['server_id']: 0 for s in config.get('servers', [])}
    
    update_check_counter = 0 

    print("[SYSTEM] SRCDS Watchdog + AutoUpdater started.")

    while True:
        try:
            config = load_config()
            global_cfg = config.get('global', global_cfg)
            telegram_cfg = config.get('telegram', {})
        except Exception as e:
            pass

        # Check for updates based on configured cycle count (default 10)
        cycles = global_cfg.get('update_check_cycles', 10)
        check_updates_time = global_cfg.get('check_updates', False) and (update_check_counter % cycles == 0)

        for server in config['servers']:
            sid = server['server_id']
            if sid not in failures:
                failures[sid] = 0
                last_restart[sid] = 0

            # Grace period check: prevents killing the server while it's still booting
            time_since_restart = time.time() - last_restart[sid]
            if time_since_restart < global_cfg['startup_grace_period_seconds']:
                timeLeft = int(global_cfg['startup_grace_period_seconds'] - time_since_restart)
                print(f"[{server['name']}] Server is booting. Skipping check (remaining: {timeLeft}s).")
                continue

            try:
                info = a2s.info((server['ip'], server['port']), timeout=global_cfg['timeout'])
                failures[sid] = 0
                
                print(f"[{server['name']}] OK | Map: {info.map_name} | Players: {info.player_count}/{info.max_players} | Version: {info.version}")

                # Check individual server update settings
                server_wants_updates = server.get('check_updates', True)
                
                if check_updates_time and server_wants_updates and 'app_id' in server:
                    print(f"[{server['name']}] Checking for Steam updates...")
                    needs_update, valve_version = check_steam_update(server['app_id'], info.version)
                    if needs_update:
                        print(f"[{server['name']}] UPDATE AVAILABLE! Server version: {info.version} | Valve version: {valve_version}")
                        max_age_hours = global_cfg.get('changelog_max_age_hours', 72)
                        changelog = fetch_steam_changelog(
                            server['app_id'],
                            news_app_id=server.get('news_app_id'),
                            max_age_hours=max_age_hours
                        )

                        msg = (
                            f"🔄 <b>Server Update Available!</b>\n"
                            f"Server: <b>{html.escape(server['name'], quote=False)}</b> ({server['ip']}:{server['port']})\n"
                            f"Current Version: <code>{html.escape(str(info.version), quote=False)}</code>\n"
                            f"Latest Steam Version: <code>{html.escape(str(valve_version), quote=False)}</code>\n"
                            f"Action: Restarting to apply update..."
                        )

                        if changelog.get("body"):
                            msg += (
                                f"\n\n📝 <b>{html.escape(changelog['title'], quote=False)}</b>\n"
                                f"<pre>{html.escape(changelog['body'], quote=False)}</pre>\n"
                                f"<a href=\"{html.escape(changelog['url'], quote=True)}\">Open full notes in Steam</a>"
                            )
                        else:
                            msg += (
                                f"\n\n📝 <i>No recent patch notes published on Steam yet.</i>\n"
                                f"<a href=\"{html.escape(changelog['url'], quote=True)}\">Check Steam News</a>"
                            )

                        send_telegram_alert(telegram_cfg, msg)
                        if restart_server(server, reason="UPDATE", first_signal="kill"):
                            last_restart[sid] = time.time()
                    else:
                        print(f"[{server['name']}] Up to date. Server version: {info.version} | Valve version: {valve_version}")

            except Exception as e:
                failures[sid] += 1
                print(f"[{server['name']}] NO RESPONSE! Attempt {failures[sid]}/{global_cfg['max_failures']}")
                
                if failures[sid] >= global_cfg['max_failures']:
                    print(f"[{server['name']}] CRITICAL FAILURE! Server hung. Initiating hard restart...")
                    msg = (
                        f"🚨 <b>Server Crash Detected!</b>\n"
                        f"Server: <b>{html.escape(server['name'], quote=False)}</b> ({server['ip']}:{server['port']})\n"
                        f"Reason: Server not responding to A2S queries ({failures[sid]}/{global_cfg['max_failures']})\n"
                        f"Action: Hard restart initiated (KILL & START)..."
                    )
                    send_telegram_alert(telegram_cfg, msg)
                    if restart_server(server, reason="CRASH"):
                        failures[sid] = 0
                        last_restart[sid] = time.time()

        update_check_counter += 1
        time.sleep(global_cfg['check_interval_seconds'])

if __name__ == "__main__":
    main()