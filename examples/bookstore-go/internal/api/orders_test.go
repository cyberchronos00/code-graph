package api_test

import (
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/go-chi/chi/v5"

	"example.com/bookstore/internal/orders"
	"example.com/bookstore/internal/pricing"
)

func TestPlaceOrder(t *testing.T) {
	h := &orders.Handler{Pricer: pricing.Default{}}
	r := chi.NewRouter()
	r.Post("/api/orders", h.Place)
	req := httptest.NewRequest("POST", "/api/orders", nil)
	rr := httptest.NewRecorder()
	r.ServeHTTP(rr, req)
}
