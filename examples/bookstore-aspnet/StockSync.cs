using Bookstore.Data;
using Microsoft.EntityFrameworkCore;

namespace Bookstore.Sync;

public class StockSync : BackgroundService
{
    private readonly IServiceScopeFactory _scopes;

    public StockSync(IServiceScopeFactory scopes)
    {
        _scopes = scopes;
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        using var scope = _scopes.CreateScope();
        var db = scope.ServiceProvider.GetRequiredService<StoreDb>();
        var books = await db.Books.ToListAsync();
        foreach (var book in books)
        {
            book.Stock += 1;
            db.Books.Update(book);
        }
        await db.SaveChangesAsync();
    }
}
