"""Preallocated ring of raw MCP2515 RX buffer images. No allocation after init."""
from array import array

RAW_LEN = 13  # SIDH SIDL EID8 EID0 DLC D0..D7 (READ RX instruction order)

# see https://docs.micropython.org/en/latest/reference/speed_python.html#memoryviews
class RxRing:
    def __init__(self, n=32):
        self.n = n
        self._buf = bytearray(n * 16)
        mv = memoryview(self._buf)
        self.slots = [mv[i * 16:i * 16 + RAW_LEN] for i in range(n)]
        self._scratch = memoryview(bytearray(RAW_LEN))  # sink when full
        self.t_rx = array("i", [0] * n)
        self.head = 0
        self.tail = 0
        self.count = 0
        self.dropped = 0

    def write_slot(self):
        """Buffer to read the next frame into (scratch if full, counted as drop)."""
        if self.count == self.n:
            self.dropped += 1
            return self._scratch
        return self.slots[self.head]

    def commit(self, t):
        if self.count == self.n:
            return                      # went to scratch
        self.t_rx[self.head] = t
        self.head = (self.head + 1) % self.n
        self.count += 1

    def pop(self):
        self.tail = (self.tail + 1) % self.n
        self.count -= 1