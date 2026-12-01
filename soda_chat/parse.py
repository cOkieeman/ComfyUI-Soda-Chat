"""Parse an LLM reply written with an st-chatu8 style image preset."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

THINK_TAG = r"(?:thinking|think|[A-Za-z]*_think)"
_THINK_MARKER = re.compile(rf"<(?P<closing>/)?(?P<tag>{THINK_TAG})\s*>", re.IGNORECASE)
_IMAGE = re.compile(r"<image\s*>(?P<body>.*?)(?:</image\s*>|\Z)", re.DOTALL | re.IGNORECASE)
_THINK_OR_IMAGE = re.compile(rf"{_THINK_MARKER.pattern}|{_IMAGE.pattern}", re.DOTALL | re.IGNORECASE)
_IMAGES_WRAPPER = re.compile(r"</?images\s*>", re.IGNORECASE)
_SIZE = re.compile(r"(\d{2,5})\s*[xX×*＊]\s*(\d{2,5})")
_BLANK_RUNS = re.compile(r"\n[ \t]*(?:\n[ \t]*){2,}")
MIN_SIDE, MAX_SIDE, SIDE_STEP = 256, 4096, 8


def _field(body: str, tags: str) -> str | None:
    pattern = rf"<(?P<tag>{tags})\s*>(?P<value>.*?)(?:</(?P=tag)\s*>|\Z)"
    match = re.search(pattern, body, re.DOTALL | re.IGNORECASE)
    return match["value"].strip() if match else None


def parse_size(raw: str | None) -> tuple[dict[str, int] | None, str | None]:
    if not raw:
        return None, None
    match = _SIZE.search(raw)
    if not match:
        return None, f"尺寸「{raw}」看不懂，未采用"
    width, height = int(match[1]), int(match[2])
    for side in (width, height):
        if not MIN_SIDE <= side <= MAX_SIDE or side % SIDE_STEP:
            return None, f"尺寸 {width}x{height} 需在 {MIN_SIDE}–{MAX_SIDE} 之间且是 8 的倍数，未采用"
    return {"width": width, "height": height}, None


def _thought_end(text: str, opening: re.Match[str]) -> tuple[int, int]:
    """Find the matching close, including when a draft quotes its own reasoning tags."""
    tag = opening["tag"].lower()
    depth = 1
    for marker in _THINK_MARKER.finditer(text, opening.end()):
        if marker["tag"].lower() == tag:
            depth += -1 if marker["closing"] else 1
            if depth == 0:
                return marker.span()
    return len(text), len(text)


def _thinking_spans(text: str, marker: re.Pattern[str]) -> Iterator[tuple[int, int, str]]:
    cursor = 0
    seen_thought = False
    while match := marker.search(text, cursor):
        cursor = match.end()
        if not match["tag"]:
            continue
        if not match["closing"]:
            body_end, cursor = _thought_end(text, match)
            yield match.start(), cursor, text[match.end() : body_end].strip()
        elif not seen_thought:
            # Some models omit the opening think tag.
            yield 0, cursor, text[:match.start()].strip()
        seen_thought = True


def strip_thinking(text: str, *, keep_image_fields: bool = False) -> tuple[str, list[str]]:
    """Separate reasoning; card parsing keeps per-image fields, while history drops them."""
    content: list[str] = []
    thoughts: list[str] = []
    cursor = 0
    marker = _THINK_OR_IMAGE if keep_image_fields else _THINK_MARKER
    for start, end, thought in _thinking_spans(text, marker):
        content.append(text[cursor:start])
        cursor = end
        if thought:
            thoughts.append(thought)
    content.append(text[cursor:])
    return "".join(content), thoughts


def parse_reply(text: str, *, finished: bool = True) -> dict[str, Any]:
    text, thoughts = strip_thinking(text, keep_image_fields=True)
    warnings: list[str] = []
    images: list[dict[str, Any]] = []
    image_spans: list[tuple[int, int]] = []
    for match in _IMAGE.finditer(text):
        body = match["body"]
        closed = bool(re.search(r"</image\s*>\s*$", match.group(0), re.IGNORECASE))
        image_spans.append(match.span())
        size, size_warning = parse_size(_field(body, "size"))
        item_warnings = [size_warning] if size_warning else []
        prompt = _field(body, "prompts|prompt")
        if prompt is None:
            item_warnings.append("这张图没有 <prompts> 内容")
        prompt_closed = re.search(r"</prompts?\s*>", body, re.IGNORECASE)
        incomplete = not closed or (prompt is not None and not prompt_closed)
        if incomplete and finished:
            item_warnings.append("回复被截断，这张图可能不完整")
        images.append(
            {
                "index": len(images),
                "title": _field(body, "title_styled|title") or "",
                "mount": _field(body, "regex") or "",
                "think": _field(body, THINK_TAG) or "",
                "size": size,
                "size_raw": _field(body, "size") or "",
                "prompt": prompt or "",
                "incomplete": incomplete,
                "warnings": item_warnings,
            }
        )
    rest = text
    for start, end in reversed(image_spans):
        rest = rest[:start] + rest[end:]
    rest = _IMAGES_WRAPPER.sub("", rest)
    return {
        "text": _BLANK_RUNS.sub("\n\n", rest).strip(),
        "thinking": thoughts,
        "images": images,
        "warnings": warnings,
    }


def history_text(reply: str) -> str:
    """Assistant reply as context for later turns: thinking removed, image blocks kept."""
    text, _ = strip_thinking(reply, keep_image_fields=True)
    text = _IMAGE.sub(lambda card: strip_thinking(card[0])[0], text)
    return _BLANK_RUNS.sub("\n\n", text).strip()


def hide_legacy_drafts(reply: str, parsed: dict[str, Any]) -> None:
    """Project old parse snapshots without changing saved card contents or editing indices."""
    images = parsed.get("images")
    if not isinstance(images, list) or not images:
        return
    legacy = list(_IMAGE.finditer(reply))
    if len(legacy) != len(images):
        return
    spans = list(_thinking_spans(reply, _THINK_OR_IMAGE))
    hidden = {
        index
        for index, match in enumerate(legacy)
        if any(start <= match.start() and match.end() <= end for start, end, _ in spans)
    }
    if not hidden:
        return
    # Require the legacy parser's original order, indices and raw fields before hiding a card.
    for index, (match, image) in enumerate(zip(legacy, images, strict=True)):
        original = _field(match["body"], "prompts|prompt") or ""
        if not isinstance(image, dict) or image.get("index") != index or image.get("prompt_raw") != original:
            return
    kept = [image for index, image in enumerate(images) if index not in hidden]
    fresh = parse_reply(reply)
    if len(kept) == len(fresh["images"]):
        parsed.update(images=kept, text=fresh["text"], thinking=fresh["thinking"])
