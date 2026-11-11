import json
import re
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict, cast
from urllib.parse import quote

from neo4j import Driver, ManagedTransaction, RoutingControl

from .collection import ACTION_KINDS, Collection, Term, utc_timestamp
from .entities import (
    AGENCY_RELATION_KINDS, LOCAL_LEVELS, Agency, ArchivedPassage, PersonIdentity,
    agency_names, archived_revision, person_names, reviewed_person_ids, validate_agencies,
)
from .relationships import RelationshipReview, leadership_rows, succession_rows


class Decision(TypedDict):
    status: str
    reason: str
    passage: NotRequired[list[str]]


class ApprovedTransfer(TypedDict):
    status: Literal["approved"]
    reason: str
    person_id: str
    person: str
    from_agency_id: str
    from_agency: str
    to_agency_id: str
    to_agency: str
    date: str | None
    scope_reason: NotRequired[str]
    time_note: NotRequired[str]
    evidence: list[ArchivedPassage]


class UnapprovedTransfer(TypedDict):
    status: Literal["needs_evidence", "rejected"]
    reason: str


class AgencyRelationDecision(Decision):
    kind: NotRequired[str]
    source_id: NotRequired[str]
    target_id: NotRequired[str]
    evidence: NotRequired[ArchivedPassage]
    scope_reason: NotRequired[str]


class ActionDecision(Decision):
    scope_reason: NotRequired[str]


class Review(RelationshipReview):
    collection_sha256: str
    decisions: dict[str, Decision]
    agencies: NotRequired[dict[str, Agency]]
    person_ids: NotRequired[dict[str, PersonIdentity]]
    agency_relations: NotRequired[dict[str, AgencyRelationDecision]]
    action_decisions: NotRequired[dict[str, ActionDecision]]
    transfers: NotRequired[dict[str, ApprovedTransfer | UnapprovedTransfer]]


class ReviewedTerm(Term):
    page_id: int
    url: str
    passage_url: str


