from __future__ import annotations

import pytest

from soda_chat.parse import history_text, parse_reply, parse_size, strip_thinking

REPLY = """<thinking>
先想一想构图。
</thinking>
这一版走雨夜氛围。
<images>
<image>
<regex>她撑着伞</regex>
<title_styled>雨夜车站</title_styled>
<scene_think>车站、雨、路灯</scene_think>
<size>832x1216</size>
<prompts>
[Tags]
1girl, solo, umbrella, rain

[Concept]
A woman waits at a station in the rain.
</prompts>
</image>
<image>
<title_styled>第二张</title_styled>
<size>1216 × 832</size>
<prompts>
[Tags]
city, night
</prompts>
</image>
</images>"""


def test_parse_reply_splits_thinking_text_and_images() -> None:
    parsed = parse_reply(REPLY)
    assert parsed["thinking"] == ["先想一想构图。"]
    assert parsed["text"] == "这一版走雨夜氛围。"
    first, second = parsed["images"]
    assert first["title"] == "雨夜车站"
    assert first["mount"] == "她撑着伞"
    assert first["think"] == "车站、雨、路灯"
    assert first["size"] == {"width": 832, "height": 1216}
    assert first["prompt"].startswith("[Tags]\n1girl, solo")
    assert first["prompt"].endswith("in the rain.")
    assert first["incomplete"] is False
    assert second["size"] == {"width": 1216, "height": 832}
    assert second["warnings"] == []


def test_truncated_image_is_flagged() -> None:
    parsed = parse_reply("<images><image><size>832x1216</size><prompts>[Tags]\n1girl, solo")
    image = parsed["images"][0]
    assert image["incomplete"] is True
    assert image["prompt"] == "[Tags]\n1girl, solo"
    assert any("截断" in w for w in image["warnings"])
    streaming = parse_reply("<image><prompts>[Tags]", finished=False)
    assert streaming["images"][0]["warnings"] == []


def test_image_drafts_in_thinking_are_not_cards() -> None:
    draft = "<image><prompts>draft</prompts></image>"
    thinking = f"consider {draft} and <think>an alternative</think> then {draft}"
    final = "<image><scene_think>framing</scene_think><prompts>final</prompts></image>"
    parsed = parse_reply(f"Before.<think>{thinking}</think>After.{final}Done.")
    assert parsed["text"] == "Before.After.Done."
    assert parsed["thinking"] == [thinking]
    assert [(card["prompt"], card["think"]) for card in parsed["images"]] == [("final", "framing")]


@pytest.mark.parametrize("finished", [True, False])
def test_unclosed_thinking_keeps_draft_images_hidden(*, finished: bool) -> None:
    draft = "<image><prompts>draft</prompts></image>"
    parsed = parse_reply(f"Intro.<thinking>{draft}", finished=finished)
    assert parsed["text"] == "Intro."
    assert parsed["thinking"] == [draft]
    assert parsed["images"] == []


def test_orphan_think_close_hides_only_the_prefix() -> None:
    draft = "<image><scene_think>framing</scene_think><prompts>discarded</prompts></image>"
    final = "<image><prompts>final</prompts></image>"
    parsed = parse_reply(f"{draft}</think>Answer.{final}")
    assert parsed["text"] == "Answer."
    assert parsed["thinking"] == [draft]
    assert [card["prompt"] for card in parsed["images"]] == ["final"]
    assert history_text(f"{draft}</think>Answer.{final}") == f"Answer.{final}"


def test_image_without_prompts_and_plain_chat() -> None:
    parsed = parse_reply("你想要什么风格？\n<image><size>800x600</size></image>")
    assert parsed["text"] == "你想要什么风格？"
    assert any("prompts" in w for w in parsed["images"][0]["warnings"])
    assert parse_reply("只是聊天")["images"] == []


@pytest.mark.parametrize(
    ("raw", "size", "warned"),
    [
        ("832x1216", {"width": 832, "height": 1216}, False),
        ("1024*1024", {"width": 1024, "height": 1024}, False),
        ("尺寸 768X1344 推荐", {"width": 768, "height": 1344}, False),
        ("830x1216", None, True),
        ("100x100", None, True),
        ("竖幅", None, True),
        ("", None, False),
    ],
)
def test_parse_size(raw: str, size: dict | None, *, warned: bool) -> None:
    result, warning = parse_size(raw)
    assert result == size
    assert bool(warning) is warned


def test_strip_thinking_variants() -> None:
    assert strip_thinking("前面的思考</thinking>正文") == ("正文", ["前面的思考"])
    assert strip_thinking("<Tag_think>a</Tag_think>b") == ("b", ["a"])
    assert strip_thinking("x<thinking>还没想完") == ("x", ["还没想完"])


def test_history_text_keeps_images_without_thinking() -> None:
    text = history_text(REPLY)
    assert "先想一想" not in text
    assert "车站、雨、路灯" not in text
    assert "<prompts>" in text
