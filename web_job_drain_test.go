package main

import (
	"errors"
	"net/http"
	"path/filepath"
	"testing"
	"time"
)

func TestWebJobDrainOwnsAdmissionUntilRelease(t *testing.T) {
	s := &webServer{jobs: map[string]*webJob{}, root: filepath.Join(t.TempDir(), "missing"), sem: make(chan struct{}, 1)}
	// Hold the existing semaphore so the accepted job is still queued.
	s.sem <- struct{}{}
	spec := []webJobSpec{{URL: "https://anyflip.com/qrfai/tfvn"}}
	responses, status, err := s.enqueueWebJobsForOwner(spec, "fixture")
	if err != nil || status != http.StatusAccepted || len(responses) != 1 {
		t.Fatalf("normal admission: %d %v", status, err)
	}
	t.Cleanup(func() {
		s.beginShutdown()
		s.jobsWG.Wait()
	})
	hold := s.beginWebJobDrain()
	if hold == nil || s.webJobsDrained(hold) || s.beginWebJobDrain() != nil {
		t.Fatal("hold must count queued work and exclude concurrent owners")
	}
	if _, status, err := s.enqueueWebJobsForOwner(spec, "fixture"); status != http.StatusServiceUnavailable || !errors.Is(err, errWebJobDrain) {
		t.Fatalf("held admission: %d %v", status, err)
	}
	<-s.sem
	deadline := time.Now().Add(5 * time.Second)
	for !s.webJobsDrained(hold) && time.Now().Before(deadline) {
		time.Sleep(time.Millisecond)
	}
	if !s.webJobsDrained(hold) {
		t.Fatal("worker completion did not drain")
	}
	s.mu.Lock()
	job := s.jobs[responses[0].ID]
	stage := job.stage
	s.mu.Unlock()
	if stage != "failed" { // Missing work directory fails before any network request.
		t.Fatalf("drain cancelled job or did not wait: %s", stage)
	}
	if !s.endWebJobDrain(hold) || s.webJobsDrained(hold) {
		t.Fatal("release must invalidate the old proof")
	}
	next := s.beginWebJobDrain()
	if next == nil || !s.webJobsDrained(next) || s.endWebJobDrain(hold) {
		t.Fatal("empty hold must drain immediately and refuse stale release")
	}
	s.beginShutdown()
	if s.webJobsDrained(next) || s.endWebJobDrain(next) {
		t.Fatal("shutdown must not grant a drain proof or allow reopening")
	}
	if _, status, err := s.enqueueWebJobsForOwner(spec, "fixture"); status != http.StatusServiceUnavailable || !errors.Is(err, errWebShuttingDown) {
		t.Fatalf("shutdown admission: %d %v", status, err)
	}
}
