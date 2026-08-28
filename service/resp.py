"""A minimal RESP client, standard library only.

Why not `redis-py`: every dependency this demo installs is a version that has
to be pinned, a network fetch that has to succeed on a clean clone, and one
more thing that can differ between the laptop and CI. The four commands used
here (LPUSH, LMOVE, BRPOPLPUSH, LLEN, GET/SET, INCR, LRANGE, LREM) are ten
lines of protocol. `tier-policy.yaml`'s dependency_currency asks for pinned,
immutable tooling; the cheapest way to satisfy it is not to add the tool.
"""

import socket


class RespError(RuntimeError):
    """The server returned a RESP error reply. Distinct from a transport error
    on purpose: `-WRONGTYPE` is the service answering, and a closed socket is
    the service not being there. A rehearsal that cannot tell those apart tells
    an operator to restart something that is running fine."""


class Resp:
    def __init__(self, host, port, timeout=8.0):
        self.s = socket.create_connection((host, int(port)), timeout)
        self.f = self.s.makefile("rb")

    def cmd(self, *args):
        out = b"*%d\r\n" % len(args)
        for a in args:
            if isinstance(a, str):
                a = a.encode()
            elif not isinstance(a, bytes):
                a = str(a).encode()
            out += b"$%d\r\n" % len(a) + a + b"\r\n"
        self.s.sendall(out)
        return self._read()

    def _read(self):
        line = self.f.readline()
        if not line:
            raise ConnectionError("redis closed the connection")
        t, rest = line[:1], line[:-2][1:]
        if t == b"+":
            return rest.decode()
        if t == b"-":
            raise RespError(rest.decode())
        if t == b":":
            return int(rest)
        if t == b"$":
            n = int(rest)
            if n == -1:
                return None
            buf = self.f.read(n + 2)
            return buf[:-2].decode()
        if t == b"*":
            n = int(rest)
            if n == -1:
                return None
            return [self._read() for _ in range(n)]
        raise RespError("unparseable RESP reply: %r" % line)

    def close(self):
        try:
            self.f.close()
        finally:
            self.s.close()


# Key names. One place, so the runbook's `references.md#queue-keys` section and
# the code cannot drift apart without the citation check noticing.
Q_READY = "rbr:queue"
Q_INFLIGHT = "rbr:inflight"
Q_DEAD = "rbr:deadletter"
K_PROCESSED = "rbr:processed"
K_HEARTBEAT = "rbr:heartbeat"
K_STARTS = "rbr:worker:starts"
K_AUDIT = "rbr:admin:audit"