_LOOKUP = Path(__file__).with_name("office_terms.cypher")
_ACTION_LOOKUP = Path(__file__).with_name("personnel_actions.cypher")
_ACTION_CONSTRAINTS = tuple(
    f"CREATE CONSTRAINT giu_chuc_{kind.lower()} IF NOT EXISTS "
    f"FOR ()-[r:{kind}]-() REQUIRE (r.snapshot, r.id) IS UNIQUE"
    for kind in ACTION_KINDS
)
_ACTION_IMPORTS = {
    kind: f"""
UNWIND $rows AS action
MERGE (can_bo:CanBo {{snapshot: $snapshot, id: action.person_id}})
  ON CREATE SET can_bo.name = action.person
MERGE (co_quan:CoQuan {{snapshot: $snapshot, id: action.agency_id}})
  ON CREATE SET co_quan.name = action.agency
MERGE (co_quan)-[r:{kind} {{snapshot: $snapshot, id: action.id}}]->(can_bo)
SET r.role = action.role, r.date = action.date, r.excerpt = action.excerpt,
    r.page_id = action.page_id, r.revision_id = action.revision_id,
    r.url = action.url, r.passage_url = action.passage_url
"""
    for kind in ACTION_KINDS
}
_CONSTRAINTS = (
    "CREATE CONSTRAINT giu_chuc_can_bo IF NOT EXISTS "
    "FOR (n:CanBo) REQUIRE (n.snapshot, n.id) IS UNIQUE",
    "CREATE CONSTRAINT giu_chuc_co_quan IF NOT EXISTS "
    "FOR (n:CoQuan) REQUIRE (n.snapshot, n.id) IS UNIQUE",
    "CREATE CONSTRAINT giu_chuc_nhiem_ky IF NOT EXISTS "
    "FOR ()-[r:GIU_CHUC_TAI]-() REQUIRE (r.snapshot, r.id) IS UNIQUE",
    "CREATE CONSTRAINT giu_chuc_ke_nhiem IF NOT EXISTS "
    "FOR ()-[r:KE_NHIEM]-() REQUIRE (r.snapshot, r.id) IS UNIQUE",
    "CREATE CONSTRAINT giu_chuc_cung_ban IF NOT EXISTS "
    "FOR ()-[r:CUNG_BAN_LANH_DAO_NHIEM_KY]-() REQUIRE (r.snapshot, r.id) IS UNIQUE",
    "CREATE CONSTRAINT giu_chuc_luot_chuyen IF NOT EXISTS "
    "FOR ()-[r:CHUYEN_CONG_TAC]-() REQUIRE (r.snapshot, r.id) IS UNIQUE",
    "CREATE CONSTRAINT giu_chuc_ngu_canh IF NOT EXISTS "
    "FOR (n:NguCanhBangChung) REQUIRE (n.snapshot, n.id) IS UNIQUE",
)
_IMPORT_TRANSFERS = """
UNWIND $transfers AS transfer
WITH transfer ORDER BY transfer.id
MERGE (person:CanBo {snapshot: $snapshot, id: transfer.person_id})
  ON CREATE SET person.name = transfer.person
MERGE (origin:CoQuan {snapshot: $snapshot, id: transfer.from_agency_id})
  ON CREATE SET origin.name = transfer.from_agency
MERGE (destination:CoQuan {snapshot: $snapshot, id: transfer.to_agency_id})
  ON CREATE SET destination.name = transfer.to_agency
MERGE (origin)-[r:CHUYEN_CONG_TAC {snapshot: $snapshot, id: transfer.id}]->(destination)
// Keep the four evidence lists in the same source order for transfers.cypher.
SET r.person_id = person.id, r.date = transfer.date, r.time_note = transfer.time_note,
    r.evidence_revision_ids = [source IN transfer.evidence | source.revision_id],
    r.evidence_page_ids = [source IN transfer.evidence | source.page_id],
    r.evidence_excerpts = [source IN transfer.evidence | source.excerpt],
    r.evidence_urls = [source IN transfer.evidence | source.url]
"""
_IMPORT_PEOPLE = """
UNWIND $people AS person
MATCH (n:CanBo {snapshot: $snapshot, id: person.id})
SET n.name = person.name, n.aliases = person.aliases
"""
_IMPORT_LOCAL_HISTORY = """
UNWIND $history AS row
MATCH (n:CanBo {snapshot: $snapshot, id: row.person_id})
SET n.local_history = row.entries
"""
_AGENCY_RELATION_CONSTRAINTS = tuple(
    f"CREATE CONSTRAINT giu_chuc_{kind.lower()} IF NOT EXISTS "
    f"FOR ()-[r:{kind}]-() REQUIRE (r.snapshot, r.id) IS UNIQUE"
    for kind in AGENCY_RELATION_KINDS
)
_IMPORT_AGENCY_RELATIONS = {
    kind: f"""
UNWIND $rows AS row
MERGE (source:CoQuan {{snapshot: $snapshot, id: row.source_id}})
MERGE (target:CoQuan {{snapshot: $snapshot, id: row.target_id}})
MERGE (source)-[r:{kind} {{snapshot: $snapshot, id: row.id}}]->(target)
SET r += row.evidence
"""
    for kind in AGENCY_RELATION_KINDS
}
_IMPORT_AGENCIES = """
UNWIND $agencies AS agency
MATCH (n:CoQuan {snapshot: $snapshot, id: agency.id})
SET n.name = agency.name, n.aliases = agency.aliases, n.level = agency.level, n.sector = agency.sector
"""
_IMPORT = """
UNWIND $terms AS term
MERGE (can_bo:CanBo {snapshot: $snapshot, id: term.person_id})
  ON CREATE SET can_bo.name = term.person
MERGE (co_quan:CoQuan {snapshot: $snapshot, id: term.agency_id})
  ON CREATE SET co_quan.name = term.agency
MERGE (can_bo)-[r:GIU_CHUC_TAI {snapshot: $snapshot, id: term.id}]->(co_quan)
SET r.role = term.role, r.start = term.start, r.end = term.end,
    r.excerpt = term.excerpt, r.url = term.url, r.passage_url = term.passage_url,
    r.page_id = term.page_id, r.revision_id = term.revision_id
"""


