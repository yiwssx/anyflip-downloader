//go:build linux

package main

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"
)

func TestStageNativeEnrollmentDoesNotAuthorizeCommit(t *testing.T) {
	b := fixtureStageDrain(t, 30*time.Second)
	expires := b.expires.UTC().Truncate(time.Second)
	s := &stageDrainSession{web: b.web, shutdown: func() { t.Error("enrollment stopped app") },
		seen: make(map[string]bool), hostname: b.binding.Container[:12]}
	e := &stageDrainEnrollment{
		AuthorityDigest: "sha256:" + strings.Repeat("1", 64),
		AuthorityIssued: expires.Add(-time.Minute).Format(time.RFC3339),
		AuthorityExpires: expires.Add(time.Minute).Format(time.RFC3339),
		Candidate: stageProofCandidate{Target:"rcat-anyflip-stage", Source:b.binding.Successor,
			ReceiptDigest:"sha256:"+b.binding.Receipt, RuntimeBase:strings.Repeat("2",40), Bridge:strings.Repeat("3",40),
			BridgeTree:strings.Repeat("4",40), SourceTree:strings.Repeat("5",40)},
	}
	ctx := context.Background()
	req := stageDrainRequest{Operation:"enroll", Binding:b.binding, Enrollment:e, Expires:&expires}
	if got := s.operation(ctx, req); got != "enrolled" {
		t.Fatalf("enroll: %s", got)
	}
	req.Operation, req.Enrollment = "commit", nil
	req.JournalDigest = "sha256:" + strings.Repeat("2", 64)
	if got := s.operation(ctx, req); got != "refused" {
		t.Fatalf("commit without held/durable proof: %s", got)
	}
}

type stageReplyFixture func([]byte) (int, error)
func (w stageReplyFixture) Write(p []byte) (int, error) { return w(p) }

func TestStageNativeCommitAttemptsAckBeforeShutdownEvenOnWriteError(t *testing.T) {
	for _, failWrite := range []bool{false, true} {
		b := fixtureStageDrain(t, 5*time.Second)
		ctx := context.Background()
		called := 0
		s := &stageDrainSession{web: b.web, b: b, shutdown: func() { called++ }}
		b.shutdown = func() { s.committed = true }
		acquire := stageDrainRequest{Operation: "acquire", Binding: b.binding}
		if s.operation(ctx, acquire) != "drained" { t.Fatal("hold unavailable") }
		req := stageDrainRequest{Operation: "commit", Binding: b.binding,
			Expires: &b.expires, JournalDigest: "sha256:" + strings.Repeat("a", 64)}
		s.respond(ctx, stageReplyFixture(func(p []byte) (int, error) {
			if called != 0 || string(p) != "\"committed\"\n" || b.web.beginWebJobDrain() != nil {
				t.Fatalf("ACK ordering/atomic barrier incorrect: %s, %d", p, called)
			}
			if failWrite { return 0, errors.New("fixture write error") }
			return len(p), nil
		}), req)
		s.respond(ctx, stageReplyFixture(func(p []byte) (int, error) {
			if string(p) != "\"refused\"\n" { t.Fatalf("replayed commit response: %s",p) }
			return len(p), nil
		}), req)
		if called != 1 { t.Fatal("shutdown callback not delivered exactly once") }
	}
}
