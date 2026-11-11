MATCH (source {snapshot: $snapshot})-[r {snapshot: $snapshot}]->(target {snapshot: $snapshot})
WHERE type(r) IN ['GIU_CHUC_TAI', 'KE_NHIEM', 'CUNG_BAN_LANH_DAO_NHIEM_KY', 'CHUYEN_CONG_TAC',
                  'TRUC_THUOC', 'KE_THUA_TO_CHUC', 'BO_NHIEM', 'BAU', 'PHE_CHUAN', 'MIEN_NHIEM']
WITH source, target, r, properties(r)['evidence_context_ids'] AS context_ids
OPTIONAL MATCH (first_context:NguCanhBangChung {snapshot: $snapshot, id: context_ids[0]})
OPTIONAL MATCH (second_context:NguCanhBangChung {snapshot: $snapshot, id: context_ids[1]})
RETURN $snapshot AS snapshot, type(r) AS kind, r.id AS edge_id,
       source.id AS source_id, source.name AS source_name,
       target.id AS target_id, target.name AS target_name,
       CASE WHEN context_ids IS NULL THEN properties(r)
            ELSE r {.*, evidence_context_excerpts: [coalesce(first_context.excerpt, ''),
                                                     coalesce(second_context.excerpt, '')]}
       END AS details
ORDER BY kind, edge_id
