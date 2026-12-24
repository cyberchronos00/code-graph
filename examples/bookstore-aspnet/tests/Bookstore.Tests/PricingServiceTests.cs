using Bookstore.Data;
using Bookstore.Pricing;
using NUnit.Framework;

namespace Bookstore.Tests;

public class PricingServiceTests
{
    [Test]
    public void AppliesDiscount()
    {
        var pricing = new PricingService();
        var total = pricing.LineTotal(new Order { Qty = 2 });
        Assert.That(pricing.ApplyDiscount(total, 10), Is.EqualTo(18));
    }
}
