<?php

use App\Http\Controllers\BookController;
use Illuminate\Support\Facades\Route;

Route::get('books/{id}', [BookController::class, 'show']);
Route::get('books', [BookController::class, 'index']);
Route::post('books', [BookController::class, 'store']);
Route::get('plain', [BookController::class, 'plain']);
