package main

import (
	"github.com/spf13/cobra"

	"example.com/bookstore/internal/store"
)

func runSync(cmd *cobra.Command, args []string) error {
	var q store.Queries
	return q.ReserveStock(nil, 1)
}

func main() {
	cmd := &cobra.Command{
		Use:  "sync",
		RunE: runSync,
	}
	_ = cmd.Execute()
}
