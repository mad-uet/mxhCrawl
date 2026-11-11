import json
import re
import time
from collections.abc import Callable, Iterator
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from typing import Any, NotRequired, TypedDict, cast
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

WIKI = "https://vi.wikipedia.org/w"


class Office(TypedDict):
    office: str
    role: str
    agency_id: str
    agency: str


class AgencyRolePassage(TypedDict):
    agency_id: str
    agency: str
    role: str
    excerpt: str


class OfficePassage(AgencyRolePassage):
    start: str | None
    end: str | None


class PersonnelActionSpec(AgencyRolePassage):
    kind: str
    date: str | None


ACTION_KINDS = ("BO_NHIEM", "BAU", "PHE_CHUAN", "MIEN_NHIEM")


class Page(TypedDict):
    title: str
    offices: list[Office]
    page_id: NotRequired[int]
    person_name: NotRequired[str]
    local_offices: NotRequired[list[OfficePassage]]
    actions: NotRequired[list[PersonnelActionSpec]]


class Plan(TypedDict):
    cutoff: str
    pages: list[Page]


class Revision(TypedDict):
    title: str
    person_id: str
    person_name: NotRequired[str]
    page_id: int
    revision_id: int
    timestamp: str
    url: str
    content: str


class RelationEvidence(AgencyRolePassage):
    person_id: str
    person: str
    revision_id: int


class Term(RelationEvidence):
    start: str | None
    end: str | None
    local: NotRequired[bool]


class PersonnelAction(PersonnelActionSpec):
    person_id: str
    person: str
    revision_id: int


class Collection(TypedDict):
    extractor: str
    plan: Plan
    revisions: list[Revision]
    terms: dict[str, Term]
    actions: NotRequired[dict[str, PersonnelAction]]


def utc_timestamp(value: str) -> datetime:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value):
        raise ValueError(f"Expected a UTC timestamp (YYYY-MM-DDTHH:MM:SSZ): {value}")
    return datetime.fromisoformat(value)


def revision_url(revision_id: int) -> str:
    return f"{WIKI}/index.php?oldid={revision_id}"


def _read_mediawiki(url: str) -> dict[str, Any]:
    request = Request(url, headers={"User-Agent": "WikipediaRevisionArchiver/1.0"})
    for attempt in range(5):
        try:
            with urlopen(request, timeout=30) as response:
                return cast(dict[str, Any], json.load(response))
        except HTTPError as error:
            if error.code not in {429, 503} or attempt == 4:
                raise
            retry_after = error.headers.get("Retry-After", "")
            delay: float = 2 ** (attempt + 1)
            if retry_after.isdecimal():
                delay = int(retry_after)
            elif retry_after:
                try:
                    retry_time = parsedate_to_datetime(retry_after)
                    if retry_time.tzinfo is None:
                        retry_time = retry_time.replace(tzinfo=timezone.utc)
                    delay = max(0, (retry_time - datetime.now(timezone.utc)).total_seconds())
                except (ValueError, OverflowError):
                    pass
            if delay > 60:
                raise
            time.sleep(delay)
    raise AssertionError("Retry loop exhausted without a result")


