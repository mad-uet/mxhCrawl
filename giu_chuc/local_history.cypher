MATCH (person:CanBo {snapshot: $snapshot, id: $person_id})
WITH coalesce(person.local_history, []) AS entries
UNWIND range(0, size(entries) - 1) AS position
RETURN entries[position] AS entry
ORDER BY position
