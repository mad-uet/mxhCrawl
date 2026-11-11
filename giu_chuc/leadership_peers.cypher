MATCH (person:CanBo {snapshot: $snapshot, id: $person_id})
      -[r:CUNG_BAN_LANH_DAO_NHIEM_KY {snapshot: $snapshot}]-(peer:CanBo)
WITH person, peer, r, properties(r)['evidence_context_ids'] AS context_ids
OPTIONAL MATCH (first_context:NguCanhBangChung {snapshot: $snapshot, id: context_ids[0]})
OPTIONAL MATCH (second_context:NguCanhBangChung {snapshot: $snapshot, id: context_ids[1]})
WITH person, peer, r, CASE WHEN context_ids IS NULL THEN properties(r)['evidence_context_excerpts']
    ELSE [first_context.excerpt, second_context.excerpt] END AS contexts
WITH person, peer, r, contexts, [i IN range(0, 1) | {
           person_id: r.evidence_person_ids[i],
           start: CASE r.evidence_starts[i] WHEN '' THEN null ELSE r.evidence_starts[i] END,
           end: CASE r.evidence_ends[i] WHEN '' THEN null ELSE r.evidence_ends[i] END,
           excerpt: r.evidence_excerpts[i], url: r.evidence_urls[i],
           page_id: r.evidence_page_ids[i], revision_id: r.evidence_revision_ids[i]
       }] AS endpoint_evidence
WITH person, peer, r, [i IN range(0, 1) |
     CASE coalesce(contexts[i], '')
     WHEN '' THEN endpoint_evidence[i]
     ELSE {person_id: r.evidence_person_ids[i],
           start: endpoint_evidence[i].start, end: endpoint_evidence[i].end,
           excerpt: r.evidence_excerpts[i], url: r.evidence_urls[i],
           page_id: r.evidence_page_ids[i], revision_id: r.evidence_revision_ids[i],
           context_excerpt: contexts[i]}
     END] AS evidence
RETURN person.id AS person_id, person.name AS person, peer.id AS peer_id, peer.name AS peer,
       r.agency_id AS agency_id, r.agency AS agency, r.board AS board, r.leadership_term AS leadership_term, evidence
ORDER BY agency_id, board, leadership_term, peer_id