def _date(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    text = re.split(r"<br\s*/?>", value, maxsplit=1)[0].strip()
    match = re.fullmatch(r"(?:(?:(\d{1,2}) )?tháng (\d{1,2}) năm )?(\d{4})", text)
    if not match:
        raise ValueError(f"Unsupported infobox date: {value}")
    day, month, year = match.groups()
    checked = date(int(year), int(month or 1), int(day or 1)).isoformat()
    return checked[:10 if day else 7 if month else 4]


def _extract(revision: Revision, office: Office) -> Term:
    field = re.escape(office["office"])
    pattern = rf"^\|[ \t]*office(?P<suffix>\d*)[ \t]*=[ \t]*{field}[ \t]*$"
    content = revision["content"]
    matches = list(re.finditer(pattern, content, re.MULTILINE))
    if len(matches) != 1:
        raise ValueError(f"Expected one matching office in {revision['title']}: {office['office']}")
    match = matches[0]
    boundary = re.compile(r"^(?:\|[ \t]*office\d*[ \t]*=|\{\{|\}\})", re.MULTILINE)
    next_block = boundary.search(content, match.end())
    block = content[match.end():next_block.start() if next_block else len(content)]
    dates: dict[str, str | None] = {}
    excerpt_end = match.end()
    for date_field in re.finditer(
        rf"^\|[ \t]*term_(start|end){match['suffix']}[ \t]*=[ \t]*(.*)$", block, re.MULTILINE
    ):
        key, value = date_field.groups()
        if key in dates:
            raise ValueError(f"Duplicate term_{key} for {revision['title']}: {office['office']}")
        dates[key] = _date(value)
        excerpt_end = match.end() + date_field.end()
    return {
        "person_id": revision["person_id"],
        "person": revision.get("person_name", revision["title"]),
        "agency_id": office["agency_id"],
        "agency": office["agency"],
        "role": office["role"],
        "start": dates.get("start"),
        "end": dates.get("end"),
        "revision_id": revision["revision_id"],
        "excerpt": content[match.start():excerpt_end],
    }


def _mediawiki_pages(
    keys: list[str | int], read_json: Callable[[str], dict[str, Any]], *, cutoff: str | None = None,
) -> list[dict[str, Any]]:
    parameter = "pageids" if isinstance(keys[0], int) else "titles"
    query = {
        "action": "query", "format": "json", "formatversion": "2",
        "prop": "revisions|pageprops", "ppprop": "wikibase_item",
        parameter: "|".join(map(str, keys)), "rvprop": "ids|timestamp|content", "rvslots": "main",
    }
    if cutoff is not None:
        query.update(rvstart=cutoff, rvdir="older", rvlimit="1")
    data = read_json(f"{WIKI}/api.php?{urlencode(query)}")
    if "error" in data:
        raise ValueError(f"MediaWiki error for {query[parameter]}: {data['error']}")
    return cast(list[dict[str, Any]], data.get("query", {}).get("pages", []))


def _page_revisions(
    plan: Plan, cutoff: datetime, read_json: Callable[[str], dict[str, Any]], batch_size: int,
) -> Iterator[tuple[Page, dict[str, Any]]]:
    if not 1 <= batch_size <= 50:
        raise ValueError("MediaWiki batch size must be between 1 and 50")
    pages = plan["pages"]
    for start in range(0, len(pages), batch_size):
        batch = pages[start:start + batch_size]
        keys: list[str | int] = []
        for page in batch:
            title = page["title"]
            if not title.strip() or "|" in title:
                raise ValueError(f"Expected a single page title: {title!r}")
            if "page_id" in page:
                if type(page["page_id"]) is not int or page["page_id"] <= 0:
                    raise ValueError(f"Invalid page ID for {title}")
                keys.append(page["page_id"])
            else:
                keys.append(title)
        # MediaWiki accepts a revision time range only for a single page.
        # Batch the current revisions, then ask for history on pages edited after the cutoff.
        latest: dict[str | int, dict[str, Any]] = {}
        for key_type, field in ((int, "pageid"), (str, "title")):
            group = [key for key in keys if isinstance(key, key_type)]
            if len(group) > 1:
                latest.update({row[field]: row for row in _mediawiki_pages(group, read_json)
                               if row.get("revisions")})
        for page, key in zip(batch, keys, strict=True):
            row = latest.get(key)
            if row is not None and utc_timestamp(row["revisions"][0]["timestamp"]) <= cutoff:
                yield page, row
                continue
            pinned = _mediawiki_pages([key], read_json, cutoff=plan["cutoff"])
            if len(pinned) != 1 or len(pinned[0].get("revisions", [])) != 1:
                raise ValueError(f"No readable revision for {page['title']} at or before {plan['cutoff']}")
            if isinstance(key, int) and pinned[0].get("pageid") != key:
                raise ValueError(f"MediaWiki returned a different page for page ID {key}")
            yield page, pinned[0]


def collect(
    plan: Plan, read_json: Callable[[str], dict[str, Any]] = _read_mediawiki, *, batch_size: int = 1,
) -> Collection:
    cutoff = utc_timestamp(plan["cutoff"])
    revisions: list[Revision] = []
    terms: dict[str, Term] = {}
    actions: dict[str, PersonnelAction] = {}
    for page, result in _page_revisions(plan, cutoff, read_json, batch_size):
        title = page["title"]
        revision = result["revisions"][0]
        slot = revision.get("slots", {}).get("main", {})
        content = slot.get("content")
        if utc_timestamp(revision["timestamp"]) > cutoff:
            raise ValueError(f"MediaWiki returned a revision after the cutoff for {title}")
        if slot.get("contentmodel") != "wikitext" or not isinstance(content, str):
            raise ValueError(f"No readable wikitext for {title} (revision {revision['revid']})")
        page_id = result["pageid"]
        saved: Revision = {
            "title": result["title"],
            "person_id": result.get("pageprops", {}).get("wikibase_item", f"viwiki:{page_id}"),
            "page_id": page_id,
            "revision_id": revision["revid"],
            "timestamp": revision["timestamp"],
            "url": revision_url(revision["revid"]),
            "content": content,
        }
        if "person_name" in page:
            saved["person_name"] = page["person_name"]
        revisions.append(saved)
        for office in page["offices"]:
            term = _extract(saved, office)
            term_id = sha256(json.dumps(term, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if term_id in terms:
                raise ValueError(f"Duplicate office term for {title}: {office['office']}")
            terms[term_id] = term
        for office_passage in page.get("local_offices", []):
            if not office_passage["excerpt"].strip() or office_passage["excerpt"] not in content:
                raise ValueError(f"Local office excerpt not found in archived revision for {title}")
            local_term: Term = {
                **office_passage, "local": True, "person_id": saved["person_id"],
                "person": saved.get("person_name", saved["title"]), "revision_id": saved["revision_id"],
            }
            term_id = sha256(json.dumps(local_term, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if term_id in terms:
                raise ValueError(f"Duplicate local office term for {title}: {office_passage['role']}")
            terms[term_id] = local_term
        for spec in page.get("actions", []):
            if spec["kind"] not in ACTION_KINDS:
                raise ValueError(f"Unknown personnel action for {title}: {spec['kind']}")
            if not spec["excerpt"].strip() or spec["excerpt"] not in content:
                raise ValueError(f"Personnel action excerpt not found in archived revision for {title}")
            action: PersonnelAction = {
                **spec,
                "person_id": saved["person_id"],
                "person": saved.get("person_name", saved["title"]),
                "revision_id": saved["revision_id"],
            }
            action_id = sha256(json.dumps(action, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if action_id in actions:
                raise ValueError(f"Duplicate personnel action for {title}: {spec['kind']}")
            actions[action_id] = action
    archive: Collection = {
        "extractor": "infobox-officeholder-v1", "plan": plan, "revisions": revisions, "terms": terms,
    }
    if actions:
        archive["extractor"] += "+personnel-actions-v1"
        archive["actions"] = actions
    return archive
