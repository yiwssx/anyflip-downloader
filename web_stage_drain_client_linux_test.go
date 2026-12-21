//go:build linux

package main

import (
	"context"
	"encoding/json"
	"net"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"
)

func TestStageDrainClientBoundExchange(t *testing.T) {
	addr := &net.UnixAddr{Name: filepath.Join(t.TempDir(), "s"), Net: "unix"}
	listener, err := net.ListenUnix("unix", addr)
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	bridge := fixtureStageDrain(t, 5*time.Second)
	run := func(req stageDrainRequest, peer syscall.Ucred, want string, wantError bool) {
		t.Helper()
		client, err := net.DialUnix("unix", nil, addr)
		if err != nil {
			t.Fatal(err)
		}
		defer client.Close()
		server, err := listener.AcceptUnix()
		if err != nil {
			t.Fatal(err)
		}
		defer server.Close()
		if err := server.SetDeadline(time.Now().Add(2*time.Second)); err != nil {
			t.Fatal(err)
		}
		done := make(chan bool, 1)
		go func() {
			defer server.Close()
			// Fixture exercises framing and actual bridge lease logic, without
			// changing the process UID or bypassing production servePeer.
			got, ok := readStageDrainRequest(server)
			if ok {
				_ = json.NewEncoder(server).Encode(bridge.handleStageDrainRequest(context.Background(), got))
			}
			done <- ok
		}()
		got, exchangeErr := exchangeStageDrain(context.Background(), client, req, peer)
		_ = client.Close()
		sawRequest := <-done
		if (exchangeErr != nil) != wantError || got != want || sawRequest == wantError {
			t.Fatalf("reply=%q err=%v serverRead=%v", got, exchangeErr, sawRequest)
		}
	}
	peer := syscall.Ucred{Pid: int32(os.Getpid()), Uid: uint32(os.Geteuid()), Gid: uint32(os.Getegid())}
	req := stageDrainRequest{Operation: "acquire", Binding: bridge.binding}
	wrong := peer
	wrong.Pid++
	run(req, wrong, "", true)
	run(req, peer, "drained", false)
	bridge.shutdown = func() {}
	req.Operation = "commit"
	req.Expires = &bridge.expires
	req.JournalDigest = "sha256:" + strings.Repeat("a", 64)
	run(req, peer, "committed", false)
}
