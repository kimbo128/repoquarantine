python3 /sink.py & sleep .5
su node -c 'cd /w/r; export CI=1 HOME=/home/node; echo "SHA $(git rev-parse HEAD)"; timeout 100 npm ci --offline --no-audit --no-fund --cache /w/c >/tmp/i.log 2>&1; echo "INSTALL $?"; cp /tmp/dns.log /tmp/dns1.log 2>/dev/null; timeout 150 npm test >/tmp/t.log 2>&1; echo "TEST $?"'
echo "DNS-INSTALL"; sort /tmp/dns1.log 2>/dev/null | uniq -c | sort -rn | head -12; echo "DNS-TOTAL"; sort /tmp/dns.log 2>/dev/null | uniq -c | sort -rn | head -25; echo "LOG"; tail -4 /tmp/i.log | cut -c1-200; tail -6 /tmp/t.log | cut -c1-200
