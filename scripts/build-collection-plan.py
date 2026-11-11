#!/usr/bin/env python3
"""Build a candidate collection plan from the Vietnamese Wikipedia SQL dumps."""

import argparse
import gzip
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from hashlib import file_digest
from pathlib import Path
from urllib.parse import quote

PREFIX = "https://vi.wikipedia.org/wiki/"
ASSEMBLY = "Đại biểu Quốc hội Việt Nam khóa "
COMMITTEE = "Ủy viên Ban Chấp hành Trung ương Đảng Cộng sản Việt Nam khóa "
ASSEMBLY_TERMS = "VII VIII IX X XI XII XIII XIV XV XVI".split()
COMMITTEE_TERMS = "V VI VII VIII IX X XI XII XIII XIV".split()
CENTRAL_OFFICES = {
    "Bộ trưởng Việt Nam", "Thứ trưởng Việt Nam", "Phó Thủ tướng Việt Nam",
    "Thủ tướng Việt Nam", "Chủ tịch nước Việt Nam",
}
PROVINCIAL_PREFIXES = (
    "Bí thư Tỉnh ủy ", "Bí thư Thành ủy ",
    "Chủ tịch Ủy ban nhân dân ", "Chủ tịch Hội đồng nhân dân ",
    "Phó Chủ tịch Ủy ban nhân dân ", "Phó Chủ tịch Hội đồng nhân dân ",
)
CENTRAL_CITIES = {"Cần Thơ", "Đà Nẵng", "Hà Nội", "Hải Phòng", "Hồ Chí Minh", "Huế"}
PROVINCES = set("""
An Giang|Bà Rịa - Vũng Tàu|Bạc Liêu|Bắc Giang|Bắc Kạn|Bắc Ninh|Bến Tre|Bình Dương|
Bình Định|Bình Phước|Bình Thuận|Cà Mau|Cần Thơ|Cao Bằng|Đà Nẵng|Đắk Lắk|Đắk Nông|
Điện Biên|Đồng Nai|Đồng Tháp|Gia Lai|Hà Giang|Hà Nam|Hà Nội|Hà Tĩnh|Hải Dương|Hải Phòng|
Hậu Giang|Hồ Chí Minh|Hòa Bình|Huế|Hưng Yên|Khánh Hòa|Kiên Giang|Kon Tum|Lai Châu|Lâm Đồng|
Lạng Sơn|Lào Cai|Long An|Nam Định|Nghệ An|Ninh Bình|Ninh Thuận|Phú Thọ|Phú Yên|Quảng Bình|
Quảng Nam|Quảng Ngãi|Quảng Ninh|Quảng Trị|Sóc Trăng|Sơn La|Tây Ninh|Thái Bình|Thái Nguyên|
Thanh Hóa|Thừa Thiên Huế|Tiền Giang|Trà Vinh|Tuyên Quang|Vĩnh Long|Vĩnh Phúc|Yên Bái|
Bình Trị Thiên|Bắc Thái|Cửu Long|Gia Lai - Kon Tum|Hà Bắc|Hà Nam Ninh|Hà Sơn Bình|Hà Tây|
Hà Tuyên|Hải Hưng|Hoàng Liên Sơn|Minh Hải|Nghệ Tĩnh|Nam Hà|Nghĩa Bình|Phú Khánh|
Quảng Nam - Đà Nẵng|Sông Bé|Thuận Hải|Vĩnh Phú
""".replace("\n", "").split("|"))
ROSTERS = re.compile(
    r"^(?:Danh sách Đại biểu Quốc hội Việt Nam khóa (?:" + "|".join(ASSEMBLY_TERMS) +
    r"|1[2-6])\b|Ban Chấp hành Trung ương Đảng Cộng sản Việt Nam khóa (?:" +
    "|".join(COMMITTEE_TERMS) +
    r")\b|Chính phủ Việt Nam (?:nhiệm kỳ|giai đoạn|thời kỳ) |"
    r"Danh sách (?:Bí thư Tỉnh ủy|Chủ tịch Ủy ban nhân dân cấp tỉnh))"
)
SQL_TEXT = rb"'((?:[^'\\]|\\.)*)'"
CATEGORY_ROW = re.compile(rb"\((\d+),14," + SQL_TEXT + rb"\)[,;]\s*$")
PAGE_ROW = re.compile(
    rb"\((\d+),0," + SQL_TEXT + rb",0,\d+,[^,]+,[^,]+,[^,]+,(\d+),\d+,'wikitext',"
)


def title_text(raw):
    return raw.replace(rb"\'", b"'").replace(rb"\\", b"\\").decode().replace("_", " ")


def wiki_url(title):
    return PREFIX + quote(title.replace(" ", "_"), safe=":()")


