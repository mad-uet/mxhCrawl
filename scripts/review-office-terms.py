#!/usr/bin/env python3
"""Extract and apply office review rules to archived Vietnamese Wikipedia revisions."""

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path

HEADER = re.compile(
    r"^\{\{[ \t]*(?:thông tin viên chức(?:[ /]?1)?|viên chức|infobox officeholder(?: 1)?)"
    r"[ \t]*(?=\n|\|)", re.IGNORECASE | re.MULTILINE,
)
FIELD = re.compile(r"^[ \t]*\|[ \t]*([^=\n]+?)[ \t]*=[ \t]*(.*)$", re.MULTILINE)
BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
FILE = re.compile(r"\[\[(?:tập[ _]tin|file|image):[^\[\]\n]*\]\]", re.IGNORECASE)
LINK = re.compile(r"\[\[([^\[\]|#]+)(?:#[^\[\]|]+)?(?:\|([^\[\]|]+))?\]\]")
COMMENT = re.compile(r"<!--[^\n]*?-->")
REF = re.compile(r"<ref\b[^\n>]*?(?:/>|>[^\n]*?</ref\s*>)", re.IGNORECASE)
CAREER = re.compile(r"^={2,6}\s*(?:quá trình công tác|quá trình hoạt động|sự nghiệp(?: chính trị)?|hoạt động chính trị|công tác)\s*={2,6}\s*$", re.I)
SECTION = re.compile(r"^={2,6}[^=]")
CAREER_PERIOD = re.compile(
    r"(?:từ\s+)?(.+?)\s*(?:\s+đến\s+|\s*[-–—~]\s*)([^:]+):\s*"
    r"(?:(?:giữ chức(?: vụ)?|làm)\s+)?(.+?)\.?", re.IGNORECASE,
)
CAREER_START = re.compile(
    r"(?:kể từ|từ)\s+(.+?)\s*[:,]\s*(?:(?:giữ chức(?: vụ)?|làm)\s+)?(.+?)\.?",
    re.IGNORECASE,
)
MONTH_YEAR = re.compile(r"tháng (\d{1,2})(?:,\s*|\s+)(\d{4})", re.IGNORECASE)
YEAR_MONTH = re.compile(r"(\d{4})[./](\d{1,2})")
OFFICE = re.compile(r"(chức vụ|office)[ \t]*(\d*)", re.IGNORECASE)
DATE = re.compile(r"(?:(?:(\d{1,2})/)?(\d{1,2})/)?(\d{4})")
VI_DATE = re.compile(r"(?:(?:(?:ngày )?(\d{1,2}) )?tháng (\d{1,2}) năm )?(\d{4})", re.IGNORECASE)
DATE_TEMPLATE = re.compile(
    r"\{\{(?:start date|end date|ngày bắt đầu|ngày kết thúc)\s*\|\s*(\d{4})\s*"
    r"(?:\|\s*(\d{1,2})\s*)?(?:\|\s*(\d{1,2})\s*)?\}\}", re.IGNORECASE,
)
UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


def visible(value):
    value = FILE.sub("", REF.sub("", COMMENT.sub("", value)))
    value = LINK.sub(lambda match: match[2] or match[1], value)
    return " ".join(BREAK.sub(" ", value).replace("'''", "").replace("''", "").split())


def parse_date(raw):
    text = visible(BREAK.split(raw, maxsplit=1)[0])
    if not text or text.casefold() in {"nay", "đương nhiệm", "đến nay", "hiện tại", "–", "-", "?"}:
        return None
    template = DATE_TEMPLATE.fullmatch(text)
    if template:
        year, month, day = template.groups()
    else:
        match = VI_DATE.fullmatch(text) or DATE.fullmatch(text)
        if match:
            day, month, year = match.groups()
        elif match := MONTH_YEAR.fullmatch(text):
            month, year = match.groups()
            day = None
        elif match := YEAR_MONTH.fullmatch(text):
            year, month = match.groups()
            day = None
        else:
            raise ValueError(raw)
    return date(int(year), int(month or 1), int(day or 1)).isoformat()[:10 if day else 7 if month else 4]


