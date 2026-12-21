//go:build linux

package main

import (
	"context"
	"encoding/json"
	"errors"
	"log"
	"io"
	"net"
	"os"
	"syscall"
	"time"
)

const stageHandoffEnable = "ANYFLIP_STAGE_HANDOFF"

type stageDrainEnrollment struct {
	AuthorityDigest string `json:"authority_digest"`
	AuthorityIssued string `json:"authority_issued"`
	AuthorityExpires string `json:"authority_expires"`
	Candidate stageProofCandidate `json:"candidate"`
}

type stageDrainSession struct {
	web *webServer
	shutdown context.CancelFunc
	b *stageDrainBridge
	seen map[string]bool
	hostname string
	committed bool
}

func exactStageTmpfs() bool {
	fd, err := syscall.Open("/tmp", syscall.O_RDONLY|syscall.O_DIRECTORY|syscall.O_NOFOLLOW|syscall.O_CLOEXEC, 0)
	if err != nil { return false }
	defer syscall.Close(fd)
	var st syscall.Stat_t
	var fs syscall.Statfs_t
	return syscall.Fstat(fd, &st) == nil && st.Mode == syscall.S_IFDIR|01777 && st.Uid == 0 &&
		syscall.Fstatfs(fd, &fs) == nil && fs.Type == 0x01021994
}

// Start only in the explicitly enrolled native Stage image. The root peer
// can enroll for a reversible hold; durable proof is still mandatory to stop.
func startStageDrainIfOptIn(ctx context.Context, shutdown context.CancelFunc, addr string, web *webServer) error {
	flag := os.Getenv(stageHandoffEnable)
	if flag == "" {
		return nil
	}
	host, err := os.Hostname()
	if flag != "hda08-v1" || os.Getenv("ANYFLIP_AUTH_MODE") != "token" ||
		addr != "0.0.0.0:8080" || web.google != nil || os.Getpid() != 1 ||
		os.Geteuid() != 10001 || os.Getegid() != 10001 || err != nil || len(host) != 12 ||
		!stageDrainHex.MatchString(host) || !exactStageTmpfs() {
		return errors.New("native Stage handoff isolation differs")
	}
	session := &stageDrainSession{web: web, shutdown: shutdown, seen: make(map[string]bool), hostname: host}
	go func() {
		if err := serveStageDrainSocket(ctx, session.servePeer); err != nil && ctx.Err() == nil {
			log.Print("native Stage handoff listener unavailable")
		}
		if session.b != nil {
			session.b.mu.Lock()
			defer session.b.mu.Unlock()
			session.b.releaseLocked()
		}
	}()
	return nil
}

// Only one socket worker calls operation. The bridge uses its separate mutex
// to serialize timer expiry, proof validation, release, and commit.
func (s *stageDrainSession) operation(ctx context.Context, req stageDrainRequest) string {
	if req.Operation == "enroll" {
		if s.b != nil && time.Now().Before(s.b.expires) {
			return "refused"
		}
		binding, enroll := req.Binding, req.Enrollment
		now := time.Now()
		if !binding.valid() || binding.Container[:12] != s.hostname || enroll == nil ||
			req.Expires == nil || req.JournalDigest != "" || s.seen[binding.HoldNonce] || len(s.seen) >= 32 ||
			!validStageProofDigest(enroll.AuthorityDigest) || enroll.Candidate.Target != "rcat-anyflip-stage" ||
			enroll.Candidate.Source != binding.Successor || enroll.Candidate.ReceiptDigest != "sha256:"+binding.Receipt ||
			!stageProofOID(enroll.Candidate.RuntimeBase) || !stageProofOID(enroll.Candidate.Bridge) ||
			!stageProofOID(enroll.Candidate.BridgeTree) || !stageProofOID(enroll.Candidate.SourceTree) ||
			!now.Before(*req.Expires) || req.Expires.Nanosecond() != 0 || req.Expires.Sub(now) > stageDrainMaxHold {
			return "refused"
		}
		issued, err1 := time.Parse(time.RFC3339, enroll.AuthorityIssued)
		expires, err2 := time.Parse(time.RFC3339, enroll.AuthorityExpires)
		if err1 != nil || err2 != nil || issued.UTC().Format(time.RFC3339) != enroll.AuthorityIssued ||
			expires.UTC().Format(time.RFC3339) != enroll.AuthorityExpires || issued.After(now) || req.Expires.After(expires) {
			return "refused"
		}
		if _, err := os.Lstat("/tmp/" + stageProofDir); !os.IsNotExist(err) {
			return "refused" // Protected proof already exists, or filesystem is uncertain.
		}
		pin := stageProofExpectation{AuthorityDigest: enroll.AuthorityDigest, Candidate: enroll.Candidate,
			AuthorityIssued: issued, AuthorityExpires: expires}
		s.b = &stageDrainBridge{web: s.web, binding: binding, expires: *req.Expires,
			verify: func(c context.Context, observed stageDrainBinding) bool {
				host, err := os.Hostname()
				return c.Err() == nil && err == nil && host == s.hostname && observed == binding && exactStageTmpfs()
			}, verifyReservation: protectedStageProofVerifier(pin), shutdown: func() { s.committed = true }}
		s.seen[binding.HoldNonce] = true
		return "enrolled"
	}
	if s.b == nil {
		return "refused"
	}
	answer := s.b.handleStageDrainRequest(ctx, req)
	if answer == "released" {
		s.b = nil
	}
	return answer
}

func (s *stageDrainSession) servePeer(ctx context.Context, c *net.UnixConn) {
	defer c.Close()
	if !stageDrainRootPeer(c) {
		return
	}
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	deadline, _ := ctx.Deadline()
	if c.SetDeadline(deadline) != nil {
		return
	}
	req, ok := readStageDrainRequest(c)
	if !ok {
		return
	}
	s.respond(ctx, c, req)
}

func (s *stageDrainSession) respond(ctx context.Context, c io.Writer, req stageDrainRequest) {
	wasCommitted := s.committed
	answer := s.operation(ctx, req)
	if s.committed && !wasCommitted {
		// Attempt the authenticated ACK while PID 1 is still alive. Admission
		// is already irreversibly sealed; even a failed write must exit.
		defer s.shutdown()
	}
	if json.NewEncoder(c).Encode(answer) != nil && req.Operation == "acquire" && answer != "refused" && s.b != nil {
		s.b.mu.Lock()
		defer s.b.mu.Unlock()
		s.b.releaseLocked()
	}
}

func stageProofOID(s string) bool { return len(s) == 40 && stageDrainHex.MatchString(s) }
