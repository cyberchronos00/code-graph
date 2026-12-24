using Bookstore.Data;
using Bookstore.Pricing;
using Microsoft.EntityFrameworkCore;

namespace Bookstore.Services;

public class OrderService
{
    private readonly StoreDb _db;
    private readonly IPricingService _pricing;

    public OrderService(StoreDb db, IPricingService pricing)
    {
        _db = db;
        _pricing = pricing;
    }

    public async Task<Order> PlaceAsync(Order order)
    {
        var book = await _db.Books.FindAsync(order.BookId);
        order.Total = _pricing.LineTotal(order);
        if (book != null)
        {
            book.Stock -= order.Qty;
            _db.Books.Update(book);
        }
        _db.Orders.Add(order);
        await _db.SaveChangesAsync();
        return order;
    }

    public async Task<Order?> FindAsync(int id) => await _db.Orders.FindAsync(id);
}
