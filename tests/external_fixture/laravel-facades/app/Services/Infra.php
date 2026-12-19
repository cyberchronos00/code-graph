<?php

namespace App\Services;

use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Facades\Mail;
use Illuminate\Support\Facades\Redis;
use Illuminate\Support\Facades\Storage;

class Infra
{
    public function remember(string $key): mixed
    {
        Redis::set($key, '1');
        return Cache::get($key);
    }

    public function namedCache(string $key): mixed
    {
        return Cache::store('redis')->get($key);
    }

    public function notify(string $to): void
    {
        Mail::mailer('smtp')->to($to)->send(new \stdClass());
    }

    public function archive(string $body): void
    {
        Storage::disk('sftp')->put('a.txt', $body);
        Storage::get('b.txt');
    }
}
