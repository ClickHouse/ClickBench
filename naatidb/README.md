# NaatiDB

1. Create a PostgreSQL 18.7 instance at https://console.kosinatti.com and export its TLS connection string:
   ```bash
   export NAATIDB_CONNECTION_STRING="postgresql://app:<PASSWORD>@<DB>.<WORKSPACE>.db.kosinatti.com:5432/app?sslmode=require"
   ```
2. Run:
   ```bash
   ./benchmark.sh
   ```
