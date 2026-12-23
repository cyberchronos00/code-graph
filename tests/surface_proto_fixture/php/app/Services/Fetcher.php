<?php

namespace App\Services;

use Illuminate\Support\Facades\Http;

class Fetcher
{
    public function get(): void
    {
        $url = $_GET['url'];
        Http::get($url);
    }
}
