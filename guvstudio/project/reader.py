"""Stream a local report as data. Never execute the JavaScript wrapper."""

import json
import re


def check(condition, message):
    if not condition:
        raise ValueError(message)


class StudyReader:
    """Use json.JSONDecoder for individual values, especially one frame at a time.

    Read one frame at a time. A caller chooses which values to retain.
    """

    def __init__(self, handle):
        self.handle = handle
        self.decoder = json.JSONDecoder()
        self.data = ""
        self.pos = 0
        self.eof = False
        self.refill()
        header = re.match(r"\s*window\.GUV_STUDY\s*=\s*", self.data)
        check(header, "无法识别 data/study.js")
        self.pos = header.end()

    def refill(self):
        rest = self.data[self.pos :]
        chunk = self.handle.read(max(2**22, len(rest)))
        self.data, self.pos, self.eof = rest + chunk, 0, not chunk

    def peek(self):
        while True:
            while self.pos < len(self.data) and self.data[self.pos].isspace():
                self.pos += 1
            if self.pos < len(self.data):
                return self.data[self.pos]
            if self.eof:
                return ""
            self.refill()

    def expect(self, char):
        check(self.peek() == char, f"data/study.js 缺少 {char}")
        self.pos += 1

    def value(self):
        self.peek()
        while True:
            try:
                v, end = self.decoder.raw_decode(self.data, self.pos)
            except json.JSONDecodeError:
                if self.eof:
                    raise
            else:
                # A number can straddle a chunk boundary, including the exponent.
                if self.eof or (end < len(self.data) and self.data[end] in ",:]} \r\n\t"):
                    self.pos = end
                    return v
            self.refill()

    def entries(self, opening, closing):
        self.expect(opening)
        if self.peek() != closing:
            while True:
                yield
                if self.peek() != ",":
                    break
                self.pos += 1
        self.expect(closing)

    def mapping(self, special, read_special):
        obj = {}
        for _ in self.entries("{", "}"):
            key = self.value()
            check(isinstance(key, str) and key not in obj, f"data/study.js 键无效或重复 · {key}")
            self.expect(":")
            obj[key] = read_special() if key == special else self.value()
        return obj

    def frame(self):
        return self.value()

    def read(self, visit_frame):
        def frames(i):
            return [
                visit_frame(i, ordinal, self.frame()) for ordinal, _ in enumerate(self.entries("[", "]"), 1)
            ]

        def fields():
            return [self.mapping("frames", lambda: frames(i)) for i, _ in enumerate(self.entries("[", "]"))]

        study = self.mapping("fields", fields)
        if self.peek() == ";":
            self.pos += 1
        check(not self.peek(), "data/study.js 结尾含有未识别的内容")
        return study
