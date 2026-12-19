package main

import (
	"net/http"

	"github.com/go-chi/chi/v5"

	"example.com/bookstore/internal/handlers"
	"example.com/bookstore/internal/orders"
	"example.com/bookstore/internal/pricing"
)

func requireAdmin(next http.Handler) http.Handler {
	return handlers.RequireAdmin(next)
}

func authMiddleware(next http.Handler) http.Handler {
	return orders.AuthMiddleware(next)
}

func healthz(w http.ResponseWriter, r *http.Request) {
	w.WriteHeader(http.StatusOK)
}

func main() {
	h := &handlers.Handler{}
	oh := &orders.Handler{Pricer: pricing.Default{}}
	r := chi.NewRouter()
	r.Route("/api/books", func(r chi.Router) {
		r.Get("/", h.ListBooks)
		r.Get("/{id}", h.GetBook)
		r.Get("/{id}/availability", h.Availability)
		r.With(requireAdmin).Post("/", h.CreateBook)
	})
	r.Group(func(r chi.Router) {
		r.Use(authMiddleware)
		r.Route("/api/orders", func(r chi.Router) {
			r.Post("/", oh.Place)
			r.Get("/{id}", oh.Get)
		})
	})
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", healthz)
	_ = r
	_ = mux
}
