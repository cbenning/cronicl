"""Markdown for bios and the intro: raw HTML is escaped, and an image loads only from the site's own media/ folder."""
from __future__ import annotations

import posixpath
from urllib.parse import quote, unquote, urlsplit

from markdown_it import MarkdownIt
from markdown_it.common.utils import escapeHtml

from ..core.media import ALLOWED, safe_relative


def _media_path(src: str | None) -> str | None:
    """The path inside media/ that an image names (`media/ada.jpg` is `ada.jpg`), or None for any other address.

    Anything else (another host, a path that leaves media/, a file that is not an image) is not shown, so the browser
    asks no other host and the site publishes nothing outside media/.
    """
    if not src or "\\" in src:
        return None
    parts = urlsplit(src)
    if parts.scheme or parts.netloc:
        return None
    path = posixpath.normpath(unquote(parts.path))
    if parts.path.startswith("/") or not path.startswith("media/"):
        return None
    inside = path[len("media/"):]
    return inside if safe_relative(inside) and inside.lower().endswith(ALLOWED) else None


def _render_image(self, tokens, idx, options, env) -> str:
    """An image from anywhere else (a tracking pixel, say) is written as its alt text: the site makes no external requests.

    `env["root"]` is the way from the page that shows the text up to the site root ("" for a page there).
    """
    token = tokens[idx]
    inside = _media_path(token.attrGet("src"))
    if inside is None:
        return escapeHtml(self.renderInlineAsText(token.children or [], options, env))
    token.attrSet("src", env.get("root", "") + "media/" + quote(inside))
    return self.image(tokens, idx, options, env)


_markdown = MarkdownIt("commonmark", {"html": False})
_markdown.add_render_rule("image", _render_image)


def render_markdown(text: str, root: str = "") -> str:
    """The HTML of `text` ("" when it is blank); `root` is the way from the page that shows it up to the site root."""
    return _markdown.render(text, {"root": root}) if text and text.strip() else ""


def images_in(text: str) -> set[str]:
    """The files in media/ that the images of `text` would load, as paths inside media/."""
    found = set()
    for block in _markdown.parse(text or ""):
        for token in block.children or []:
            if token.type == "image" and (path := _media_path(token.attrGet("src"))):
                found.add(path)
    return found