_IMPORT_SUCCESSIONS = """
UNWIND $rows AS row
MATCH (successor:CanBo {snapshot: $snapshot, id: row.successor_id})
MERGE (predecessor:CanBo {snapshot: $snapshot, id: row.predecessor_id})
  ON CREATE SET predecessor.name = row.predecessor_name
MERGE (successor)-[r:KE_NHIEM {snapshot: $snapshot, id: row.id}]->(predecessor)
SET r += row.evidence, r.role = row.role, r.agency_id = row.agency_id, r.agency = row.agency
"""


_IMPORT_LEADERSHIP = """
UNWIND $rows AS row
MERGE (first:CanBo {snapshot: $snapshot, id: row.first_id})
  ON CREATE SET first.name = row.first_name
MERGE (second:CanBo {snapshot: $snapshot, id: row.second_id})
  ON CREATE SET second.name = row.second_name
MERGE (first)-[r:CUNG_BAN_LANH_DAO_NHIEM_KY {snapshot: $snapshot, id: row.id}]->(second)
SET r.agency_id = row.agency_id, r.agency = row.agency, r.board = row.board,
    r.leadership_term = row.leadership_term,
    r.evidence_person_ids = [source IN row.evidence | source.person_id],
    r.evidence_starts = [source IN row.evidence | coalesce(source.start, '')],
    r.evidence_ends = [source IN row.evidence | coalesce(source.end, '')],
    r.evidence_excerpts = [source IN row.evidence | source.excerpt],
    r.evidence_urls = [source IN row.evidence | source.url],
    r.evidence_page_ids = [source IN row.evidence | source.page_id],
    r.evidence_revision_ids = [source IN row.evidence | source.revision_id],
    r.evidence_context_ids = row.context_ids
REMOVE r.evidence_context_excerpts
"""

_IMPORT_LEADERSHIP_CONTEXT = """
UNWIND $contexts AS context
MERGE (n:NguCanhBangChung {snapshot: $snapshot, id: context.id})
SET n.excerpt = context.excerpt
"""


def _check_date(value: str | None) -> None:
    if value is None:
        return
    if not re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", value):
        raise ValueError(f"Expected YYYY, YYYY-MM or YYYY-MM-DD: {value}")
    date.fromisoformat(value + {4: "-01-01", 7: "-01", 10: ""}[len(value)])


def _passage_url(url: str, excerpt: str, decision: Decision, edge_id: str) -> str:
    passage = decision.get("passage", [])
    if (
        not isinstance(passage, list)
        or len(passage) not in {1, 2}
        or any(not isinstance(text, str) or not text.strip() or text not in excerpt for text in passage)
    ):
        raise ValueError(f"Expected one or two excerpts of visible source text for {edge_id}")
    fragment = ",".join(quote(text, safe="").replace("-", "%2D") for text in passage)
    return f"{url}#mw-content-text:~:text={fragment}"


