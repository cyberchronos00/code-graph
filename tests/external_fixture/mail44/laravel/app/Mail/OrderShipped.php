<?php

namespace App\Mail;

use Illuminate\Mail\Mailable;

class OrderShipped extends Mailable
{
    public function build()
    {
        return $this->subject('Shipped')->view('mail.shipped');
    }
}
