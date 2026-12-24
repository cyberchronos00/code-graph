using System.ComponentModel.DataAnnotations.Schema;

namespace Bookstore.Data;

[Table("store_books")]
public class Book
{
    public int Id { get; set; }
    public string Title { get; set; } = "";
    public int Price { get; set; }
    public int Stock { get; set; }
}
