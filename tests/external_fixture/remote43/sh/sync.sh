#!/bin/sh
# command-line file transfer
scp build.tar deploy@drop.example.net:/srv/in/
rsync -e ssh -a dist/ deploy@drop.example.net:/srv/www/
ssh -o StrictHostKeyChecking=no deploy@legacy.example.net uptime
smbclient //nas.example.net/docs -c 'ls'
