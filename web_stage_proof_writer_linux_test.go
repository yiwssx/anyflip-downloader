//go:build linux

package main

import (
	"bytes"
	"context"
	"path/filepath"
	"syscall"
	"os"
	"testing"
)

func TestProofWriterPublishesOnceToExactReader(t *testing.T) {
	parent := t.TempDir()
	fd, err := syscall.Open(parent, syscall.O_RDONLY|syscall.O_DIRECTORY|syscall.O_CLOEXEC, 0)
	if err != nil {
		t.Fatal(err)
	}
	defer syscall.Close(fd)
	uid, gid := uint32(os.Geteuid()), uint32(os.Getegid())
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	raw := []byte("canonical proof fixture")
	if writeStageProofAt(ctx, fd, uid, gid, raw) {
		t.Fatal("cancelled writer published")
	}
	if _, err := os.Stat(filepath.Join(parent, stageProofDir)); !os.IsNotExist(err) {
		t.Fatal("cancelled writer created the directory")
	}
	if !writeStageProofAt(context.Background(), fd, uid, gid, raw) ||
		!bytes.Equal(readStageProofAt(fd, uid, gid), raw) {
		t.Fatal("writer and reader disagreed on protected bytes")
	}
	if writeStageProofAt(context.Background(), fd, uid, gid, []byte("replacement")) ||
		!bytes.Equal(readStageProofAt(fd, uid, gid), raw) {
		t.Fatal("old proof was overwritten")
	}
}
