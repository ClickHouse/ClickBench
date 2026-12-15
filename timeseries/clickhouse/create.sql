-- TimeSeries benchmark table.
-- Requires allow_experimental_time_series_table=1 (set in users.xml profile).

-- Default inner-table codecs; loaded (timed) and queried for the benchmark.
CREATE TABLE IF NOT EXISTS default.bench ENGINE = TimeSeries;
