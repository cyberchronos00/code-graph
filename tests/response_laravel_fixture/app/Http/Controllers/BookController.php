<?php

namespace App\Http\Controllers;

use App\Http\Resources\BookResource;
use Illuminate\Http\Request;

class BookController extends Controller
{
    public function show(string $id)
    {
        return new BookResource(['id' => $id]);
    }

    public function index()
    {
        return BookResource::collection([]);
    }

    public function store(Request $request)
    {
        return response()->json(['id' => 1, 'title' => 'Dune', 'available' => true], 201);
    }

    public function plain()
    {
        return response()->json(['ok' => true]);
    }
}
