package handlers

import (
	"net/http"

	"example.com/bookstore/internal/store"
)

type Handler struct {
	DB *store.DB
}

func (h *Handler) ListBooks(w http.ResponseWriter, r *http.Request) {
	var books []store.Book
	h.DB.Model(&store.Book{}).Find(&books)
}

func (h *Handler) GetBook(w http.ResponseWriter, r *http.Request) {
	var book store.Book
	h.DB.First(&book, 1)
}

func (h *Handler) Availability(w http.ResponseWriter, r *http.Request) {
	var book store.Book
	h.DB.First(&book, 1)
}

func (h *Handler) CreateBook(w http.ResponseWriter, r *http.Request) {
	book := store.Book{Title: "Dune"}
	h.DB.Create(&book)
}
