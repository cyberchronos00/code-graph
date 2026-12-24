using Bookstore.Data;
using Bookstore.Pricing;
using Bookstore.Services;
using Bookstore.Sync;
using Microsoft.EntityFrameworkCore;

var builder = WebApplication.CreateBuilder(args);
builder.Services.AddControllers();
builder.Services.AddScoped<IPricingService, PricingService>();
builder.Services.AddScoped<OrderService>();
builder.Services.AddDbContext<StoreDb>();
builder.Services.AddHostedService<StockSync>();

var app = builder.Build();
app.MapControllers();

var books = app.MapGroup("/api/books");
books.MapGet("/", async (StoreDb db) => await db.Books.ToListAsync());
books.MapGet("/{id:int}", async (int id, StoreDb db) => await db.Books.FindAsync(id));
books.MapGet("/{id:int}/availability", async (int id, StoreDb db) =>
    await db.Books.Where(b => b.Id == id).FirstOrDefaultAsync());
books.MapPost("/", async (Book book, StoreDb db) =>
{
    db.Books.Add(book);
    await db.SaveChangesAsync();
    return book;
}).RequireAuthorization("Admin");

app.Run();

public partial class Program { }
