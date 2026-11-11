MATCH (agency:CoQuan {snapshot: $snapshot})
WHERE agency.level IN ['central', 'provincial'] AND agency.sector IN ['party', 'state']
RETURN count(agency) AS agency_count