def _reviewed_terms(
    collection: Collection, review: Review, person_ids: dict[int, str],
) -> dict[str, ReviewedTerm]:
    cutoff = utc_timestamp(collection["plan"]["cutoff"])
    revisions = {revision["revision_id"]: revision for revision in collection["revisions"]}
    terms = collection["terms"]
    declared = review.get("agencies")
    if declared is not None:
        validate_agencies(collection, declared)
    decisions = review["decisions"]
    if terms.keys() != decisions.keys():
        raise ValueError("The review must record one decision per extracted term")
    approved: dict[str, ReviewedTerm] = {}
    agencies: dict[str, str] = {}
    for term_id, term in terms.items():
        decision = decisions[term_id]
        status = decision["status"]
        if status not in {"approved", "historical", "needs_evidence", "rejected"} or not decision["reason"].strip():
            raise ValueError(f"Invalid review decision for {term_id}")
        if status not in {"approved", "historical"}:
            continue
        start, end = term["start"], term["end"]
        _check_date(start)
        _check_date(end)
        if start and end and start[:len(end)] > end[:len(start)]:
            raise ValueError(f"Term ends before it starts: {term_id}")
        agency_id, agency = term["agency_id"], term["agency"]
        identity = declared.get(agency_id) if declared is not None else None
        is_local = identity is not None and identity["level"] in LOCAL_LEVELS
        if term.get("local") and not is_local:
            raise ValueError(f"Local office term needs an agency at district or commune level: {term_id}")
        if status == "historical":
            if is_local or end is None or end[:4] >= "1986":
                raise ValueError(f"Historical predecessor term must end before 1986 at an in-scope agency: {term_id}")
        elif not is_local and (end or start or "")[:4] < "1986":
            raise ValueError(f"Approved term needs evidence in or after 1986: {term_id}")
        revision = archived_revision(revisions, cutoff, term)
        if (
            revision["person_id"] != term["person_id"]
            or revision.get("person_name", revision["title"]) != term["person"]
            or not (term["person"] in revision["title"] or term["person"] in revision["content"])
        ):
            raise ValueError(f"Approved term does not match its archived source: {term_id}")
        if not term["person_id"].strip() or not term["person"].strip():
            raise ValueError(f"Missing person ID or name: {term_id}")
        if not agency_id.strip() or not agency.strip():
            raise ValueError(f"Missing agency ID or name: {term_id}")
        if declared is not None:
            if identity is None or agency not in agency_names(identity):
                raise ValueError(f"Agency name or scope is not reviewed for {agency_id}: {term_id}")
            agency = identity["name"]
        elif agencies.setdefault(agency_id, agency) != agency:
            raise ValueError(f"Missing or conflicting endpoint name for {agency_id}: {term_id}")
        approved[term_id] = {
            **term,
            "person_id": person_ids.get(revision["page_id"], term["person_id"]),
            "agency": agency,
            "local": is_local,
            "page_id": revision["page_id"],
            "url": revision["url"],
            "passage_url": _passage_url(revision["url"], term["excerpt"], decision, term_id),
        }
    return approved


def _check_graph_agency(
    review: Review, legacy_names: dict[str, str], agency_id: str, name: str, record_id: str,
) -> None:
    if not agency_id.strip() or not name.strip():
        raise ValueError(f"Missing agency ID or name: {record_id}")
    if "agencies" not in review:
        if legacy_names.setdefault(agency_id, name) != name:
            raise ValueError(f"Conflicting endpoint name for {agency_id}: {record_id}")
        return
    agency = review["agencies"].get(agency_id)
    if agency is None or agency["level"] in LOCAL_LEVELS or name not in agency_names(agency):
        raise ValueError(f"Endpoint needs a reviewed central or provincial agency: {agency_id}: {record_id}")


def _transfer_rows(
    collection: Collection, review: Review, terms: dict[str, ReviewedTerm],
) -> list[dict[str, Any]]:
    cutoff = utc_timestamp(collection["plan"]["cutoff"])
    revisions = {revision["revision_id"]: revision for revision in collection["revisions"]}
    agencies = {term["agency_id"]: term["agency"] for term in terms.values()}
    required = {"person_id", "person", "from_agency_id", "from_agency", "to_agency_id", "to_agency", "date"}
    rows: list[dict[str, Any]] = []
    for transfer_id, decision in sorted(review.get("transfers", {}).items()):
        if (
            not transfer_id.strip()
            or decision.get("status") not in {"approved", "needs_evidence", "rejected"}
            or not decision.get("reason", "").strip()
        ):
            raise ValueError(f"Invalid transfer review decision for {transfer_id}")
        if decision["status"] != "approved":
            continue
        if missing := required.difference(decision):
            raise ValueError(f"Missing transfer fields for {transfer_id}: {', '.join(sorted(missing))}")
        transfer_date = decision["date"]
        _check_date(transfer_date)
        if transfer_date is None:
            in_scope = bool(decision.get("scope_reason", "").strip())
        else:
            in_scope = transfer_date[:4] >= "1986"
        if not in_scope:
            raise ValueError(f"Approved transfer needs evidence in or after 1986: {transfer_id}")
        if decision["from_agency_id"] == decision["to_agency_id"]:
            raise ValueError(f"Transfer needs two distinct agencies: {transfer_id}")
        if not decision["person_id"].strip() or not decision["person"].strip():
            raise ValueError(f"Missing person ID or name: {transfer_id}")
        for entity_id, name in (
            (decision["from_agency_id"], decision["from_agency"]),
            (decision["to_agency_id"], decision["to_agency"]),
        ):
            _check_graph_agency(review, agencies, entity_id, name, transfer_id)
        sources: dict[tuple[int, str], dict[str, Any]] = {}
        for source in decision.get("evidence", []):
            try:
                revision = archived_revision(revisions, cutoff, source)
            except (KeyError, ValueError) as error:
                raise ValueError(f"Approved transfer does not match its archived source: {transfer_id}") from error
            revision_id, excerpt = source["revision_id"], source["excerpt"]
            sources[revision_id, excerpt] = {
                "revision_id": revision_id, "page_id": revision["page_id"],
                "excerpt": excerpt, "url": revision["url"],
            }
        if not sources:
            raise ValueError(f"Approved transfer needs archived evidence: {transfer_id}")
        time_note = decision.get("time_note")
        if time_note is not None and (
            not time_note.strip() or not any(time_note in excerpt for _, excerpt in sources)
        ):
            raise ValueError(f"Transfer time note must appear in the archived evidence: {transfer_id}")
        rows.append({**decision, "id": transfer_id, "evidence": [sources[key] for key in sorted(sources)]})
    return rows


