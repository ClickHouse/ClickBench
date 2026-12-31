// One simple-query exchange per process, with psql -tA style output.
#include <libpq-fe.h>
#include <stdio.h>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    PGconn *db = PQconnectdb("host=127.0.0.1 user=postgres dbname=postgres "
                            "sslmode=disable gssencmode=disable");
    PGresult *r = PQstatus(db) == CONNECTION_OK ? PQexec(db, argv[1]) : NULL;
    int ok = PQresultStatus(r) == PGRES_TUPLES_OK;
    if (!ok) {
        fputs(PQerrorMessage(db), stderr);
    } else {
        for (int i = 0; i < PQntuples(r); i++) {
            for (int j = 0; j < PQnfields(r); j++) {
                if (j) putchar('|');
                fputs(PQgetvalue(r, i, j), stdout);
            }
            putchar('\n');
        }
    }
    PQclear(r);
    PQfinish(db);
    return !(ok && fflush(stdout) == 0 && !ferror(stdout));
}
