# DNS sink: log every lookup, always answer NXDOMAIN.
import socket
s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.bind(("127.0.0.1",53)); f=open("/tmp/dns.log","a",buffering=1)
while True:
    d,a=s.recvfrom(2048); i=12; n=[]
    while d[i]: n.append(d[i+1:i+1+d[i]].decode("latin1")); i+=d[i]+1
    f.write(".".join(n)+"\n"); s.sendto(d[:2]+b"\x81\x83"+d[4:6]+b"\0\0\0\0\0\0"+d[12:i+5],a)
