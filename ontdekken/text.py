"""Turning HTML into plain text and links, with the standard library only."""

import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin

SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "form"}
BLOCK = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "tr", "section", "article", "ul", "ol"}


class _Parser(HTMLParser):
    def __init__(self, base_url=""):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.parts = []
        self.links = []
        self.skip = 0
        self.href = None
        self.link_text = []

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.skip += 1
        elif tag in BLOCK:
            self.parts.append("\n")
        if tag == "a":
            href = dict(attrs).get("href")
            self.href = urljoin(self.base_url, href) if href else None
            self.link_text = []

    def handle_endtag(self, tag):
        if tag in SKIP and self.skip:
            self.skip -= 1
        elif tag in BLOCK:
            self.parts.append("\n")
        if tag == "a" and self.href:
            self.links.append((urldefrag(self.href)[0], clean(" ".join(self.link_text))))
            self.href = None

    def handle_data(self, data):
        if self.href is not None:
            self.link_text.append(data)
        if not self.skip:
            self.parts.append(data)


def clean(text):
    return re.sub(r"\s+", " ", unescape(text or "")).strip()


def html_to_text(html, limit=8000):
    parser = _Parser()
    parser.feed(html or "")
    text = "".join(parser.parts)
    lines = [clean(line) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)[:limit]


def links(html, base_url):
    parser = _Parser(base_url)
    parser.feed(html or "")
    return parser.links
