"""Minimal PDF writer: text, rectangles and lines in the built-in Helvetica fonts. Pure Python."""
W, H = 595.28, 841.89

# Helvetica advance widths for ASCII 32..126 (1/1000 em)
_W = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
      556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
      1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
      667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
      333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
      556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]


def text_width(s, size, bold=False):
    t = sum(_W[ord(c) - 32] if 32 <= ord(c) <= 126 else 556 for c in str(s))
    return t * size / 1000 * (1.07 if bold else 1.0)      # bold widths are approximated


def wrap(s, size, maxw, bold=False):
    lines, cur = [], ""
    for w in str(s).split():
        t = (cur + " " + w).strip()
        if not cur or text_width(t, size, bold) <= maxw:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [""]


def _esc(s):
    return str(s).encode("cp1252", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class Pdf:
    """y values are measured from the top of the page, in points."""

    def __init__(self, title="Report"):
        self.title = title
        self.pages = []
        self.new_page()

    def new_page(self):
        self.cur = []
        self.pages.append(self.cur)

    @staticmethod
    def _rgb(c):
        return "%.3f %.3f %.3f" % (c[0] / 255, c[1] / 255, c[2] / 255)

    def text(self, x, y, s, size=10, bold=False, color=(0, 0, 0), align="l"):
        w = text_width(s, size, bold)
        if align == "r":
            x -= w
        elif align == "c":
            x -= w / 2
        head = "BT /%s %.2f Tf %s rg %.2f %.2f Td (" % ("F2" if bold else "F1", size, self._rgb(color), x, H - y)
        self.cur.append(head.encode() + _esc(s) + b") Tj ET")

    def rect(self, x, y, w, h, fill=None, stroke=None, lw=0.6):
        parts = []
        if fill:
            parts.append(self._rgb(fill) + " rg")
        if stroke:
            parts.append("%s RG %.2f w" % (self._rgb(stroke), lw))
        op = "B" if fill and stroke else ("f" if fill else "S")
        parts.append("%.2f %.2f %.2f %.2f re %s" % (x, H - y - h, w, h, op))
        self.cur.append(" ".join(parts).encode())

    def line(self, x1, y1, x2, y2, color=(0, 0, 0), lw=0.6):
        self.cur.append(("%s RG %.2f w %.2f %.2f m %.2f %.2f l S"
                         % (self._rgb(color), lw, x1, H - y1, x2, H - y2)).encode())

    def output(self):
        n = len(self.pages)
        kids = " ".join("%d 0 R" % (6 + 2 * i) for i in range(n))
        objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
                ("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, n)).encode(),
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
        for i, ops in enumerate(self.pages):
            data = b"\n".join(ops)
            objs.append(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
            objs.append(("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] "
                         "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>"
                         % (W, H, 5 + 2 * i)).encode())
        objs.append(b"<< /Title (" + _esc(self.title) + b") /Producer (Vector-Borne Disease Watch) >>")
        out, offs = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
        for i, body in enumerate(objs, 1):
            offs.append(len(out))
            out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
        x = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        for o in offs:
            out += b"%010d 00000 n \n" % o
        out += b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
            len(objs) + 1, len(objs), x)
        return bytes(out)