MATCH (origin:CoQuan {snapshot: $snapshot})
      -[transfer:CHUYEN_CONG_TAC {snapshot: $snapshot}]->(destination:CoQuan {snapshot: $snapshot})
RETURN origin.id AS from_agency_id, origin.name AS from_agency,
       destination.id AS to_agency_id, destination.name AS to_agency,
       count(transfer) AS transfer_count, count(DISTINCT transfer.person_id) AS person_count
ORDER BY from_agency_id, to_agency_id
