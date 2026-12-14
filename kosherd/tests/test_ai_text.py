"""Generated text is inspected across provider delta boundaries."""

import pytest
from kosherd.ai_text import OutputBlocked, TextFilter, TextPolicy, TextStream
from kosherd.content import Scorer
from kosherd.language import Wordlist


def checker(mode: str = "substitute") -> TextFilter:
    return TextFilter(TextPolicy(mode, "nsfw"), (
        Wordlist({"damn": "darn"}),
        Scorer({"restricted": ("nsfw", 30), "content": ("nsfw", 30)}),
    ))


def test_substitutes_word_split_across_events() -> None:
    # Given a provider that splits a listed word across deltas.
    stream = TextStream(checker())
    # When the deltas arrive and the content block ends.
    result = stream.push("a da") + stream.push("mn shame") + stream.finish()
    # Then no original spelling reaches the consumer.
    assert result == "a darn shame"


def test_blocks_content_split_across_events() -> None:
    # Given a content term split across provider events.
    stream = TextStream(checker())
    assert stream.push("restr") == ""
    # When enough text arrives to identify it, nothing is released, and the
    # answer is refused before any of it could be.
    assert stream.push("icted content") == ""
    with pytest.raises(OutputBlocked):
        stream.finish()


def test_releases_checked_text_before_end_of_answer() -> None:
    # Given an answer longer than the inspection tail.
    stream = TextStream(checker())
    text = "A useful answer. " * 100
    # When the first portion arrives.
    early = stream.push(text)
    # Then content streams before EOF and reconstructs without duplication.
    assert early
    assert early + stream.finish() == text


def test_block_mode_never_substitutes() -> None:
    # Given an account whose language policy is block.
    stream = TextStream(checker("block"))
    # When a listed word arrives, then no replacement is released.
    assert stream.push("damn") == ""
    with pytest.raises(OutputBlocked):
        stream.finish()


def test_output_blocks_have_independent_context() -> None:
    # Given two responses being generated concurrently.
    first, second = TextStream(checker()), TextStream(checker())
    # When their deltas interleave.
    first.push("da")
    second.push("mn")
    # Then they cannot combine into a different user's listed word.
    assert first.finish() == "da"
    assert second.finish() == "mn"


def _deltas(text: str, size: int):
    return [text[i:i + size] for i in range(0, len(text), size)]


def _streamed(check: TextFilter, text: str, size: int) -> str:
    stream = TextStream(check)
    out = "".join(stream.push(d) for d in _deltas(text, size))
    return out + stream.finish()


def test_a_long_answer_is_refused_in_the_middle_as_a_whole_answer_would_be() -> None:
    # Given two content terms far apart in a long answer: neither convicts
    # alone (one witness), together they do.
    text = "plain words here. " * 200 + "restricted " + "more plain words. " * 200 + "content " + "end. " * 100
    # When it streams, then it is refused, and the text before the second
    # term may have been released but not the second term.
    stream = TextStream(checker())
    released = ""
    with pytest.raises(OutputBlocked):
        for delta in _deltas(text, 7):
            released += stream.push(delta)
        stream.finish()
    assert "content" not in released


def test_streaming_counts_each_term_once() -> None:
    # Given the same term over and over: one witness, never a refusal, as a
    # single score of the whole text says.
    text = ("restricted, " + "filler words go here. " * 20) * 30
    check = checker()
    assert check.check(text) == text
    # When it streams in deltas of any size, then it is released whole.
    for size in (1, 5, 64, 1000):
        assert _streamed(check, text, size) == text


def test_streaming_agrees_with_checking_the_whole_answer() -> None:
    import random
    rng = random.Random(7)
    vocabulary = ["plain", "words", "and", "more", "restricted", "content", "damn", "d a m n",
                  "help", "recovery", "\n", "the", "of"]
    check = checker()
    for _ in range(200):
        text = " ".join(rng.choice(vocabulary) for _ in range(rng.randrange(10, 400)))
        try:
            whole = check.check(text)
        except OutputBlocked:
            whole = None
        for size in (1, 3, 17):
            try:
                streamed = _streamed(check, text, size)
            except OutputBlocked:
                streamed = None
            assert streamed == whole, (text, size)
