#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sirius TV — جلب القنوات وروابط البث وتوليد ملف M3U
النسخة: Python (محوّلة من Bash)
"""

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

try:
    import requests
except ImportError:
    print("❌ المكتبة 'requests' غير مثبتة. نفّذ: pip install requests")
    sys.exit(1)

# ═══════════════════════════════════════════════════════════
# الألوان
# ═══════════════════════════════════════════════════════════
class C:
    RED    = '\033[0;31m'
    GREEN  = '\033[0;32m'
    YELLOW = '\033[1;33m'
    BLUE   = '\033[0;34m'
    CYAN   = '\033[0;36m'
    NC     = '\033[0m'


def log_info(msg):  print(f"{C.BLUE}[ℹ]{C.NC} {msg}")
def log_ok(msg):    print(f"{C.GREEN}[✓]{C.NC} {msg}")
def log_warn(msg):  print(f"{C.YELLOW}[⚠]{C.NC} {msg}")
def log_error(msg): print(f"{C.RED}[✗]{C.NC} {msg}")


# ═══════════════════════════════════════════════════════════
# الإعدادات
# ═══════════════════════════════════════════════════════════
BASE_URL = "https://auth.stackgrid.cloud"
HOME     = Path.home()
OUTPUT_DIR      = HOME / "sirius_output"
OUTPUT_CHANNELS = OUTPUT_DIR / "channels.json"
OUTPUT_STREAMS  = OUTPUT_DIR / "streams.txt"
OUTPUT_M3U      = OUTPUT_DIR / "sirius.m3u"

HEADERS_BASE = {
    "x-device-platform": "android",
    "x-device-app":      "siriustv",
    "x-app-version":     "1.0.3",
    "User-Agent":        "ktor-client",
}


def build_headers(token: str | None = None) -> dict:
    """بناء الهيدرز مع request-id جديد"""
    headers = dict(HEADERS_BASE)
    headers["x-request-id"] = str(uuid.uuid4())
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


# ═══════════════════════════════════════════════════════════
# 1. جلب التوكن
# ═══════════════════════════════════════════════════════════
def get_token(device_uid: str, app_id: int) -> tuple[str, str, str]:
    print("\n" + "═" * 45)
    log_info("🎯 1. جلب التوكن")
    print("═" * 45)

    headers = build_headers()
    headers["Content-Type"] = "application/json"

    payload = {"device_uid": device_uid, "app_id": app_id}

    try:
        r = requests.post(f"{BASE_URL}/api/auth/v2/sessions",
                          headers=headers, json=payload, timeout=30)
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        log_error(f"فشل الاتصال: {e}")
        sys.exit(1)

    token         = data.get("data", {}).get("access_token")
    refresh_token = data.get("data", {}).get("refresh_token", "")
    plan          = data.get("data", {}).get("subscription", {}).get("plan", "N/A")

    if not token:
        log_error("فشل جلب التوكن")
        sys.exit(1)

    log_ok(f"التوكن: {token[:60]}...")
    log_ok(f"الخطة: {plan}")

    # حفظ آمن
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    token_file = OUTPUT_DIR / ".access_token"
    refresh_file = OUTPUT_DIR / ".refresh_token"

    token_file.write_text(token)
    refresh_file.write_text(refresh_token)
    os.chmod(token_file, 0o600)
    os.chmod(refresh_file, 0o600)

    return token, refresh_token, plan


# ═══════════════════════════════════════════════════════════
# 2. جلب القنوات
# ═══════════════════════════════════════════════════════════
def get_channels(token: str, group_id: int, subgroup_id: int) -> list:
    print("\n" + "═" * 45)
    log_info("🎯 2. جلب القنوات")
    print("═" * 45)

    url = f"{BASE_URL}/api/live/v2/catalog/groups/{group_id}/subgroups/{subgroup_id}/channels"
    headers = build_headers(token)
    headers["Accept"] = "application/json"

    try:
        r = requests.get(url, headers=headers, timeout=30)
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        log_error(f"فشل جلب القنوات: {e}")
        sys.exit(1)

    OUTPUT_CHANNELS.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    channels = data.get("data") or []
    if not channels:
        log_error("ما في قنوات")
        sys.exit(1)

    log_ok(f"عدد القنوات: {len(channels)}")
    return channels


# ═══════════════════════════════════════════════════════════
# 3. جلب روابط البث
# ═══════════════════════════════════════════════════════════
def get_streams(token: str, channels: list) -> tuple[int, int]:
    print("\n" + "═" * 45)
    log_info("🎯 3. جلب روابط البث")
    print("═" * 45)

    total    = len(channels)
    success  = 0
    failed   = 0
    lines    = []

    for i, ch in enumerate(channels, 1):
        ch_id    = ch.get("id", "")
        name     = ch.get("name", "بدون اسم")
        play_url = ch.get("play_url", "")
        logo     = ch.get("logo", "")

        print(f"{C.CYAN}[{i}/{total}]{C.NC} {name} ... ", end="", flush=True)

        if not play_url:
            print(f"{C.RED}✗ (no play_url){C.NC}")
            lines.append(f"{name}|ERROR|{logo}")
            failed += 1
            continue

        headers = build_headers(token)
        headers["Accept"] = "application/json"

        try:
            r = requests.get(f"{play_url}?json=1", headers=headers, timeout=20)
            stream_json = r.json()
        except Exception:
            print(f"{C.RED}✗{C.NC}")
            lines.append(f"{name}|ERROR|{logo}")
            failed += 1
            time.sleep(0.2)
            continue

        d = stream_json.get("data") or {}
        stream_url = (
            d.get("url") or d.get("stream_url") or
            d.get("play_url") or d.get("hls") or
            stream_json.get("url") or ""
        )

        if stream_url and stream_url != "null":
            print(f"{C.GREEN}✓{C.NC}")
            lines.append(f"{name}|{stream_url}|{logo}")
            success += 1
        else:
            print(f"{C.RED}✗{C.NC}")
            lines.append(f"{name}|ERROR|{logo}")
            failed += 1

        time.sleep(0.2)

    OUTPUT_STREAMS.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print()
    log_ok(f"نجح: {success} / {total}")
    if failed > 0:
        log_warn(f"فشل: {failed}")

    return success, failed


# ═══════════════════════════════════════════════════════════
# 4. توليد M3U
# ═══════════════════════════════════════════════════════════
def generate_m3u() -> int:
    print("\n" + "═" * 45)
    log_info("🎯 4. توليد M3U")
    print("═" * 45)

    lines = ["#EXTM3U"]
    count = 0

    for raw in OUTPUT_STREAMS.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        parts = raw.split("|")
        if len(parts) < 3:
            continue
        name, url, logo = parts[0], parts[1], parts[2]

        if url == "ERROR":
            continue

        if logo:
            lines.append(
                f'#EXTINF:-1 tvg-name="{name}" tvg-logo="{logo}" '
                f'group-title="Sports",{name}'
            )
        else:
            lines.append(
                f'#EXTINF:-1 tvg-name="{name}" group-title="Sports",{name}'
            )
        lines.append(url)
        count += 1

    OUTPUT_M3U.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log_ok(f"M3U: {OUTPUT_M3U} ({count} قناة)")
    return count


# ═══════════════════════════════════════════════════════════
# 5. عرض النتائج
# ═══════════════════════════════════════════════════════════
def show_results():
    print("\n" + "═" * 45)
    log_ok("🎉 اكتمل!")
    print("═" * 45 + "\n")
    print("📁 الملفات:")
    print(f"  • القنوات:  {OUTPUT_CHANNELS}")
    print(f"  • الروابط:  {OUTPUT_STREAMS}")
    print(f"  • M3U:      {OUTPUT_M3U}\n")

    valid = []
    for raw in OUTPUT_STREAMS.read_text(encoding="utf-8").splitlines():
        if "|ERROR|" in raw or not raw.strip():
            continue
        parts = raw.split("|")
        if len(parts) >= 2:
            valid.append(parts)

    print(f"🎬 {len(valid)} قناة جاهزة\n")
    print("🎬 أول 10 روابط:")
    print("─" * 45)
    for parts in valid[:10]:
        name = parts[0]
        url  = parts[1]
        print(f"  • {name:<30}")
        print(f"    {url}\n")


# ═══════════════════════════════════════════════════════════
# main
# ═══════════════════════════════════════════════════════════
def main():
    parser = argparse.ArgumentParser(description="Sirius TV Fetcher")
    parser.add_argument("device_uid", nargs="?",
                        default="5d313cbb31b3e460", help="Device UID")
    parser.add_argument("app_id", nargs="?", type=int, default=7, help="App ID")
    parser.add_argument("group_id", nargs="?", type=int, default=29, help="Group ID")
    parser.add_argument("subgroup_id", nargs="?", type=int, default=69, help="Subgroup ID")
    args = parser.parse_args()

    print("╔═══════════════════════════════════════════╗")
    print("║  🎬 Sirius TV — جلب القنوات والروابط     ║")
    print("╚═══════════════════════════════════════════╝")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    token, _, _ = get_token(args.device_uid, args.app_id)
    channels    = get_channels(token, args.group_id, args.subgroup_id)
    get_streams(token, channels)
    generate_m3u()
    show_results()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"\n{C.YELLOW}⚠ تم الإيقاف بواسطة المستخدم{C.NC}")
        sys.exit(130)
