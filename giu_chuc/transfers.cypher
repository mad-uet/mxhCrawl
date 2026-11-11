MATCH (origin:CoQuan {snapshot: $snapshot})
      -[transfer:CHUYEN_CONG_TAC {snapshot: $snapshot}]->(destination:CoQuan {snapshot: $snapshot})
WHERE ($person_id IS NOT NULL AND transfer.person_id = $person_id
       AND $from_agency_id IS NULL AND $to_agency_id IS NULL)
   OR ($person_id IS NULL AND origin.id = $from_agency_id AND destination.id = $to_agency_id)
MATCH (person:CanBo {snapshot: $snapshot, id: transfer.person_id})
RETURN transfer.id AS transfer_id, person.id AS person_id, person.name AS person,
       origin.id AS from_agency_id, origin.name AS from_agency,
       destination.id AS to_agency_id, destination.name AS to_agency,
       transfer.date AS date, transfer.time_note AS time_note,
       // The importer writes the four evidence lists in the same order.
       [i IN range(0, size(transfer.evidence_revision_ids) - 1) | {
           revision_id: transfer.evidence_revision_ids[i], page_id: transfer.evidence_page_ids[i],
           excerpt: transfer.evidence_excerpts[i], url: transfer.evidence_urls[i]
       }] AS evidence
ORDER BY date, transfer_id
