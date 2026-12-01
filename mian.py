#!/usr/bin/env python3
# Sirius TV — Python version for GitHub Actions
import json
import os
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

import requests

BASE_URL = os.getenv("SIRIUS_BASE_URL", "https://auth.stackgrid.cloud").rstrip("/")
DEVICE_UID = os.getenv("DEVICE_UID", "")
APP_ID = os.getenv("APP_ID", "7")
GROUP_ID = os.getenv("GROUP_ID", "29")
SUBGROUP_ID = os.getenv("SUBGROUP_ID", "69")
APP_VERSION = os.getenv("APP_VERSION", "1.0.3")
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "output"))
TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "30"))

HEADERS = {
    "x-device-platform": "android",
    "x-device-app": "siriustv",
    "x-app-version": APP_VERSION,
    "User-Agent": "ktor-client",
    "Accept": "application/json",
}

def log(message):
    print(message, flush=True)

def request_id():
    return str(uuid.uuid4())

def make_session():
    session = requests.Session()
    session.headers.update(HEADERS)
    return session

def request_json(session, method, url, **kwargs):
    headers = kwargs.pop("headers", {})
    headers["x-request-id"] = request_id()
    response = session.request(
        method, url, headers=headers, timeout=TIMEOUT, **kwargs
    )
    response.raise_for_status()
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError(f"الخادم لم يُرجع JSON صالحاً: {url}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"تنسيق استجابة غير متوقع: {url}")
    return data

def get_token(session):
    log("[1/4] جلب التوكن...")
    if not DEVICE_UID:
        raise RuntimeError("يجب ضبط DEVICE_UID في GitHub Secrets أو متغيرات البيئة.")

    payload = {"device_uid": DEVICE_UID, "app_id": int(APP_ID)}
    data = request_json(
        session,
        "POST",
        f"{BASE_URL}/api/auth/v2/sessions",
        headers={"Content-Type": "application/json"},
        json=payload,
    )

    body = data.get("data") or {}
    token = body.get("access_token")
    if not token or token == "null":
        message = data.get("message") or data.get("error") or "لم يتم إرجاع access_token"
        raise RuntimeError(f"فشل جلب التوكن: {message}")

    log(f"تم جلب التوكن بنجاح. الخطة: {((body.get('subscription') or {}).get('plan')) or 'غير محددة'}")
    return token

def get_channels(session, token):
    log("[2/4] جلب القنوات...")
    url = (
        f"{BASE_URL}/api/live/v2/catalog/groups/{GROUP_ID}"
        f"/subgroups/{SUBGROUP_ID}/channels"
    )
    data = request_json(
        session,
        "GET",
        url,
        headers={"Authorization": f"Bearer {token}"},
    )
    channels = (data.get("data") or [])
    if not isinstance(channels, list) or not channels:
        raise RuntimeError("لم يتم العثور على قنوات في استجابة API.")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUT_DIR / "channels.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log(f"تم العثور على {len(channels)} قناة.")
    return channels

def add_json_parameter(url):
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["json"] = "1"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))

def extract_stream_url(data):
    body = data.get("data") or {}
    if isinstance(body, dict):
        for key in ("url", "stream_url", "play_url", "hls"):
            value = body.get(key)
            if isinstance(value, str) and value.strip() and value != "null":
                return value.strip()
    for key in ("url", "stream_url", "play_url", "hls"):
        value = data.get(key)
        if isinstance(value, str) and value.strip() and value != "null":
            return value.strip()
    return ""

def get_streams(session, token, channels):
    log("[3/4] استخراج روابط البث...")
    results = []
    total = len(channels)
    success = 0

    for index, channel in enumerate(channels, start=1):
        name = str(channel.get("name") or channel.get("title") or f"Channel {index}")
        logo = str(channel.get("logo") or "")
        play_url = channel.get("play_url")

        if not isinstance(play_url, str) or not play_url.strip():
            log(f"[{index}/{total}] {name}: لا يوجد play_url")
            results.append({"name": name, "url": "", "logo": logo, "status": "error"})
            continue

        try:
            stream_data = request_json(
                session,
                "GET",
                add_json_parameter(play_url.strip()),
                headers={"Authorization": f"Bearer {token}"},
            )
            stream_url = extract_stream_url(stream_data)
            if not stream_url:
                raise RuntimeError("لم يُعثر على رابط البث داخل الاستجابة")

            results.append({"name": name, "url": stream_url, "logo": logo, "status": "ok"})
            success += 1
            log(f"[{index}/{total}] OK - {name}")
        except (requests.RequestException, RuntimeError, ValueError) as exc:
            results.append({"name": name, "url": "", "logo": logo, "status": "error"})
            log(f"[{index}/{total}] ERROR - {name}: {exc}")

    (OUTPUT_DIR / "streams.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (OUTPUT_DIR / "streams.txt").open("w", encoding="utf-8") as file:
        for item in results:
            url = item["url"] if item["url"] else "ERROR"
            file.write(f'{item["name"]}|{url}|{item["logo"]}\n')

    log(f"نتيجة استخراج الروابط: {success}/{total} ناجحة.")
    return results

def generate_m3u(results):
    log("[4/4] إنشاء ملف M3U...")
    path = OUTPUT_DIR / "sirius.m3u"
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as file:
        file.write("#EXTM3U\n")
        for item in results:
            url = item.get("url", "")
            if not url:
                continue
            name = str(item.get("name", "Channel")).replace('"', "'")
            logo = str(item.get("logo", "")).replace('"', "%22")
            attrs = f'tvg-name="{name}"'
            if logo:
                attrs += f' tvg-logo="{logo}"'
            file.write(f'#EXTINF:-1 {attrs} group-title="Sports",{name}\n')
            file.write(url + "\n")
            count += 1
    log(f"اكتمل إنشاء {path} — عدد القنوات: {count}")
    return count

def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    session = make_session()
    try:
        token = get_token(session)
        channels = get_channels(session, token)
        results = get_streams(session, token, channels)
        count = generate_m3u(results)
        log(f"انتهى التحديث بنجاح. القنوات الجاهزة: {count}")
        if count == 0:
            sys.exit("لم يتم استخراج أي رابط بث صالح.")
    finally:
        session.close()

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"فشل التشغيل: {exc}")
        sys.exit(1)
