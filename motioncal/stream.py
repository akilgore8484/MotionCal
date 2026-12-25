"""Hands live accelerometer batches to the MotionCal service (0.30.0).

Endpoint motioncal/stream on Klipper's API socket, params {chips: "a,b"}.
For each chip a capture client is started the same way MotionCal's own tests
start one; every quarter second the batches the sensor delivered since the
last tick are sent to the subscribing connection as they are, and dropped
here. Nothing is converted or analysed in Klipper: that is the service's
work, in its own process.

Ends when the subscriber disconnects, after an hour, or at shutdown.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import logging

TICK = 0.25
MAX_SECONDS = 3600.0
MAX_SUBS = 6


class Streamer:
    def __init__(self, printer):
        self.printer = printer
        self.reactor = printer.get_reactor()
        self.subs = []
        self.timer = None
        wh = printer.lookup_object("webhooks")
        from . import incsave
        wh.register_endpoint("motioncal/stream", incsave.wrap_endpoint(
            printer, "motioncal/stream", self._ep_stream))
        printer.register_event_handler("klippy:shutdown", self.stop_all)

    def _ep_stream(self, web_request):
        names = [c.strip() for c in web_request.get_str("chips").split(",")
                 if c.strip()]
        if not names:
            raise web_request.error("no sensor named")
        if len(self.subs) >= MAX_SUBS:
            raise web_request.error("too many live streams open")
        # 0.44.0: every name is looked up before any sensor starts, and the
        # clients already started are ended before any refusal, so a refused
        # request leaves no sensor recording into memory
        objs = []
        for n in names[:4]:
            obj = self.printer.lookup_object(n, None)
            if obj is None or not hasattr(obj, "start_internal_client"):
                raise web_request.error("accelerometer [%s] unavailable" % n)
            objs.append((n, obj))
        clients = []
        try:
            for n, obj in objs:
                cl = obj.start_internal_client()
                clients.append((n, cl))
                if not isinstance(getattr(cl, "msgs", None), list):
                    raise web_request.error(
                        "[%s] cannot stream live data with this Klipper" % n)
        except BaseException:
            self._end_clients(clients)
            raise
        sub = {"conn": web_request.get_client_connection(),
               "template": web_request.get_dict("response_template", {}),
               "clients": clients, "start": self.reactor.monotonic()}
        self.subs.append(sub)
        now = self.reactor.monotonic()
        if self.timer is None:
            self.timer = self.reactor.register_timer(self._tick, now + TICK)
        else:
            self.reactor.update_timer(self.timer, now + TICK)
        web_request.send({"streaming": [n for n, _ in clients], "tick": TICK})

    @staticmethod
    def _end_clients(clients):
        # finish_measurements() waits for the toolhead; marking the client
        # finished is enough for it to refuse further batches
        for _, cl in clients:
            try:
                cl.is_finished = True
                del cl.msgs[:]
            except Exception:
                pass

    def _tick(self, eventtime):
        for sub in list(self.subs):
            conn = sub["conn"]
            if conn.is_closed() or eventtime - sub["start"] > MAX_SECONDS:
                self._end(sub)
                continue
            data = {}
            for n, cl in sub["clients"]:
                k = len(cl.msgs)
                if not k:
                    continue
                rows = []
                for m in cl.msgs[:k]:
                    rows.extend(m.get("data") or ())
                del cl.msgs[:k]
                if rows:
                    data[n] = rows
            if data:
                msg = dict(sub["template"])
                msg["params"] = {"data": data}
                try:
                    conn.send(msg)
                except Exception:
                    logging.exception("motioncal: live stream send failed")
                    self._end(sub)
        if not self.subs:
            return self.reactor.NEVER
        return eventtime + TICK

    def _end(self, sub):
        self._end_clients(sub["clients"])
        if sub in self.subs:
            self.subs.remove(sub)

    def stop_all(self):
        for sub in list(self.subs):
            self._end(sub)
