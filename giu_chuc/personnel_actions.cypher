MATCH (co_quan:CoQuan {snapshot: $snapshot})
      -[r:BO_NHIEM|BAU|PHE_CHUAN|MIEN_NHIEM {snapshot: $snapshot}]->
      (can_bo:CanBo {snapshot: $snapshot})
WHERE ($person_id IS NOT NULL OR $agency_id IS NOT NULL)
  AND ($person_id IS NULL OR can_bo.id = $person_id)
  AND ($agency_id IS NULL OR co_quan.id = $agency_id)
  AND ($kind IS NULL OR type(r) = $kind)
RETURN type(r) AS kind, co_quan.id AS agency_id, co_quan.name AS agency,
       can_bo.id AS person_id, can_bo.name AS person, r.role AS role, r.date AS date,
       r.excerpt AS excerpt, r.url AS url, r.passage_url AS passage_url,
       r.page_id AS page_id, r.revision_id AS revision_id
ORDER BY date, kind, agency_id, person_id, role, r.id
