# NaatiDB

1. Request a private beta invite at https://kosinatti.com (or sign in at https://console.kosinatti.com if invited), provision a NaatiDB instance, and export its Direct Primary (`-direct`) TLS connection string:
   ```bash
   export NAATIDB_CONNECTION_STRING="postgresql://app:<PASSWORD>@<DB>-direct.<WORKSPACE>.db.kosinatti.com:5432/app?sslmode=require"
   ```
2. Run `./benchmark.sh` from a client VM colocated in South Africa (`za-jhb` / `af-south-1`) so intercontinental TLS handshake RTT (180+ ms) is not added to each sequential `psql` invocation in `./query`:
   ```bash
   ./benchmark.sh
   ```
