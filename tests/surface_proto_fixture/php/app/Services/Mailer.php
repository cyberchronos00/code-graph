<?php

namespace App\Services;

use PHPMailer\PHPMailer\PHPMailer;

class Mailer
{
    public function send(): void
    {
        $mail = new PHPMailer(true);
        $mail->isSMTP();
        $mail->Host = 'smtp.shop-php.example';
        $mail->Port = 25;
        $mail->SMTPSecure = false;
        $mail->SMTPAuth = true;
        $mail->Password = 'SURFEXT-PHP-SMTP-PW';
        $mail->send();
    }
}
