"""Render a digest markdown file into a mobile-first, colour-coded HTML email.

The digest format is fixed by scripts/prompt_instructions.txt: ## sections,
- bullets (sometimes nested two spaces), - [ ] checkboxes in the action-steps
section, **bold**, *italic*, `code`, occasional [links](url). No tables, no
code fences. This renderer covers exactly that subset -- it is not a general
markdown implementation, and it does not need to be.

Layout decisions, all in service of reading it on a phone at 7am:
  * "Today's Action Steps" is lifted from the bottom to a card at the top, so
    opening the mail leads with something to do rather than a wall to scroll.
  * Every section gets its own accent colour, a chip heading and a coloured
    rule down the left, so you can tell where you are mid-scroll.
  * Bullets are drawn as tables with a coloured marker cell -- list-marker
    colour via ::marker is not safe in mail clients, a table cell is.
  * Nothing is dropped: every section of the source markdown is rendered.
"""
import html
import re

INK = "#111827"
BODY = "#1f2937"
MUTED = "#6b7280"
RULE = "#e5e7eb"
PAGE_BG = "#eef1f6"

# heading (lowercased) -> palette. Unknown sections fall back to NEUTRAL, so a
# new section in the prompt template still renders, just without a colour.
SECTIONS = {
    "bloomberg technology": {
        "accent": "#b45309", "tint": "#fffbeb", "border": "#fcd34d", "kicker": "Markets"},
    "top papers": {
        "accent": "#4338ca", "tint": "#f5f3ff", "border": "#c4b5fd", "kicker": "Research"},
    "what engineers are talking about": {
        "accent": "#0f766e", "tint": "#f0fdfa", "border": "#5eead4", "kicker": "Practice"},
    "career angle": {
        "accent": "#be185d", "tint": "#fdf2f8", "border": "#f9a8d4", "kicker": "For you"},
    "deep dive": {
        "accent": "#1d4ed8", "tint": "#eff6ff", "border": "#93c5fd", "kicker": "More time"},
    "today's action steps": {
        "accent": "#047857", "tint": "#ecfdf5", "border": "#6ee7b7", "kicker": "Do today"},
}
NEUTRAL = {"accent": "#374151", "tint": "#f9fafb", "border": "#d1d5db", "kicker": ""}

ACTION_HEADING = "today's action steps"
DEEP_DIVE_HEADING = "deep dive"
FONT = ("-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,"
        "sans-serif")
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"


def palette(heading):
    return SECTIONS.get(heading.strip().lower(), NEUTRAL)


# --- inline -----------------------------------------------------------------

def _inline(text, accent=None):
    """Escape, then apply inline markdown. Code spans are pulled out first so
    their contents can't be re-parsed as bold/italic/links."""
    link_colour = accent or "#4338ca"
    spans = []

    def stash(m):
        spans.append(m.group(1))
        return f"\x00{len(spans) - 1}\x00"

    text = re.sub(r"`([^`]+)`", stash, text)
    text = html.escape(text, quote=False)
    text = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        rf'<a href="\2" style="color:{link_colour};text-decoration:underline">\1</a>',
        text,
    )
    # non-greedy, and tolerant of *italics* nested inside the bold run
    text = re.sub(r"\*\*(.+?)\*\*", rf'<strong style="color:{INK}">\1</strong>', text)
    text = re.sub(r"(?<![*\w])\*([^*\s][^*]*)\*(?!\w)", r"<em>\1</em>", text)
    text = re.sub(r"(?<![_\w])_([^_\s][^_]*)_(?!\w)", r"<em>\1</em>", text)
    # arXiv-style ids read as identifiers, so give them a monospace tint
    text = re.sub(
        r"\((\d{4}\.\d{4,5})\)",
        rf'(<span style="font-family:{MONO};font-size:0.87em;color:{MUTED}">\1</span>)',
        text,
    )

    def unstash(m):
        code = html.escape(spans[int(m.group(1))], quote=False)
        return (f'<code style="font-family:{MONO};font-size:0.87em;'
                f'background:#f1f5f9;color:#0f172a;padding:1px 5px;'
                f'border-radius:4px">{code}</code>')

    return re.sub(r"\x00(\d+)\x00", unstash, text)


# --- block parsing ----------------------------------------------------------

def _parse_blocks(lines):
    """Group lines into ('para'|'list'|'checklist'|'h3', payload) blocks."""
    blocks, para, items, kind = [], [], [], None

    def flush():
        nonlocal para, items, kind
        if para:
            blocks.append(("para", " ".join(para)))
            para = []
        if items:
            blocks.append((kind, items))
            items, kind = [], None

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            flush()
            blocks.append(("hr", None))
            continue
        m = re.match(r"^(#{3,4})\s+(.*)$", stripped)
        if m:
            flush()
            blocks.append(("h3", m.group(2)))
            continue
        m = re.match(r"^([-*])\s+\[[ xX]\]\s+(.*)$", stripped)
        if m:
            if para:
                blocks.append(("para", " ".join(para)))
                para = []
            if kind and kind != "checklist":
                blocks.append((kind, items))
                items = []
            kind = "checklist"
            items.append((0, m.group(2)))
            continue
        m = re.match(r"^([-*]|\d+\.)\s+(.*)$", stripped)
        if m:
            if para:
                blocks.append(("para", " ".join(para)))
                para = []
            indent = len(line) - len(line.lstrip(" "))
            this_kind = "olist" if m.group(1)[0].isdigit() else "list"
            if kind and kind != this_kind:
                blocks.append((kind, items))
                items = []
            kind = this_kind
            items.append((1 if indent >= 2 else 0, m.group(2)))
            continue
        if items:  # a wrapped continuation line of the last bullet
            items[-1] = (items[-1][0], items[-1][1] + " " + stripped)
            continue
        para.append(stripped)

    flush()
    return blocks