def infobox_fields(content):
    tokens = re.compile(r"<!--.*?-->|<ref\b[^>]*?(?:/>|>.*?</ref\s*>)|\{\{|\}\}|^[ \t]*\|[ \t]*[^=\n]+?=", re.S | re.M | re.I)
    comments = list(re.finditer(r"<!--.*?(?:-->|\Z)", content, re.DOTALL))
    first = next((header for header in HEADER.finditer(content)
                  if not any(comment.start() <= header.start() < comment.end() for comment in comments)), None)
    if first is None:
        return
    depth = 1
    fields = []
    for token in tokens.finditer(content, first.end()):
        text = token[0]
        if text == "{{":
            depth += 1
        elif text == "}}":
            depth -= 1
            if depth == 0:
                yield fields
                return
        elif depth == 1 and text.lstrip().startswith("|"):
            field = FIELD.match(content, token.start())
            if field:
                fields.append(field)


def office_blocks(content):
    for fields in infobox_fields(content):
        offices = [(index, OFFICE.fullmatch(field[1].strip())) for index, field in enumerate(fields)]
        boundaries = [(index, match) for index, match in offices if match is not None]
        for offset, (index, office) in enumerate(boundaries):
            next_index = boundaries[offset + 1][0] if offset + 1 < len(boundaries) else len(fields)
            suffix = office[2]
            date_keys = ("bắt đầu", "kết thúc", "tiền nhiệm") if office[1].casefold() == "chức vụ" else (
                "term_start", "term_end", "predecessor",
            )
            expected = {key + suffix: key for key in date_keys}
            relevant = defaultdict(list)
            for field in fields[index + 1:next_index]:
                key = re.sub(r"[ \t]+(?=\d+$)", "", field[1].strip().casefold())
                if key in expected:
                    relevant[expected[key]].append(field)
            if any(len(items) != 1 for items in relevant.values()):
                continue
            selected = [relevant[key][0] if key in relevant else None for key in date_keys]
            entry = fields[index]
            excerpt = content[entry.start():max([entry.end()] + [field.end() for field in selected if field])]
            yield entry[2], *(field[2].strip() if field else "" for field in selected), excerpt


def career_blocks(content):
    in_career = False
    for line in content.splitlines():
        if SECTION.match(line):
            in_career = CAREER.fullmatch(line) is not None
            continue
        if not in_career:
            continue
        text = visible(line.lstrip("*#;: \t"))
        if match := CAREER_PERIOD.fullmatch(text):
            start, end, label = match.groups()
        elif match := CAREER_START.fullmatch(text):
            start, label = match.groups()
            end = ""
        else:
            continue
        try:
            if parse_date(start) is None:
                continue
            parse_date(end)
        except ValueError:
            continue
        yield label, start, end, "", line


def normalized_office(value):
    return visible(value).replace(" – ", " - ").replace(" — ", " - ").casefold()


