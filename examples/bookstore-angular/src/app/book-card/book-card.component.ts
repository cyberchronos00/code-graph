import { Component, Input } from "@angular/core";

@Component({
  selector: "app-book-card",
  standalone: true,
  template: "<article>{{ book.title }}</article>",
})
export class BookCardComponent {
  @Input() book: { id: number; title: string } | null = null;
}