def _marker_rows(items, accent, glyph_top, glyph_nested=None, numbered=False):
    """Bullets/checkboxes as a fixed-layout table: a narrow marker cell in the
    accent colour, then the text. Fixed layout stops a long code token from
    widening the whole mail past the screen."""
    rows = []
    n = 0
    for depth, text in items:
        if numbered and not depth:
            n += 1
            glyph = f"{n}."
        elif depth:
            glyph = glyph_nested or glyph_top
        else:
            glyph = glyph_top
        pad_left = 18 if depth else 0
        size = "13px" if depth else "15px"
        rows.append(
            f'<tr><td style="width:{22 + pad_left}px;padding:0 9px 11px {pad_left}px;'
            f'vertical-align:top;font-size:{size};line-height:1.6;color:{accent};'
            f'font-weight:700">{glyph}</td>'
            f'<td style="padding:0 0 11px;font-size:{"15px" if depth else "16px"};'
            f'line-height:1.62;overflow-wrap:anywhere;word-break:break-word;'
            f'color:{BODY if not depth else MUTED}">{_inline(text, accent)}</td></tr>'
        )
    return ('<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:100%;table-layout:fixed;margin:0 0 6px">{"".join(rows)}</table>')


def _render_blocks(blocks, accent):
    out = []
    while blocks and blocks[-1][0] == "hr":
        blocks = blocks[:-1]
    for kind, payload in blocks:
        if kind == "hr":
            out.append(f'<div style="height:1px;background:{RULE};'
                       f'margin:20px 0 20px"></div>')
        elif kind == "h3":
            out.append(
                f'<h3 style="margin:24px 0 9px;font-size:16px;line-height:1.35;'
                f'font-weight:700;overflow-wrap:break-word;color:{accent}">'
                f'{_inline(payload, accent)}</h3>'
            )
        elif kind == "para":
            out.append(
                f'<p style="margin:0 0 14px;font-size:16px;line-height:1.65;'
                f'overflow-wrap:break-word;color:{BODY}">{_inline(payload, accent)}</p>'
            )
        elif kind == "checklist":
            out.append(_marker_rows(payload, accent, "&#9744;"))
        elif kind == "list":
            out.append(_marker_rows(payload, accent, "&#9679;", "&#9702;"))
        elif kind == "olist":
            out.append(_marker_rows(payload, accent, "", "&#9702;", numbered=True))
    return "\n".join(out)


def _split_sections(md):
    """-> [(heading, [lines]), ...] for each '## ' section."""
    sections, heading, buf = [], None, []
    for line in md.splitlines():
        m = re.match(r"^##\s+(?!#)(.*)$", line)
        if m:
            if heading is not None or buf:
                sections.append((heading, buf))
            heading, buf = m.group(1).strip(), []
        else:
            buf.append(line)
    if heading is not None or buf:
        sections.append((heading, buf))
    return [(h, b) for h, b in sections if h]


def _chip(heading, pal):
    kicker = ""
    if pal["kicker"]:
        kicker = (f'<span style="color:{MUTED};font-weight:600;'
                  f'letter-spacing:.04em"> &nbsp;/&nbsp; {pal["kicker"]}</span>')
    return (f'<div style="display:inline-block;background:{pal["tint"]};'
            f'border:1px solid {pal["border"]};border-radius:999px;'
            f'padding:6px 13px;font-size:12px;letter-spacing:.07em;'
            f'text-transform:uppercase;font-weight:700;color:{pal["accent"]};'
            f'margin:0 0 13px">{html.escape(heading)}{kicker}</div>')


# --- public -----------------------------------------------------------------

def subject(md, pretty_date):
    """Lead with the actual headline; the lock screen preview should already
    be worth reading. Falls back through sections if the first is empty."""
    for _, body in _split_sections(md):
        for line in body:
            m = re.match(r"^\s*[-*]\s+(?!\[[ xX]\])(.*)$", line)
            if m:
                text = re.sub(r"[`*_]", "", m.group(1)).strip()
                text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
                if len(text) > 88:
                    text = text[:88].rsplit(" ", 1)[0].rstrip(".,;:—-") + "…"
                return f"AI digest · {text}"
    return f"AI digest · {pretty_date}"


