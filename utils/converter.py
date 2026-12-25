# FROM https://github.com/mercuree/html-telegraph-poster/blob/7212225e28a0206803c32e67d1185bbfbd1fc181/html_telegraph_poster/converter.py
import math
import re
import unicodedata
from itertools import zip_longest

from lxml import html as lxml_html
from lxml.html import HtmlElement
from lxml.html.clean import Cleaner
from markdown import markdown

allowed_tags = (
    "a",
    "aside",
    "b",
    "blockquote",
    "br",
    "code",
    "em",
    "figcaption",
    "figure",
    "h3",
    "h4",
    "hr",
    "i",
    "iframe",
    "img",
    "li",
    "ol",
    "p",
    "pre",
    "s",
    "strong",
    "u",
    "ul",
    "video",
)
telegram_embed_script_re = re.compile(
    r"""<script(?=[^>]+\sdata-telegram-post=['"]([^'"]+))[^<]+</script>""",
    re.IGNORECASE,
)
pre_content_re = re.compile(r"<(pre|code)(>|\s[^>]*>)[\s\S]*?</\1>")
pre_block_re = re.compile(r"<pre(?:>|\s[^>]*>)[\s\S]*?</pre>")
line_breaks_inside_pre = re.compile(r"<br(/?>|\s[^<>]*>)")
line_breaks_and_empty_strings = re.compile(r"(\s{2,}|\s*\r?\n\s*)")
header_re = re.compile(r"<head[^a-z][\s\S]*</head>")

FIXED_TABLE_TARGET_WIDTH = 66
FIXED_TABLE_MIN_COLUMN_WIDTH = 6
_table_delimiter_cell_re = re.compile(r":?-{3,}:?")
_indented_code_re = re.compile(r"^(?: {4}|\t)")
_fence_re = re.compile(r"^ {0,3}(```+|~~~+)")


