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

# Keep published releases through 26.12 on the historical TPC-DS dataset.
# Bare build numbers and monthly reconstructions also predate this switch.
tpcds_modern() {
    [[ $1 == master ]] || { [[ $1 =~ ^[0-9]{2}\. ]] && (( ${1%%.*} >= 27 )); }
}
