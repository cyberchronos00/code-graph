import { Routes } from "@angular/router";
import { AdminComponent } from "./admin.component";
import { AdminBooksComponent } from "./admin-books.component";

export const ADMIN_ROUTES: Routes = [
  { path: "", component: AdminComponent },
  { path: "books", component: AdminBooksComponent },
];
