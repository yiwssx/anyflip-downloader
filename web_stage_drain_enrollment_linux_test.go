//go:build linux

package main

import (
	"context"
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
