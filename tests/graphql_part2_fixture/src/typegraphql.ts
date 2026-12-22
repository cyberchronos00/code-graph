import { FieldResolver, Query, Resolver, Root, UseGuards } from 'type-graphql';

class AuthGuard {
  canActivate() {
    return true;
  }
}

@Resolver()
export class CatalogResolver {
  @Query(() => [String])
  @UseGuards(AuthGuard)
  catalog() {
    return [];
  }
}

@Resolver(() => Item)
export class ItemResolver {
  @FieldResolver(() => String)
  label(@Root() item: Item) {
    return item.id;
  }
}

class Item {
  id: string;
}
