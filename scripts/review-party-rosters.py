#!/usr/bin/env python3
"""Match original Central Committee election rosters to archived biographies."""

import argparse
import json
import re
from pathlib import Path

AGENCY_ID = "Q5060621"
AGENCY = "Ban Chấp hành Trung ương Đảng Cộng sản Việt Nam"
TERMS = {
    "VI": (124, "1986-12-18", "đã bầu ra '''Ban Chấp hành Trung ương Đảng khóa VI'''"),
    "VII": (146, "1991-06-27", "đã bầu ra '''Ban Chấp hành Trung ương Đảng khóa VII'''"),
    "VIII": (170, "1996-07-01", "đã bầu ra '''Ban Chấp hành Trung ương Đảng khóa VIII'''"),
    "IX": (150, "2001-04-22", "đã bầu ra '''Ban Chấp hành Trung ương Đảng khóa IX'''"),
    "X": (160, "2006-04-25", "đã bầu ra '''Ban Chấp hành Trung ương Đảng khóa X'''"),
    "XIV": (180, "2026-01-22", "bầu ra ngày [[22 tháng 1]] năm [[2026]]"),
}
ROSTER = re.compile(r"^={2,4}[ \t]*(?:Danh sách ủy viên|Ủy viên chính thức[^\n=]*)[ \t]*={2,4}[ \t]*$", re.M)
ROW = re.compile(r"^\|-.*$", re.M)
OLDER_ROW = re.compile(r"\s*\|(\d+)\n\|([^\n]+)")
RECENT_ROW = re.compile(r'\s*\|[^\n|]*\|\s*(\d+)\s*\n\|([^\n]+)|\s*\|(\d+)\s*\n\|([^\n]+)')
PERSON_LINK = re.compile(r"\[\[([^\]|#]+)(?:\|[^\]]+)?\]\]")


def roster_members(revisions):
    for revision in revisions:
        title = revision["title"]
        term = title.removeprefix(AGENCY + " khóa ")
        if term not in TERMS or title == term:
            continue
        size, day, wording = TERMS[term]
        content = revision["content"]
        lead = next((line.split("<ref", 1)[0].strip() for line in content.splitlines() if wording in line), None)
        if not lead:
            raise ValueError(f"Missing election evidence for term {term}")
        context = lead
        if term != "XIV":
            date_line = next(line for line in content.splitlines() if line.startswith("| start ="))
            expected_date = f"{int(day[8:])} tháng {int(day[5:7])} năm {day[:4]}"
            if expected_date not in date_line:
                raise ValueError(f"Starting date is not supported for term {term}")
            # Keep the term name, start field and election statement together.
            context = content[:content.index(lead) + len(lead)].strip()
        section = ROSTER.search(content)
        if section is None:
            raise ValueError(f"Missing roster for term {term}")
        table_start = content.index('{|', section.end())
        table_end = content.index('\n|}', table_start)
        rows = ROW.split(content[table_start:table_end])[1:]
        observed = set()
        for row in rows:
            if term == "XIV":
                match = RECENT_ROW.match(row)
                if match is None:
                    continue
                number, cell = match.groups()[:2] if match[1] else match.groups()[2:]
            else:
                match = OLDER_ROW.match(row)
                if match is None:
                    if observed and re.search(r"bầu bổ sung", row, re.IGNORECASE):
                        break
                    continue
                number, cell = match.groups()
            number = int(number)
            if number > size or number in observed:
                continue
            observed.add(number)
            links = PERSON_LINK.findall(cell.split("<br", 1)[0])
            if len(links) != 1:
                continue
            yield term, day, revision["revision_id"], links[0], match[0].strip(), context


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--missing-titles", type=Path)
    args = parser.parse_args()
    revisions = [revision for path in args.source for revision in json.loads(path.read_bytes())["revisions"]]
    by_title = {revision["title"]: revision for revision in revisions}
    marks = set()
    memberships = []
    missing = set()
    for term, day, revision_id, title, excerpt, context in roster_members(revisions):
        person = by_title.get(title)
        if person is None:
            missing.add(title)
            continue
        if re.match(r"\s*#(?:redirect|đổi)", person["content"], re.IGNORECASE):
            continue
        label = term, person["person_id"]
        if label in marks:
            continue
        marks.add(label)
        memberships.append({
            "person_id": person["person_id"], "person": person.get("person_name", title),
            "agency_id": AGENCY_ID, "board": AGENCY, "leadership_term": f"khóa {term}",
            "start": day, "end": None, "context_excerpt": context,
            "reason": "Bảng ủy viên chính thức ghi tên trong nhóm được bầu tại đại hội.",
            "evidence": {"revision_id": revision_id, "excerpt": excerpt},
        })
    payload = {"agencies": {AGENCY_ID: {"name": AGENCY, "level": "central", "sector": "party"}},
               "leadership_memberships": memberships}
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(payload, output, ensure_ascii=False, indent=2)
        output.write("\n")
    if args.missing_titles:
        with args.missing_titles.open("x", encoding="utf-8") as output:
            json.dump(sorted(missing), output, ensure_ascii=False, indent=2)
            output.write("\n")


if __name__ == "__main__":
    main()
