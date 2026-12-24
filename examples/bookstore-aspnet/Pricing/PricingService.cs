using Bookstore.Data;

namespace Bookstore.Pricing;

public interface IPricingService
{
    int LineTotal(Order order);
}

public class PricingService : IPricingService
{
    public int LineTotal(Order order) => order.Qty * 10;

    public int ApplyDiscount(int total, int percent) => total - (total * percent / 100);
}
