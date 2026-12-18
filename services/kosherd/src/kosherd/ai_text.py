"""Text policy for generated output, with a retained streaming lookahead."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, final

from .content import HELP_CONTEXT, Scorer
from .language import Wordlist
from .textfold import fold

MAX_TEXT_CHARS: Final = 1_000_000
# A stream is checked once this much has arrived past the retained tail,
# not on every delta: nothing unchecked is released either way, and a
# check per three-word delta is most of what a long answer used to cost.
STEP: Final = 128
# Folded text kept from before the released point, for the patterns'
# look-behind.
CONTEXT: Final = 64


class OutputBlocked(ValueError):
    """Generated output cannot be released under the account's policy.

    `reason` is the short machine-readable word the activity log carries:
    "language", "content", "image" or "protocol".
    """

    def __init__(self, message: str, *, reason: str = "protocol") -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class TextPolicy:
    """The account's existing choices, applied to plain generated text.

    `language` is the account's language filter ("off", "substitute" or
    "block"); `tolerance` is the content level at which an answer is refused
    (None scores nothing).
    """

    language: str
    tolerance: str | None


@final
class TextFilter:
    """Share immutable policy and dictionaries across response-local buffers."""

    def __init__(self, policy: TextPolicy, dictionaries: tuple[Wordlist, Scorer]) -> None:
        self.policy = policy
        self.words, self.scorer = dictionaries
        # Listed disguises allow punctuation and spaces between letters.
        # Retain substantially more than the longest configured term.
        terms = (*self.words.replacements, *self.scorer.terms)
        self.lookahead = max(256, max(map(len, terms), default=0) * 8 + 64)

    def check(self, text: str, *, score: bool = True) -> str:
        """Judge the entire supplied context before returning any replacement.

        `score=False` leaves the content score to the caller: a stream
        scores its whole answer as it goes (TextStream), not piece by piece.
        """
        if len(text) > MAX_TEXT_CHARS:
            raise OutputBlocked("AI text exceeds the inspection limit")
        if self.policy.language == "block" and self.words.contains_any(text):
            raise OutputBlocked("AI output blocked by language policy", reason="language")
        if score and self.policy.tolerance is not None \
                and self.scorer.score(text).at_least(self.policy.tolerance):
            raise OutputBlocked("AI output blocked by content policy", reason="content")
        if self.policy.language == "substitute":
            return self.words.clean(text)[0]
        return text

    def withhold(self, text: str) -> str:
        """A snapshot with its unfinished tail held back, cut at a word boundary."""
        end = len(text) - self.lookahead
        if end <= 0:
            return ""
        boundary = text.rfind(" ", 0, end)
        return text[:boundary + 1] if boundary >= 0 else ""


@final
class TextStream:
    """Accumulate context and retain a tail before releasing checked text.

    State belongs to one output content block, never to a connection or user.
    Earlier released text cannot be recalled when later context changes a score.

    The work is in proportion to the answer's length. Checking the whole
    answer again on every delta, as this once did, made a 32,000-character
    answer cost over two minutes of the proxy's one thread, and every other
    request of that account waited behind it. Now the language list (and
    the `clean` given, pictures included) sees only the unreleased tail,
    and the content score is kept as running counts: each term is counted
    once, when the text around it can no longer change, which is the same
    count a single score of the whole answer gives.
    """

    def __init__(self, checker: TextFilter, clean: Callable[..., str] | None = None) -> None:
        self.checker = checker
        self.clean = clean or checker.check
        self._tail = ""                    # received and not yet released
        self._size = 0
        self._parts: list[str] = []       # released, as cleaned
        self._counts: dict[str, int] = {}  # content terms in the released text
        self._help = False                 # released text is about getting help
        self._context = ""                 # its last folded characters
        self._next = 0                     # where the next tally begins

    @property
    def released(self) -> str:
        return "".join(self._parts)

    def push(self, text: str) -> str:
        self._size += len(text)
        if self._size > MAX_TEXT_CHARS:
            raise OutputBlocked("AI text exceeds the inspection limit")
        self._tail += text
        if len(self._tail) < self.checker.lookahead + STEP:
            return ""
        return self._advance(final=False)

    def finish(self) -> str:
        return self._advance(final=True)

    def _cut(self, tail: str) -> int:
        """Where the tail may be released up to: after the last space or
        line break that leaves the lookahead behind it, or nowhere yet."""
        end = len(tail) - self.checker.lookahead
        if end <= 0:
            return 0
        return max(tail.rfind(" ", 0, end), tail.rfind("\n", 0, end), tail.rfind("\t", 0, end)) + 1

    def _advance(self, *, final: bool) -> str:
        tail = self._tail
        cut = len(tail) if final else self._cut(tail)
        # The language list: what is released has to read as it does with
        # what follows it, so a disguised word ("d a m n") that runs over
        # the cut waits until it is wholly on one side.
        whole = self.clean(tail, score=False)
        if final:
            cleaned = whole
        elif cut:
            cleaned = self.clean(tail[:cut], score=False)
            if cleaned + self.clean(tail[cut:], score=False) != whole:
                cut, cleaned = 0, ""
        else:
            cleaned = ""
        released, rest = fold(tail[:cut]), fold(tail[cut:])
        window = self._context + released + rest
        stop = len(self._context) + len(released)
        scorer = self.checker.scorer
        counts = dict(self._counts)
        after = scorer.tally(window, counts, self._next, stop)
        everything = dict(counts)
        scorer.tally(window, everything, after)
        found = HELP_CONTEXT.search(window)
        help_released = self._help or (found is not None and found.start() < stop)
        tolerance = self.checker.policy.tolerance
        if tolerance is not None and \
                scorer.verdict(everything, help_released or found is not None).at_least(tolerance):
            raise OutputBlocked("AI output blocked by content policy", reason="content")
        if cut:
            joined = self._context + released
            self._context = joined[-CONTEXT:]
            self._next = after - (len(joined) - len(self._context))
            self._counts, self._help = counts, help_released
            self._tail = tail[cut:]
            self._parts.append(cleaned)
        return cleaned
