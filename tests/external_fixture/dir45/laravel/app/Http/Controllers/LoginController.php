<?php

namespace App\Http\Controllers;

use Laravel\Socialite\Facades\Socialite;

class LoginController
{
    public function redirect()
    {
        return Socialite::driver("oidc")->redirect();
    }

    public function callback()
    {
        return Socialite::driver("oidc")->user();
    }
}
