<?php

namespace App\Http\Controllers;

use App\Mail\OrderShipped;
use Illuminate\Support\Facades\Mail;

class OrderController
{
    public function ship($user): void
    {
        Mail::to($user)->send(new OrderShipped());
    }

    public function tenant($user, $mailer): void
    {
        Mail::mailer($mailer)->to($user)->send(new OrderShipped());
    }
}
