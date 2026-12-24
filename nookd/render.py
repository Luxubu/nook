"""Syntax highlighting and README rendering. Repo content is untrusted, so HTML is always cleaned."""
import nh3
from markdown_it import MarkdownIt
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name, get_lexer_for_filename
from pygments.lexers.special import TextLexer
from pygments.util import ClassNotFound

MAX = 512 * 1024
_fmt = HtmlFormatter(nowrap=True, classprefix="y-")  # the prefix keeps these apart from page styles


def code_lines(name, text):
    try:
        lexer = get_lexer_for_filename(name, stripnl=False, ensurenl=False)
    except ClassNotFound:
        lexer = TextLexer(stripnl=False, ensurenl=False)
    if len(text) > MAX // 2:
        lexer = TextLexer(stripnl=False, ensurenl=False)
    lines = highlight(text, lexer, _fmt).split("\n")
    while len(lines) > 1 and lines[-1] == "":
        lines.pop()
    return lines


def _fence(code, lang, _attrs):
    try:
        return highlight(code, get_lexer_by_name(lang), _fmt) if lang else ""
    except ClassNotFound:
        return ""


_md = MarkdownIt("commonmark", {"html": True, "highlight": _fence}).enable(["table", "strikethrough"])
_attrs = {k: set(v) for k, v in nh3.ALLOWED_ATTRIBUTES.items()}
for tag in ("span", "code", "pre"):
    _attrs.setdefault(tag, set()).add("class")
_attrs.setdefault("img", set()).update({"src", "alt", "title", "width", "height"})


def _keep(_tag, attr, value):
    """A README may use syntax colours, but not Nook's own styles (it could imitate the interface)."""
    return value if attr != "class" or all(c.startswith("y-") for c in value.split()) else None


def markdown(text):
    return nh3.clean(_md.render(text[:MAX]), attributes=_attrs, attribute_filter=_keep, link_rel="noopener noreferrer",
                     url_schemes={"http", "https", "mailto"})