def _stats(sections):
    """Small counts for the header strip -- tells you the shape of today's
    digest before you commit to reading it."""
    counts = {}
    total_words = 0
    deep_words = 0
    for heading, body in sections:
        text = "\n".join(body)
        words = len(text.split())
        total_words += words
        if heading.strip().lower() == DEEP_DIVE_HEADING:
            deep_words += words
        bullets = len(re.findall(r"^\s*[-*]\s+(?!\[[ xX]\])", text, re.M))
        checks = len(re.findall(r"^\s*[-*]\s+\[[ xX]\]", text, re.M))
        counts[heading.strip().lower()] = bullets + checks
    quick_min = max(1, round((total_words - deep_words) / 220))
    full_min = max(1, round(total_words / 220))
    return counts, quick_min, full_min


def render(md, pretty_date, digest_path=""):
    sections = _split_sections(md)
    counts, quick_min, full_min = _stats(sections)
    actions = [(h, b) for h, b in sections if h.strip().lower() == ACTION_HEADING]
    rest = [(h, b) for h, b in sections if h.strip().lower() != ACTION_HEADING]

    pills = []
    for label, key in (("news", "bloomberg technology"),
                       ("papers", "top papers"),
                       ("from the field", "what engineers are talking about"),
                       ("actions", ACTION_HEADING)):
        if counts.get(key):
            pills.append(f'{counts[key]} {label}')
    pills.append(f"{quick_min} min quick read")
    pills.append(f"{full_min} min all in")

    parts = [
        # header
        f'<div style="background:linear-gradient(135deg,#4338ca 0%,#7c3aed 55%,'
        f'#be185d 100%);background-color:#4338ca;border-radius:14px 14px 0 0;'
        f'padding:26px 22px 22px">'
        f'<div style="font-size:12px;letter-spacing:.11em;text-transform:uppercase;'
        f'color:#e9d5ff;font-weight:700">{html.escape(pretty_date)}</div>'
        f'<div style="margin:7px 0 0;font-size:27px;line-height:1.15;'
        f'font-weight:800;color:#ffffff">AI/ML Digest</div>'
        f'<div style="margin:12px 0 0;font-size:13px;line-height:1.5;'
        f'color:#ede9fe">{html.escape(" · ".join(pills))}</div>'
        f'</div>'
    ]

    body_open = ('<div style="background:#ffffff;border-radius:0 0 14px 14px;'
                 'padding:26px 22px 24px">')
    parts.append(body_open)

    if actions:
        pal = SECTIONS[ACTION_HEADING]
        inner = _render_blocks(_parse_blocks(actions[0][1]), pal["accent"])
        parts.append(
            f'<div style="background:{pal["tint"]};border:1px solid {pal["border"]};'
            f'border-radius:11px;padding:18px 17px 12px;margin:0 0 28px">'
            f'<div style="font-size:13px;letter-spacing:.06em;'
            f'text-transform:uppercase;color:{pal["accent"]};font-weight:800;'
            f'margin:0 0 3px">&#9889; Today&#39;s action steps</div>'
            f'<div style="font-size:13px;color:{MUTED};margin:0 0 14px">'
            f'Start here &mdash; the rest of the mail is why.</div>{inner}</div>'
        )

    for heading, body in rest:
        pal = palette(heading)
        is_deep = heading.strip().lower() == DEEP_DIVE_HEADING
        if is_deep:
            parts.append(
                f'<div style="margin:30px 0 20px;background:{pal["tint"]};'
                f'border:1px solid {pal["border"]};border-radius:11px;'
                f'padding:15px 17px">'
                f'<div style="font-size:13px;letter-spacing:.06em;'
                f'text-transform:uppercase;font-weight:800;color:{pal["accent"]}">'
                f'&#9662; Deep dive</div>'
                f'<div style="margin:5px 0 0;font-size:14px;color:{MUTED};'
                f'line-height:1.5">Everything above, expanded &mdash; '
                f'about {max(1, full_min - quick_min)} more minutes.</div></div>'
            )
            parts.append(_render_blocks(_parse_blocks(body), pal["accent"]))
        else:
            parts.append(
                f'<div style="margin:0 0 26px">{_chip(heading, pal)}'
                f'<div style="border-left:3px solid {pal["border"]};padding-left:15px">'
                + _render_blocks(_parse_blocks(body), pal["accent"])
                + '</div></div>'
            )

    parts.append(
        f'<div style="margin:34px 0 0;border-top:1px solid {RULE};padding-top:16px;'
        f'font-size:13px;line-height:1.65;color:{MUTED}">'
        f'On the Mac: <code style="font-family:{MONO};background:#f1f5f9;'
        f'padding:1px 5px;border-radius:4px">rd</code> opens today&#39;s in glow.'
        + (f'<br><span style="font-family:{MONO};font-size:12px">'
           f'{html.escape(digest_path)}</span>' if digest_path else "")
        + "</div></div>"
    )

    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light">'
        f'<title>AI/ML Digest {html.escape(pretty_date)}</title></head>'
        f'<body style="margin:0;padding:0;background:{PAGE_BG}">'
        f'<div style="max-width:640px;margin:0 auto;padding:18px 14px 36px;'
        f'font-family:{FONT};color:{INK};-webkit-text-size-adjust:100%">'
        + "\n".join(parts)
        + "</div></body></html>"
    )
