"""Carrying a solver's connection into OpenFOAM's container, which has no network (ADR 0094).

The container's own loopback is all it can use. The other solver of a coupled run connects to
a port on this machine's loopback, and each connection is carried by a process that
``docker exec`` starts inside the container, over its standard input and output.
"""

from __future__ import annotations

import socket
import subprocess
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

CHUNK = 65536


class PortUnavailable(Exception):
    """The port the other solver is to connect to cannot be listened on."""


_INSIDE = """
use IO::Socket::INET; use IO::Select; use Socket qw(IPPROTO_TCP TCP_NODELAY);
my $peer;
for (1 .. 100) {
    $peer = IO::Socket::INET->new(PeerAddr => "127.0.0.1", PeerPort => $ARGV[0]) and last;
    select(undef, undef, undef, 0.1);
}
$peer or die "nothing listens on port $ARGV[0]\\n";
setsockopt($peer, IPPROTO_TCP, TCP_NODELAY, 1);
sub carry {
    my ($from, $to) = @_;
    my $n = sysread($from, my $data, 65536);
    return 0 unless $n;
    for (my $done = 0; $done < $n; ) {
        my $part = syswrite($to, $data, $n - $done, $done);
        return 0 unless defined $part;
        $done += $part;
    }
    return 1;
}
my $ready = IO::Select->new($peer, \\*STDIN);
while (my @from = $ready->can_read) {
    for my $one (@from) {
        my $out = $one == $peer;
        next if carry($one, $out ? \\*STDOUT : $peer);
        exit if $out;
        $ready->remove($one);
        shutdown($peer, 1);
    }
}
"""
"""Perl is the one language OpenCFD's run-time image has with sockets."""


@contextmanager
def relay(docker: str, container: str, port: int) -> Iterator[None]:
    """Carry connections to ``port`` on this machine's loopback to the container's.

    It raises :class:`PortUnavailable` when the port is taken.
    """
    processes: list[subprocess.Popen[bytes]] = []
    try:
        listening = socket.create_server(("127.0.0.1", port))
    except OSError as err:
        raise PortUnavailable(f"port {port} cannot be listened on: {err}") from err
    with listening as server:
        command = [docker, "exec", "--interactive", container, "perl", "-e", _INSIDE, str(port)]

        def serve() -> None:
            while True:
                try:
                    peer, _ = server.accept()
                except OSError:  # closed: the run is over
                    return
                processes.append(_carry(peer, command))

        _start(serve)
        try:
            yield
        finally:
            for process in processes:
                process.kill()
                process.wait()


def _carry(peer: socket.socket, command: list[str]) -> subprocess.Popen[bytes]:
    """Start the process inside the container, and copy both ways between it and ``peer``."""
    peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    inside = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    assert inside.stdin is not None and inside.stdout is not None
    _start(_pump, peer.recv, _writer(inside.stdin.write), inside.stdin.close)
    _start(_pump, inside.stdout.read, peer.sendall, lambda: peer.shutdown(socket.SHUT_WR))
    return inside


def _start(work: Callable[..., None], *given: object) -> None:
    threading.Thread(target=work, args=given, daemon=True).start()


def _writer(write: Callable[[bytes], int | None]) -> Callable[[bytes], None]:
    """Return a function that writes all of its bytes, as an unbuffered pipe may not."""

    def whole(data: bytes) -> None:
        left = memoryview(data)
        while left:
            left = left[write(left) or 0 :]  # type: ignore[arg-type]

    return whole


def _pump(
    read: Callable[[int], bytes], write: Callable[[bytes], None], close: Callable[[], None]
) -> None:
    """Copy until the end of what there is to read, or until the other side is gone."""
    try:
        while data := read(CHUNK):
            write(data)
        close()
    except OSError:
        return
