<?php

function remote() {
    return new PDO('mysql:host=db.remote.example;port=3306;dbname=app', 'app', 'hardcoded-fixture-pw');
}

function local() {
    return new PDO('mysql:host=127.0.0.1;port=3306;dbname=app', 'app', 'local-fixture-pw');
}
