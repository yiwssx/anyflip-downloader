//go:build !linux

package main

func maybeStageProofWriter() bool { return false }
