import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

FEED_URL = "https://feeds.feedburner.com/srytk/XPdv"
OUTPUT_FILE = "programs.json"
KEEP_DAYS = 7
JST = timezone(timedelta(hours=9))

IMG_SRC_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)
TVER_EP_RE = re.compile(r'tver\.jp/episodes/(ep[a-zA-Z0-9]+)')


def get_text(parent, tag, namespaces=None):
    el = parent.find(tag, namespaces or {})
    return el.text.strip() if el is not None and el.text else ""


def extract_thumbnail(item, link, guid, ns):
    # 1. media:thumbnail
    media_thumb = item.find("media:thumbnail", ns)
    if media_thumb is not None and media_thumb.attrib.get("url"):
        return media_thumb.attrib["url"].strip()

    # 2. media:content
    for media_content in item.findall("media:content", ns):
        url = media_content.attrib.get("url", "").strip()
        medium = media_content.attrib.get("medium", "")
        mime = media_content.attrib.get("type", "")
        if url and (medium == "image" or mime.startswith("image/")):
            return url

    # 3. enclosure
    for enc in item.findall("enclosure"):
        url = enc.attrib.get("url", "").strip()
        mime = enc.attrib.get("type", "")
        if url and mime.startswith("image/"):
            return url

    # 4. description / content:encoded 内の <img> タグ
    for tag in ("description", "content:encoded"):
        html_text = get_text(item, tag, ns)
        if html_text:
            m = IMG_SRC_RE.search(html_text)
            if m:
                return m.group(1).strip()

    # 5. フォールバック: TVerのエピソードIDからサムネイルURLを生成
    for candidate in (link, guid):
        m = TVER_EP_RE.search(candidate or "")
        if m:
            ep_id = m.group(1)
            return f"https://statics.tver.jp/images/content/thumbnail/episode/small/{ep_id}.jpg"

    return ""


def parse_datetime_safe(date_str):
    if not date_str:
        return None
    # RFC 2822 (RSS標準の pubDate)
    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        return dt.astimezone(JST)
    except Exception:
        pass
    # ISO 8601 (dc:date や fetchedAt)
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        return dt.astimezone(JST)
    except Exception:
        return None


def get_item_timestamp(item, fallback_dt):
    dt = parse_datetime_safe(item.get("pubDate", ""))
    if dt is not None:
        return dt
    dt = parse_datetime_safe(item.get("fetchedAt", ""))
    if dt is not None:
        return dt
    return fallback_dt


def load_existing_items():
    if not os.path.exists(OUTPUT_FILE):
        return []
    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        items = data.get("items", [])
        return items if isinstance(items, list) else []
    except Exception:
        return []


def main():
    now = datetime.now(JST)
    now_iso = now.isoformat()
    cutoff = now - timedelta(days=KEEP_DAYS)

    req = urllib.request.Request(FEED_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as res:
        xml_data = res.read()

    root = ET.fromstring(xml_data)
    ns = {
        "dc": "http://purl.org/dc/elements/1.1/",
        "atom": "http://www.w3.org/2005/Atom",
        "content": "http://purl.org/rss/1.0/modules/content/",
        "media": "http://search.yahoo.com/mrss/",
    }

    fetched_items = []
    channel = root.find("channel")
    if channel is not None:
        for item in channel.findall("item"):
            title = get_text(item, "title")
            link = get_text(item, "link")
            guid = get_text(item, "guid") or link or title
            pub_date = get_text(item, "pubDate") or get_text(item, "dc:date", ns)
            thumbnail = extract_thumbnail(item, link, guid, ns)
            if title:
                fetched_items.append({
                    "id": guid,
                    "title": title,
                    "link": link,
                    "pubDate": pub_date,
                    "thumbnail": thumbnail,
                    "fetchedAt": now_iso,
                })

    if not fetched_items:
        raise RuntimeError("No items found in RSS feed.")

    # 既存データとマージ（同じIDは最新データで更新しつつ、初回取得日時を引き継ぐ）
    merged = {}
    for old_item in load_existing_items():
        item_id = old_item.get("id")
        if item_id:
            merged[item_id] = old_item

    for new_item in fetched_items:
        item_id = new_item["id"]
        if item_id in merged and merged[item_id].get("fetchedAt"):
            new_item["fetchedAt"] = merged[item_id]["fetchedAt"]
        merged[item_id] = new_item

    # 直近7日以内の番組だけを残し、新しい順に並び替え
    kept_items = [
        item for item in merged.values()
        if get_item_timestamp(item, now) >= cutoff
    ]
    kept_items.sort(key=lambda x: get_item_timestamp(x, now), reverse=True)

    output = {
        "updatedAt": now.strftime("%Y-%m-%d %H:%M JST"),
        "count": len(kept_items),
        "items": kept_items,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
