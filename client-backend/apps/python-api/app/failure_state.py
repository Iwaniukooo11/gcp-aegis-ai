import time


class PythonFailureState:
    """In-memory manual failure windows for controlled demo scenarios."""

    def __init__(self, now_fn=time.time) -> None:
        self._now_fn = now_fn
        self._checkout_calculation_bug_until = 0.0

    def enable_checkout_calculation_bug(self, seconds: int) -> float:
        expires_at = self._now_fn() + seconds
        self._checkout_calculation_bug_until = expires_at
        return expires_at

    def checkout_calculation_bug_active(self) -> bool:
        return self._now_fn() < self._checkout_calculation_bug_until

    def checkout_calculation_bug_expires_at(self) -> float | None:
        if not self.checkout_calculation_bug_active():
            return None
        return self._checkout_calculation_bug_until

    def reset(self) -> None:
        self._checkout_calculation_bug_until = 0.0
