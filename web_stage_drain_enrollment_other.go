//go:build !linux

package main

import (
	"context"
	"errors"
	"os"
)

func maybeNativeStageDrainClient() bool { return false }

func startStageDrainIfOptIn(_ context.Context, _ context.CancelFunc, _ string, _ *webServer) error {
	if os.Getenv("ANYFLIP_STAGE_HANDOFF") != "" {
		return errors.New("native Stage handoff unavailable")
	}
	return nil
}
