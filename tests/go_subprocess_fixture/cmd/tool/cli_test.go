package main

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

func TestGoRun(t *testing.T) {
	cmd := exec.Command("go", "run", "./")
	if err := cmd.Run(); err != nil {
		t.Fatal(err)
	}
}

func TestGoRunPkg(t *testing.T) {
	cmd := exec.Command("go", "run", "./cmd/tool")
	_ = cmd
}

func TestOsArgs(t *testing.T) {
	cmd := exec.Command(os.Args[0], "-test.run=TestHelper")
	_ = cmd
}

func TestBuiltBinary(t *testing.T) {
	bin := filepath.Join(t.TempDir(), "tool")
	build := exec.Command("go", "build", "-o", bin, "./cmd/tool")
	if err := build.Run(); err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command(bin, "--help")
	_ = cmd
}

func TestCommandContext(t *testing.T) {
	cmd := exec.CommandContext(context.Background(), "go", "run", "./cmd/tool")
	_ = cmd
}

func TestGit(t *testing.T) {
	_ = exec.Command("git", "status")
}
