import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from db import SQL, connect, migrate, sql
from scheduler import cancel, submit


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, data):
        body = json.dumps(data, default=str).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != '/jobs':
            return self.reply(404, {'error': 'unknown endpoint'})
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 8192:
                raise ValueError('Expected JSON body of 1..8192 bytes')
            job = submit(json.loads(self.rfile.read(size)))
        except ValueError as exc:
            return self.reply(400, {'error': str(exc)})
        self.reply(201, {'id': job})

    def do_DELETE(self):
        if m := re.fullmatch(r'/jobs/([0-9]{1,18})', self.path):
            try:
                return self.reply(200, {'state': cancel(int(m[1]))})
            except KeyError:
                pass
        self.reply(404, {'error': 'unknown job'})

    def do_GET(self):
        with connect() as db:
            if self.path == '/health':
                return self.reply(200, db.execute('SELECT true AS healthy').fetchone())
            if self.path == '/metrics':
                return self.reply(200, db.execute(sql((SQL / 'metrics.sql').read_text())).fetchone())
            if m := re.fullmatch(r'/jobs/([0-9]{1,18})(/attempts|/parts)?', self.path):
                job = int(m[1])
                row = db.execute('SELECT *,4.0*hits/points AS pi FROM jobs WHERE id=%s', (job,)).fetchone()
                if row:
                    if m[2] == '/attempts':
                        row = db.execute(
                            'SELECT a.* FROM attempts a JOIN parts p ON p.id=a.part WHERE p.job=%s ORDER BY a.id',
                            (job,),
                        ).fetchall()
                    if m[2] == '/parts':
                        row = db.execute('SELECT * FROM parts WHERE job=%s ORDER BY ordinal', (job,)).fetchall()
                    return self.reply(200, row)
        self.reply(404, {'error': 'unknown endpoint or job'})


if __name__ == '__main__':
    migrate()
    ThreadingHTTPServer(('0.0.0.0', 8000), Handler).serve_forever()
