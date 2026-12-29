-- Attaches the Iceberg REST catalog as `lake`. ./start fills in the
-- placeholders from lib/iceberg/env.sh and writes the result to init.sql.
CREATE SECRET storage (TYPE s3, KEY_ID '{AWS_ACCESS_KEY_ID}', SECRET '{AWS_SECRET_ACCESS_KEY}', REGION '{AWS_REGION}', ENDPOINT '{LAKE_S3_ENDPOINT_HOST}', URL_STYLE 'path', USE_SSL {LAKE_S3_USE_SSL});
CREATE SECRET catalog (TYPE iceberg, CLIENT_ID '{LAKE_CLIENT_ID}', CLIENT_SECRET '{LAKE_CLIENT_SECRET}', OAUTH2_SERVER_URI '{LAKE_OAUTH_URI}');
ATTACH '{LAKE_WAREHOUSE}' AS lake (TYPE iceberg, URI '{LAKE_CATALOG_URI}', SECRET 'catalog');
USE lake.clickbench;
