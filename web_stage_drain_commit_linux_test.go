//go:build linux

package main

import (
	"context"
	"net/http"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestStageDrainCommitEmptySealsAgainstConcurrentAdmissionAndRelease(t *testing.T) {
	b := fixtureStageDrain(t, 5*time.Second)
	ctx := context.Background()
	req := stageDrainRequest{Operation: "acquire", Binding: b.binding}
	if b.operation(ctx, req) != "drained" {
		t.Fatal("acquire refused")
	}
	lease := b.lease
	var callbacks atomic.Int32
	started := make(chan struct{})
	finish := make(chan struct{})
	first := make(chan bool, 1)
	go func() {
		first <- b.commitEmpty(ctx, fixtureDrainReservation(b, b.binding), lease, func() {
			callbacks.Add(1)
			close(started)
			<-finish
		})
	}()
	select {
	case <-started:
	case <-time.After(2*time.Second):
		t.Fatal("commit did not invoke lifecycle callback")
	}
	var wg sync.WaitGroup
	wg.Add(2)
	go func() {
		defer wg.Done()
		req.Operation = "release"
		if got := b.operation(ctx, req); got != "refused" {
			t.Errorf("release after commit: %s", got)
		}
	}()
	go func() {
		defer wg.Done()
		_, status, err := b.web.enqueueWebJobs([]webJobSpec{{URL: "https://anyflip.com/qrfai/tfvn"}})
		if status != http.StatusServiceUnavailable || err != errWebShuttingDown {
			t.Errorf("admission reopened during handoff: %d %v", status, err)
		}
	}()
	if b.commitEmpty(ctx, fixtureDrainReservation(b, b.binding), lease, func() { callbacks.Add(1) }) {
		t.Error("second commit succeeded")
	}
	wg.Wait()
	close(finish)
	if !<-first || callbacks.Load() != 1 || b.web.beginWebJobDrain() != nil {
		t.Fatal("shutdown commit was not permanent and one-shot")
	}
}

func TestStageDrainCommitRefusesBusyWrongAndExpired(t *testing.T) {
	b := fixtureStageDrain(t, time.Second)
	ctx := context.Background()
	req := stageDrainRequest{Operation: "acquire", Binding: b.binding}
	b.web.admittedWorkers = 1
	if b.operation(ctx, req) != "draining" {
		t.Fatal("busy lease unavailable")
	}
	hold := b.lease
	bad := b.binding
	bad.Started = "2026-12-02T02:03:04Z"
	var invoked bool
	callback := func() { invoked = true }
	if b.commitEmpty(ctx, fixtureDrainReservation(b, bad), hold, callback) || b.lease != hold {
		t.Fatal("wrong epoch changed exact lease")
	}
	if b.commitEmpty(ctx, fixtureDrainReservation(b, b.binding), hold, callback) || b.lease != nil || invoked {
		t.Fatal("busy commit changed into shutdown or stranded hold")
	}
	if next := b.web.beginWebJobDrain(); next == nil {
		t.Fatal("busy refusal blocked reopening")
	} else {
		b.web.endWebJobDrain(next)
	}

	expired := fixtureStageDrain(t, 5*time.Second)
	if expired.operation(ctx, stageDrainRequest{Operation: "acquire", Binding: expired.binding}) != "drained" {
		t.Fatal("idle lease unavailable")
	}
	// Force the time check after lock acquisition, with no timer dependency.
	held := expired.lease
	if expired.web.commitWebJobDrain(ctx, held, time.Now().Add(-time.Millisecond)) ||
		expired.web.beginWebJobDrain() != nil || !expired.web.endWebJobDrain(held) {
		t.Fatal("expired check committed or modified the lease")
	}
	if expired.commitEmpty(ctx, fixtureDrainReservation(expired, expired.binding), held, callback) || invoked {
		t.Fatal("stale hold invoked shutdown")
	}
}

func fixtureDrainReservation(b *stageDrainBridge, binding stageDrainBinding) stageDrainReservation {
	return stageDrainReservation{Binding: binding, JournalDigest: "sha256:" + strings.Repeat("a", 64), Expires: b.expires}
}

func TestStageDrainCommitWithoutIndependentReservationVerifierRefuses(t *testing.T) {
	b := fixtureStageDrain(t, 5*time.Second)
	ctx := context.Background()
	if b.operation(ctx, stageDrainRequest{Operation: "acquire", Binding: b.binding}) != "drained" {
		t.Fatal("lease unavailable")
	}
	b.verifyReservation = nil
	if b.commitEmpty(ctx, fixtureDrainReservation(b, b.binding), b.lease, func() { t.Error("shutdown invoked") }) {
		t.Fatal("unverified caller-supplied digest committed")
	}
	if live := b.web.beginWebJobDrain(); live == nil {
		t.Fatal("unverified proof stranded admissions")
	} else {
		b.web.endWebJobDrain(live)
	}
}

func TestStageDrainWireCommitCannotUseOrdinaryStatusAsProof(t *testing.T) {
	b := fixtureStageDrain(t, 5*time.Second)
	ctx := context.Background()
	req := stageDrainRequest{Operation: "acquire", Binding: b.binding}
	if b.handleStageDrainRequest(ctx, req) != "drained" {
		t.Fatal("hold unavailable in fixture")
	}
	req.Operation = "commit"
	req.Expires = &b.expires
	req.JournalDigest = "sha256:" + strings.Repeat("a", 64)
	if b.handleStageDrainRequest(ctx, req) != "refused" {
		t.Fatal("commit allowed without enrolled lifecycle")
	}
	var called int
	b.shutdown = func() { called++ }
	b.verifyReservation = func(_ context.Context, r stageDrainReservation) bool {
		return r.Binding == b.binding && r.Expires.Equal(b.expires) &&
			r.JournalDigest == "sha256:" + strings.Repeat("b", 64)
	}
	req.JournalDigest = "sha256:" + strings.Repeat("b", 64)
	if b.handleStageDrainRequest(ctx, req) != "committed" || called != 1 {
		t.Fatal("exact protected commit refused")
	}
	if b.handleStageDrainRequest(ctx, req) != "refused" || called != 1 {
		t.Fatal("stale wire replay invoked lifecycle")
	}
}
