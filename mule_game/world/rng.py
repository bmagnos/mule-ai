"""The original's random-number generator.

M.U.L.E. uses one additive lagged-Fibonacci generator for everything: a table
of 55 bytes and two positions in it, 23 apart, that walk down the table
(wrapping from the bottom to the top). Each step adds the byte at the first
position into the byte at the second, and that sum is the new random byte.
`below(n)` scales a byte to 0..n-1 by taking the high byte of byte * n.

Where the seed comes from
-------------------------
The table is filled once at power-on: starting from $36, each entry (from the
top) is the previous value + $15 + the carry of the previous addition.
Straight after that the console waits for the picture chip twice, stepping
the generator while it waits; on a standard power-on that is 318 steps
(measured in the Mesen recording). From then on the title screen steps the
generator once per frame until a button is pressed, and the menus draw from it
too, so what really seeds a game is *how long the players take on the title
and setup screens*. `Random.power_on()` gives the state right after the boot
wait; the title scene should call `next_byte()` once per frame as the original
does, and everything else draws in the original's order.
"""
from __future__ import annotations

TABLE_SIZE = 55
FIRST_START = 23        # starting position of the "lag" index
SECOND_START = 54       # starting position of the index that is written
BOOT_WAIT_STEPS = 318   # steps taken while the console waits for the picture chip


JUMP_MIN_STEPS = 2000   # skips this long jump whole sweeps (Random._jump)
_powers: list | None = None


def _sweep_powers() -> list | None:
    """[M, M^2, M^4, ...] (numpy, modulo 256; grown as needed) for M the table's
    change over one sweep of 55 steps from positions 23 / 54: new table =
    M @ old table. None without numpy (the steps are then taken one by one)."""
    global _powers
    if _powers is None:
        try:
            import numpy as np
        except ImportError:
            _powers = []
            return None
        rows = np.eye(TABLE_SIZE, dtype=np.int64)      # row i: entry i as a sum of the old entries
        first, second = FIRST_START, SECOND_START
        for _ in range(TABLE_SIZE):
            first = TABLE_SIZE - 1 if first == 0 else first - 1
            second = TABLE_SIZE - 1 if second == 0 else second - 1
            rows[second] = (rows[second] + rows[first]) % 256
        _powers = [rows]
    return _powers or None


class Random:
    """The 55-byte lagged-Fibonacci generator of the original."""

    def __init__(self, table: list[int] | None = None, first: int = FIRST_START,
                 second: int = SECOND_START):
        if table is None:
            table = self.initial_table()
        if len(table) != TABLE_SIZE:
            raise ValueError("the table holds 55 bytes")
        self.table = [b & 0xFF for b in table]
        self.first = first
        self.second = second
        self.draws = 0          # bytes drawn so far (for debugging / comparisons)

    @staticmethod
    def initial_table(carry: int = 0) -> list[int]:
        """The table as power-on fills it: from the top, $36 + $15 + carry each entry.
        The carry is whatever the processor's carry flag held (0 at power-on)."""
        table = [0] * TABLE_SIZE
        value = 0x36
        for i in range(TABLE_SIZE - 1, -1, -1):
            value += 0x15 + carry
            carry = value >> 8
            value &= 0xFF
            table[i] = value
        return table

    @classmethod
    def power_on(cls) -> "Random":
        """The generator as it is when the title screen starts (after the boot wait)."""
        rng = cls()
        rng.skip(BOOT_WAIT_STEPS)
        rng.draws = 0
        return rng

    def skip(self, steps: int) -> None:
        """Step the generator `steps` times, throwing the bytes away (next_byte's
        steps, on local variables; a long skip - a simulated game's seed is
        seed x 37 steps - jumps whole sweeps of the table at once, the same
        bytes: see ``_jump``)."""
        if steps >= JUMP_MIN_STEPS and self._jump(steps):
            return
        self._step(steps)

    def _step(self, steps: int) -> None:
        table, first, second = self.table, self.first, self.second
        last = TABLE_SIZE - 1
        for _ in range(steps):
            first = last if first == 0 else first - 1
            second = last if second == 0 else second - 1
            table[second] = (table[second] + table[first]) & 0xFF
        self.first, self.second = first, second
        self.draws += max(0, steps)

    def _jump(self, steps: int) -> bool:
        """``skip`` by whole sweeps: 55 steps bring both positions back where
        they were and add bytes of the table into others, a linear map of the
        table modulo 256 (a 55 x 55 matrix, the same for every sweep that
        starts with the first position at 23); n sweeps are that matrix to the
        n-th power, by squaring. False (nothing done) without numpy or with
        positions not 31 apart."""
        powers = _sweep_powers()
        if powers is None or (self.second - self.first) % TABLE_SIZE != SECOND_START - FIRST_START:
            return False
        import numpy as np
        lead = (self.first - FIRST_START) % TABLE_SIZE      # steps until the first position is at 23
        self._step(lead)
        sweeps, rest = divmod(steps - lead, TABLE_SIZE)
        table = np.array(self.table, dtype=np.int64)
        k = 0
        left = sweeps
        while left:
            if k == len(powers):
                powers.append(powers[-1] @ powers[-1] % 256)
            if left & 1:
                table = powers[k] @ table % 256
            left >>= 1
            k += 1
        self.table[:] = table.tolist()
        self.draws += sweeps * TABLE_SIZE
        self._step(rest)
        return True

    def next_byte(self) -> int:
        """The next random byte, 0..255."""
        self.first = TABLE_SIZE - 1 if self.first == 0 else self.first - 1
        self.second = TABLE_SIZE - 1 if self.second == 0 else self.second - 1
        value = (self.table[self.second] + self.table[self.first]) & 0xFF
        self.table[self.second] = value
        self.draws += 1
        return value

    def below(self, n: int) -> int:
        """A random number 0..n-1 (n is 0..255; 0 gives 0 but still uses a byte)."""
        return (self.next_byte() * (n & 0xFF)) >> 8

    def spread(self, base: int, width: int) -> int:
        """`base` plus a bell-shaped random offset, as production and prices use it.

        Width 0 returns `base` and draws nothing. Otherwise twelve random bytes
        are summed and centred (minus 1530), the sum is scaled by width/2 and
        rounded to a whole unit (a remainder above 128/256 rounds up). The result
        is a signed byte, so callers treat values of 128 and more as negative.
        """
        if width == 0:
            return base
        total = sum(self.next_byte() for _ in range(12)) - 0x5FA
        total &= 0xFFFF
        if width != 2:
            # times width, then halved keeping the sign (16-bit, as the original)
            total = (total * width) & 0xFFFF
            total = (total >> 1) | (total & 0x8000)
        high, low = total >> 8, total & 0xFF
        if low >= 0x81:
            high += 1
        return (high + base) & 0xFF

    # ---- state, for saving and for comparisons with the original
    def state(self) -> tuple[int, int, tuple[int, ...]]:
        return self.first, self.second, tuple(self.table)

    def copy(self) -> "Random":
        other = Random(list(self.table), self.first, self.second)
        other.draws = self.draws
        return other


def signed_byte(value: int) -> int:
    """A byte read as -128..127."""
    value &= 0xFF
    return value - 256 if value & 0x80 else value
