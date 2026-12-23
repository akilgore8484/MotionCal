"""Test-only stand-in for Klipper's API socket, for testing the MotionCal
service and the dashboard's live view without a printer.

  python3 test/web/fake_klippy.py DATA_DIR [SOCKET]

Answers objects/subscribe (motioncal status, read from STATE_FILE, which the
mock Moonraker writes while a mock test runs) and motioncal/stream (synthetic
accelerometer batches: a 60 Hz vibration plus noise, beacon also 120 Hz).
Writes DATA_DIR/service.json so the service finds it."""
import json, math, os, socket, sys, threading, time
import numpy as np

DATA = sys.argv[1]
SOCK = sys.argv[2] if len(sys.argv) > 2 else "/tmp/fake_klippy.sock"
STATE_FILE = os.environ.get("MC_KLIPPY_STATE", "/tmp/fake_klippy_state.json")
FS = 3200.0


def state():
    try:
        return json.load(open(STATE_FILE))
    except (OSError, ValueError):
        return {"busy": False, "task": None, "stage": "", "progress": None, "recording": None}


def send(conn, lock, obj):
    with lock:
        conn.sendall(json.dumps(obj).encode() + b"\x03")


def client(conn):
    lock = threading.Lock()
    buf = b""
    subs = []
    t0 = time.time()

    def streamer(chips, key):
        rng = np.random.default_rng(1)
        n = int(FS * 0.25)
        k = 0
        while True:
            time.sleep(0.25)
            t = (k * n + np.arange(n)) / FS
            k += 1
            data = {}
            for c in chips:
                x = 300 * np.sin(2 * math.pi * 60 * t) + rng.normal(0, 80, n)
                y = rng.normal(0, 80, n) + (150 * np.sin(2 * math.pi * 120 * t) if c == "beacon" else 0)
                z = 9806 + rng.normal(0, 80, n)
                data[c] = np.column_stack([t, x, y, z]).round(3).tolist()
            try:
                send(conn, lock, {"key": key, "params": {"data": data}})
            except OSError:
                return

    def status_pusher(key):
        last = None
        while True:
            time.sleep(0.4)
            st = state()
            if st != last:
                last = st
                try:
                    send(conn, lock, {"key": key, "params": {"status": {"motioncal": st}}})
                except OSError:
                    return
    try:
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                return
            buf += chunk
            while b"\x03" in buf:
                raw, buf = buf.split(b"\x03", 1)
                req = json.loads(raw)
                m, p = req.get("method"), req.get("params") or {}
                key = (p.get("response_template") or {}).get("key")
                if m == "objects/subscribe":
                    send(conn, lock, {"id": req["id"], "result": {"status": {"motioncal": state()}}})
                    threading.Thread(target=status_pusher, args=(key,), daemon=True).start()
                elif m == "motioncal/stream":
                    chips = [c for c in p.get("chips", "").split(",") if c]
                    send(conn, lock, {"id": req["id"], "result": {"streaming": chips, "tick": 0.25}})
                    threading.Thread(target=streamer, args=(chips, key), daemon=True).start()
                elif m == "motioncal/tower_info":      # the shaper tower's setup (mock_tower.py)
                    import mock_tower
                    send(conn, lock, {"id": req["id"], "result": mock_tower.info(p, DATA)})
                else:
                    send(conn, lock, {"id": req["id"], "error": {"message": "unknown method"}})
    except OSError:
        return


def main():
    os.makedirs(DATA, exist_ok=True)
    try:
        os.remove(SOCK)
    except OSError:
        pass
    json.dump({"apifile": SOCK, "config_dir": os.path.dirname(DATA.rstrip("/")),
               "data_dir": DATA, "version": "fake"}, open(os.path.join(DATA, "service.json"), "w"))
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(SOCK)
    s.listen(8)
    while True:
        c, _ = s.accept()
        threading.Thread(target=client, args=(c,), daemon=True).start()


if __name__ == "__main__":
    main()
