package shop;

import org.springframework.graphql.data.method.annotation.QueryMapping;
import org.springframework.graphql.data.method.annotation.SchemaMapping;
import org.springframework.security.access.annotation.Secured;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.stereotype.Controller;

@Controller
public class BookController {
    @QueryMapping
    @PreAuthorize("hasRole('USER')")
    public String books() {
        return "ok";
    }

    @SchemaMapping(typeName = "Book", field = "author")
    public String author() {
        return "a";
    }

    @QueryMapping
    @Secured("ROLE_ADMIN")
    public String adminBooks() {
        return "admin";
    }
}
