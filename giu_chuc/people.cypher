MATCH (person:CanBo {snapshot: $snapshot})
WHERE person.name = $name OR $name IN person.aliases
RETURN person.id AS person_id, person.name AS person, coalesce(person.aliases, []) AS aliases
ORDER BY person_id
