"""HTTP server: static page + JSON API. Run: python -m energy_monitor.server"""
import json
import logging
import mimetypes
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from datetime import date

from . import db, events as ev, queries, seed, update
from .config import BASE_DIR, PACKAGE_DIR, load_config
from .scheduler import Scheduler

log = logging.getLogger("energy_monitor")
STATIC = PACKAGE_DIR / "static"
MAX_HOURLY_DAYS = 800


class BadRequest(Exception):
    pass


def _date(q, name, default=None):
    v = q.get(name, [default])[0]
    if v is None:
        raise BadRequest(f"missing parameter: {name}")
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise BadRequest(f"bad date in {name}: {v!r}")


def _int(q, name, default, lo, hi):
    try:
        v = int(q.get(name, [default])[0])
    except ValueError:
        raise BadRequest(f"bad integer in {name}")
    if not lo <= v <= hi:
        raise BadRequest(f"{name} must be {lo}..{hi}")
    return v


def _daytype(q):
    v = q.get("daytype", ["all"])[0]
    if v not in queries.DAYTYPES:
        raise BadRequest(f"daytype must be one of {queries.DAYTYPES}")
    return v


def make_handler(cfg, scheduler_ref):
    class Handler(BaseHTTPRequestHandler):
        server_version = "energy-monitor"

        def log_message(self, fmt, *args):
            log.info("%s %s", self.address_string(), fmt % args)

        # ---- helpers
        def _send(self, code, body: bytes, ctype="application/json", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, separators=(",", ":")).encode(),
                       extra={"Cache-Control": "no-store"})

        def _static(self, rel):
            path = (STATIC / rel).resolve()
            if STATIC.resolve() not in path.parents or not path.is_file():
                return self._json({"error": "not found"}, 404)
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self._send(200, path.read_bytes(), ctype, {"Cache-Control": "no-cache"})

        # ---- routing
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            try:
                if url.path in ("/", "/index.html"):
                    return self._static("index.html")
                if url.path.startswith("/static/"):
                    return self._static(url.path[len("/static/"):])
                if url.path.startswith("/api/"):
                    return self._api(url.path, q)
                self._json({"error": "not found"}, 404)
            except BadRequest as e:
                self._json({"error": str(e)}, 400)
            except Exception:
                log.exception("request failed: %s", self.path)
                self._json({"error": "internal error"}, 500)

        def do_POST(self):
            url = urlparse(self.path)
            if url.path != "/api/update":
                return self._json({"error": "not found"}, 404)
            if update.is_running():
                return self._json({"started": False, "message": "An update is already running."}, 409)
            threading.Thread(target=update.run_update, args=(cfg.db_path, "api"),
                             daemon=True).start()
            self._json({"started": True}, 202)

        def _api(self, path, q):
            conn = db.connect(cfg.db_path)
            try:
                if path == "/api/health":
                    conn.execute("SELECT 1 FROM readings LIMIT 1").fetchone()
                    return self._json({"ok": True})
                events = ev.load_events(cfg.events_file)
                end = queries.data_end(conn)
                if path == "/api/status":
                    s = queries.status_info(conn)
                    sch = scheduler_ref.get("s")
                    s.update(last_run=db.last_run(conn), update_running=update.is_running(),
                             update_at=cfg.update_at,
                             next_update=sch.next_at.isoformat(timespec="minutes")
                             if sch and sch.next_at else None)
                    return self._json(s)
                if path == "/api/events":
                    return self._json({"events": events})
                if path == "/api/summary":
                    return self._json(queries.summary(conn, events))
                if path == "/api/monthly":
                    return self._json({"months": queries.monthly(conn)})
                if path == "/api/costs":
                    return self._json({"months": queries.cost_monthly(conn)})
                if path == "/api/daily":
                    s, e = _date(q, "start"), _date(q, "end", end)
                    return self._json({"days": queries.daily(conn, s, e)})
                if path == "/api/profile":
                    s, e = _date(q, "start"), _date(q, "end", end)
                    return self._json(queries.profile(conn, s, e, _daytype(q)))
                if path == "/api/hourly":
                    s, e = _date(q, "start"), _date(q, "end", end)
                    if (date.fromisoformat(e) - date.fromisoformat(s)).days > MAX_HOURLY_DAYS:
                        raise BadRequest(f"range over {MAX_HOURLY_DAYS} days")
                    return self._json(queries.hourly(conn, s, e))
                if path == "/api/compare":
                    days = _int(q, "days", 30, 1, 365)
                    eid = q.get("event", [None])[0]
                    if eid:
                        match = [x for x in events if x["id"] == eid]
                        if not match:
                            raise BadRequest(f"unknown event: {eid}")
                        d = match[0]["date"]
                    else:
                        d = _date(q, "date")
                    res = queries.compare(conn, d, days, _daytype(q))
                    res["event"] = next((x for x in events if x["date"] == d and
                                         (not eid or x["id"] == eid)), None)
                    return self._json(res)
                return self._json({"error": "not found"}, 404)
            finally:
                conn.close()

    return Handler


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config()
    db.init_db(cfg.db_path)
    bundled = BASE_DIR / "events.example.json"
    if not cfg.events_file.exists() and bundled.is_file():  # first start: copy the default
        cfg.events_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bundled, cfg.events_file)
        log.info("Created %s from the default events file", cfg.events_file)
    n = seed.seed_if_empty(cfg.db_path, cfg.seed_csv)
    if n:
        log.info("Seeded %d rows from %s", n, cfg.seed_csv)
    ref = {}
    sch = Scheduler(cfg.db_path, cfg.update_at)
    ref["s"] = sch
    sch.start()
    httpd = ThreadingHTTPServer((cfg.host, cfg.port), make_handler(cfg, ref))
    log.info("Listening on %s:%d (daily update at %s)", cfg.host, cfg.port, cfg.update_at)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        sch.stop()
        httpd.server_close()


if __name__ == "__main__":
    main()
