MATCH (source:CoQuan {snapshot: $snapshot})
      -[relation:TRUC_THUOC|KE_THUA_TO_CHUC {snapshot: $snapshot}]->(target:CoQuan {snapshot: $snapshot})
RETURN relation.id AS id, type(relation) AS kind,
       source.id AS source_id, source.name AS source,
       target.id AS target_id, target.name AS target,
       relation.excerpt AS excerpt, relation.url AS url,
       relation.passage_url AS passage_url,
       relation.page_id AS page_id, relation.revision_id AS revision_id
ORDER BY kind, source_id, target_id, id
