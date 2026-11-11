MATCH (origin:CoQuan {snapshot: $snapshot})
      -[transfer:CHUYEN_CONG_TAC {snapshot: $snapshot}]->(destination:CoQuan {snapshot: $snapshot})
WHERE ($from_agency_id IS NULL AND $to_agency_id IS NULL)
   OR (origin.id = $from_agency_id AND destination.id = $to_agency_id)
WITH count(transfer) AS transfer_count, count(DISTINCT transfer.person_id) AS person_count,
     collect(transfer.date) AS confirmed_dates
WITH transfer_count, person_count, confirmed_dates, size(confirmed_dates) AS known_year_count
RETURN transfer_count, person_count, known_year_count,
       transfer_count - known_year_count AS unknown_year_count,
       CASE WHEN transfer_count > 0 THEN toFloat(known_year_count) / transfer_count END AS year_coverage,
       COLLECT {
           UNWIND confirmed_dates AS confirmed_date
           WITH toInteger(left(confirmed_date, 4)) AS year
           WITH year, count(*) AS year_transfer_count
           ORDER BY year
           RETURN {year: year, transfer_count: year_transfer_count}
       } AS by_year
