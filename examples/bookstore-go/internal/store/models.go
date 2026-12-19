package store

import "gorm.io/gorm"

type Book struct {
	ID    int
	Title string
	Price int
	Stock int
}

func (Book) TableName() string { return "store_books" }

type Order struct {
	ID     int
	BookID int
}

type DB struct {
	*gorm.DB
}
