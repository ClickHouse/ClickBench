package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestPostRemoteWriteUsesBasicAuth(t *testing.T) {
	const wantUser = "bench"
	const wantPassword = "secret"

	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		user, password, ok := r.BasicAuth()
		if !ok || user != wantUser || password != wantPassword {
			t.Errorf("BasicAuth = (%q, %q, %v)", user, password, ok)
		}
		if _, err := io.ReadAll(r.Body); err != nil {
			t.Errorf("read request: %v", err)
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer server.Close()

	rwBasicUser = wantUser
	rwBasicPass = wantPassword
	t.Cleanup(func() {
		rwBasicUser = ""
		rwBasicPass = ""
	})

	statusCode, retryable, err := postRemoteWriteOnce(server.Client(), server.URL, []byte("body"), remoteWriteV1, 0)
	if err != nil {
		t.Fatalf("postRemoteWriteOnce: %v", err)
	}
	if statusCode != http.StatusNoContent {
		t.Fatalf("status = %d, want %d", statusCode, http.StatusNoContent)
	}
	if retryable {
		t.Fatal("successful request marked retryable")
	}
}

func TestPostRemoteWriteV2HeadersAndCounts(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Content-Type") != rwV2ContentType {
			t.Errorf("Content-Type = %q, want %q", r.Header.Get("Content-Type"), rwV2ContentType)
		}
		if r.Header.Get("X-Prometheus-Remote-Write-Version") != rwV2Version {
			t.Errorf("version header = %q, want %q", r.Header.Get("X-Prometheus-Remote-Write-Version"), rwV2Version)
		}
		if _, err := io.ReadAll(r.Body); err != nil {
			t.Errorf("read request: %v", err)
		}
		w.Header().Set(rwSamplesWrittenHeader, "12")
		w.Header().Set(rwHistogramsWrittenHeader, "0")
		w.Header().Set(rwExemplarsWrittenHeader, "0")
		w.WriteHeader(http.StatusNoContent)
	}))
	defer server.Close()

	if _, _, err := postRemoteWriteOnce(server.Client(), server.URL, []byte("body"), remoteWriteV2, 12); err != nil {
		t.Fatalf("postRemoteWriteOnce: %v", err)
	}
}

func TestPostRemoteWriteV2MissingWrittenHeaders(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusNoContent)
	}))
	defer server.Close()

	_, retryable, err := postRemoteWriteOnce(server.Client(), server.URL, []byte("body"), remoteWriteV2, 1)
	if err == nil {
		t.Fatal("expected missing header error")
	}
	if retryable {
		t.Fatal("missing v2 headers must not be retryable")
	}
	if !strings.Contains(err.Error(), rwSamplesWrittenHeader) {
		t.Fatalf("error = %v, want missing samples header", err)
	}
}

func TestPostRemoteWriteV2SampleCountMismatch(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set(rwSamplesWrittenHeader, "3")
		w.Header().Set(rwHistogramsWrittenHeader, "0")
		w.Header().Set(rwExemplarsWrittenHeader, "0")
		w.WriteHeader(http.StatusNoContent)
	}))
	defer server.Close()

	_, retryable, err := postRemoteWriteOnce(server.Client(), server.URL, []byte("body"), remoteWriteV2, 12)
	if err == nil {
		t.Fatal("expected sample count mismatch")
	}
	if retryable {
		t.Fatal("sample count mismatch must not be retryable")
	}
	if !strings.Contains(err.Error(), rwSamplesWrittenHeader) {
		t.Fatalf("error = %v, want samples written mismatch", err)
	}
}
