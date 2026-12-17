"""Loopback self-test for the MCP2515 driver and the CanManager fast path.

Run from the REPL with main not running:   import can_test
Needs no bus traffic and no other node (internal loopback mode).
"""

import gc
import time
from binascii import hexlify

import asyncio
from canio import Match, Message, RemoteTransmissionRequest
from can_manager import CanManager

cm = CanManager(loopback=True, silent=True, use_irq=False)
b = cm.can_bus
raw = memoryview(bytearray(13))
failures = 0


def check(label, ok, detail=""):
    global failures
    if not ok:
        failures += 1
    print("%s  %-44s %s" % ("PASS" if ok else "FAIL", label, detail))


def desc(f):
    if f is None:
        return "nothing received"
    if isinstance(f, RemoteTransmissionRequest):
        body = "RTR len=%d" % f.length
    else:
        body = "data=%s" % hexlify(bytes(f.data)).decode()
    return "0x%X ext=%s %s" % (f.id, f.extended, body)


def flush():
    """Empty both RX buffers and clear overflow flags."""
    for _ in range(4):
        st = b.rx_pending()
        if not st:
            break
        b.read_rx_raw(0 if st & 1 else 1, raw)
    b.take_overflow()


def wait_rx(timeout_ms=20):
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < timeout_ms:
        st = b.rx_pending()
        if st:
            return st
    return 0


def roundtrip(frame):
    """Send a frame; return the decoded received frame, or None if nothing arrived."""
    flush()
    if not b.send(frame):
        return None
    st = wait_rx()
    if not st:                              # never read a buffer that isn't full
        return None
    b.read_rx_raw(0 if st & 1 else 1, raw)
    return b.decode_raw(raw)


def same(a, r):
    if r is None or r.id != a.id or r.extended != a.extended:
        return False
    a_rtr = isinstance(a, RemoteTransmissionRequest)
    if a_rtr != isinstance(r, RemoteTransmissionRequest):
        return False
    if a_rtr:
        return r.length == a.length
    return bytes(r.data) == bytes(a.data)


# 1. Encoding round trip, accept-all ----------------------------------------
print("-- accept-all (reset_filters)")
cm.reset_filters()
frames = (
    Message(0x123, b"\x01\x02"),
    Message(0x7FF, b""),
    Message(0x000, b"\xff" * 8),
    Message(0x1ABCDE12, b"\xde\xad\xbe\xef\x00\x11\x22\x33", extended=True),
    Message(0x1FFFFFFF, b"\x55", extended=True),
    Message(0x00000001, b"", extended=True),
    RemoteTransmissionRequest(0x321, 4),
    RemoteTransmissionRequest(0x12345, 2, extended=True),
)
for f in frames:
    r = roundtrip(f)
    check(desc(f), same(f, r), "-> " + desc(r))

# 2. Hardware filters ---------------------------------------------------------
print("-- hardware filters")
cm.configure_filters([Match(0x123), Match(0x1ABCDE12, extended=True)])
m = Message(0x123, b"\x01")
check("std match accepted", same(m, roundtrip(m)))
check("std non-match rejected", roundtrip(Message(0x124, b"\x01")) is None)
check("std id 0 rejected (free filters filled)", roundtrip(Message(0x000, b"")) is None)
m = Message(0x1ABCDE12, b"\x02", extended=True)
check("ext match accepted", same(m, roundtrip(m)))
check("ext non-match rejected",
      roundtrip(Message(0x1ABCDE13, b"", extended=True)) is None)

b.restart()                                  # filters must survive a restart
check("filters re-applied after restart()",
      roundtrip(Message(0x124, b"")) is None and same(m, roundtrip(m)))

cm.reset_filters()
m = Message(0x0ABCDEF, b"\x03", extended=True)
check("accept-all restored (ext frame)", same(m, roundtrip(m)))

# 3. Hardware overflow detection ----------------------------------------------
print("-- hardware overflow detection")
flush()
for i in range(3):                           # 3 frames into 2 RX buffers
    b.send(Message(0x100 + i, bytes([i])))
time.sleep_ms(5)
ovf = b.take_overflow()
check("overflow flagged (3 frames, 2 RX buffers)", ovf >= 1, "ovf=%d" % ovf)
flush()

# 4. CanManager drain -> ring -> processing -----------------------------------
print("-- CanManager drain + process")
got = []
cm.rx_callbacks = [got.append]
sent = [Message(0x200 + i, bytes([i])) for i in range(6)]
for msg in sent:
    b.send(msg)
    time.sleep_ms(1)
    cm._drain()
check("ring captured all frames", cm.ring.count == len(sent),
      "count=%d" % cm.ring.count)
asyncio.run(cm._process_ring())
check("callbacks got all frames in order",
      [x.id for x in got] == [x.id for x in sent],
      str([hex(x.id) for x in got]))
cm.rx_callbacks = []

# 5. Cost and allocation per call ---------------------------------------------
print("-- cost per call (expect ~0 bytes allocated)")


def bench(label, f, n=1000):
    gc.collect()
    m0 = gc.mem_free()
    t0 = time.ticks_us()
    for _ in range(n):
        f()
    dt = time.ticks_diff(time.ticks_us(), t0) / n
    print("      %-14s %6.1f us/call, %d bytes allocated" % (label, dt, m0 - gc.mem_free()))


bench("rx_pending", b.rx_pending)
bench("read_rx_raw", lambda: b.read_rx_raw(0, raw))
tx = Message(0x123, b"\x01\x02\x03\x04")
bench("send", lambda: b.send(tx))   # includes 'busy' returns once TX buffers fill
time.sleep_ms(5)
flush()

print("== %s (%d failure%s)" % ("OK" if not failures else "FAILED",
                                 failures, "" if failures == 1 else "s"))