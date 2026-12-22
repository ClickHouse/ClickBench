#!/usr/bin/env bash
# Shared by the VM bootstrap, table creation and benchmark runner.
TPCDS_TABLES=(
    call_center catalog_page catalog_returns catalog_sales
    customer_address customer_demographics customer date_dim
    household_demographics income_band inventory item
    promotion reason ship_mode store_returns
    store_sales store time_dim warehouse
    web_page web_returns web_sales web_site
)

# Keep published releases through 26.12 on the historical TPC-DS schema.
# Bare build numbers and monthly reconstructions also predate this switch.
tpcds_modern() {
    [[ $1 == master ]] || { [[ $1 =~ ^[0-9]{2}\. ]] && (( ${1%%.*} >= 27 )); }
}

# The Native files match the historical schema, including the partition date.
tpcds_native_columns() {
    echo 'synth_date Date,'
    sed -E 's/Nullable\((.*)\)/\1/; s/Decimal\([0-9]+,2\)/Float64/; s/Date32/Date/' "$1"
}

# Read Native directly, omitting synth_date. Round to whole cents first because
# casting Float64 to Decimal truncates (e.g. 1.15 can become 1.14).
tpcds_select() {
    local file="${HERE}/create/schema/${1}.columns"
    [[ $1 != customer ]] || file="${HERE}/create/schema/tpcds_customer.columns"
    awk 'BEGIN { printf "SELECT " }
         NR > 1 { printf ", " }
         /Decimal/ { printf "toDecimal64(round(%s * 100), 2) / 100", $1; next }
         { printf "%s", $1 }' "$file"
    echo " FROM input('$(tpcds_native_columns "$file")')"
}
