//go:build linux

package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"
)

func TestProtectedStageProofVerifiesDurablePayloadNotJustHash(t *testing.T) {
	b := fixtureStageDrain(t, 30*time.Second)
	b.expires = b.expires.UTC().Truncate(time.Second)
	r := stageDrainReservation{Binding: b.binding, Expires: b.expires}
	expected := stageProofExpectation{
		AuthorityDigest: "sha256:" + strings.Repeat("a", 64),
		ReleaseDigest: "sha256:" + strings.Repeat("b", 64),
		Candidate: stageProofCandidate{
			Target: "rcat-anyflip-stage", RuntimeBase: strings.Repeat("1", 40), Bridge: strings.Repeat("2", 40),
			BridgeTree: strings.Repeat("3", 40), Source: b.binding.Successor, SourceTree: strings.Repeat("4", 40),
			ReceiptDigest: "sha256:" + b.binding.Receipt,
		},
	}
	n := time.Now().UTC()
	holds := stageProofHold{b.binding.Container, b.binding.Image, b.binding.Started, b.binding.HoldNonce, b.binding.Successor,
		"sha256:" + b.binding.Receipt, b.expires.Format(time.RFC3339)}
	record := map[string]any{
		"kind": "rcat.hda08.anyflip-handoff-reservation.v1", "authority_digest": expected.AuthorityDigest,
		"release_digest": expected.ReleaseDigest, "issued": n.Add(-time.Second).Format(time.RFC3339),
		"expires": n.Add(time.Minute).Format(time.RFC3339), "lanes": map[string]any{"anyflip-web": expected.Candidate},
		"deployment_executed": false, "handoff": holds,
	}
	check := func(want bool) {
		t.Helper()
		tmp, _ := json.Marshal(record)
		var canonical map[string]any
		if err := json.Unmarshal(tmp, &canonical); err != nil { t.Fatal(err) }
		raw, _ := json.Marshal(canonical)
		sum := sha256.Sum256(raw)
		r.JournalDigest = "sha256:" + hex.EncodeToString(sum[:])
		if validStageProof(raw, r, expected, n) != want { t.Fatalf("unexpected verifier result, want %v", want) }
	}
	check(true)
	record["deployment_executed"] = true
	check(false)
	record["deployment_executed"] = false
	holds.StartedAt = "2026-12-02T02:03:04Z"
	record["handoff"] = holds
	check(false)
}

func TestReadStageProofAtRejectsWritableWrongOwnerSymlinkAndHardlink(t *testing.T) {
	parent := t.TempDir()
	dir := filepath.Join(parent, stageProofDir)
	file := filepath.Join(dir, stageProofFile)
	if err := os.Mkdir(dir, 0750); err != nil { t.Fatal(err) }
	if err := os.Chmod(dir, 0750); err != nil { t.Fatal(err) }
	fd, err := syscall.Open(parent, syscall.O_RDONLY|syscall.O_DIRECTORY|syscall.O_CLOEXEC, 0)
	if err != nil { t.Fatal(err) }
	defer syscall.Close(fd)
	owner, group := uint32(os.Geteuid()), uint32(os.Getegid())
	if err := os.WriteFile(file, []byte("proof"), 0440); err != nil { t.Fatal(err) }
	if err := os.Chmod(file, 0440); err != nil { t.Fatal(err) }
	if got := readStageProofAt(fd, owner, group); string(got) != "proof" { t.Fatal("valid fixture refused") }
	if got := readStageProofAt(fd, owner+1, group); got != nil { t.Fatal("wrong owner accepted") }
	if err := os.Chmod(file, 0660); err != nil { t.Fatal(err) }
	if got := readStageProofAt(fd, owner, group); got != nil { t.Fatal("writable proof accepted") }
	if err := os.Chmod(file, 0440); err != nil { t.Fatal(err) }
	other := filepath.Join(dir, "other")
	if err := os.Link(file, other); err != nil { t.Fatal(err) }
	if got := readStageProofAt(fd, owner, group); got != nil { t.Fatal("multiply linked proof accepted") }
	if err := os.Remove(file); err != nil { t.Fatal(err) }
	if err := os.Symlink(other, file); err != nil { t.Fatal(err) }
	if got := readStageProofAt(fd, owner, group); got != nil { t.Fatal("symlink accepted") }
}
