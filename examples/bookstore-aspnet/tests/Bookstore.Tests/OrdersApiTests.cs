using System.Net.Http.Json;
using Bookstore.Data;
using Microsoft.AspNetCore.Mvc.Testing;
using Xunit;

namespace Bookstore.Tests;

public class OrdersApiTests : IClassFixture<WebApplicationFactory<Program>>
{
    private readonly HttpClient _client;

    public OrdersApiTests(WebApplicationFactory<Program> factory)
    {
        _client = factory.CreateClient();
    }

    [Fact]
    public async Task PlacesOrder()
    {
        await _client.PostAsJsonAsync("/api/orders", new Order { BookId = 1, Qty = 2 });
    }
}