def _action_rows(
    collection: Collection, review: Review, terms: dict[str, ReviewedTerm], person_ids: dict[int, str],
) -> dict[str, list[dict[str, Any]]]:
    actions = collection.get("actions", {})
    decisions = review.get("action_decisions", {})
    if actions.keys() != decisions.keys():
        raise ValueError("The review must record one decision per extracted personnel action")
    cutoff = utc_timestamp(collection["plan"]["cutoff"])
    revisions = {revision["revision_id"]: revision for revision in collection["revisions"]}
    declared = review.get("agencies")
    agencies = {term["agency_id"]: term["agency"] for term in terms.values()}
    rows: dict[str, list[dict[str, Any]]] = {}
    for action_id, action in sorted(actions.items()):
        decision = decisions[action_id]
        status = decision["status"]
        if status not in {"approved", "needs_evidence", "rejected"} or not decision["reason"].strip():
            raise ValueError(f"Invalid personnel action review decision for {action_id}")
        if status != "approved":
            continue
        kind = action["kind"]
        if kind not in ACTION_KINDS or not action["role"].strip():
            raise ValueError(f"Approved personnel action needs a valid type and role: {action_id}")
        action_date = action["date"]
        _check_date(action_date)
        in_scope = bool(decision.get("scope_reason", "").strip()) if action_date is None else action_date[:4] >= "1986"
        if not in_scope:
            raise ValueError(f"Approved personnel action needs evidence in or after 1986: {action_id}")
        revision = archived_revision(revisions, cutoff, action)
        if (
            revision["person_id"] != action["person_id"]
            or revision.get("person_name", revision["title"]) != action["person"]
            or not (action["person"] in revision["title"] or action["person"] in revision["content"])
        ):
            raise ValueError(f"Approved personnel action does not match its archived person: {action_id}")
        if kind == "MIEN_NHIEM" and not re.search(
            r"\b(?:miễn\s+nhiệm|cho\s+thôi\s+(?:giữ\s+chức|chức|làm))\b", action["excerpt"], re.IGNORECASE,
        ):
            raise ValueError(f"Approved dismissal needs explicit dismissal wording: {action_id}")
        if not action["person_id"].strip() or not action["person"].strip():
            raise ValueError(f"Missing person ID or name: {action_id}")
        agency_id, agency = action["agency_id"], action["agency"]
        _check_graph_agency(review, agencies, agency_id, agency, action_id)
        rows.setdefault(kind, []).append({
            **action, "id": action_id, "agency": declared[agency_id]["name"] if declared is not None else agency,
            "page_id": revision["page_id"], "url": revision["url"],
            "person_id": person_ids.get(revision["page_id"], action["person_id"]),
            "passage_url": _passage_url(revision["url"], action["excerpt"], decision, action_id),
        })
    return rows


