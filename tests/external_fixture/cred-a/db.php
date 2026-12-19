<?php

function connect() {
    return new PDO(getenv('DATABASE_URL'), 'shop', getenv('DB_PASSWORD_A'));
}
