import json
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

FEED_URL = "https://feeds.feedburner.com/srytk/XPdv"
OUTPUT_FILE = "programs.json"
JST = timezone(timedelta(hours=9))

def get_text(parent, tag, namespaces=None):
    el = parent.find(tag, namespaces or {})
    return el.text.strip() if el is not None and el.text else ""

def main():
    req = urllib.request.Request(FEED_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as res:
        xml_data = res.read()

    root = ET.fromstring(xml_data)
    ns = {
        "dc": "http://purl.org/dc/elements/1.1/",
        "atom": "http://www.w3.org/2005/Atom",
    }

    items = []
    channel = root.find("channel")
    if channel is not None:
        for item in channel.findall("item"):
            title = get_text(item, "title")
            link = get_text(item, "link")
            guid = get_text(item, "guid") or link or title
            pub_date = get_text(item, "pubDate") or get_text(item, "dc:date", ns)
            if title:
                items.append({
                    "id": guid,
                    "title": title,
                    "link": link,
                    "pubDate": pub_date,
                })

    # 取得失敗等で空になった場合は既存データを壊さないよう終了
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
