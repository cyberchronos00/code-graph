<?php

namespace App\Jobs;

use App\Mail\OrderShipped;
use Illuminate\Support\Facades\Mail;

class SendReceipt
{
    public function handle($user): void
    {
        Mail::to($user)->queue(new OrderShipped());
    }
}
