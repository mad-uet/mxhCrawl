MATCH (can_bo:CanBo {snapshot: $snapshot, id: $person_id})
      -[nhiem_ky:GIU_CHUC_TAI {snapshot: $snapshot}]->(co_quan:CoQuan)
RETURN can_bo.id AS person_id, can_bo.name AS person,
       co_quan.id AS agency_id, co_quan.name AS agency,
       nhiem_ky.role AS role, nhiem_ky.start AS start, nhiem_ky.end AS end,
       nhiem_ky.excerpt AS excerpt, nhiem_ky.url AS url,
       nhiem_ky.passage_url AS passage_url,
       nhiem_ky.page_id AS page_id, nhiem_ky.revision_id AS revision_id
ORDER BY start, end, agency_id, role, nhiem_ky.id
