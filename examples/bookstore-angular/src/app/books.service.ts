import { Injectable, inject } from "@angular/core";
import { HttpClient } from "@angular/common/http";
import { environment } from "../environments/environment";
import { PRICING } from "./pricing";

@Injectable({ providedIn: "root" })
export class BooksService {
  private readonly http = inject(HttpClient);
  private readonly pricing = inject(PRICING);
  private readonly base = `${environment.apiUrl}/books`;

  list() {
    return this.http.get(`${this.base}/`);
  }

  get(id: string) {
    return this.http.get(`${this.base}/${id}/`);
  }
}
