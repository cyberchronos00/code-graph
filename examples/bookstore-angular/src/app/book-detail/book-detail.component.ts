import { Component } from "@angular/core";
import { Router } from "@angular/router";
import { OrdersService } from "../orders.service";

@Component({
  selector: "app-book-detail",
  standalone: true,
  template: `
    <button (click)="order()">Place order</button>
  `,
})
export class BookDetailComponent {
  constructor(
    private readonly orders: OrdersService,
    private readonly router: Router,
  ) {}

  order() {
    this.orders.place();
    this.router.navigate(["/"]);
  }
}