def _agency_relation_rows(
    collection: Collection, review: Review, verified_agencies: set[str],
) -> dict[str, list[dict[str, Any]]]:
    cutoff = utc_timestamp(collection["plan"]["cutoff"])
    revisions = {revision["revision_id"]: revision for revision in collection["revisions"]}
    eligible = {
        agency_id for agency_id, agency in review.get("agencies", {}).items()
        if agency["level"] not in LOCAL_LEVELS and (agency_id in verified_agencies or "scope_evidence" in agency)
    }
    rows: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, str, str]] = set()
    for relation_id, decision in sorted(review.get("agency_relations", {}).items()):
        status = decision["status"]
        if not relation_id.strip() or status not in {"approved", "needs_evidence", "rejected"} or not decision["reason"].strip():
            raise ValueError(f"Invalid agency relation review decision for {relation_id}")
        if status != "approved":
            continue
        kind, source_id, target_id = decision["kind"], decision["source_id"], decision["target_id"]
        if kind not in AGENCY_RELATION_KINDS or source_id == target_id:
            raise ValueError(f"Invalid agency relation type or endpoints: {relation_id}")
        if source_id not in eligible or target_id not in eligible:
            raise ValueError(f"Agency relation endpoints need reviewed scope and evidence of a qualifying office: {relation_id}")
        if not decision.get("scope_reason", "").strip():
            raise ValueError(f"Approved agency relation needs evidence in or after 1986: {relation_id}")
        edge = kind, source_id, target_id
        if edge in seen:
            raise ValueError(f"Duplicate agency relation: {relation_id}")
        seen.add(edge)
        source = decision["evidence"]
        revision = archived_revision(revisions, cutoff, source)
        rows.setdefault(kind, []).append({
            "id": relation_id, "source_id": source_id, "target_id": target_id,
            "evidence": {
                "excerpt": source["excerpt"], "revision_id": source["revision_id"],
                "page_id": revision["page_id"], "url": revision["url"],
                "passage_url": _passage_url(revision["url"], source["excerpt"], decision, relation_id),
            },
        })
    return rows


