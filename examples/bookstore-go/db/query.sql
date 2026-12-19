-- name: ReserveStock :exec
UPDATE store_books SET stock = stock - 1 WHERE id = ? AND stock > 0;
