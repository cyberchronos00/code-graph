import { Component, OnInit } from "@angular/core";
import { RouterLink } from "@angular/router";
import { BookCardComponent } from "../book-card/book-card.component";
import { BooksService } from "../books.service";

@Component({
  selector: "app-book-list",
  standalone: true,
  imports: [BookCardComponent, RouterLink],
  templateUrl: "./book-list.component.html",
})
export class BookListComponent implements OnInit {
  books: { id: number; title: string }[] = [];

  constructor(private readonly booksApi: BooksService) {}

  ngOnInit() {
    this.booksApi.list();
  }
}
