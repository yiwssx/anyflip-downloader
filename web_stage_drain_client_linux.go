//go:build linux

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"fmt"
	"net"
	"os"
	"syscall"
	"time"
)

var errStageDrainClient = errors.New("private Stage drain request refused or unavailable")

// prepareStageDrain is an inactive transport seam, not stop authorization.
// Exact container/image/start and signed successor must first be verified by
// the caller. A drained response is a transient observation; in particular,
// a caller must not follow it with an external stop as the lease can expire.
func prepareStageDrain(ctx context.Context, req stageDrainRequest) (string, error) {
	if os.Geteuid() != 0 || os.Getegid() != 10001 {
		return "", errStageDrainClient
	}
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	conn, err := (&net.Dialer{}).DialContext(ctx, "unix", stageDrainSocket)
	if err != nil {
		return "", errStageDrainClient
	}
	unix := conn.(*net.UnixConn)
	defer unix.Close()
	// The reviewed isolated Compose image runs the app directly as PID 1.
	// The future caller separately proves the selected Docker generation.
	return exchangeStageDrain(ctx, unix, req, syscall.Ucred{Pid: 1, Uid: 10001, Gid: 10001})
}

func exchangeStageDrain(ctx context.Context, conn *net.UnixConn, req stageDrainRequest, expected syscall.Ucred) (string, error) {
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	validOp := req.Operation == "acquire" || req.Operation == "status" || req.Operation == "release" || req.Operation == "commit" || req.Operation == "enroll"
	if req.Operation == "commit" {
		validOp = req.Expires != nil && validStageProofDigest(req.JournalDigest)
	} else if req.Operation == "enroll" {
		validOp = req.Enrollment != nil && req.Expires != nil && req.JournalDigest == ""
	} else if req.Expires != nil || req.JournalDigest != "" || req.Enrollment != nil {
		validOp = false
	}
	actual := stageDrainPeerCred(conn)
	if !validOp || !req.Binding.valid() || actual == nil || *actual != expected || ctx.Err() != nil {
		return "", errStageDrainClient
	}
	deadline, _ := ctx.Deadline()
	if conn.SetDeadline(deadline) != nil {
		return "", errStageDrainClient
	}
	stop := context.AfterFunc(ctx, func() { _ = conn.Close() })
	defer stop()
	if json.NewEncoder(conn).Encode(req) != nil || conn.CloseWrite() != nil {
		return "", errStageDrainClient
	}
	const capBytes = 64
	raw, err := io.ReadAll(io.LimitReader(conn, capBytes+1))
	var result string
	if err != nil || len(raw) > capBytes || json.Unmarshal(bytes.TrimSpace(raw), &result) != nil || ctx.Err() != nil {
		return "", errStageDrainClient
	}
	switch result {
	case "refused":
		return result, nil
	case "draining", "drained":
		if req.Operation == "acquire" || req.Operation == "status" {
			return result, nil
		}
	case "enrolled":
		if req.Operation == "enroll" {
			return result, nil
		}
	case "committed":
		if req.Operation == "commit" {
			return result, nil
		}
	case "released":
		if req.Operation == "release" {
			return result, nil
		}
	}
	return "", errStageDrainClient
}

func maybeNativeStageDrainClient() bool {
	const command = "--internal-stage-drain-client"
	if len(os.Args) < 2 || os.Args[1] != command {
		return false
	}
	if len(os.Args) != 2 || os.Getenv(stageHandoffEnable) != "hda08-v1" ||
		os.Getenv("ANYFLIP_AUTH_MODE") != "token" || os.Geteuid() != 0 || os.Getegid() != 10001 {
		fmt.Fprintln(os.Stderr, "private Stage drain refused")
		os.Exit(1)
	}
	req, ok := readStageDrainRequest(os.Stdin)
	if !ok {
		fmt.Fprintln(os.Stderr, "private Stage drain refused")
		os.Exit(1)
	}
	reply, err := prepareStageDrain(context.Background(), req)
	if err != nil {
		fmt.Fprintln(os.Stderr, "private Stage drain refused")
		os.Exit(1)
	}
	fmt.Println(reply)
	return true
}
