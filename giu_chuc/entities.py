import re
from collections.abc import Iterable
from datetime import datetime
from typing import NotRequired, TypedDict

from .collection import Collection, Revision, Term, revision_url, utc_timestamp

LOCAL_LEVELS = {"district", "commune"}
AGENCY_RELATION_KINDS = ("TRUC_THUOC", "KE_THUA_TO_CHUC")


class ArchivedPassage(TypedDict):
    revision_id: int
    excerpt: str


def archived_revision(
    revisions: dict[int, Revision], cutoff: datetime, source: ArchivedPassage,
) -> Revision:
    revision_id = source["revision_id"]
    revision = revisions.get(revision_id)
    excerpt = source["excerpt"]
    if (
        revision is None or utc_timestamp(revision["timestamp"]) > cutoff
        or revision["url"] != revision_url(revision_id)
        or not excerpt.strip() or excerpt not in revision["content"]
    ):
        raise ValueError(f"Evidence does not match archived revision {revision_id}")
    return revision


class PersonIdentity(TypedDict):
    id: str
    reason: str
    evidence: ArchivedPassage


def reviewed_person_ids(collection: Collection, decisions: dict[str, PersonIdentity]) -> dict[int, str]:
    cutoff = utc_timestamp(collection["plan"]["cutoff"])
    revisions = {revision["revision_id"]: revision for revision in collection["revisions"]}
    pages = {str(revision["page_id"]): revision["page_id"] for revision in revisions.values()}
    people: dict[int, str] = {}
    for page, decision in decisions.items():
        person_id = decision["id"]
        if (
            page not in pages or not decision["reason"].strip()
            or not re.fullmatch(r"Q[1-9]\d*|viwiki:[1-9]\d*|noi-bo:[\w-]+", person_id)
        ):
            raise ValueError(f"Invalid reviewed person identity for page {page}")
        archived_revision(revisions, cutoff, decision["evidence"])
        people[pages[page]] = person_id
    return people


class Agency(TypedDict):
    name: str
    level: str
    sector: str
    aliases: NotRequired[dict[str, ArchivedPassage]]
    scope_evidence: NotRequired[ArchivedPassage]


def validate_agencies(collection: Collection, agencies: dict[str, Agency]) -> None:
    cutoff = utc_timestamp(collection["plan"]["cutoff"])
    revisions = {revision["revision_id"]: revision for revision in collection["revisions"]}
    for agency_id, agency in agencies.items():
        if (
            not agency_id.strip() or not agency["name"].strip()
            or agency["level"] not in {"central", "provincial", *LOCAL_LEVELS}
            or agency["sector"] not in {"party", "state"}
        ):
            raise ValueError(f"Invalid agency identity or scope: {agency_id}")
        if "scope_evidence" in agency:
            scope_evidence = agency["scope_evidence"]
            archived_revision(revisions, cutoff, scope_evidence)
            if not any(name in scope_evidence["excerpt"] for name in agency_names(agency) if name.strip()):
                raise ValueError(f"Scope evidence must name the agency: {agency_id}")
        for alias, source in agency.get("aliases", {}).items():
            archived_revision(revisions, cutoff, source)
            excerpt = source["excerpt"]
            if not alias.strip() or alias == agency["name"] or alias not in excerpt or agency["name"] not in excerpt:
                raise ValueError(f"Agency alias needs archived evidence for both names: {agency_id}: {alias}")


def agency_names(agency: Agency) -> set[str]:
    return {agency["name"], *agency.get("aliases", {})}


class EntityNames(TypedDict):
    id: str
    name: str
    aliases: list[str]


def person_names(terms: Iterable[Term], revisions: list[Revision]) -> list[EntityNames]:
    revision_ids_with_person_name = {revision["revision_id"] for revision in revisions if "person_name" in revision}
    names: dict[str, set[str]] = {}
    preferred: dict[str, set[str]] = {}
    for term in terms:
        person_id, person = term["person_id"], term["person"]
        names.setdefault(person_id, set()).add(person)
        if term["revision_id"] in revision_ids_with_person_name:
            preferred.setdefault(person_id, set()).add(person)
    results: list[EntityNames] = []
    for person_id, aliases in sorted(names.items()):
        name = min(preferred.get(person_id, aliases))
        results.append({"id": person_id, "name": name, "aliases": sorted(aliases - {name})})
    return results
