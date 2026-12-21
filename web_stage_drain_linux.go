//go:build linux

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net"
	"os"
	"regexp"
	"sync"
	"syscall"
	"time"
)

const stageDrainDir = "/tmp/anyflip-stage-drain"
const stageDrainSocket = stageDrainDir + "/control.sock"
const stageDrainMaxHold = 60 * time.Second

var stageDrainHex = regexp.MustCompile(`^[0-9a-f]+$`)

// stageDrainBinding is provided by the future verified Staging caller, never
// constructed from a socket request. This prototype does not verify signatures,
// authorize stop, or enable a listener in any application entry point.
type stageDrainBinding struct {
	Container string `json:"container"`
	Image string `json:"image"`
	Started string `json:"started"`
	Successor string `json:"successor"`
	Receipt string `json:"receipt"`
	HoldNonce string `json:"hold_nonce"`
}

type stageDrainRequest struct {
	Operation string `json:"operation"`
	Binding stageDrainBinding `json:"binding"`
	JournalDigest string `json:"journal_digest,omitempty"`
	Expires *time.Time `json:"expires,omitempty"`
	Enrollment *stageDrainEnrollment `json:"enrollment,omitempty"`
}

type stageDrainBridge struct {
	mu sync.Mutex
	web *webServer
	binding stageDrainBinding
	expires time.Time
	// verify must independently recheck exact live Staging runtime, signed
	// successor receipt and bounded authority, observing the context deadline.
	verify func(context.Context, stageDrainBinding) bool
	// Never implement this by merely echoing a request or trusting socket UID.
	verifyReservation func(context.Context, stageDrainReservation) bool
	lease *webJobDrain
	spent bool
	shutdown context.CancelFunc
}

func (b stageDrainBinding) valid() bool {
	hex := func(s string, n int) bool {
		return len(s) == n && stageDrainHex.MatchString(s)
	}
	_, err := time.Parse(time.RFC3339Nano, b.Started)
	return err == nil && len(b.Started) <= 40 &&
		hex(b.Container, 64) && len(b.Image) == 71 && b.Image[:7] == "sha256:" && hex(b.Image[7:], 64) &&
		hex(b.Successor, 40) && hex(b.Receipt, 64) && hex(b.HoldNonce, 64) &&
		b.HoldNonce != "0000000000000000000000000000000000000000000000000000000000000000"
}

func (b *stageDrainBridge) releaseLocked() {
	if b.lease != nil {
		b.web.endWebJobDrain(b.lease)
		b.lease = nil
	}
}

func (b *stageDrainBridge) operation(ctx context.Context, req stageDrainRequest) string {
	if req.Binding != b.binding || !b.binding.valid() || b.web == nil {
		return "refused"
	}
	proof := false
	if req.Operation == "acquire" || req.Operation == "status" {
		now := time.Now()
		proof = now.Before(b.expires) && b.expires.Sub(now) <= stageDrainMaxHold &&
			ctx.Err() == nil && b.verify != nil && b.verify(ctx, b.binding)
	}
	// Do not hold the lease lock across external revalidation.
	b.mu.Lock()
	defer b.mu.Unlock()
	if req.Operation == "release" && b.lease != nil {
		b.releaseLocked()
		return "released"
	}
	if req.Operation != "acquire" && req.Operation != "status" {
		return "refused"
	}
	if (req.Operation == "status" && b.lease == nil) || (req.Operation == "acquire" && b.spent) {
		return "refused"
	}
	if !proof || ctx.Err() != nil || !time.Now().Before(b.expires) {
		b.releaseLocked()
		return "refused"
	}
	if req.Operation == "acquire" {
		hold := b.web.beginWebJobDrain()
		if hold == nil {
			return "refused"
		}
		b.lease, b.spent = hold, true
		time.AfterFunc(time.Until(b.expires), func() {
			b.mu.Lock()
			defer b.mu.Unlock()
			if b.lease == hold {
				b.releaseLocked()
			}
		})
	}
	if b.web.webJobsDrained(b.lease) {
		return "drained"
	}
	return "draining"
}

// stageDrainRootPeer checks kernel credentials, not client-supplied data.
func stageDrainRootPeer(c *net.UnixConn) bool {
	cred := stageDrainPeerCred(c)
	return cred != nil && cred.Uid == 0
}

func stageDrainPeerCred(c *net.UnixConn) *syscall.Ucred {
	raw, err := c.SyscallConn()
	if err != nil {
		return nil
	}
	var cred *syscall.Ucred
	var sockErr error
	err = raw.Control(func(fd uintptr) {
		cred, sockErr = syscall.GetsockoptUcred(int(fd), syscall.SOL_SOCKET, syscall.SO_PEERCRED)
	})
	if err != nil || sockErr != nil {
		return nil
	}
	return cred
}

func (b *stageDrainBridge) serve(ctx context.Context) error {
	if os.Geteuid() != 10001 || os.Getegid() != 10001 || b.web == nil || b.verify == nil ||
		!b.binding.valid() || !time.Now().Before(b.expires) || time.Until(b.expires) > stageDrainMaxHold {
		return os.ErrPermission
	}
	ctx, cancel := context.WithDeadline(ctx, b.expires)
	defer cancel()
	if err := ctx.Err(); err != nil {
		return err
	}
	defer func() {
		b.mu.Lock()
		defer b.mu.Unlock()
		b.releaseLocked()
	}()
	return serveStageDrainSocket(ctx, b.servePeer)
}

