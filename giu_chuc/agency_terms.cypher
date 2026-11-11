MATCH (agency:CoQuan {snapshot: $snapshot})
WHERE agency.name = $name OR $name IN agency.aliases
OPTIONAL MATCH (person:CanBo {snapshot: $snapshot})-[term:GIU_CHUC_TAI {snapshot: $snapshot}]->(agency)
RETURN person.id AS person_id, person.name AS person,
       agency.id AS agency_id, agency.name AS agency,
       term.role AS role, term.start AS start, term.end AS end,
       term.excerpt AS excerpt, term.url AS url, term.passage_url AS passage_url,
       term.page_id AS page_id, term.revision_id AS revision_id
ORDER BY agency_id, start, end, person_id, role, term.id
