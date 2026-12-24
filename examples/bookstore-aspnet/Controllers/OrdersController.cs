using Bookstore.Data;
using Bookstore.Services;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;

namespace Bookstore.Controllers;

[ApiController]
[Route("api/[controller]")]
[Authorize]
public class OrdersController : ControllerBase
{
    private readonly OrderService _orders;

    public OrdersController(OrderService orders)
    {
        _orders = orders;
    }

    [HttpPost]
    public async Task<Order> Create(Order order) => await _orders.PlaceAsync(order);

    [HttpGet("{id:int}")]
    public async Task<Order?> Get(int id) => await _orders.FindAsync(id);
}
