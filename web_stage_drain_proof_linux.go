//go:build linux

package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"syscall"
	"time"
)

const stageProofDir = "anyflip-stage-proof"
const stageProofFile = "start.json"
const stageProofLimit = 8192

type stageProofCandidate struct {
	Target string `json:"target"`
	RuntimeBase string `json:"runtime_base"`
	Bridge string `json:"bridge"`
	BridgeTree string `json:"bridge_tree"`
	Source string `json:"source"`
	SourceTree string `json:"source_tree"`
	ReceiptDigest string `json:"receipt_digest"`
}

type stageProofHold struct {
	ContainerID string `json:"container_id"`
	ImageID string `json:"image_id"`
	StartedAt string `json:"started_at"`
	HoldNonce string `json:"hold_nonce"`
	Source string `json:"source"`
	ReceiptDigest string `json:"receipt_digest"`
	LeaseExpires string `json:"lease_expires"`
}

type stageProofRecord struct {
	Kind string `json:"kind"`
	AuthorityDigest string `json:"authority_digest"`
	ReleaseDigest string `json:"release_digest"`
	Issued string `json:"issued"`
	Expires string `json:"expires"`
	Lanes map[string]stageProofCandidate `json:"lanes"`
	DeploymentExecuted *bool `json:"deployment_executed"`
	Handoff stageProofHold `json:"handoff"`
}

// stageProofExpectation is supplied by the future trusted Stage caller from
// current authorization and signed custody, never from a socket request.
type stageProofExpectation struct {
	AuthorityDigest string
	ReleaseDigest string
	Candidate stageProofCandidate
	AuthorityIssued time.Time
	AuthorityExpires time.Time
}

func validStageProofDigest(s string) bool {
	return len(s) == 71 && s[:7] == "sha256:" && stageDrainHex.MatchString(s[7:])
}

func validStageProof(raw []byte, reservation stageDrainReservation, expected stageProofExpectation, now time.Time) bool {
	if !reservation.Binding.valid() || !validStageProofDigest(expected.AuthorityDigest) ||
		(expected.ReleaseDigest != "" && !validStageProofDigest(expected.ReleaseDigest)) || !validStageProofDigest(reservation.JournalDigest) {
		return false
	}
	sum := sha256.Sum256(raw)
	if "sha256:"+hex.EncodeToString(sum[:]) != reservation.JournalDigest {
		return false
	}
	// Canonical compact JSON with sorted keys only (the host journal writer
	// format). This also refuses duplicate input keys and trailing material.
	var object map[string]any
	if json.Unmarshal(raw, &object) != nil {
		return false
	}
	canonical, err := json.Marshal(object)
	if err != nil || !bytes.Equal(canonical, raw) {
		return false
	}
	var row stageProofRecord
	d := json.NewDecoder(bytes.NewReader(raw))
	d.DisallowUnknownFields()
	if d.Decode(&row) != nil || row.Kind != "rcat.hda08.anyflip-handoff-reservation.v1" ||
		row.DeploymentExecuted == nil || *row.DeploymentExecuted || len(row.Lanes) != 1 ||
		row.AuthorityDigest != expected.AuthorityDigest || !validStageProofDigest(row.ReleaseDigest) ||
		expected.Candidate.Target != "rcat-anyflip-stage" || row.Lanes["anyflip-web"] != expected.Candidate {
		return false
	}
	b := reservation.Binding
	expires := reservation.Expires.UTC().Format(time.RFC3339)
	if !now.Before(reservation.Expires) || reservation.Expires.Sub(now) > stageDrainMaxHold || reservation.Expires.Nanosecond() != 0 ||
		expected.Candidate.Source != b.Successor || expected.Candidate.ReceiptDigest != "sha256:"+b.Receipt ||
		row.Handoff != (stageProofHold{b.Container, b.Image, b.Started, b.HoldNonce, b.Successor, "sha256:" + b.Receipt, expires}) {
		return false
	}
	issued, err := time.Parse(time.RFC3339, row.Issued)
	if err != nil || issued.After(now) || !issued.Before(reservation.Expires) || issued.UTC().Format(time.RFC3339) != row.Issued {
		return false
	}
	latest, err := time.Parse(time.RFC3339, row.Expires)
	if err != nil || reservation.Expires.After(latest) || latest.UTC().Format(time.RFC3339) != row.Expires {
		return false
	}
	if expected.ReleaseDigest != "" {
		return row.ReleaseDigest == expected.ReleaseDigest
	}
	// The pre-hold enrollment cannot know the durable journal issued time.
	// Recompute the exact release digest using independently protected contents.
	end := issued.Add(30 * time.Minute)
	if expected.AuthorityExpires.Before(end) {
		end = expected.AuthorityExpires
	}
	if expected.AuthorityIssued.IsZero() || issued.Before(expected.AuthorityIssued) || !latest.Equal(end) {
		return false
	}
	exact, err := json.Marshal(map[string]any{"kind": "rcat.hda08.exact-native-stage.v1",
		"issued": row.Issued, "expires": row.Expires, "lanes": object["lanes"]})
	sumExact := sha256.Sum256(exact)
	return err == nil && row.ReleaseDigest == "sha256:"+hex.EncodeToString(sumExact[:])
}

