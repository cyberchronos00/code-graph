import { Routes } from "@angular/router";
import { BookListComponent } from "./book-list/book-list.component";
import { authGuard } from "./auth.guard";

export const routes: Routes = [
  { path: "", component: BookListComponent },
  {
    path: "books/:id",
    loadComponent: () => import("./book-detail/book-detail.component").then((m) => m.BookDetailComponent),
    canActivate: [authGuard],
  },
  {
    path: "admin",
    loadChildren: () => import("./admin/admin.routes").then((m) => m.ADMIN_ROUTES),
  },
  { path: "**", redirectTo: "" },
];
