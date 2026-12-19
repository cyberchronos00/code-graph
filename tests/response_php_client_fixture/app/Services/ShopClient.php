<?php

namespace App\Services;

use Illuminate\Http\Client\Factory;

final class ShopClient
{
    public function __construct(private Factory $http, private string $baseUrl) {}

    public function createPayment(int $orderId, int $amount): string
    {
        $res = $this->request('POST', '/payments', ['order_id' => $orderId, 'amount' => $amount]);
        return $res['payment_id'];
    }

    public function refundId(): string
    {
        $res = $this->http->post(rtrim($this->baseUrl, '/') . '/refunds', ['order_id' => 1]);
        return $res->json('refund_id');
    }

    public function status(): string
    {
        $res = $this->http->get(rtrim($this->baseUrl, '/') . '/payments/1');
        return $res->json()['status'];
    }

    public function title(): string
    {
        $res = $this->http->get(rtrim($this->baseUrl, '/') . '/books/1');
        return $res->object()->title;
    }

    public function optionalNote(): ?string
    {
        $res = $this->http->get(rtrim($this->baseUrl, '/') . '/payments/1')->json();
        if (isset($res['note'])) {
            return $res['note'] ?? null;
        }
        return $res['note'] ?? 'none';
    }

    public function passedOn(): array
    {
        return $this->http->get(rtrim($this->baseUrl, '/') . '/plain')->json();
    }

    public function nested(): string
    {
        $res = $this->http->get(rtrim($this->baseUrl, '/') . '/payments/1');
        return $res->json('data.id');
    }

    private function request(string $method, string $path, array $body = []): array
    {
        return $this->http->withBody(json_encode($body), 'application/json')
            ->send($method, rtrim($this->baseUrl, '/') . $path)->json();
    }
}
