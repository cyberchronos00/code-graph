package orders

import (
	"net/http"

	"example.com/bookstore/internal/pricing"
	"example.com/bookstore/internal/store"
)

func AuthMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		next.ServeHTTP(w, r)
	})
}

type Handler struct {
	Pricer pricing.Pricer
	DB     *store.DB
}

func (h *Handler) Place(w http.ResponseWriter, r *http.Request) {
	var book store.Book
	h.DB.First(&book, 1)
	_ = pricing.LineTotal(book.Price, 1)
	_ = h.Pricer.LineTotal(book.Price, 1)
	order := store.Order{BookID: book.ID}
	h.DB.Create(&order)
}

func (h *Handler) Get(w http.ResponseWriter, r *http.Request) {
	var order store.Order
	h.DB.First(&order, 1)
}
