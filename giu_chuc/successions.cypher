MATCH (successor:CanBo {snapshot: $snapshot, id: $person_id})
      -[r:KE_NHIEM {snapshot: $snapshot}]->(predecessor:CanBo)
RETURN successor.id AS successor_id, successor.name AS successor,
       predecessor.id AS predecessor_id, predecessor.name AS predecessor,
       r.agency_id AS agency_id, r.agency AS agency, r.role AS role,
       r.excerpt AS excerpt, r.url AS url, r.page_id AS page_id, r.revision_id AS revision_id
ORDER BY agency_id, role, predecessor_id, r.id
