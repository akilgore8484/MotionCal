"""0.44.0, findings 46-50: the service on port 7150 against requests from
the network (key on every change, CORS only for this machine, body length,
timeouts, failed stream starts that left Klipper connections open)."""
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest

from motioncal import service


class FakeKlippy(object):
    """Klipper's API socket, as far as the service uses it: motioncal/stream
    refuses any sensor but adxl345, as motioncal/stream.py does."""

    def __init__(self, path):
        self.path = path
        self.open = set()
        self.lock = threading.Lock()
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(path)
        self.srv.listen(64)
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            with self.lock:
                self.open.add(c)
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        buf = b""
        try:
            while True:
                d = c.recv(65536)
                if not d:
                    break
                buf += d
                while b"\x03" in buf:
                    raw, buf = buf.split(b"\x03", 1)
                    m = json.loads(raw)
                    meth, p = m.get("method"), m.get("params") or {}
                    if meth == "objects/subscribe":
                        r = {"result": {"status": {"motioncal": {}}}}
                    elif meth == "motioncal/stream":
                        names = [x for x in p.get("chips", "").split(",") if x]
                        if any(n != "adxl345" for n in names):
                            r = {"error": {"message": "accelerometer [%s] "
                                           "unavailable" % names[0]}}
                        else:
                            r = {"result": {"streaming": names}}
                    else:
                        r = {"error": {"message": "no such method"}}
                    r["id"] = m.get("id")
                    c.sendall(json.dumps(r).encode() + b"\x03")
        except OSError:
            pass
        finally:
            with self.lock:
                self.open.discard(c)
            c.close()

    def count(self):
        with self.lock:
            return len(self.open)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="mc0440c-")
        cls.kpath = os.path.join(cls.tmp, "k.sock")
        cls.klippy = FakeKlippy(cls.kpath)
        with open(os.path.join(cls.tmp, "service.json"), "w") as f:
            json.dump({"apifile": cls.kpath}, f)
        cls.old_idle = service.IDLE_TIMEOUT
        service.IDLE_TIMEOUT = 2
        cls.svc = service.Service(cls.tmp, 0, "127.0.0.1", port_fallback=False)
        cls.svc.read_info()
        cls.httpd = cls.svc.serve()
        service.IDLE_TIMEOUT = cls.old_idle
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def raw(self, text):
        """Send `text` as is; (status, headers, body)."""
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        s.sendall(text.encode())
        data = b""
        try:
            while True:
                d = s.recv(65536)
                if not d:
                    break
                data += d
        except socket.timeout:
            pass
        s.close()
        head, _, body = data.partition(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        status = int(lines[0].split()[1])
        h = {}
        for ln in lines[1:]:
            k, _, v = ln.partition(":")
            h[k.strip().lower()] = v.strip()
        return status, h, body

    def ask(self, method, path, body=None, token=True, **headers):
        import http.client
        if token is True:
            token = self.svc.token
        if token:
            headers[service.TOKEN_HEADER] = token
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=body, headers=headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict((k.lower(), v) for k, v in r.getheaders()), data


class Token(Base):
    def test_port_file_carries_the_token(self):
        with open(os.path.join(self.tmp, service.PORT_FILE)) as f:
            pf = json.load(f)
        self.assertEqual(pf["token"], self.svc.token)
        self.assertEqual(len(pf["token"]), 32)

    def test_every_post_needs_it(self):
        for path in ("/api/compare", "/api/live/start", "/api/live/stop",
                     "/api/live/reset_peak", "/api/pluck/start",
                     "/api/tower/forget"):
            for tok in (None, "nope"):
                st, h, data = self.ask("POST", path, body='{"chips":["adxl345"]}',
                                       token=tok, **{"Content-Type": "text/plain"})
                self.assertEqual(st, 403, (path, tok))
                self.assertEqual(json.loads(data)["token"], "bad")
        st, _h, _d = self.ask("POST", "/api/live/stop", body="{}")
        self.assertEqual(st, 200)

    def test_tower_needs_it_also_for_get_and_without_origin(self):
        st, _h, _d = self.ask("GET", "/api/tower/plan", token=None)
        self.assertEqual(st, 403)
        st, _h, _d = self.ask("GET", "/api/tower/plan")
        self.assertEqual(st, 200)

    def test_reading_stays_open(self):
        for path in ("/api/health", "/api/runs", "/api/trends"):
            st, _h, _d = self.ask("GET", path, token=None)
            self.assertEqual(st, 200, path)


class Cors(Base):
    def host(self):
        return "127.0.0.1:%d" % self.port

    def test_only_this_machine(self):
        mine = "http://127.0.0.1:8080"
        st, h, _ = self.ask("GET", "/api/runs", token=None, Origin=mine,
                            Host=self.host())
        self.assertEqual(h.get("access-control-allow-origin"), mine)
        st, h, _ = self.ask("GET", "/api/runs", token=None,
                            Origin="http://evil.example", Host=self.host())
        self.assertNotIn("access-control-allow-origin", h)
        self.assertEqual(h.get("vary"), "Origin")

    def test_preflight_allows_the_key_header(self):
        st, h, _ = self.ask("OPTIONS", "/api/live/start", token=None,
                            Origin="http://127.0.0.1", Host=self.host())
        self.assertEqual(st, 204)
        self.assertEqual(h.get("access-control-max-age"), "600")
        self.assertIn(service.TOKEN_HEADER, h["access-control-allow-headers"])

    def test_rebinding_gets_nothing_done_without_the_key(self):
        evil = {"Origin": "http://evil.example", "Host": "evil.example:7150",
                "Content-Type": "application/json"}
        st, _h, _d = self.ask("POST", "/api/tower/make", body="{}", token=None, **evil)
        self.assertEqual(st, 403)
        st, _h, _d = self.ask("POST", "/api/live/start", body='{"chips":["adxl345"]}',
                              token=None, **evil)
        self.assertEqual(st, 403)


class Body(Base):
    def post(self, length, extra=""):
        return self.raw("POST /api/live/stop HTTP/1.1\r\nHost: x\r\n%s: %s\r\n"
                        "Content-Length: %s\r\nConnection: close\r\n\r\n%s"
                        % (service.TOKEN_HEADER, self.svc.token, length, extra))

    def test_bad_lengths(self):
        self.assertEqual(self.post("abc")[0], 400)
        for odd in ("1_0", "+5", " 5x", "2e3"):          # R3 7
            self.assertEqual(self.post(odd, "{}")[0], 400, odd)
        self.assertEqual(self.post("99999999", "{}")[0], 413)
        self.assertEqual(self.post("-1", "x" * 1000)[0], 413)
        self.assertEqual(self.post("2000000")[0], 413)
        self.assertEqual(self.post("2", "{}")[0], 200)

    def test_json_that_is_not_an_object(self):
        for body in ("[]", "null", "3", '"x"'):
            st, _h, data = self.ask("POST", "/api/compare", body=body)
            self.assertEqual(st, 400, body)
            self.assertIn("JSON object", json.loads(data)["error"])

    def test_chips_must_be_a_list(self):
        for body in ('{"chips": 5}', '{"chips": null}', '{"chips": "adxl345"}'):
            for path in ("/api/live/start", "/api/pluck/start"):
                st, _h, data = self.ask("POST", path, body=body)
                self.assertEqual(st, 400, (path, body))
                self.assertIn("list", json.loads(data)["error"])

    def test_live_fmax(self):
        for v in ("0", "-5", "nan", "abc"):
            st, _h, _d = self.ask("GET", "/api/live?fmax=" + v, token=None)
            self.assertEqual(st, 400, v)

    def test_silent_connection_is_dropped(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        t0 = time.time()
        got = s.recv(10)       # nothing sent: the service closes it
        s.close()
        self.assertEqual(got, b"")
        self.assertLess(time.time() - t0, 8)


class Streams(Base):
    def test_failed_starts_leave_no_klipper_connection(self):
        time.sleep(0.3)
        before = self.klippy.count()
        for _ in range(20):
            st, _h, _d = self.ask("POST", "/api/live/start",
                                  body='{"chips":["nosuch"]}')
            self.assertEqual(st, 500)
            st, _h, _d = self.ask("POST", "/api/pluck/start",
                                  body='{"chips":["nosuch"]}')
            self.assertEqual(st, 500)
        time.sleep(0.5)
        self.assertLessEqual(self.klippy.count(), before)
        self.assertIsNone(self.svc.pluck_stream)


class Live(unittest.TestCase):
    def test_snapshot_waits_for_the_lock(self):
        lv = service.LiveView(None)
        done = []
        with lv.lock:
            th = threading.Thread(target=lambda: done.append(lv.snapshot()))
            th.start()
            time.sleep(0.2)
            self.assertEqual(done, [])
        th.join(2)
        self.assertEqual(done, [{"running": False}])

    def test_request_when_klipper_goes_away(self):
        a, b = socket.socketpair()
        conn = service.KlippyConnection("unused", lambda m: None)
        conn.sock = a
        threading.Thread(target=conn._reader, daemon=True).start()

        def drop():
            time.sleep(0.2)
            b.close()
        threading.Thread(target=drop, daemon=True).start()
        with self.assertRaises(ConnectionError):
            conn.request("info", timeout=5)


if __name__ == "__main__":
    unittest.main()
