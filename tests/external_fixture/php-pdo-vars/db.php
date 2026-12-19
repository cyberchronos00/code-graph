<?php

function from_literal() {
    return new PDO('mysql:host=reports.internal;port=3306;dbname=reports', 'r', 'lit-pdo-pw');
}

function from_variable() {
    $dsn = getenv('DATABASE_URL');
    return new PDO($dsn);
}

function from_config() {
    return new PDO(config('database.url'));
}

function from_config_var() {
    $dsn = config('database.reports_dsn');
    return new PDO($dsn, 'r', getenv('REPORTS_PASSWORD'));
}
