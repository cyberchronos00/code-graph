<?php

use App\Http\Controllers\ShopController;
use Illuminate\Support\Facades\Route;

Route::delete('/admin/orders', [ShopController::class, 'purge']);
Route::post('/hooks/github-open', [ShopController::class, 'githubOpen']);
Route::get('/ldap', [ShopController::class, 'ldapSearch']);
Route::get('/ldap-cert', [ShopController::class, 'ldapCertOff']);
Route::get('/mail', [ShopController::class, 'sendMail']);
Route::get('/snmp', [ShopController::class, 'snmpGet']);
Route::get('/dns', [ShopController::class, 'dnsLookup']);
Route::get('/fetch', [ShopController::class, 'fetchUrl']);
Route::get('/ftp', [ShopController::class, 'ftpGet']);
Route::get('/ssh', [ShopController::class, 'sshLoose']);
