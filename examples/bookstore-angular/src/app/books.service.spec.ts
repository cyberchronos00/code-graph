import { TestBed } from "@angular/core/testing";
import { provideHttpClient } from "@angular/common/http";
import { HttpTestingController, provideHttpClientTesting } from "@angular/common/http/testing";
import { BooksService } from "./books.service";

describe("BooksService", () => {
  it("lists books", () => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting(), BooksService],
    });
    const svc = TestBed.inject(BooksService);
    const http = TestBed.inject(HttpTestingController);
    svc.list().subscribe();
    http.expectOne("/api/books/");
  });
});
