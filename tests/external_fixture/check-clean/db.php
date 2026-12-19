<?php

function local() {
    return new PDO(getenv('DATABASE_URL'));
}
