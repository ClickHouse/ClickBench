CREATE OR REPLACE VIEW hits AS
SELECT * FROM read_parquet('hits.parquet');
