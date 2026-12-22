"""How a task says no: the reason and the way out on stderr, exit code 1, and no traceback.

A precondition the caller can fix (the wrong branch, a dirty tree, a tag that exists) is an answer,
not a crash. Raised as a plain `ValueError` it ended in a dozen frames of invoke with the one useful
sentence last, which reads as a bug in the task. invoke prints an `Exit`'s message and nothing else.

`Refusal` is a `ValueError` as well, so code that reads one of these functions and catches the
refusal (`semver`, `doctor`, `tags`) is untouched, and so is a consumer's.

A plain `ValueError` is left for what only a programmer can fix, where the traceback is the point.
`tests/unit/test_source_conventions.py` holds the list of those."""

from invoke import Exit


class Refusal(Exit, ValueError):
    """A task will not go on, and `reason` says why and what makes it succeed."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason, code=1)
