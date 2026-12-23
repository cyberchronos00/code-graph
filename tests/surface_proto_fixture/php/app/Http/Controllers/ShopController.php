<?php

namespace App\Http\Controllers;

use App\Services\Directory;
use App\Services\DnsLookup;
use App\Services\Fetcher;
use App\Services\FtpFetch;
use App\Services\Mailer;
use App\Services\SnmpPoll;
use App\Services\SshRun;
use Illuminate\Http\Request;

class ShopController extends Controller
{
    public function purge()
    {
        \App\Models\Order::query()->delete();

        return response()->json(['purged' => true]);
    }

    public function githubOpen(Request $request)
    {
        $event = $request->header('X-GitHub-Event');

        return response()->json(['seen' => $event]);
    }

    public function ldapSearch(Directory $dir)
    {
        $dir->search();

        return response()->json(['ok' => true]);
    }

    public function ldapCertOff(Directory $dir)
    {
        $dir->certOff();

        return response()->json(['ok' => true]);
    }

    public function sendMail(Mailer $mail)
    {
        $mail->send();

        return response()->json(['ok' => true]);
    }

    public function snmpGet(SnmpPoll $snmp)
    {
        $snmp->get();

        return response()->json(['ok' => true]);
    }

    public function dnsLookup(DnsLookup $dns)
    {
        $dns->resolve();

        return response()->json(['ok' => true]);
    }

    public function fetchUrl(Fetcher $http)
    {
        $http->get();

        return response()->json(['ok' => true]);
    }

    public function ftpGet(FtpFetch $ftp)
    {
        $ftp->list();

        return response()->json(['ok' => true]);
    }

    public function sshLoose(SshRun $ssh)
    {
        $ssh->exec();

        return response()->json(['ok' => true]);
    }
}
