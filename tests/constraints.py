"""Constraints for core tests: a script of tokens, and one that fails on a chosen call."""

from tests.plans import only

from ullm.runner.base import ConstraintFailed, Mask


class Script:
    """Allows exactly ``tokens`` in order, then only ``end``. Counts its calls."""

    def __init__(self, vocab_size: int, tokens: tuple[int, ...], end: int) -> None:
        self._vocab = vocab_size
        self._tokens = tokens
        self._end = end
        self.accepted: list[int] = []
        self.calls = 0

    def _next(self) -> int:
        n = len(self.accepted)
        return self._tokens[n] if n < len(self._tokens) else self._end

    def allowed(self) -> Mask:
        self.calls += 1
        return only(self._vocab, self._next())

    def accept(self, token: int) -> None:
        self.calls += 1
        if token != self._next():
            raise ConstraintFailed(f"{token} is not {self._next()}")
        self.accepted.append(token)


class FailsOnCall(Script):
    """A script whose ``n``th call, counting from 1, raises."""

    def __init__(self, vocab_size: int, tokens: tuple[int, ...], end: int, n: int) -> None:
        super().__init__(vocab_size, tokens, end)
        self._fail_at = n

    def allowed(self) -> Mask:
        self._maybe_fail()
        return super().allowed()

    def accept(self, token: int) -> None:
        self._maybe_fail()
        super().accept(token)

    def _maybe_fail(self) -> None:
        if self.calls + 1 == self._fail_at:
            self.calls += 1
            raise ConstraintFailed("the grammar gave up")
