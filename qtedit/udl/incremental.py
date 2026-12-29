"""Colouring a UDL document (PHP, templates, ...) after an edit without
running the lexer over all of it: the run starts at the last line start
above the edit whose lexer state was kept, and stops at the first line
start past the edit where the state is the one the previous run had
there; the spans after it are the previous ones, moved by the edit."""
from bisect import bisect_left, bisect_right


class UdlColoring:
    """The spans and line-start states of a document's last run."""

    def __init__(self, spans, checkpoints, text_length):
        self.spans = spans
        self.checkpoints = checkpoints
        self.positions = sorted(checkpoints)
        self.text_length = text_length

    @classmethod
    def full(cls, interpreter, text):
        checkpoints = {}
        spans = interpreter.colorize(text, checkpoints)
        return cls(spans, checkpoints, len(text))

    def recolor(self, interpreter, text, position, removed, inserted):
        """After `removed` characters at `position` were replaced by
        `inserted` ones (text is the new document). Returns (start, end):
        the characters whose spans were made again; the coloring then
        describes the new text."""
        delta = inserted - removed
        line_start = text.rfind("\n", 0, position) + 1
        index = bisect_right(self.positions, line_start) - 1
        if index < 0:
            new = UdlColoring.full(interpreter, text)
            self.__dict__.update(new.__dict__)
            return 0, len(text)
        start = self.positions[index]
        state = self.checkpoints[start]
        starts = [span[0] for span in self.spans]
        split = bisect_left(starts, start - state[-1])
        prior = self.spans[:split]
        old_checkpoints = self.checkpoints
        new_checkpoints = {}

        def until(pos, snapshot):
            return old_checkpoints.get(pos - delta) == snapshot

        new_spans, stop = interpreter.colorize_from(text, start, state, prior, new_checkpoints, until,
                                                    position + inserted)
        if stop is None:
            tail = []
            tail_checkpoints = {}
            end = len(text)
        else:
            old_stop = stop - delta
            first = bisect_left(starts, old_stop - old_checkpoints[old_stop][-1])
            tail = [(s + delta, e + delta, style) for s, e, style in self.spans[first:]]
            tail_checkpoints = {pos + delta: snapshot for pos, snapshot in old_checkpoints.items() if pos >= old_stop}
            end = stop
        checkpoints = {pos: snapshot for pos, snapshot in old_checkpoints.items() if pos < start}
        start -= state[-1]
        checkpoints.update(new_checkpoints)
        checkpoints.update(tail_checkpoints)
        self.spans = prior + new_spans + tail
        self.checkpoints = checkpoints
        self.positions = sorted(checkpoints)
        self.text_length = len(text)
        return start, end
