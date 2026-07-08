"""
讀取 data/places.json，分類後產生 KML 匯入 Google My Maps。

用法: python generate_kml.py
輸出: data/tokyo_places.kml
"""

import json
import re
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring, indent

DATA_DIR = Path(__file__).parent / "data"
EXISTING_KML = DATA_DIR / "existing_map.kml"


def load_existing_names() -> set[str]:
    """Load place names from existing My Maps KML for dedup."""
    if not EXISTING_KML.exists():
        return set()
    from xml.etree.ElementTree import parse as xml_parse
    ns = {"kml": "http://www.opengis.net/kml/2.2"}
    tree = xml_parse(str(EXISTING_KML))
    names = set()
    for pm in tree.getroot().findall(".//kml:Placemark/kml:name", ns):
        if pm.text:
            # normalize: lowercase, strip parenthetical notes, strip whitespace
            raw = pm.text.strip()
            clean = re.sub(r'[（(].+?[）)]', '', raw).strip().lower()
            names.add(clean)
            names.add(raw.lower())
    return names


CATEGORIES = {
    "喝的": {
        "keywords": ["coffee", "café", "cafe", "カフェ", "珈琲", "コーヒー",
                      "tea", "茶", "抹茶", "latte", "roast", "brew",
                      "咖啡", "飲料", "奶茶", "果汁", "甜甜圈", "donut", "doughnut",
                      "bakery", "パン", "麵包"],
        "icon": "https://maps.google.com/mapfiles/kml/paddle/blu-blank.png",
    },
    "買衣服": {
        "keywords": ["beams", "stussy", "visvim", "nanamica", "united arrows",
                      "beauty.*youth", "1ldk", "freak", "ragtag", "2nd street",
                      "vintage", "second hand", "古着", "服", "衣", "穿搭",
                      "fashion", "wear", "clothing", "shirt", "pants", "shoes",
                      "sneaker", "靴", "shoe", "boot", "paraboot", "nike",
                      "select shop", "セレクト", "潮牌", "潮流", "日牌",
                      "購物", "shopping", "store", "shop", "boutique",
                      "warehouse", "denim", "loftman", "ciota", "graphpaper",
                      "jieda", "bonbon", "billy", "parco", "伊勢丹",
                      "snow peak", "le labo", "nigel cabourn", "bring",
                      "kindal", "charcoal"],
        "icon": "https://maps.google.com/mapfiles/kml/paddle/pink-blank.png",
    },
    "隨便吃小吃": {
        "keywords": ["拉麵", "ラーメン", "ramen", "餃子", "天ぷら", "天婦羅",
                      "壽司", "寿司", "sushi", "丼", "うどん", "蕎麦",
                      "燒肉", "焼肉", "yakiniku", "居酒屋", "izakaya",
                      "食堂", "定食", "カレー", "curry", "咖喱",
                      "炸", "串", "煎餅", "たこ焼き", "章魚燒",
                      "餐廳", "restaurant", "吃", "食", "飯", "料理",
                      "小吃", "snack", "牛", "豬", "雞", "肉",
                      "和牛", "炸肉餅", "可樂餅", "croquette"],
        "icon": "https://maps.google.com/mapfiles/kml/paddle/ylw-blank.png",
    },
    "泡湯": {
        "keywords": ["湯", "溫泉", "錢湯", "銭湯", "onsen", "bath",
                      "風呂", "spa", "sauna", "サウナ"],
        "icon": "https://maps.google.com/mapfiles/kml/paddle/ltblu-blank.png",
    },
    "廟": {
        "keywords": ["神宮", "神社", "寺", "temple", "shrine", "大社",
                      "鳥居", "参拝", "お寺", "稲荷"],
        "icon": "https://maps.google.com/mapfiles/kml/paddle/red-blank.png",
    },
    "辦公": {
        "keywords": ["辦公", "coworking", "co-working", "work", "workspace",
                      "ワーク", "リモート", "remote", "wifi", "插座",
                      "reading", "study", "書", "閱讀"],
        "icon": "https://maps.google.com/mapfiles/kml/paddle/grn-blank.png",
    },
    "住的附近": {
        "keywords": ["高田馬場", "takadanobaba", "早稻田", "waseda", "早稲田",
                      "新大久保", "目白", "落合"],
        "icon": "https://maps.google.com/mapfiles/kml/paddle/wht-blank.png",
    },
}


