INSERT INTO hits
SELECT * REPLACE (
    make_date(EventDate) AS EventDate,
    epoch_ms(CAST(EventTime AS BIGINT) * 1000) AS EventTime,
    epoch_ms(CAST(ClientEventTime AS BIGINT) * 1000) AS ClientEventTime,
    epoch_ms(CAST(LocalEventTime AS BIGINT) * 1000) AS LocalEventTime)
FROM read_parquet('hits.parquet', binary_as_string=True);