func serveStageDrainSocket(ctx context.Context, handle func(context.Context, *net.UnixConn)) error {
	if err := os.Mkdir(stageDrainDir, 0750); err != nil {
		return err // Never reuse, unlink, or listen in a preexisting directory.
	}
	defer os.Remove(stageDrainDir)
	if err := os.Chmod(stageDrainDir, 0750); err != nil {
		return err
	}
	l, err := net.ListenUnix("unix", &net.UnixAddr{Name: stageDrainSocket, Net: "unix"})
	if err != nil {
		return err
	}
	defer l.Close()
	if err := os.Chmod(stageDrainSocket, 0660); err != nil {
		return err
	}
	// GID 10001 provides DAC access without granting capabilities; the peer
	// must additionally be UID 0. No HTTP/TCP listener or user-token action.
	stop := context.AfterFunc(ctx, func() { _ = l.Close() })
	defer stop()
	for {
		c, err := l.AcceptUnix()
		if err != nil {
			return err
		}
		handle(ctx, c)
	}
}

func (b *stageDrainBridge) servePeer(ctx context.Context, c *net.UnixConn) {
	defer c.Close()
	if !stageDrainRootPeer(c) {
		return
	}
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	deadline, _ := ctx.Deadline()
	if err := c.SetDeadline(deadline); err != nil {
		return
	}
	req, ok := readStageDrainRequest(c)
	if !ok {
		return
	}
	reply := b.handleStageDrainRequest(ctx, req)
	if err := json.NewEncoder(c).Encode(reply); err != nil && req.Operation == "acquire" && reply != "refused" {
		b.mu.Lock()
		defer b.mu.Unlock()
		if req.Binding == b.binding {
			b.releaseLocked()
		}
	}
}

func readStageDrainRequest(src io.Reader) (stageDrainRequest, bool) {
	const limit = 2048
	var req stageDrainRequest
	// A synthetic EOF exactly at the size cap must not conceal a suffix.
	// The peer must half-close its write side after the one JSON object.
	data, err := io.ReadAll(io.LimitReader(src, limit+1))
	if err != nil || len(data) > limit {
		return req, false
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.DisallowUnknownFields()
	var extra any
	if d.Decode(&req) != nil || d.Decode(&extra) != io.EOF {
		return stageDrainRequest{}, false
	}
	if len(data) > 1024 && req.Operation != "enroll" {
		return stageDrainRequest{}, false
	}
	return req, true
}

// stageDrainReservation identifies an independently verified, immutable
// host reservation. The app holds no host journal credentials and this
// source-only prototype does not supply a live enrollment or startup.
type stageDrainReservation struct {
	Binding stageDrainBinding
	JournalDigest string
	Expires time.Time
}

// commitEmpty is an atomic internal handoff reached only after root-peer authentication.
// The future caller must first authorize the exact runtime and successor and
// provide the original hold and normal in-process lifecycle cancellation.
// The runner must still read back the actual stopped epoch independently.
func (b *stageDrainBridge) commitEmpty(ctx context.Context, reservation stageDrainReservation,
	hold *webJobDrain, shutdown context.CancelFunc) bool {
	binding := reservation.Binding
	if !binding.valid() || binding != b.binding || hold == nil || shutdown == nil || b.web == nil ||
		len(reservation.JournalDigest) != 71 || reservation.JournalDigest[:7] != "sha256:" ||
		!stageDrainHex.MatchString(reservation.JournalDigest[7:]) || !reservation.Expires.Equal(b.expires) {
		return false
	}
	ctx, cancel := context.WithDeadline(ctx, b.expires)
	defer cancel()
	now := time.Now()
	verified := now.Before(b.expires) && b.expires.Sub(now) <= stageDrainMaxHold &&
		ctx.Err() == nil && b.verify != nil && b.verify(ctx, binding) &&
		b.verifyReservation != nil && b.verifyReservation(ctx, reservation) && ctx.Err() == nil

	b.mu.Lock()
	if b.lease != hold {
		b.mu.Unlock() // A stale caller cannot release or commit another hold.
		return false
	}
	if !verified || !b.web.commitWebJobDrain(ctx, hold, b.expires) {
		b.releaseLocked()
		b.mu.Unlock()
		return false
	}
	b.lease = nil
	b.mu.Unlock()
	// Once stopping is set, no release, timer, or racing new job can reopen
	// admission, even if delivery of the existing shutdown signal is delayed.
	shutdown()
	return true
}

func (b *stageDrainBridge) handleStageDrainRequest(ctx context.Context, req stageDrainRequest) string {
	if req.Enrollment != nil {
		return "refused"
	}
	if req.Operation != "commit" {
		if req.JournalDigest != "" || req.Expires != nil {
			return "refused"
		}
		return b.operation(ctx, req)
	}
	if req.Expires == nil || b.shutdown == nil || b.verifyReservation == nil {
		return "refused"
	}
	b.mu.Lock()
	hold := b.lease
	b.mu.Unlock()
	if !b.commitEmpty(ctx, stageDrainReservation{Binding: req.Binding, JournalDigest: req.JournalDigest, Expires: *req.Expires}, hold, b.shutdown) {
		return "refused"
	}
	return "committed"
}
