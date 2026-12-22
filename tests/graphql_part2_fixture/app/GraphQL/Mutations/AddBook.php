<?php

namespace App\GraphQL\Mutations;

class AddBook
{
    public function __invoke($_, array $args)
    {
        return ['title' => $args['title']];
    }
}
