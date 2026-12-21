//go:build linux

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"syscall"
	"time"
)

const stageProofWriterArg = "--internal-stage-proof-write"
const stageProofWriterEnv = "ANYFLIP_STAGE_PROOF_WRITER"

type stageProofWriteRequest struct {
	Raw []byte
	Reservation stageDrainReservation
	Expectation stageProofExpectation
}

// This internal executable mode is disabled unless the trusted fixed Stage
// invocation opts in, and never starts a listener, stops, or deploys.
func maybeStageProofWriter() bool {
	if len(os.Args) < 2 || os.Args[1] != stageProofWriterArg {
		return false
	}
	if len(os.Args) != 2 || os.Geteuid() != 0 || os.Getegid() != 10001 ||
		os.Getenv(stageProofWriterEnv) != "hda08-v1" || os.Getenv("ANYFLIP_AUTH_MODE") != "token" ||
		!stageWriteFromInput(os.Stdin) {
		fmt.Fprintln(os.Stderr, "private Stage proof refused")
		os.Exit(1)
	}
	return true
}

func stageWriteFromInput(input io.Reader) bool {
	const maxEnvelope = 16384
	body, err := io.ReadAll(io.LimitReader(input, maxEnvelope+1))
	if err != nil || len(body) > maxEnvelope {
		return false
	}
	var request stageProofWriteRequest
	d := json.NewDecoder(bytes.NewReader(body))
	d.DisallowUnknownFields()
	var extra any
	if d.Decode(&request) != nil || d.Decode(&extra) != io.EOF ||
		len(request.Raw) > stageProofLimit || !validStageProof(request.Raw, request.Reservation, request.Expectation, time.Now()) {
		return false
	}
	host, err := os.Hostname()
	if err != nil || host != request.Reservation.Binding.Container[:12] {
		return false
	}
	tmp, err := syscall.Open("/tmp", syscall.O_RDONLY|syscall.O_DIRECTORY|syscall.O_NOFOLLOW|syscall.O_CLOEXEC, 0)
	if err != nil {
		return false
	}
	defer syscall.Close(tmp)
	var info syscall.Stat_t
	var fs syscall.Statfs_t
	if syscall.Fstat(tmp, &info) != nil || info.Mode != syscall.S_IFDIR|01777 || info.Uid != 0 ||
		syscall.Fstatfs(tmp, &fs) != nil || fs.Type != 0x01021994 {
		return false
	}
	ctx, cancel := context.WithDeadline(context.Background(), request.Reservation.Expires)
	defer cancel()
	if !writeStageProofAt(ctx, tmp, 0, 10001, request.Raw) {
		return false
	}
	fmt.Println("stage-proof-written:" + request.Reservation.JournalDigest)
	return true
}

// Publish a fresh root-owned directory only after exact file fsync/readback.
// Until fchmod opens group traversal, the reader cannot accept this directory.
// A preexisting directory or ambiguous write is never automatically retried.
func writeStageProofAt(ctx context.Context, parent int, uid, gid uint32, raw []byte) bool {
	if ctx.Err() != nil || len(raw) < 1 || len(raw) > stageProofLimit ||
		syscall.Mkdirat(parent, stageProofDir, 0700) != nil {
		return false
	}
	dir, err := syscall.Openat(parent, stageProofDir, syscall.O_RDONLY|syscall.O_DIRECTORY|syscall.O_NOFOLLOW|syscall.O_CLOEXEC, 0)
	if err != nil {
		return false
	}
	defer syscall.Close(dir)
	var st, ds syscall.Stat_t
	if syscall.Fstat(parent, &st) != nil || syscall.Fstat(dir, &ds) != nil ||
		ds.Dev != st.Dev || ds.Mode != syscall.S_IFDIR|0700 || ds.Uid != uid || ds.Gid != gid {
		return false
	}
	fd, err := syscall.Openat(dir, stageProofFile, syscall.O_RDWR|syscall.O_CREAT|syscall.O_EXCL|syscall.O_NOFOLLOW|syscall.O_CLOEXEC, 0440)
	if err != nil {
		return false
	}
	f := os.NewFile(uintptr(fd), stageProofFile)
	defer f.Close()
	if syscall.Fchmod(fd, 0440) != nil {
		return false
	}
	n, err := f.Write(raw)
	if err != nil || n != len(raw) || f.Sync() != nil {
		return false
	}
	var proof syscall.Stat_t
	if syscall.Fstat(fd, &proof) != nil || proof.Mode != syscall.S_IFREG|0440 || proof.Uid != uid || proof.Gid != gid ||
		proof.Nlink != 1 || proof.Dev != ds.Dev || int64(len(raw)) != proof.Size {
		return false
	}
	if _, err := f.Seek(0, io.SeekStart); err != nil {
		return false
	}
	check, err := io.ReadAll(io.LimitReader(f, stageProofLimit+1))
	if err != nil || !bytes.Equal(check, raw) || syscall.Fsync(dir) != nil || ctx.Err() != nil {
		return false
	}
	return syscall.Fchmod(dir, 0750) == nil && syscall.Fsync(dir) == nil && syscall.Fsync(parent) == nil &&
		ctx.Err() == nil && bytes.Equal(readStageProofAt(parent, uid, gid), raw)
}
