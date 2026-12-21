//go:build linux

package main

import (
	"context"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func fixtureStageDrain(t *testing.T, ttl time.Duration) *stageDrainBridge {
	t.Helper()
	return &stageDrainBridge{
		web: &webServer{},
		binding: stageDrainBinding{
			Container: strings.Repeat("a", 64), Image: "sha256:" + strings.Repeat("b", 64),
			Started: "2026-12-01T02:03:04.000000001Z",
			Successor: strings.Repeat("c", 40), Receipt: strings.Repeat("d", 64), HoldNonce: strings.Repeat("e", 64),
		},
		expires: time.Now().Add(ttl),
		verify: func(context.Context, stageDrainBinding) bool { return true },
		verifyReservation: func(context.Context, stageDrainReservation) bool { return true },
	}
}

func TestStageDrainBridgeRefusesWrongGenerationAndLostAuthority(t *testing.T) {
	b := fixtureStageDrain(t, 5*time.Second)
	ctx := context.Background()
	req := stageDrainRequest{Operation: "acquire", Binding: b.binding}
	req.Binding.Started = "2026-12-02T02:03:04Z"
	if got := b.operation(ctx, req); got != "refused" {
		t.Fatalf("wrong runtime generation: %s", got)
	}
	req.Binding = b.binding
	req.Binding.Receipt = strings.Repeat("e", 64)
	if got := b.operation(ctx, req); got != "refused" {
		t.Fatalf("wrong successor receipt: %s", got)
	}
	req.Binding = b.binding
	if got := b.operation(ctx, req); got != "drained" {
		t.Fatalf("exact request: %s", got)
	}
	b.verify = func(context.Context, stageDrainBinding) bool { return false }
	req.Operation = "status"
	if got := b.operation(ctx, req); got != "refused" {
		t.Fatalf("lost authority: %s", got)
	}
	next := b.web.beginWebJobDrain()
	if next == nil {
		t.Fatal("authority refusal stranded admissions")
	}
	defer b.web.endWebJobDrain(next)
	req.Operation = "release"
	if got := b.operation(ctx, req); got != "refused" || !b.web.webJobsDrained(next) {
		t.Fatalf("stale release touched unrelated lease: %s", got)
	}
}

func TestStageDrainBridgeExpiresWithoutAClient(t *testing.T) {
	b := fixtureStageDrain(t, time.Second)
	req := stageDrainRequest{Operation: "acquire", Binding: b.binding}
	if got := b.operation(context.Background(), req); got != "drained" {
		t.Fatalf("initial hold: %s", got)
	}
	deadline := time.Now().Add(4*time.Second)
	for time.Now().Before(deadline) {
		if next := b.web.beginWebJobDrain(); next != nil {
			defer b.web.endWebJobDrain(next)
			if time.Now().Before(b.expires) || b.operation(context.Background(), req) != "refused" {
				t.Fatal("hold released prematurely or replay reopened gate")
			}
			return
		}
		time.Sleep(10*time.Millisecond)
	}
	t.Fatal("timer stranded admissions")
}

func TestStageDrainPeerUsesKernelUID(t *testing.T) {
	path := filepath.Join(t.TempDir(), "p")
	addr := &net.UnixAddr{Name: path, Net: "unix"}
	l, err := net.ListenUnix("unix", addr)
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	client, err := net.DialUnix("unix", nil, addr)
	if err != nil {
		t.Fatal(err)
	}
	defer client.Close()
	server, err := l.AcceptUnix()
	if err != nil {
		t.Fatal(err)
	}
	defer server.Close()
	if stageDrainRootPeer(server) != (os.Geteuid() == 0) {
		t.Fatal("peer authentication differed from actual kernel UID")
	}
}

func TestStageDrainRequestRejectsOversizeAfterCompleteObject(t *testing.T) {
	const object = `{"operation":"status"}`
	if _, ok := readStageDrainRequest(strings.NewReader(object + strings.Repeat(" ", 1024-len(object)))); !ok {
		t.Fatal("valid request at size cap refused")
	}
	if _, ok := readStageDrainRequest(strings.NewReader(object + strings.Repeat(" ", 1024-len(object)) + "x")); ok {
		t.Fatal("oversize suffix hidden by synthetic EOF")
	}
}
