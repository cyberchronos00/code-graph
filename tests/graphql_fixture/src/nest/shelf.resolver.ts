import { UseGuards } from '@nestjs/common';
import { Args, Mutation, Query, ResolveField, Resolver, Root } from '@nestjs/graphql';

class AuthGuard {
  canActivate() {
    return true;
  }
}

@Resolver()
export class ShelfResolver {
  @Query(() => [String])
  @UseGuards(AuthGuard)
  shelves() {
    return [];
  }

  @Mutation(() => String, { name: 'renameShelf' })
  rename(@Args('name') name: string) {
    return name;
  }
}

@Resolver(() => Book)
export class BookResolver {
  @ResolveField(() => Author)
  author(@Root() book: { authorId: string }) {
    return { id: book.authorId };
  }
}

class Book {
  authorId: string;
}
class Author {
  id: string;
}