def category_group(name):
    if name in {ASSEMBLY + term for term in ASSEMBLY_TERMS}:
        return "quoc-hoi"
    if name in {COMMITTEE + term for term in COMMITTEE_TERMS}:
        return "trung-uong-dang"
    if name in CENTRAL_OFFICES:
        return "chuc-vu-trung-uong"
    for prefix in PROVINCIAL_PREFIXES:
        if name.startswith(prefix):
            place = name[len(prefix):].replace(" – ", " - ")
            if place.lower().startswith("thành phố "):
                places = CENTRAL_CITIES
                place = place[len("thành phố "):]
            elif prefix == "Bí thư Thành ủy ":
                places = CENTRAL_CITIES
            else:
                places = PROVINCES
                place = re.sub(r"^tỉnh ", "", place, flags=re.I)
            if place in places:
                return "chuc-vu-cap-tinh"
    return None


def load_categories(dump_path):
    categories = {}
    with gzip.open(dump_path, "rb") as source:
        for line in source:
            match = CATEGORY_ROW.match(line)
            if match is None:
                continue
            name = title_text(match[2])
            if group := category_group(name):
                categories[int(match[1])] = {"title": name, "group": group, "url": wiki_url("Thể loại:" + name)}
    return categories


def load_members(dump_path, categories):
    matches = defaultdict(set)
    category_ids = set(categories)
    with gzip.open(dump_path, "rb") as source:
        for line in source:
            if not line.startswith(b"("):
                continue
            row = line.rstrip(b",;\r\n)")
            _, page_type, _, category = row.rsplit(b",", 3)
            if page_type == b"'page'" and int(category) in category_ids:
                page_id = int(row[1:row.index(b",")])
                matches[page_id].add(int(category))
    return matches


def load_pages(dump_path, categories, members):
    pages = []
    with gzip.open(dump_path, "rb") as source:
        for line in source:
            if not line.startswith(b"("):
                continue
            page_id, namespace, rest = line[1:].split(b",", 2)
            if namespace != b"0":
                continue
            page_id = int(page_id)
            roster_prefixes = (
                b"'Danh_s", b"'Ban_Ch", b"'Ch\xc3\xadnh_ph\xe1\xbb\xa7_Vi",
            )
            if page_id not in members and not rest.startswith(roster_prefixes):
                continue
            match = PAGE_ROW.match(line)
            if match is None:
                continue
            title = title_text(match[2])
            roster = bool(ROSTERS.match(title))
            if not roster and (page_id not in members or title.startswith((
                "Danh sách ", ASSEMBLY, "Quốc hội Việt Nam khóa ", "Ban Chấp hành Trung ương ",
            )) or title.endswith("(định hướng)")):
                continue
            revision_id = int(match[3])
            pages.append({
                "title": title,
                "page_id": page_id,
                "dump_revision_id": revision_id,
                "dump_revision_url": f"https://vi.wikipedia.org/w/index.php?oldid={revision_id}",
                "roster": roster,
                "categories": sorted(members.get(page_id, ()), key=lambda key: categories[key]["title"]),
            })
    return sorted(pages, key=lambda page: page["title"].casefold())


def save_json(path, payload):
    with path.open("x", encoding="utf-8") as output:
        json.dump(payload, output, ensure_ascii=False, indent=2)
        output.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dump_directory", type=Path)
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--dump-date", required=True)
    args = parser.parse_args()
    datetime_format = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"
    if not re.fullmatch(datetime_format, args.cutoff) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.dump_date):
        parser.error("Expected UTC cutoff timestamp and ISO dump date")
    try:
        dump_date = date.fromisoformat(args.dump_date)
        cutoff = datetime.fromisoformat(args.cutoff)
    except ValueError as error:
        parser.error(str(error))
    if dump_date > cutoff.date():
        parser.error("The dump date must be on or before the cutoff date")
    if args.output_directory.exists():
        parser.error("The output directory must be new")
    dump_files = {}
    for name in ("linktarget", "categorylinks", "page"):
        filename = f"{name}.sql.gz"
        with (args.dump_directory / filename).open("rb") as source:
            digest = file_digest(source, "sha256").hexdigest()
        dump_files[filename] = {
            "url": f"https://dumps.wikimedia.org/viwiki/latest/viwiki-latest-{filename}",
            "sha256": digest,
        }
    categories = load_categories(args.dump_directory / "linktarget.sql.gz")
    members = load_members(args.dump_directory / "categorylinks.sql.gz", categories)
    pages = load_pages(args.dump_directory / "page.sql.gz", categories, members)
    if not categories or not members or not pages:
        parser.error("The dumps did not yield any selected categories or pages")
    used = Counter(category for page in pages for category in page["categories"])
    args.output_directory.mkdir()
    save_json(args.output_directory / "plan.json", {
        "cutoff": args.cutoff,
        "pages": [{"title": page["title"], "page_id": page["page_id"], "offices": []} for page in pages],
    })
    save_json(args.output_directory / "sources.json", {
        "dump_date": dump_date.isoformat(),
        "cutoff": args.cutoff,
        "dump_files": dump_files,
        "categories": {str(key): {**categories[key], "page_count": used[key]} for key in sorted(used)},
        "pages": pages,
    })
    group_count = Counter()
    for page in pages:
        group_count.update({categories[key]["group"] for key in page["categories"]})
    print(f"{len(pages)} pages, {sum(page['roster'] for page in pages)} rosters, {len(used)} categories")
    print(dict(sorted(group_count.items())))


if __name__ == "__main__":
    main()
