# like Apache with tools/htaccess: files of ours, or on to Flathub
import sys,os,http.server
root,port,log=sys.argv[1],int(sys.argv[2]),sys.argv[3]
os.chdir(root)
class H(http.server.SimpleHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def do_GET(s):
        p=s.path.split('?')[0].lstrip('/')
        here=os.path.isfile(p)
        open(log,'a').write(f"{'own' if here else 'miss'} {p} {os.path.getsize(p) if here else 0}\n")
        if not here and p.split('/')[0] in('objects','deltas','delta-indexes'):
            s.send_response(302); s.send_header('Location','https://dl.flathub.org/repo/'+p); s.send_header('Content-Length','0'); s.end_headers(); return
        super().do_GET()
    def log_message(s,*a): pass
http.server.ThreadingHTTPServer(('127.0.0.1',port),H).serve_forever()
