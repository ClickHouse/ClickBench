.PHONY: loadgen loadgen-test verify-loadgen

# Build the Go remote-write loader.
loadgen:
	cd loadgen && go build -o loadgen .

# Go unit tests (golden values sampled from the Python generator).
loadgen-test:
	cd loadgen && go test -count=1 ./...

# Cross-language bit-identity gate: Go frames must decode to the same
# canonical sample stream as the Python reference generator.
verify-loadgen: loadgen
	tools/loadgen_identity.sh
