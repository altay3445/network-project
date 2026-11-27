"""Convert docs/report.md to docs/report.pdf with reportlab (a tiny Markdown subset).

Only needed to build the report (pip install reportlab); the game itself does not use it.
Supports: # / ## headings, paragraphs, **bold**, `code`, _italic_, bullet and numbered lists,
pipe tables, fenced code blocks and images.
"""

import os
import re

import matplotlib
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Image, ListFlowable, ListItem, PageBreak, Paragraph, Preformatted,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "fonts", "ttf")
pdfmetrics.registerFont(TTFont("DejaVu", os.path.join(FONTS, "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DejaVu-Bold", os.path.join(FONTS, "DejaVuSans-Bold.ttf")))
pdfmetrics.registerFont(TTFont("DejaVu-Oblique", os.path.join(FONTS, "DejaVuSans-Oblique.ttf")))
pdfmetrics.registerFont(TTFont("DejaVuMono", os.path.join(FONTS, "DejaVuSansMono.ttf")))
pdfmetrics.registerFontFamily("DejaVu", normal="DejaVu", bold="DejaVu-Bold", italic="DejaVu-Oblique",
                              boldItalic="DejaVu-Bold")

ss = getSampleStyleSheet()
BODY = ParagraphStyle("body", parent=ss["BodyText"], fontName="DejaVu", fontSize=9.5, leading=13.5,
                      spaceAfter=5)
H1 = ParagraphStyle("h1", parent=BODY, fontName="DejaVu-Bold", fontSize=20, leading=24,
                    alignment=TA_CENTER, spaceAfter=4)
H2 = ParagraphStyle("h2", parent=BODY, fontName="DejaVu-Bold", fontSize=13.5, leading=17,
                    spaceBefore=12, spaceAfter=6, textColor=colors.HexColor("#1f3b70"))
CELL = ParagraphStyle("cell", parent=BODY, fontSize=8.3, leading=10.5, spaceAfter=0)
CODE = ParagraphStyle("code", parent=BODY, fontName="DejaVuMono", fontSize=6.9, leading=8.6,
                      backColor=colors.HexColor("#f4f4f4"), borderPadding=4)
SUB = ParagraphStyle("sub", parent=BODY, alignment=TA_CENTER, textColor=colors.HexColor("#555555"))


def inline(t: str) -> str:
    t = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = re.sub(r"`([^`]+)`", r'<font face="DejaVuMono" color="#8a1c1c">\1</font>', t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w/])_([^_]+)_(?![\w/])", r"<i>\1</i>", t)
    return t


def table(rows):
    data = [[Paragraph(inline(c.strip()), CELL) for c in r] for r in rows]
    ncol = len(rows[0])
    width = 17 * cm
    t = Table(data, colWidths=[width / ncol] * ncol if ncol != 2 else [5.5 * cm, 11.5 * cm],
              repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e3e9f5")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8c2d6")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return t


def build(md_path, pdf_path):
    lines = open(md_path, encoding="utf-8").read().splitlines()
    story, i, first_h1 = [], 0, True
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            j = i + 1
            while not lines[j].startswith("```"):
                j += 1
            story.append(Preformatted("\n".join(lines[i + 1:j]), CODE))
            story.append(Spacer(1, 6))
            i = j + 1
        elif ln.startswith("# "):
            story.append(Paragraph(inline(ln[2:]), H1))
            first_h1 = False
            i += 1
        elif ln.startswith("## "):
            story.append(Paragraph(inline(ln[3:]), H2))
            i += 1
        elif ln.startswith("!["):
            m = re.match(r"!\[(.*)\]\((.*)\)", ln)
            path = os.path.join(HERE, m.group(2))
            img = Image(path)
            max_w, max_h = 17 * cm, 24 * cm
            scale = min(max_w / img.imageWidth, max_h / img.imageHeight)
            img.drawWidth, img.drawHeight = img.imageWidth * scale, img.imageHeight * scale
            story += [PageBreak(), img, Paragraph(inline(m.group(1)), SUB)]
            i += 1
        elif ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = lines[i].strip().strip("|").split("|")
                if not all(re.fullmatch(r"\s*:?-+:?\s*", c) for c in cells):
                    rows.append(cells)
                i += 1
            story += [table(rows), Spacer(1, 7)]
        elif re.match(r"\s*(- |\d+\. )", ln):
            numbered = bool(re.match(r"\s*\d+\. ", ln))
            items, j = [], i
            while j < len(lines) and re.match(r"\s*(- |\d+\. )", lines[j]) or (
                    j < len(lines) and lines[j].startswith("  ") and lines[j].strip()):
                cur = lines[j]
                if re.match(r"\s*(- |\d+\. )", cur):
                    indent = len(cur) - len(cur.lstrip())
                    items.append([indent, re.sub(r"^\s*(- |\d+\. )", "", cur)])
                else:
                    items[-1][1] += " " + cur.strip()
                j += 1
            top = [x for x in items if x[0] == 0]
            flow = []
            for k, (ind, text) in enumerate(items):
                if ind == 0:
                    subs = []
                    for ind2, t2 in items[k + 1:]:
                        if ind2 == 0:
                            break
                        subs.append(ListItem(Paragraph(inline(t2), BODY), leftIndent=26))
                    content = [Paragraph(inline(text), BODY)]
                    if subs:
                        content.append(ListFlowable(subs, bulletType="bullet", start="–",
                                                    leftIndent=14, bulletFontName="DejaVu"))
                    flow.append(ListItem(content, leftIndent=14))
            story.append(ListFlowable(flow, bulletType="1" if numbered else "bullet",
                                      start=None if numbered else "•", leftIndent=14,
                                      bulletFontName="DejaVu", bulletFontSize=9))
            i = j
        elif not ln.strip():
            i += 1
        else:
            para = [ln]
            i += 1
            while i < len(lines) and lines[i].strip() and not re.match(r"(#|\||```|!\[|\s*- |\s*\d+\. )", lines[i]):
                para.append(lines[i])
                i += 1
            story.append(Paragraph(inline(" ".join(para)), BODY))

    def footer(canvas, doc):
        canvas.setFont("DejaVu", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawCentredString(A4[0] / 2, 1.2 * cm, f"TCP Game – Project Report · page {doc.page}")

    doc = SimpleDocTemplate(pdf_path, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm,
                            topMargin=1.8 * cm, bottomMargin=2 * cm, title="TCP Game – Project Report")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    print("wrote", pdf_path)


if __name__ == "__main__":
    build(os.path.join(HERE, "report.md"), os.path.join(HERE, "report.pdf"))
