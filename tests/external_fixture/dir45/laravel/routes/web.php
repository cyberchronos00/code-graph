<?php

use App\Http\Controllers\LoginController;
use Illuminate\Support\Facades\Route;

Route::get("/login/oidc", [LoginController::class, "redirect"]);
Route::get("/login/oidc/callback", [LoginController::class, "callback"]);
