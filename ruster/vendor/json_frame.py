"""Incremental framing for the bridge's one-JSON-object-at-a-time protocol."""
import re


_TOKENS = re.compile(rb'["{}\\]')


class ObjectFrame:
    """Find the outer closing brace without decoding partial JSON or UTF-8."""

    def __init__(self, limit, error):
        self.data = bytearray()
        self.limit = limit
        self.error = error
        self.depth = 0
        self.quoted = False
        self.escape = False

    def feed(self, chunk):
        if len(self.data) + len(chunk) > self.limit:
            raise ValueError(self.error)
        if not self.depth and chunk.lstrip() and not chunk.lstrip().startswith(b'{'):
            raise ValueError('MCP messages must be JSON objects')
        self.data.extend(chunk)
        # Backslashes can escape the first byte of the next socket read.
        start = int(self.escape)
        self.escape = False
        for token in _TOKENS.finditer(chunk, start):
            pos = token.start()
            if pos < start:
                continue
            char = chunk[pos]
            if char == 34:  # double quote
                self.quoted = not self.quoted
            elif self.quoted:
                if char == 92:  # backslash
                    start = pos + 2
                    self.escape = start > len(chunk)
            elif char == 123:  # {
                self.depth += 1
            elif char == 125:  # }
                self.depth -= 1
                if not self.depth:
                    return True  # json.loads validates the whole buffer once.
        return False
