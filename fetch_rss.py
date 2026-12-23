import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

FEEDS = [
    ("drama", "https://junk.srytk.com/tverrss/drama.xml"),
    ("variety", "https://junk.srytk.com/tverrss/variety.xml"),
    ("sports", "https://junk.srytk.com/tverrss/sports.xml"),
    ("news_documentary", "https://junk.srytk.com/tverrss/news_documentary.xml"),
    ("other", "https://junk.srytk.com/tverrss/other.xml"),
    ("anime", "https://junk.srytk.com/tverrss/anime.xml"),
]

REQUEST_INTERVAL_SEC = 15
OUTPUT_FILE = "programs.json"
KEEP_DAYS = 7
JST = timezone(timedelta(hours=9))

IMG_SRC_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)
TVER_EP_RE = re.compile(r'tver\.jp/episodes/(ep[a-zA-Z0-9]+)')

NS = {
    "rss1": "http://purl.org/rss/1.0/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "atom": "http://www.w3.org/2005/Atom",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "media": "http://search.yahoo.com/mrss/",
}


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

    # 4. description / content:encoded 等の中の <img> タグ
    for tag in ("description", "rss1:description", "content:encoded", "atom:content", "atom:summary"):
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


def parse_feed_items(xml_data, category, now_iso):
    root = ET.fromstring(xml_data)
    items = []

    # 1. RSS 2.0
    channel = root.find("channel")
    if channel is not None:
        for item in channel.findall("item"):
            title = get_text(item, "title")
            link = get_text(item, "link")
            guid = get_text(item, "guid") or link or title
            pub_date = get_text(item, "pubDate") or get_text(item, "dc:date", NS)
            thumbnail = extract_thumbnail(item, link, guid, NS)
            if title:
                items.append({
                    "id": guid,
                    "title": title,
                    "link": link,
                    "pubDate": pub_date,
                    "thumbnail": thumbnail,
                    "fetchedAt": now_iso,
                    "categories": [category],
                })
        return items

    # 2. RSS 1.0 (RDF)
    rdf_items = root.findall("rss1:item", NS)
    if rdf_items:
        for item in rdf_items:
            title = get_text(item, "rss1:title", NS) or get_text(item, "title")
            link = get_text(item, "rss1:link", NS) or get_text(item, "link")
            guid = (
                item.attrib.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about", "").strip()
                or link
                or title
            )
            pub_date = get_text(item, "dc:date", NS) or get_text(item, "pubDate")
            thumbnail = extract_thumbnail(item, link, guid, NS)
            if title:
                items.append({
                    "id": guid,
                    "title": title,
                    "link": link,
                    "pubDate": pub_date,
                    "thumbnail": thumbnail,
                    "fetchedAt": now_iso,
                    "categories": [category],
                })
        return items

    # 3. Atom
    for entry in root.findall("atom:entry", NS):
        title = get_text(entry, "atom:title", NS)
        link = ""
        for link_el in entry.findall("atom:link", NS):
            href = link_el.attrib.get("href", "").strip()
            rel = link_el.attrib.get("rel", "alternate")
            if href and rel == "alternate":
                link = href
                break
            if href and not link:
                link = href
        guid = get_text(entry, "atom:id", NS) or link or title
        pub_date = get_text(entry, "atom:published", NS) or get_text(entry, "atom:updated", NS)
        thumbnail = extract_thumbnail(entry, link, guid, NS)
        if title:
            items.append({
                "id": guid,
                "title": title,
                "link": link,
                "pubDate": pub_date,
                "thumbnail": thumbnail,
                "fetchedAt": now_iso,
                "categories": [category],
            })
    return items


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


def merge_categories(old_cats, new_cats):
    result = []
    for c in (old_cats or []) + (new_cats or []):
        if c and c not in result:
            result.append(c)
    return result


def fetch_single_feed(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as res:
        return res.read()


def main():
    now = datetime.now(JST)
    now_iso = now.isoformat()
    cutoff = now - timedelta(days=KEEP_DAYS)

    fetched_by_id = {}
    success_feeds = 0

    for idx, (category, url) in enumerate(FEEDS):
        if idx > 0:
            time.sleep(REQUEST_INTERVAL_SEC)
        try:
            xml_data = fetch_single_feed(url)
            items = parse_feed_items(xml_data, category, now_iso)
            note = " (NOTE: 100 items)" if len(items) == 100 else ""
            print(f"[{category}] fetched {len(items)} items{note}")
            if items:
                success_feeds += 1
            for item in items:
                item_id = item["id"]
                if item_id in fetched_by_id:
                    existing = fetched_by_id[item_id]
                    existing["categories"] = merge_categories(
                        existing.get("categories"), item.get("categories")
                    )
                    if not existing.get("pubDate") and item.get("pubDate"):
                        existing["pubDate"] = item["pubDate"]
                    if not existing.get("thumbnail") and item.get("thumbnail"):
                        existing["thumbnail"] = item["thumbnail"]
                else:
                    fetched_by_id[item_id] = item
        except Exception as e:
            print(f"[{category}] ERROR: {e}")

    if not fetched_by_id:
        raise RuntimeError("No items found in any RSS feed.")

    # 既存データとマージ（同じIDは最新データで更新しつつ、初回取得日時等を引き継ぐ）
    merged = {}
    for old_item in load_existing_items():
        item_id = old_item.get("id")
        if item_id:
            merged[item_id] = old_item

    new_count = 0
    for item_id, new_item in fetched_by_id.items():
        if item_id in merged:
            old_item = merged[item_id]
            if old_item.get("fetchedAt"):
                new_item["fetchedAt"] = old_item["fetchedAt"]
            if not new_item.get("pubDate") and old_item.get("pubDate"):
                new_item["pubDate"] = old_item["pubDate"]
            if not new_item.get("thumbnail") and old_item.get("thumbnail"):
                new_item["thumbnail"] = old_item["thumbnail"]
            new_item["categories"] = merge_categories(
                old_item.get("categories"), new_item.get("categories")
            )
        else:
            new_count += 1
        merged[item_id] = new_item

    # 直近7日以内の番組だけを残し、新しい順に並び替え
    kept_items = [
        item for item in merged.values()
        if get_item_timestamp(item, now) >= cutoff
    ]
    kept_items.sort(key=lambda x: get_item_timestamp(x, now), reverse=True)

    print(
        f"Summary: feeds={success_feeds}/{len(FEEDS)}, "
        f"unique_fetched={len(fetched_by_id)}, new={new_count}, total_kept={len(kept_items)}"
    )

    output = {
        "updatedAt": now.strftime("%Y-%m-%d %H:%M JST"),
        "count": len(kept_items),
        "items": kept_items,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
