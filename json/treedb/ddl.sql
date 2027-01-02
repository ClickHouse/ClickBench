DROP TABLE IF EXISTS bluesky;

CREATE TABLE bluesky (
    kind TEXT NOT NULL,
    operation TEXT PATH 'commit.operation',
    collection TEXT PATH 'commit.collection',
    did TEXT NOT NULL,
    time_us BIGINT NOT NULL
) ENGINE = column WITH (
    document_format = 'json',
    retained_payload = 'non-column',
    omit_primary_key_index = true
) ORDER BY (kind, operation, collection, did, time_us);
