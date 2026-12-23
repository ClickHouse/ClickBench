#!/usr/bin/env bash
# Keep published releases through 26.12 on their historical schemas and query settings.
# Bare build numbers and monthly reconstructions also predate this switch.
uses_sql_nulls() {
    [[ $1 == master ]] || { [[ $1 =~ ^[0-9]{2}\. ]] && (( ${1%%.*} >= 27 )); }
}

# These JOB tables store missing notes as empty strings in the Native files.
job_has_note() {
    case "$1" in
        aka_title|cast_info|movie_companies|movie_info|movie_info_idx|person_info) return 0 ;;
        *) return 1 ;;
    esac
}
