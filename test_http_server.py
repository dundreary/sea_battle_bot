"""HttpServer tests (moved out of test_audit_fixes.py)."""
import unittest
import threading
import time
from unittest.mock import patch


class HttpServerTests(unittest.TestCase):
    def test_http_json_uses_compact_wire_encoding(self):
        import io
        import main
        class Handler:
            def __init__(self):
                self.wfile = io.BytesIO()
            def send_response(self, code):
                self.code = code
            def send_header(self, *args):
                pass
            def end_headers(self):
                pass
            def _send_cors_headers(self):
                pass
        handler = Handler()
        main.MainHandler._json(handler, {'a': [1, 2], 'b': True})
        self.assertEqual(handler.wfile.getvalue(), b'{"a":[1,2],"b":true}')

    def test_static_files_support_conditional_304_responses(self):
        import io
        import os
        import tempfile
        import main
        class Handler:
            def __init__(self, headers=None):
                self.headers = headers or {}
                self.response = None
                self.sent = {}
                self.wfile = io.BytesIO()
            def send_response(self, code):
                self.response = code
            def send_header(self, name, value):
                self.sent[name] = value
            def end_headers(self):
                pass
            def _json(self, data, code=200):
                self.response = code
        with tempfile.TemporaryDirectory() as tempdir:
            with open(os.path.join(tempdir, 'asset.txt'), 'wb') as asset:
                asset.write(b'cached asset')
            with patch.object(main, 'STATIC_DIR', tempdir):
                initial = Handler()
                main.MainHandler._serve_file(initial, 'asset.txt', 'text/plain')
                self.assertEqual(initial.response, 200)
                self.assertEqual(initial.wfile.getvalue(), b'cached asset')
                etag = initial.sent['ETag']
                last_modified = initial.sent['Last-Modified']
                for headers in ({'If-None-Match': etag},
                                {'If-Modified-Since': last_modified}):
                    cached = Handler(headers)
                    main.MainHandler._serve_file(cached, 'asset.txt', 'text/plain')
                    self.assertEqual(cached.response, 304)
                    self.assertEqual(cached.wfile.getvalue(), b'')

    def test_http_server_rejects_requests_over_worker_limit(self):
        import threading
        import main
        class Socket:
            def __init__(self): self.data = b''
            def sendall(self, data): self.data += data
        server = object.__new__(main.AppHTTPServer)
        server._worker_slots = threading.BoundedSemaphore(0)
        server.shutdown_request = lambda request: setattr(server, 'closed', request)
        request = Socket()
        main.AppHTTPServer.process_request(server, request, ('127.0.0.1', 1))
        self.assertTrue(request.data.startswith(b'HTTP/1.1 503 Service Unavailable'))
        self.assertIs(server.closed, request)

    def test_static_text_assets_are_gzipped_and_cache_validators_match_variant(self):
        import gzip
        import io
        import os
        import tempfile
        import main
        class Handler:
            def __init__(self, headers=None):
                self.headers = headers or {}
                self.response = None
                self.sent = {}
                self.wfile = io.BytesIO()
            def send_response(self, code): self.response = code
            def send_header(self, name, value): self.sent[name] = value
            def end_headers(self): pass
            def _json(self, data, code=200): self.response = code
        with tempfile.TemporaryDirectory() as tempdir:
            payload = (b'body{background:#123456;color:#fff}\n' * 256)
            with open(os.path.join(tempdir, 'large.css'), 'wb') as asset:
                asset.write(payload)
            with patch.object(main, 'STATIC_DIR', tempdir):
                compressed = Handler({'Accept-Encoding': 'br, gzip;q=1'})
                main.MainHandler._serve_file(compressed, 'large.css', 'text/css')
                self.assertEqual(compressed.response, 200)
                self.assertEqual(compressed.sent.get('Content-Encoding'), 'gzip')
                self.assertIn('Accept-Encoding', compressed.sent.get('Vary', ''))
                self.assertEqual(gzip.decompress(compressed.wfile.getvalue()), payload)
                cached = Handler({'Accept-Encoding': 'gzip', 'If-None-Match': compressed.sent['ETag']})
                main.MainHandler._serve_file(cached, 'large.css', 'text/css')
                self.assertEqual(cached.response, 304)
                self.assertEqual(cached.wfile.getvalue(), b'')
                plain = Handler({'Accept-Encoding': 'gzip;q=0'})
                main.MainHandler._serve_file(plain, 'large.css', 'text/css')
                self.assertNotIn('Content-Encoding', plain.sent)
                self.assertEqual(plain.wfile.getvalue(), payload)
        self.assertFalse(main._accepts_gzip('gzip;q=0, *;q=1'))
        self.assertTrue(main._accepts_gzip('br, gzip;q=0.5'))

    def test_bot_polling_retries_then_propagates_to_supervisor(self):
        import main
        calls = []
        delays = []
        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError('injected bot crash')
            return 'running'
        with patch.object(main, 'run_bot', flaky):
            self.assertEqual(main.run_bot_with_retries(5, delays.append), 'running')
        self.assertEqual(len(calls), 3)
        self.assertEqual(delays, [1, 2])

        calls.clear()
        def always_crash():
            calls.append(1)
            raise RuntimeError('persistent bot crash')
        with patch.object(main, 'run_bot', always_crash), self.assertRaises(RuntimeError):
            main.run_bot_with_retries(3, lambda _: None)
        self.assertEqual(len(calls), 3)

    def test_main_flushes_persisted_state_on_sigterm(self):
        import os, subprocess, sys, tempfile, time
        marker = tempfile.mktemp(prefix='codex-sigterm-flush-')
        code = r'''
import main, persist, signal, os
marker = os.environ['FLUSH_MARKER']
def dump():
    with open(marker, 'w') as f: f.write('flushed')
persist._dump = dump
main.load_state = lambda: None
main.keepalive.start = lambda: None
main.run_http = lambda: None
def run_bot():
    with open(marker + '.ready', 'w') as f: f.write('ready')
    signal.pause()
main.run_bot = run_bot
persist._dirty = True
main.main()
'''
        env = dict(os.environ, BOT_TOKEN='test',
                   PYTHONPATH=os.pathsep.join(['.'] + [p for p in sys.path if p]),
                   FLUSH_MARKER=marker)
        process = subprocess.Popen([sys.executable, '-c', code], env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 5
            while not os.path.exists(marker + '.ready') and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(os.path.exists(marker + '.ready'), 'child did not reach signal wait')
            process.terminate()
            self.assertNotEqual(process.wait(timeout=5), 0)
            with open(marker) as f:
                self.assertEqual(f.read(), 'flushed')
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            for path in (marker, marker + '.ready'):
                if os.path.exists(path): os.unlink(path)

    def test_http_cors_preflight_is_scoped_to_app_origin(self):
        import main
        class Request:
            def __init__(self, origin):
                self.headers = {'Origin': origin, 'Host': 'app.example.test'}
        with patch.object(main.config, 'WEBAPP_URL', 'https://app.example.test/'):
            self.assertEqual(main.MainHandler._cors_origin(Request('https://app.example.test')),
                             'https://app.example.test')
            self.assertIsNone(main.MainHandler._cors_origin(Request('https://evil.example')))

    def test_http_server_backlog_is_bounded_above_default(self):
        import main
        self.assertEqual(main.AppHTTPServer.request_queue_size, 64)
        self.assertEqual(main.MainHandler.protocol_version, 'HTTP/1.1')
        self.assertTrue(hasattr(main.MainHandler, 'do_HEAD'))

    def test_http_body_framing_accepts_chunked_identity_and_rejects_ambiguity(self):
        import io
        from email.message import Message
        from types import SimpleNamespace
        import main

        def handler(headers, body):
            return SimpleNamespace(headers=headers, rfile=io.BytesIO(body))

        headers = Message(); headers['Transfer-Encoding'] = 'chunked'
        self.assertEqual(main._read_request_body(handler(
            headers, b'7\r\n{"x":1}\r\n0\r\n\r\n')), b'{"x":1}')

        headers = Message(); headers['Transfer-Encoding'] = 'identity'; headers['Content-Length'] = '2'
        self.assertEqual(main._read_request_body(handler(headers, b'{}')), b'{}')

        for invalid in ('+2', '1_0', '-1'):
            headers = Message(); headers['Content-Length'] = invalid
            with self.subTest(content_length=invalid), self.assertRaises(main.RequestBodyError):
                main._read_request_body(handler(headers, b'{}'))

        headers = Message(); headers['Content-Length'] = '1'; headers['Content-Length'] = '1'
        with self.assertRaises(main.RequestBodyError):
            main._read_request_body(handler(headers, b'{}'))

        headers = Message(); headers['Transfer-Encoding'] = 'chunked'; headers['Content-Length'] = '7'
        with self.assertRaises(main.RequestBodyError):
            main._read_request_body(handler(headers, b'7\r\n{"x":1}\r\n0\r\n\r\n'))

    def test_http_duplicate_content_length_sends_one_error_response(self):
        import io
        from email.message import Message
        import main
        class Handler:
            def __init__(self):
                self.headers = Message()
                self.headers['Content-Length'] = '1'
                self.headers['Content-Length'] = '1'
                self.rfile = io.BytesIO(b'{}')
                self.close_connection = False
                self.responses = []
            def _json(self, payload, status=200):
                self.responses.append((payload, status))
        handler = Handler()
        main.MainHandler.do_POST(handler)
        self.assertTrue(handler.close_connection)
        self.assertEqual(handler.responses, [({'error': 'ambiguous_request_framing'}, 400)])

    def test_http_access_log_is_debug_level(self):
        import main
        with patch.object(main.logger, 'debug') as debug, \
                patch.object(main.logger, 'info') as info:
            main.MainHandler.log_message(None, 'request %s', 'GET /health')
        debug.assert_called_once_with('HTTP %s', 'GET /health')
        info.assert_not_called()

    def test_bot_shared_code_rejects_markup_and_escapes_valid_code(self):
        from bot import format_shared_game_code
        self.assertIsNone(format_shared_game_code('<b>EVIL</b>', 'en'))
        self.assertIsNone(format_shared_game_code(None, 'en'))
        result = format_shared_game_code('<SCRIPT>', 'en')
        self.assertIsNone(result)
        result = format_shared_game_code('ab12cd', 'en')
        self.assertIn('<b>AB12CD</b>', result)
        self.assertNotIn('<SCRIPT>', result)


if __name__ == '__main__':
    unittest.main()
