import json
from calendar import monthrange
from collections import defaultdict
from collections.abc import Mapping
from datetime import date, datetime
from hashlib import sha256
from itertools import combinations
from typing import NotRequired, TypedDict

from .collection import Collection, Revision, Term, utc_timestamp
from .entities import LOCAL_LEVELS, Agency, ArchivedPassage, archived_revision


class VerifiedEvidence(ArchivedPassage):
    page_id: int
    url: str


class Succession(TypedDict):
    successor_term: str
    predecessor_term: str
    reason: str
    evidence: ArchivedPassage


class LeadershipMembership(TypedDict):
    person_id: str
    person: str
    agency_id: str
    board: str
    leadership_term: str
    start: str | None
    end: str | None
    reason: str
    evidence: ArchivedPassage
    context_excerpt: NotRequired[str]


class RelationshipReview(TypedDict):
    successions: NotRequired[list[Succession]]
    leadership_memberships: NotRequired[list[LeadershipMembership]]


class MembershipEvidence(VerifiedEvidence):
    person_id: str
    start: str | None
    end: str | None
    context_excerpt: NotRequired[str]


class DatedMembership(TypedDict):
    person: str
    latest_start: date
    earliest_end: date
    evidence: MembershipEvidence


class LeadershipRow(TypedDict):
    id: str
    first_id: str
    first_name: str
    second_id: str
    second_name: str
    agency_id: str
    agency: str
    board: str
    leadership_term: str
    evidence: list[MembershipEvidence]


class SuccessionRow(TypedDict):
    id: str
    successor_id: str
    predecessor_id: str
    predecessor_name: str
    agency_id: str
    agency: str
    role: str
    evidence: VerifiedEvidence


def _edge_id(*parts: str) -> str:
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def _verified_evidence(
    evidence: ArchivedPassage, revisions: dict[int, Revision], cutoff: datetime,
) -> VerifiedEvidence:
    revision = archived_revision(revisions, cutoff, evidence)
    return {
        "revision_id": evidence["revision_id"], "excerpt": evidence["excerpt"],
        "page_id": revision["page_id"], "url": revision["url"],
    }


def _date_bounds(value: str) -> tuple[date, date]:
    suffix = {4: "-01-01", 7: "-01", 10: ""}.get(len(value))
    if suffix is None:
        raise ValueError(f"Expected YYYY, YYYY-MM or YYYY-MM-DD: {value}")
    earliest = date.fromisoformat(value + suffix)
    if earliest.isoformat() != value + suffix:
        raise ValueError(f"Expected YYYY, YYYY-MM or YYYY-MM-DD: {value}")
    if len(value) == 4:
        return earliest, date(earliest.year, 12, 31)
    if len(value) == 7:
        return earliest, earliest.replace(day=monthrange(earliest.year, earliest.month)[1])
    return earliest, earliest


def succession_rows(
    collection: Collection, review: RelationshipReview, terms: Mapping[str, Term],
    historical: Mapping[str, Term],
) -> list[SuccessionRow]:
    revisions = {item["revision_id"]: item for item in collection["revisions"]}
    cutoff = utc_timestamp(collection["plan"]["cutoff"])
    rows: dict[str, SuccessionRow] = {}
    for succession in review.get("successions", []):
        successor_key, predecessor_key = succession["successor_term"], succession["predecessor_term"]
        successor = terms.get(successor_key)
        predecessor = terms.get(predecessor_key) or historical.get(predecessor_key)
        if (
            successor is None or predecessor is None
            or successor["person_id"] == predecessor["person_id"]
            or successor["agency_id"] != predecessor["agency_id"]
            or successor["role"] != predecessor["role"]
            or not successor["role"].strip()
            or not succession["reason"].strip()
        ):
            raise ValueError("Succession requires reviewed terms for two people in the same office")
        start = successor["start"]
        if start is None or start[:4] < "1986":
            raise ValueError("Succession requires a successor start in or after 1986")
        latest_start = _date_bounds(start)[1]
        for bound in (predecessor["start"], predecessor["end"]):
            if bound is not None and _date_bounds(bound)[0] > latest_start:
                raise ValueError("Succession contradicts the chronology of the reviewed terms")
        edge_id = _edge_id(successor_key, predecessor_key)
        if edge_id in rows:
            raise ValueError("Duplicate reviewed succession")
        rows[edge_id] = {
            "id": edge_id, "successor_id": successor["person_id"], "predecessor_id": predecessor["person_id"],
            "predecessor_name": predecessor["person"], "agency_id": successor["agency_id"],
            "agency": successor["agency"], "role": successor["role"],
            "evidence": _verified_evidence(succession["evidence"], revisions, cutoff),
        }
    return list(rows.values())