def _is_table_row(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and stripped.endswith("|")


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", stripped)]


def _is_table_delimiter(line: str, column_count: int) -> bool:
    cells = _split_table_row(line)
    return len(cells) == column_count and all(_table_delimiter_cell_re.fullmatch(cell) for cell in cells)


def _html_text_preserving_links(node: HtmlElement) -> str:
    parts = [node.text or ""]
    for child in node:
        if child.tag == "a":
            label = _html_text_preserving_links(child).strip()
            href = child.get("href", "")
            parts.append(label if not href or label == href else f"{label} ({href})")
        elif child.tag == "img":
            parts.append(child.get("alt", ""))
        elif child.tag == "br":
            parts.append(" ")
        else:
            parts.append(_html_text_preserving_links(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _markdown_inline_text(text: str) -> str:
    original = text.strip()
    if not original:
        return ""

    rendered = markdown(original)
    root = lxml_html.fromstring(f"<div>{rendered}</div>")
    if len(root) != 1 or root[0].tag != "p":
        return original.replace(r"\|", "|")
    return _html_text_preserving_links(root[0]).strip().replace(r"\|", "|")


def _char_units(char: str) -> int:
    return 10 if unicodedata.east_asian_width(char) in "WF" else 6


def _east_asian_units(text: str) -> int:
    """按 Telegraph 实测比例估算宽度：西文 6 单位，中日韩全宽 10 单位"""
    return sum(map(_char_units, text))


def _display_width(text: str) -> float:
    return _east_asian_units(text) / 6


def _pad_cell(text: str, width: int) -> str:
    missing = width * 6 - _east_asian_units(text)
    return text + " " * max(0, math.ceil(missing / 6))


def _prefix_by_units(text: str, max_units: int) -> str:
    total = 0
    output = ""
    for char in text:
        units = _char_units(char)
        if total + units > max_units:
            break
        output += char
        total += units
    return output


def _soft_cut(text: str) -> int:
    best = 0
    for index, char in enumerate(text):
        if char in " /":
            best = max(best, index + 1)
        elif char in "，,、；;：:.-_":
            best = max(best, index + 1)
        elif char in "（(" and index >= 3:
            best = max(best, index)
    return best if best >= max(3, int(len(text) * 0.25)) else 0


def _wrap_table_cell(text: str, width: int) -> list[str]:
    if not text:
        return [""]

    max_units = width * 6
    lines = []
    rest = text
    while _east_asian_units(rest) > max_units:
        part = _prefix_by_units(rest, max_units)
        cut = _soft_cut(part) or len(part)
        lines.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    lines.append(rest)
    return lines


def _allocate_table_widths(rows: list[list[str]], target: int = FIXED_TABLE_TARGET_WIDTH) -> list[int]:
    column_count = max(len(row) for row in rows)
    widths = []
    for index in range(column_count):
        natural = max((_display_width(row[index]) if index < len(row) else 0) for row in rows)
        widths.append(max(FIXED_TABLE_MIN_COLUMN_WIDTH, math.ceil(natural)))

    gap_width = 2 * (column_count - 1)
    while sum(widths) + gap_width > target and any(width > FIXED_TABLE_MIN_COLUMN_WIDTH for width in widths):
        index = max(
            (i for i, width in enumerate(widths) if width > FIXED_TABLE_MIN_COLUMN_WIDTH),
            key=lambda i: widths[i],
        )
        widths[index] -= 1
    return widths


def _render_fixed_width_table(rows: list[list[str]]) -> str:
    widths = _allocate_table_widths(rows)
    lines = []
    for row_index, row in enumerate(rows):
        wrapped_cells = [
            _wrap_table_cell(row[index] if index < len(row) else "", widths[index]) for index in range(len(widths))
        ]
        for line_cells in zip_longest(*wrapped_cells, fillvalue=""):
            lines.append(
                "  ".join(_pad_cell(cell, widths[index]) for index, cell in enumerate(line_cells)).rstrip()
            )
        if row_index < len(rows) - 1:
            lines.append("")
    return "\n".join(lines)


def _updated_fence_marker(line: str, current: str | None) -> tuple[str | None, bool]:
    match = _fence_re.match(line)
    if not match:
        return current, False
    marker = match.group(1)
    if current is None:
        return marker, True
    return (None, True) if marker.startswith(current) else (current, True)


def _is_table_start(lines: list[str], index: int) -> bool:
    return bool(
        index + 1 < len(lines)
        and _is_table_row(lines[index])
        and _is_table_row(lines[index + 1])
        and _is_table_delimiter(lines[index + 1], len(_split_table_row(lines[index])))
    )


def _table_rows(table_lines: list[str]) -> list[list[str]]:
    rows = []
    for table_line in table_lines:
        raw_cells = _split_table_row(table_line)
        if not raw_cells or all(_table_delimiter_cell_re.fullmatch(cell) for cell in raw_cells):
            continue
        cells = [_markdown_inline_text(cell) for cell in raw_cells]
        if any(cells):
            rows.append(cells)
    return rows


def convert_markdown_tables_to_pre(markdown_text: str) -> str:
    """把 Markdown pipe table 转成等宽文本代码块，避免 Telegraph 不支持表格节点."""
    lines = markdown_text.splitlines()
    output = []
    index = 0
    fence_marker = None
    while index < len(lines):
        line = lines[index]
        fence_marker, is_fence = _updated_fence_marker(line, fence_marker)
        if is_fence or fence_marker is not None or _indented_code_re.match(line) or not _is_table_start(lines, index):
            output.append(line)
            index += 1
            continue

        table_lines = []
        while index < len(lines) and _is_table_row(lines[index]):
            table_lines.append(lines[index])
            index += 1

        rows = _table_rows(table_lines)
        output.extend(("```", _render_fixed_width_table(rows), "```") if rows else table_lines)
    return "\n".join(output)


def clean_article_html(html_string: str) -> str:
    html_string = html_string.replace("<h1", "<h3").replace("</h1>", "</h3>")
    # telegram will convert <b> anyway
    html_string = re.sub(r"<(/?)b(?=\s|>)", r"<\1strong", html_string)
    html_string = re.sub(r"<(/?)(h2|h5|h6)", r"<\1h4", html_string)
    # convert telegram embed posts before cleaner
    html_string = re.sub(
        telegram_embed_script_re,
        r'<iframe src="https://t.me/\1"></iframe>',
        html_string,
    )
    # remove <head> if present (can't do this with Cleaner)
    html_string = header_re.sub("", html_string)

    c = Cleaner(
        allow_tags=allowed_tags,
        style=True,
        remove_unknown_tags=False,
        embedded=False,
        safe_attrs_only=True,
        safe_attrs=("src", "href", "class"),
    )
    # wrap with div to be sure it is there
    # (otherwise lxml will add parent element in some cases
    html_string = f"<div>{html_string}</div>"
    cleaned = c.clean_html(html_string)
    # remove wrapped div
    cleaned = cleaned[5:-6]
    # remove all line breaks and empty strings
    html_string = replace_line_breaks_except_pre(cleaned)
    # but replace multiple br tags with one line break, telegraph will convert it to <br class="inline">
    html_string = re.sub(r"(<br(/?>|\s[^<>]*>)\s*)+", "\n", html_string)
    html_string = convert_pre_line_breaks_to_br(html_string)

    return html_string.strip(" \t")


def convert_pre_line_breaks_to_br(html_string: str) -> str:
    """Telegraph 会把 pre/code 里的换行渲染成 inline br, 显式 br 才能保留换行."""
    return pre_block_re.sub(lambda match: re.sub(r"\r?\n", "<br>", match.group(0)), html_string)


def replace_line_breaks_except_pre(html_string: str, replace_by: str = " ") -> str:
    # Remove all line breaks and empty strings, except pre tag
    # how to make it in one string? :\
    pre_ranges = [0]
    out = ""

    # replace non-breaking space with usual space
    html_string = html_string.replace("\u00a0", " ")

    # get <pre> start/end postion
    for x in pre_content_re.finditer(html_string):
        start, end = x.start(), x.end()
        pre_ranges.extend((start, end))
    pre_ranges.append(len(html_string))

    # all odd elements are <pre>, leave them untouched
    for k in range(1, len(pre_ranges)):
        part = html_string[pre_ranges[k - 1] : pre_ranges[k]]
        if k % 2 == 0:
            out += line_breaks_inside_pre.sub("\n", part)
        else:
            out += line_breaks_and_empty_strings.sub(replace_by, part)
    return out
