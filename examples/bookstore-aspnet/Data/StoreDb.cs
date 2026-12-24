using Microsoft.EntityFrameworkCore;

namespace Bookstore.Data;

public class Order
{
    public int Id { get; set; }
    public int BookId { get; set; }
    public int Qty { get; set; }
    public int Total { get; set; }
}

public class StoreDb : DbContext
{
    public DbSet<Book> Books => Set<Book>();
    public DbSet<Order> Orders => Set<Order>();
}