def classify(place: dict) -> str:
    text = " ".join([
        place.get("place_name") or "",
        place.get("video_title") or "",
        place.get("resolved_url") or "",
    ]).lower()

    # 住的附近 has priority — geographic match
    for kw in CATEGORIES["住的附近"]["keywords"]:
        if kw.lower() in text:
            return "住的附近"

    # then check other categories
    scores = {}
    for cat, conf in CATEGORIES.items():
        if cat == "住的附近":
            continue
        score = sum(1 for kw in conf["keywords"] if kw.lower() in text)
        if score > 0:
            scores[cat] = score

    if scores:
        return max(scores, key=scores.get)

    return "喝的"  # default: 不確定就放喝的


def build_kml(places: list[dict]) -> bytes:
    kml = Element("kml", xmlns="http://www.opengis.net/kml/2.2")
    doc = SubElement(kml, "Document")
    SubElement(doc, "name").text = "東京情報猿 地點"

    # group by category
    by_cat = {}
    for p in places:
        cat = p.get("category", "喝的")
        by_cat.setdefault(cat, []).append(p)

    for cat_name in CATEGORIES:
        items = by_cat.get(cat_name, [])
        if not items:
            continue

        folder = SubElement(doc, "Folder")
        SubElement(folder, "name").text = cat_name

        for p in items:
            if not p.get("lat") or not p.get("lng"):
                continue
            pm = SubElement(folder, "Placemark")
            SubElement(pm, "name").text = p.get("place_name") or "未知地點"
            SubElement(pm, "description").text = (
                f"影片: {p.get('video_title', '')}\n"
                f"連結: {p.get('resolved_url', '')}"
            )
            point = SubElement(pm, "Point")
            SubElement(point, "coordinates").text = f"{p['lng']},{p['lat']},0"

    indent(kml, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + tostring(kml, encoding="unicode").encode("utf-8")


def main():
    places_file = DATA_DIR / "resolved_places.json"
    if not places_file.exists():
        places_file = DATA_DIR / "places.json"
    if not places_file.exists():
        print("✗ 請先執行 crawl.py + resolve.py")
        return

    places = json.loads(places_file.read_text())
    print(f"讀取 {len(places)} 個地點")

    # deduplicate by resolved_url
    seen = set()
    unique = []
    for p in places:
        key = p.get("resolved_url") or p.get("original_url")
        if key not in seen:
            seen.add(key)
            unique.append(p)
    print(f"去重後 {len(unique)} 個")

    # filter out places already on existing map
    existing = load_existing_names()
    if existing:
        before = len(unique)
        filtered = []
        skipped = []
        for p in unique:
            name = (p.get("place_name") or "").strip().lower()
            name_clean = re.sub(r'[（(].+?[）)]', '', name).strip()
            if name and (name in existing or name_clean in existing):
                skipped.append(p.get("place_name"))
            else:
                filtered.append(p)
        unique = filtered
        print(f"排除既有地圖重複: {len(skipped)} 個")
        if skipped:
            for s in skipped[:10]:
                print(f"  ✗ {s}")
            if len(skipped) > 10:
                print(f"  ... 還有 {len(skipped) - 10} 個")
        print(f"剩餘: {len(unique)} 個新地點")

    # classify
    no_coords = 0
    for p in unique:
        p["category"] = classify(p)
        if not p.get("lat"):
            no_coords += 1

    # report
    from collections import Counter
    counts = Counter(p["category"] for p in unique)
    print("\n分類結果:")
    for cat, count in counts.most_common():
        print(f"  {cat}: {count}")
    if no_coords:
        print(f"\n⚠ {no_coords} 個地點缺少座標（短網址未解析或 URL 無座標），KML 中會跳過")

    # save classified
    classified_file = DATA_DIR / "classified_places.json"
    classified_file.write_text(json.dumps(unique, ensure_ascii=False, indent=2))

    # generate KML
    kml_data = build_kml(unique)
    kml_file = DATA_DIR / "tokyo_places.kml"
    kml_file.write_bytes(kml_data)
    print(f"\n✓ KML → {kml_file}")
    print(f"  匯入方式: Google My Maps → 匯入 → 選擇此 KML 檔")


if __name__ == "__main__":
    main()
