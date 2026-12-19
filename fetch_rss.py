import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

FEED_URL = "https://feeds.feedburner.com/srytk/XPdv"
OUTPUT_FILE = "programs.json"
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

def main():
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

    items = []
    channel = root.find("channel")
    if channel is not None:
        for item in channel.findall("item"):
            title = get_text(item, "title")
            link = get_text(item, "link")
            guid = get_text(item, "guid") or link or title
            pub_date = get_text(item, "pubDate") or get_text(item, "dc:date", ns)
            thumbnail = extract_thumbnail(item, link, guid, ns)
            if title:
                items.append({
                    "id": guid,
                    "title": title,
                    "link": link,
                    "pubDate": pub_date,
                    "thumbnail": thumbnail,
                })

    if not items:
        raise RuntimeError("No items found in RSS feed.")

    output = {
        "updatedAt": datetime.now(JST).strftime("%Y-%m-%d %H:%M JST"),
        "count": len(items),
        "items": items,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
