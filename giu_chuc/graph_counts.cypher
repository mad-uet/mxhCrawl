WITH ['GIU_CHUC_TAI', 'KE_NHIEM', 'CUNG_BAN_LANH_DAO_NHIEM_KY', 'CHUYEN_CONG_TAC',
      'TRUC_THUOC', 'KE_THUA_TO_CHUC', 'BO_NHIEM', 'BAU', 'PHE_CHUAN', 'MIEN_NHIEM'] AS kinds
CALL (kinds) {
    MATCH (n {snapshot: $snapshot})
    WHERE (n:CanBo OR n:CoQuan) AND EXISTS {
        MATCH (n)-[r {snapshot: $snapshot}]-(other {snapshot: $snapshot})
        WHERE type(r) IN kinds
    }
    RETURN count(CASE WHEN n:CanBo THEN n END) AS person_count,
           count(CASE WHEN n:CoQuan AND n.level IN ['central', 'provincial']
                       AND n.sector IN ['party', 'state'] THEN n END) AS agency_count,
           count(CASE WHEN n:CoQuan THEN n END) AS incident_agency_count
}
CALL (kinds) {
    MATCH ({snapshot: $snapshot})-[r {snapshot: $snapshot}]->({snapshot: $snapshot})
    WHERE type(r) IN kinds
    WITH type(r) AS kind, count(r) AS count
    RETURN collect({kind: kind, count: count}) AS present
}
WITH person_count, agency_count, incident_agency_count, present,
     [kind IN kinds | {kind: kind, count: coalesce(head([row IN present WHERE row.kind = kind | row.count]), 0)}]
         AS relationships
WITH *, person_count + agency_count AS node_count,
     reduce(total = 0, row IN relationships | total + row.count) AS edge_count
RETURN $snapshot AS snapshot, person_count, agency_count,
       incident_agency_count - agency_count AS unclassified_agency_count,
       node_count, edge_count, relationships,
       node_count >= 2000 AS meets_node_minimum,
       edge_count >= 5000 AS meets_edge_minimum,
       size(present) = size(relationships) AS has_all_relationship_types
