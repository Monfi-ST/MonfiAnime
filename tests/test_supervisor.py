from app import supervisor
from app.__main__ import EXIT_PORT_BUSY


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def run(codes: list[int], lifetimes: list[float] | None = None) -> tuple[int, list[float], int]:
    clock = Clock()
    sleeps: list[float] = []
    lifetimes = lifetimes or [1.0] * len(codes)
    calls = iter(zip(codes, lifetimes, strict=True))
    spawned = 0

    def spawn() -> int:
        nonlocal spawned
        spawned += 1
        code, life = next(calls)
        clock.t += life
        return code

    result = supervisor.supervise(spawn=spawn, sleep=sleeps.append, clock=clock)
    return result, sleeps, spawned


def test_restarts_on_crash_with_backoff() -> None:
    result, sleeps, spawned = run([1, 1, 1, 0])
    assert result == 0
    assert spawned == 4
    assert sleeps == [5.0, 10.0, 20.0]


def test_backoff_capped_and_reset_after_stable_run() -> None:
    result, sleeps, _ = run([1] * 6 + [1, 0], [1.0] * 6 + [600.0, 1.0])
    assert sleeps[:6] == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0]
    assert sleeps[6] == 5.0
    assert result == 0


def test_port_busy_gives_up() -> None:
    result, sleeps, spawned = run([EXIT_PORT_BUSY] * 3)
    assert result == EXIT_PORT_BUSY
    assert spawned == 3
    assert sleeps == [supervisor.PORT_BUSY_WAIT] * 2


def test_port_busy_then_ok() -> None:
    result, _, spawned = run([EXIT_PORT_BUSY, 1, 0])
    assert result == 0
    assert spawned == 3
