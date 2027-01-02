# NaatiDB

1. Sign in at https://console.kosinatti.com (or request access at https://kosinatti.com while private beta is active) and click **Create Database**:
   - **Region:** Johannesburg (`za-jnb-1`)
   - **Tier / Size:**
     - For `16GiB`: select the **16 GiB RAM · 8 vCPU** single-node preset (`100 GiB` storage).
     - For `32GiB`: select the **32 GiB RAM · 12 vCPU** single-node preset (`100 GiB` storage).
   - Once the instance status is **Ready**, copy its Direct Primary (`-direct`) TLS connection URI:
     ```bash
     export NAATIDB_CONNECTION_STRING="postgresql://app:<PASSWORD>@<DB>-direct.<WORKSPACE>.db.kosinatti.com:5432/app?sslmode=require"
     ```
2. Run `./benchmark.sh` from a client VM colocated in South Africa (`za-jnb` / `af-south-1`) so intercontinental TLS handshake RTT (180+ ms) is not added to each sequential `psql` invocation in `./query`. These results were recorded from a **Vultr Cloud Compute High Performance AMD `vhp-4c-8gb-amd`** client VM (`4 vCPU`, `8 GiB RAM`, `180 GB NVMe`, Ubuntu 24.04 LTS x64) in **Johannesburg (`jnb`)**:
   ```bash
   ./benchmark.sh
   ```
