package store

// Queries is the sqlc query handle. Generated `*.sql.go` carries the Code generated banner,
// so table edges come from db/query.sql.
type Queries struct{}

func (q *Queries) ReserveStock(ctx interface{}, id int) error {
	return nil
}