func sameStageProofStat(a, b syscall.Stat_t) bool {
	// Opening/reading may update atime; it is not content or inode identity.
	return a.Dev == b.Dev && a.Ino == b.Ino && a.Mode == b.Mode && a.Nlink == b.Nlink &&
		a.Uid == b.Uid && a.Gid == b.Gid && a.Size == b.Size && a.Mtim == b.Mtim && a.Ctim == b.Ctim
}

// readStageProofAt holds directory FDs and verifies opened objects before and
// after bounded reads. uid/gid are fixed by the Stage wrapper.
func readStageProofAt(parent int, uid, gid uint32) []byte {
	dirFlags := syscall.O_RDONLY | syscall.O_DIRECTORY | syscall.O_NOFOLLOW | syscall.O_CLOEXEC
	fileFlags := syscall.O_RDONLY | syscall.O_NOFOLLOW | syscall.O_NONBLOCK | syscall.O_CLOEXEC
	dir, err := syscall.Openat(parent, stageProofDir, dirFlags, 0)
	if err != nil { return nil }
	defer syscall.Close(dir)
	var ps, ds syscall.Stat_t
	if syscall.Fstat(parent, &ps) != nil || syscall.Fstat(dir, &ds) != nil || ds.Dev != ps.Dev || ds.Mode != syscall.S_IFDIR|0750 || ds.Uid != uid || ds.Gid != gid {
		return nil
	}
	fd, err := syscall.Openat(dir, stageProofFile, fileFlags, 0)
	if err != nil { return nil }
	f := os.NewFile(uintptr(fd), stageProofFile)
	defer f.Close()
	var before, after syscall.Stat_t
	if syscall.Fstat(fd, &before) != nil || before.Mode != syscall.S_IFREG|0440 || before.Uid != uid || before.Gid != gid ||
		before.Nlink != 1 || before.Dev != ds.Dev || before.Size < 1 || before.Size > stageProofLimit {
		return nil
	}
	raw, err := io.ReadAll(io.LimitReader(f, stageProofLimit+1))
	if err != nil || int64(len(raw)) != before.Size || syscall.Fstat(fd, &after) != nil || !sameStageProofStat(before, after) {
		return nil
	}
	cur, err := syscall.Openat(parent, stageProofDir, dirFlags, 0)
	if err != nil { return nil }
	defer syscall.Close(cur)
	var dsNow syscall.Stat_t
	if syscall.Fstat(cur, &dsNow) != nil || !sameStageProofStat(ds, dsNow) {
		return nil
	}
	current, err := syscall.Openat(cur, stageProofFile, fileFlags, 0)
	if err != nil { return nil }
	defer syscall.Close(current)
	if syscall.Fstat(current, &after) != nil || !sameStageProofStat(before, after) {
		return nil
	}
	return raw
}

// protectedStageProofVerifier reads only from the existing private sticky
// tmpfs. No caller-supplied filename, credentials, startup or writer.
func protectedStageProofVerifier(expected stageProofExpectation) func(context.Context, stageDrainReservation) bool {
	return func(ctx context.Context, reservation stageDrainReservation) bool {
		if ctx.Err() != nil || os.Geteuid() != 10001 || os.Getegid() != 10001 {
			return false
		}
		tmp, err := syscall.Open("/tmp", syscall.O_RDONLY|syscall.O_DIRECTORY|syscall.O_NOFOLLOW|syscall.O_CLOEXEC, 0)
		if err != nil { return false }
		defer syscall.Close(tmp)
		var st syscall.Stat_t
		var fs syscall.Statfs_t
		if syscall.Fstat(tmp, &st) != nil || st.Mode != syscall.S_IFDIR|01777 || st.Uid != 0 ||
			syscall.Fstatfs(tmp, &fs) != nil || fs.Type != 0x01021994 { // Linux TMPFS_MAGIC
			return false
		}
		return validStageProof(readStageProofAt(tmp, 0, 10001), reservation, expected, time.Now()) && ctx.Err() == nil
	}
}
