from rich.console import Console, ConsoleOptions, RenderableType, RenderResult
from rich.segment import Segment

INDENT = 2
MAX_WIDTH = 100


class Block:
    def __init__(self, content: RenderableType):
        self.content = content

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        width = max(1, min(options.max_width, MAX_WIDTH) - INDENT)
        for line in console.render_lines(self.content, options.update(width=width, height=None), pad=False):
            while line and not line[-1].text.strip():
                line.pop()
            if line:
                yield Segment(" " * INDENT)
                yield from line[:-1]
                yield Segment(line[-1].text.rstrip(), line[-1].style)
            yield Segment.line()
