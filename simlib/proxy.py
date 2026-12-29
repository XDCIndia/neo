"""A TCP proxy on one link between two nodes. The traffic is encrypted, so it can delay, stall or
close a link, in each direction, but it cannot choose or change messages."""
import socket, threading, time


class Link:
    """Listens on `ip` and passes everything on to `target`. Modes for each direction ("out" is
    from the side that dials): seconds of delay, or "stall". close() cuts it, open() permits it again."""

    def __init__(self, target, ip="127.0.0.1"):
        self.target, self.mode, self.up, self.pairs, self.lock = target, {"out": 0.0, "in": 0.0}, True, [], threading.Lock()
        self.server = socket.create_server((ip, 0))
        self.address = self.server.getsockname()
        self.bytes = {"out": 0, "in": 0}
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                a, _ = self.server.accept()
            except OSError:
                return
            if not self.up:
                a.close()
                continue
            try:
                b = socket.create_connection(self.target, 5)
            except OSError:
                a.close()
                continue
            b.settimeout(None)
            with self.lock:
                self.pairs.append((a, b))
            for x, y, way in ((a, b, "out"), (b, a, "in")):
                threading.Thread(target=self.pump, args=(x, y, way), daemon=True).start()

    def pump(self, src, dst, way):
        queue, ready, ended = [], threading.Condition(), []

        def reader():
            try:
                while True:
                    data = src.recv(65536)
                    with ready:
                        if not data:
                            break
                        queue.append((time.time(), data))
                        ready.notify()
            except OSError:
                pass
            with ready:
                ended.append(1)
                ready.notify()
        threading.Thread(target=reader, daemon=True).start()
        try:
            while True:
                with ready:
                    while not queue and not ended:
                        ready.wait()
                    if not queue:
                        break
                    came, data = queue.pop(0)
                while self.mode[way] == "stall" or time.time() < came + self.mode[way]:     # the mode may change while it waits
                    time.sleep(0.02)
                    if not self.up:
                        return
                self.bytes[way] += len(data)
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                s.close()

    def set(self, out=0.0, back=0.0):
        self.mode = {"out": out, "in": back}

    def close(self):
        self.up = False
        with self.lock:
            pairs, self.pairs = self.pairs, []
        for p in pairs:
            for s in p:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def open(self):
        self.up = True

    def stop(self):
        self.close()
        self.server.close()