def rebuild(driver: Driver, database: str, collection_path: Path, review_path: Path) -> str:
    """Load a reviewed archive without contacting MediaWiki or Hermes."""
    archive = collection_path.read_bytes()
    review_bytes = review_path.read_bytes()
    collection = cast(Collection, json.loads(archive))
    review = cast(Review, json.loads(review_bytes))
    collection_hash = sha256(archive).hexdigest()
    if review["collection_sha256"] != collection_hash:
        raise ValueError("Review belongs to a different collection archive")
    person_ids = reviewed_person_ids(collection, review.get("person_ids", {}))
    reviewed = _reviewed_terms(collection, review, person_ids)
    historical = {key: term for key, term in reviewed.items() if review["decisions"][key]["status"] == "historical"}
    terms = {key: term for key, term in reviewed.items() if key not in historical and not term.get("local")}
    agencies = review.get("agencies", {})
    local_history: dict[str, list[str]] = {}
    for term in sorted(reviewed.values(), key=lambda row: (row["start"] or "", row["revision_id"])):
        if term.get("local"):
            entry = {
                "agency_id": term["agency_id"], "agency": term["agency"], "role": term["role"],
                "start": term["start"], "end": term["end"], "excerpt": term["excerpt"],
                "page_id": term["page_id"], "revision_id": term["revision_id"], "url": term["url"],
                "passage_url": term["passage_url"], "level": agencies[term["agency_id"]]["level"],
            }
            local_history.setdefault(term["person_id"], []).append(json.dumps(entry, ensure_ascii=False))
    actions = _action_rows(collection, review, terms, person_ids)
    transfers = _transfer_rows(collection, review, terms)
    verified_agencies = {term["agency_id"] for term in terms.values()}
    verified_agencies.update(action["agency_id"] for group in actions.values() for action in group)
    verified_agencies.update(transfer[field] for transfer in transfers for field in ("from_agency_id", "to_agency_id"))
    agency_relations = _agency_relation_rows(collection, review, verified_agencies)
    successions = succession_rows(collection, review, terms, historical)
    leadership = leadership_rows(collection, review, agencies)
    context_ids: dict[str, str] = {}
    leadership_payload = []
    for row in leadership:
        ids = []
        for source in row["evidence"]:
            excerpt = source.get("context_excerpt", "")
            if excerpt and excerpt not in context_ids:
                context_ids[excerpt] = sha256(excerpt.encode()).hexdigest()
            ids.append(context_ids.get(excerpt, ""))
        leadership_payload.append({
            **row, "context_ids": ids if any(ids) else None,
            "evidence": [{key: value for key, value in source.items() if key != "context_excerpt"}
                         for source in row["evidence"]],
        })
    snapshot = sha256(collection_hash.encode() + review_bytes).hexdigest()
    rows = [{**term, "id": term_id} for term_id, term in sorted(terms.items())]

    people = person_names(reviewed.values(), collection["revisions"])

    def write(tx: ManagedTransaction) -> None:
        tx.run(_IMPORT, snapshot=snapshot, terms=rows).consume()
        for kind, action_rows in actions.items():
            tx.run(_ACTION_IMPORTS[kind], snapshot=snapshot, rows=action_rows).consume()
        if transfers:
            tx.run(_IMPORT_TRANSFERS, snapshot=snapshot, transfers=transfers).consume()
        if successions:
            tx.run(_IMPORT_SUCCESSIONS, snapshot=snapshot, rows=successions).consume()
        if context_ids:
            tx.run(_IMPORT_LEADERSHIP_CONTEXT, snapshot=snapshot, contexts=[
                {"id": key, "excerpt": excerpt} for excerpt, key in context_ids.items()
            ]).consume()
        for offset in range(0, len(leadership_payload), 1000):
            tx.run(_IMPORT_LEADERSHIP, snapshot=snapshot, rows=leadership_payload[offset:offset + 1000]).consume()

        tx.run(_IMPORT_PEOPLE, snapshot=snapshot, people=people).consume()
        for kind, relation_rows in agency_relations.items():
            tx.run(_IMPORT_AGENCY_RELATIONS[kind], snapshot=snapshot, rows=relation_rows).consume()
        if agencies:
            tx.run(_IMPORT_AGENCIES, snapshot=snapshot, agencies=[
                {"id": agency_id, "name": agency["name"], "aliases": sorted(agency.get("aliases", {})),
                 "level": agency["level"], "sector": agency["sector"]}
                for agency_id, agency in agencies.items() if agency["level"] not in LOCAL_LEVELS
            ]).consume()
        if local_history:
            tx.run(_IMPORT_LOCAL_HISTORY, snapshot=snapshot, history=[
                {"person_id": person_id, "entries": entries} for person_id, entries in local_history.items()
            ]).consume()

    with driver.session(database=database) as session:
        constraints = _CONSTRAINTS + (_ACTION_CONSTRAINTS if actions else ())
        if agency_relations:
            constraints += _AGENCY_RELATION_CONSTRAINTS
        for constraint in constraints:
            session.run(constraint).consume()
        session.execute_write(write)
    return snapshot


def lookup_actions(
    driver: Driver, database: str, snapshot: str, *,
    person_id: str | None = None, agency_id: str | None = None, kind: str | None = None,
) -> list[dict[str, Any]]:
    result = driver.execute_query(
        _ACTION_LOOKUP.read_text(encoding="utf-8"),
        snapshot=snapshot, person_id=person_id, agency_id=agency_id, kind=kind,
        database_=database, routing_=RoutingControl.READ,
    )
    return [record.data() for record in result.records]


def lookup(driver: Driver, database: str, snapshot: str, person_id: str) -> list[dict[str, Any]]:
    result = driver.execute_query(
        _LOOKUP.read_text(encoding="utf-8"),
        snapshot=snapshot,
        person_id=person_id,
        database_=database,
        routing_=RoutingControl.READ,
    )
    return [record.data() for record in result.records]
