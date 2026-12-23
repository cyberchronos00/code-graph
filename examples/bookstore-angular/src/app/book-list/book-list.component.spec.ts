import { TestBed } from "@angular/core/testing";
import { BookListComponent } from "./book-list.component";

describe("BookListComponent", () => {
  it("creates", () => {
    const fixture = TestBed.createComponent(BookListComponent);
    expect(fixture.componentInstance).toBeTruthy();
  });
});