def stable_id(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def save(path, value):
    with path.open("x", encoding="utf-8") as output:
        json.dump(value, output, ensure_ascii=False, indent=2)
        output.write("\n")


def utc_timestamp(value):
    if UTC.fullmatch(value) is None:
        raise ValueError(f"Expected UTC timestamp: {value}")
    return datetime.fromisoformat(value)


def verify_source(collection):
    cutoff = utc_timestamp(collection["plan"]["cutoff"])
    revisions = collection["revisions"]
    for field in ("revision_id", "page_id"):
        if len({revision[field] for revision in revisions}) != len(revisions):
            raise ValueError(f"Repeated {field} in source archive")
    for revision in revisions:
        if utc_timestamp(revision["timestamp"]) > cutoff or revision["url"] != (
            f"https://vi.wikipedia.org/w/index.php?oldid={revision['revision_id']}"
        ):
            raise ValueError(f"Invalid source revision {revision['revision_id']}")


def merge_agencies(agencies, curated):
    for key, incoming in curated.items():
        current = agencies.setdefault(key, incoming)
        for field in ("name", "level", "sector"):
            if current[field] != incoming[field]:
                raise ValueError(f"Conflicting agency {key}: {current[field]} vs {incoming[field]}")
        for field in ("scope_evidence", "aliases"):
            if field in incoming and current.setdefault(field, incoming[field]) != incoming[field]:
                raise ValueError(f"Conflicting {field} for agency {key}")


def review_offices(collection, config):
    rules = {normalized_office(label): value for label, value in config["offices"].items()}
    agencies = {}
    terms = {}
    decisions = {}
    unmatched = Counter()
    predecessors = {}
    accepted_keys = set()
    for revision in collection["revisions"]:
        blocks = list(office_blocks(revision["content"]))
        title = revision.get("person_name", revision["title"]).split(" (", 1)[0]
        if blocks or f"'''{title}'''" in revision["content"][:5000]:
            blocks.extend(career_blocks(revision["content"]))
        for raw, raw_start, raw_end, predecessor, excerpt in blocks:
            label = normalized_office(raw)
            if not label:
                continue
            if label not in rules:
                unmatched[visible(raw)] += 1
                continue
            role, agency_id = rules[label]
            agency = config["agencies"][agency_id]
            if not isinstance(agency, dict):
                raise ValueError(f"Invalid agency {agency_id}")
            dates = []
            unsupported_date = False
            for value in (raw_start, raw_end):
                try:
                    dates.append(parse_date(value))
                except ValueError:
                    unsupported_date = True
                    dates.append(None)
            start, end = dates
            boundary = config.get("agency_boundaries", {}).get(agency_id)
            ambiguous_agency = False
            if boundary:
                ambiguous_agency = not fits_agency_period(start, end, boundary)
            # The Ministry of Interior name referred to a different ministry before 1998.
            if agency["name"] == "Bộ Nội vụ" and (start is None or start < "2002"):
                ambiguous_agency = True
            term = {
                "person_id": revision["person_id"], "person": revision.get("person_name", revision["title"]),
                "agency_id": agency_id, "agency": agency["name"], "role": role,
                "start": start, "end": end, "excerpt": excerpt, "revision_id": revision["revision_id"],
            }
            term_id = stable_id(term)
            if term_id in terms:
                continue
            terms[term_id] = term
            if unsupported_date or not (end or start) or (start and end and start[:len(end)] > end[:len(start)]):
                decisions[term_id] = {"status": "needs_evidence", "reason": "Chưa xác nhận được mốc nhiệm kỳ từ trường ngày."}
                continue
            if ambiguous_agency:
                decisions[term_id] = {"status": "needs_evidence", "reason": "Cần xác minh cơ quan qua lần sắp xếp địa giới."}
                continue
            term_key = term["person_id"], agency_id, role, start, end
            if term_key in accepted_keys:
                decisions[term_id] = {"status": "rejected", "reason": "Trùng cán bộ, cơ quan, chức vụ và mốc nhiệm kỳ."}
                continue
            status = "approved" if (end or start)[:4] >= "1986" else "historical" if end else "needs_evidence"
            if status == "needs_evidence":
                decisions[term_id] = {"status": status, "reason": "Mốc bắt đầu trước 1986, chưa có mốc kết thúc."}
                continue
            date_text = raw_start if start else raw_end
            passage_options = [role]
            if not DATE_TEMPLATE.fullmatch(visible(BREAK.split(date_text, maxsplit=1)[0])):
                passage_options = [
                    *re.findall(r"\d{1,2} tháng \d{1,2}(?: năm \d{4})?", date_text),
                    (start or end)[:4], role,
                ]
            passage = next((text for text in passage_options if text in excerpt), None)
            if passage is None:
                decisions[term_id] = {"status": "needs_evidence", "reason": "Chưa chọn được đoạn dẫn trong phiên bản."}
                continue
            decisions[term_id] = {
                "status": status,
                "reason": "Trường chức vụ khớp danh mục đã duyệt. Các mốc lấy từ cùng khối chức vụ của infobox.",
                "passage": [passage],
            }
            accepted_keys.add(term_key)
            agencies[agency_id] = agency.copy()
            if predecessor:
                predecessors[term_id] = predecessor
    successions = succession_review(terms, decisions, predecessors)
    used_historical = {row["predecessor_term"] for row in successions}
    for term_id, decision in decisions.items():
        if decision["status"] == "historical" and term_id not in used_historical:
            decisions[term_id] = {"status": "rejected", "reason": "Nhiệm kỳ kết thúc trước năm 1986."}
    return terms, {"agencies": agencies, "decisions": decisions, "successions": successions}, unmatched


def fits_agency_period(start, end, boundary):
    # Require an unambiguous pre-reorganization interval for name collisions.
    return end is not None and end < boundary and (start is None or start < boundary) and (
        len(end) == 10 or end != boundary[:len(end)]
    )


def succession_review(terms, decisions, predecessors):
    by_office = defaultdict(list)
    for term_id, term in terms.items():
        if decisions[term_id]["status"] in {"approved", "historical"}:
            by_office[term["person"], term["agency_id"], term["role"]].append((term_id, term))
    rows = []
    for term_id, raw in predecessors.items():
        term = terms[term_id]
        start = term["start"]
        if decisions[term_id]["status"] != "approved" or not start or len(start) != 10 or start[:4] < "1986":
            continue
        predecessor = LINK.fullmatch(raw)
        if predecessor is None:
            continue
        options = [key for key, other in by_office.get((predecessor[1], term["agency_id"], term["role"]), [])
                   if other["end"] == start and other["person_id"] != term["person_id"]]
        if len(options) == 1:
            rows.append({
                "successor_term": term_id, "predecessor_term": options[0],
                "reason": "Infobox nêu đích danh người tiền nhiệm. Hai nhiệm kỳ cùng chức vụ, cơ quan và ngày bàn giao.",
                "evidence": {"revision_id": term["revision_id"], "excerpt": term["excerpt"]},
            })
    return rows


def apply_curated(collection, review, curated):
    merge_agencies(review["agencies"], curated.get("agencies", {}))
    for name in ("transfers", "agency_relations", "leadership_memberships", "person_ids"):
        if name in curated:
            if name in review:
                raise ValueError(f"Repeated curated section {name}")
            review[name] = curated[name]
    if curated.get("actions"):
        if "actions" in collection:
            raise ValueError("Repeated curated actions")
        collection["actions"] = actions = {}
        review["action_decisions"] = decisions = {}
        revisions = {revision["page_id"]: revision for revision in collection["revisions"]}
        for row in curated["actions"]:
            revision = revisions[row["page_id"]]
            action = {field: row[field] for field in ("kind", "agency_id", "agency", "role", "date", "excerpt")}
            action.update(person_id=revision["person_id"], person=revision.get("person_name", revision["title"]),
                          revision_id=revision["revision_id"])
            key = stable_id(action)
            if key in actions:
                raise ValueError("Repeated action")
            actions[key] = action
            decisions[key] = {"status": "approved", **{field: row[field] for field in ("reason", "passage")}}
            if "scope_reason" in row:
                decisions[key]["scope_reason"] = row["scope_reason"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("config", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--curated", action="append", type=Path, default=[])
    parser.add_argument("--additional-source", action="append", type=Path, default=[])
    args = parser.parse_args()
    source = args.source.read_bytes()
    config_bytes = args.config.read_bytes()
    collection, config = json.loads(source), json.loads(config_bytes)
    source_hashes = [sha256(source).hexdigest()]
    for path in args.additional_source:
        payload = path.read_bytes()
        supplement = json.loads(payload)
        if supplement["plan"]["cutoff"] != collection["plan"]["cutoff"]:
            raise ValueError(f"Cutoff mismatch in {path}")
        collection["plan"]["pages"].extend(supplement["plan"]["pages"])
        collection["revisions"].extend(supplement["revisions"])
        source_hashes.append(sha256(payload).hexdigest())
    verify_source(collection)
    terms, review, unmatched = review_offices(collection, config)
    collection.update(extractor="reviewed-office-infobox-v1", terms=terms,
                      source_collection_sha256=source_hashes,
                      extraction_config_sha256=sha256(config_bytes).hexdigest())
    curated_inputs = {}
    reserved = {"office-config.json", "collection.json", "review.json", "extraction-report.json"}
    for path in args.curated:
        if path.name in reserved or path.name in curated_inputs:
            raise ValueError(f"Duplicate or reserved review filename: {path.name}")
        payload = path.read_bytes()
        apply_curated(collection, review, json.loads(payload))
        curated_inputs[path.name] = payload
    args.output.mkdir()
    (args.output / "office-config.json").write_bytes(config_bytes)
    for name, payload in curated_inputs.items():
        with (args.output / name).open("xb") as output:
            output.write(payload)
    save(args.output / "collection.json", collection)
    review["collection_sha256"] = sha256((args.output / "collection.json").read_bytes()).hexdigest()
    save(args.output / "review.json", review)
    save(args.output / "extraction-report.json", {
        "source_collection_sha256": collection["source_collection_sha256"],
        "extraction_config_sha256": collection["extraction_config_sha256"],
        "curated_sha256": {name: sha256(payload).hexdigest() for name, payload in curated_inputs.items()},
        "candidate_pages": len(collection["revisions"]),
        "decisions": dict(Counter(decision["status"] for decision in review["decisions"].values())),
        "unmatched_offices": unmatched.most_common(),
        "approved_successions": len(review["successions"]),
    })


if __name__ == "__main__":
    main()