def _membership_bounds(start: str | None, end: str | None, person_id: str) -> tuple[date, date] | None:
    if start is None and end is None:
        return None
    # A known join or departure also proves membership on that date.
    start_value = start if start is not None else end
    end_value = end if end is not None else start
    assert start_value is not None and end_value is not None
    first_start, last_start = _date_bounds(start_value)
    first_end, last_end = _date_bounds(end_value)
    if first_start > last_end:
        raise ValueError(f"Leadership membership ends before it starts for {person_id}")
    # A membership's start cannot be after its end, even when one date has coarser precision.
    return min(last_start, last_end), max(first_start, first_end)


def leadership_rows(
    collection: Collection, review: RelationshipReview, agencies: Mapping[str, Agency],
) -> list[LeadershipRow]:
    revisions = {item["revision_id"]: item for item in collection["revisions"]}
    cutoff = utc_timestamp(collection["plan"]["cutoff"])
    people: dict[str, str] = {}
    groups: dict[tuple[str, str, str], list[DatedMembership]] = defaultdict(list)
    for membership in review.get("leadership_memberships", []):
        person_id, person = membership["person_id"], membership["person"]
        agency_id, board, term = membership["agency_id"], membership["board"], membership["leadership_term"]
        agency = agencies.get(agency_id)
        if agency is None or agency["level"] in LOCAL_LEVELS:
            raise ValueError(f"Leadership membership requires a reviewed in-scope agency: {agency_id}")
        if not board.strip() or not term.strip() or not membership["reason"].strip():
            raise ValueError("Leadership membership requires a named board, term and review reason")
        if not person_id.strip() or not person.strip() or people.setdefault(person_id, person) != person:
            raise ValueError(f"Missing or conflicting leadership endpoint name for {person_id}")
        evidence = _verified_evidence(membership["evidence"], revisions, cutoff)
        start, end = membership["start"], membership["end"]
        membership_evidence: MembershipEvidence = {
            "revision_id": evidence["revision_id"], "excerpt": evidence["excerpt"],
            "page_id": evidence["page_id"], "url": evidence["url"],
            "person_id": person_id, "start": start, "end": end,
        }
        if "context_excerpt" in membership:
            context_excerpt = membership["context_excerpt"]
            archived_revision(revisions, cutoff, {"revision_id": evidence["revision_id"], "excerpt": context_excerpt})
            membership_evidence["context_excerpt"] = context_excerpt
        bounds = _membership_bounds(start, end, person_id)
        if bounds is None or bounds[1].year < 1986:
            continue
        latest_start, earliest_end = bounds
        groups[agency_id, board, term].append({
            "person": person, "latest_start": latest_start, "earliest_end": earliest_end,
            "evidence": membership_evidence,
        })

    rows: dict[str, LeadershipRow] = {}
    for (agency_id, board, term), memberships in groups.items():
        for first, second in combinations(sorted(memberships, key=lambda item: item["evidence"]["person_id"]), 2):
            first_id, second_id = first["evidence"]["person_id"], second["evidence"]["person_id"]
            if first_id == second_id:
                continue
            if (
                first["latest_start"] > second["earliest_end"]
                or second["latest_start"] > first["earliest_end"]
            ):
                continue
            edge_id = _edge_id(agency_id, board, term, first_id, second_id)
            rows.setdefault(edge_id, {
                "id": edge_id, "first_id": first_id, "first_name": first["person"],
                "second_id": second_id, "second_name": second["person"], "agency_id": agency_id,
                "agency": agencies[agency_id]["name"], "board": board, "leadership_term": term,
                "evidence": [first["evidence"], second["evidence"]],
            })
    return list(rows.values())
