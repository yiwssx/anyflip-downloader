package main

import (
	"context"
	"time"
)

// webJobDrain is a process-local hold, not deployment or stop authority.
// The nonzero field makes distinct lease pointers compare unequal.
type webJobDrain struct{ held bool }

// beginWebJobDrain pauses admissions without cancelling or waiting on jobs.
// An aborted handoff may release only its own active lease.
func (s *webServer) beginWebJobDrain() *webJobDrain {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.stopping || s.jobDrain != nil {
		return nil
	}
	s.jobDrain = &webJobDrain{held: true}
	return s.jobDrain
}

// webJobsDrained is meaningful only while this exact hold remains active.
// Count full worker lifetimes, including queued work and deferred cleanup.
func (s *webServer) webJobsDrained(hold *webJobDrain) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return hold != nil && s.jobDrain == hold && !s.stopping && s.admittedWorkers == 0
}

func (s *webServer) endWebJobDrain(hold *webJobDrain) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	if hold == nil || s.jobDrain != hold || s.stopping {
		return false
	}
	s.jobDrain = nil
	return true
}

func (s *webServer) finishAdmittedWorker() {
	s.mu.Lock()
	s.admittedWorkers--
	s.mu.Unlock()
	s.jobsWG.Done()
}

// commitWebJobDrain changes a reversible hold into the normal irreversible
// admission shutdown state. It does not signal or cancel existing work.
func (s *webServer) commitWebJobDrain(ctx context.Context, hold *webJobDrain, expires time.Time) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	if hold == nil || s.jobDrain != hold || s.stopping || s.admittedWorkers != 0 ||
		ctx.Err() != nil || !time.Now().Before(expires) {
		return false
	}
	s.stopping = true
	s.jobDrain = nil
	return true
}
