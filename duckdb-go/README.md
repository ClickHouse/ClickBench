# YANGGMM/duckdb-go

[This Go project](https://github.com/YANGGMM/duckdb-go/tree/9c2a30149a03a18913ac62c48c0c52ae42e231d5)
implements parts of query binding and optimization. Its
[entry point](https://github.com/YANGGMM/duckdb-go/blob/9c2a30149a03a18913ac62c48c0c52ae42e231d5/main.go)
is empty. [exec.go](https://github.com/YANGGMM/duckdb-go/blob/9c2a30149a03a18913ac62c48c0c52ae42e231d5/exec.go)
defines the execution interfaces. This revision has no implementation that
can read Hits and execute a query.

With Go 1.24.4, the following builds and exits successfully without producing
any output.

```sh
git clone https://github.com/YANGGMM/duckdb-go.git
cd duckdb-go
git checkout 9c2a30149a03a18913ac62c48c0c52ae42e231d5
go build -o duckdb-go .
./duckdb-go -c 'SELECT 1'
```

The separate `duckdb/duckdb-go` client runs the upstream DuckDB engine.
