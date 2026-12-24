"""The notch's Notes (2026-11-03, the owner's brief "Notch: Complete Notes Experience"): the list of the owner's notes and an editor for
one, in the notch's Note view (core/qtnotch.py), over Core's /api/notes (core/notes.py, the one database). Before this the Note widget
held one plain-text note in data/desktop.json; that note becomes the first row here (Notch.notes_migrate).

The editor is a QTextDocument: Markdown in (Qt's own reader, GitHub's dialect: headings, lists, nested `- [ ]` checklists whose boxes
toggle on a click, code fences, rules, quotes, links; `<u>` and a background span for underline and highlight), Markdown out through
md_of (a walk of the document: Qt's own writer loses underline and highlight). Autosaved NOTE_SAVE_MS after the last change and when
the view is left (PATCH /api/notes/<id>; the id came from Core when the note was made, so a save never makes a second row). The
formatting toolbar shows when words are selected or the Aa switch is on (the owner: "formatting options should appear when relevant");
the To-do button stays in the editor's head, and a list row says "2/5 done" (2026-11-04, the owner: "features like to-do list and tick
mark"); the keys work always: Ctrl+B / I / U, Ctrl+Shift+X strike, Ctrl+Shift+H highlight, Ctrl+1 / 2 / 3 headings, Ctrl+0 plain, Ctrl+Shift+8
bullets, Ctrl+Shift+7 numbers, Ctrl+Shift+9 checklist, Ctrl+Enter check / uncheck, Tab / Shift+Tab nest, Alt+↑ / ↓ move the line,
Ctrl+K link, Ctrl+E code, Ctrl+Shift+E code block, Ctrl+Shift+- a rule, Ctrl+Z / Y undo / redo (the document's own), Esc back.

Check: python -m core.qtnotes --check
"""
from __future__ import annotations

import re
import sys
import time

from . import island as I
from . import notes as NT
from . import qtkit as K
from .qtkit import TEXT, TEXT_2, TEXT_3, Button, IconButton, font, label, mix
from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QKeySequence, QPainter, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextDocument, QTextFormat, QTextLength, QTextListFormat)
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QInputDialog, QLineEdit, QMenu, QScrollArea, QSizePolicy, QTextEdit,
                               QVBoxLayout, QWidget)

NOTE_SAVE_MS = 500          # the note kept this long after its last change (and at once on leaving)
LIST_RELOAD_MS = 250        # NOTE_CHANGED events while the list shows: read again this long after the last
NOTES_H, NOTES_TALL_H = 318, 470   # the view's card: the list and the editor; the editor opened wide (the ⤢ switch, kept as a pref)
ROW_H, ROWS_SHOWN = 46, 5   # a note's row; the rows the list shows before it scrolls
TOOL_PX = 24                # a toolbar button
HIGHLIGHT = "#5c4a12"       # the highlighter's colour on the dark card (a dark amber: the words stay light)
HEADING_PX = {1: 1.5, 2: 1.3, 3: 1.15}   # a heading's size over the body's
CODE_BG = "#0B0C0E"
TILE_BG, ROW, ROW_HOVER = "#141518", "#161819", "#1E2124"
EDGE = "#22272A"
DIALECT = QTextDocument.MarkdownFeature.MarkdownDialectGitHub
NUMBERED = (QTextListFormat.Style.ListDecimal, QTextListFormat.Style.ListLowerAlpha, QTextListFormat.Style.ListUpperAlpha,
            QTextListFormat.Style.ListLowerRoman, QTextListFormat.Style.ListUpperRoman)
CHECKED, UNCHECKED, NO_MARK = QTextBlockFormat.MarkerType.Checked, QTextBlockFormat.MarkerType.Unchecked, QTextBlockFormat.MarkerType.NoMarker
_LINE_SIGN = re.compile(r"^(#{1,6}\s|[-+*]\s|\d+[.)]\s|>|```|---)")


def todo_words(todo):
    """A list row's "2/5 done" for a note with checklist boxes (notes.todo_count); "" without any."""
    return f"{todo['done']}/{todo['total']} done" if isinstance(todo, dict) and todo.get("total") else ""


# -- Markdown out of the document (Qt's reader brings it back) --------------------------------------------------------------------------
def _escape(s):
    return re.sub(r"([\\*_`\[\]<>])", r"\\\1", s)


def _mono(cf):
    return cf.fontFixedPitch() or any("mono" in f.lower() or f in K.MONO_PREFER for f in (cf.fontFamilies() or []))


def _inline(block, heading=False, raw=False):
    """A block's words as Markdown: fragments with their marks, neighbours with the same marks joined, spaces kept outside the marks."""
    runs = []
    it = block.begin()
    while not it.atEnd():
        f = it.fragment()
        cf = f.charFormat()
        m = {"b": cf.fontWeight() >= 600 and not heading, "i": cf.fontItalic(), "u": cf.fontUnderline(), "s": cf.fontStrikeOut(),
             "code": _mono(cf) and not raw, "bg": cf.background().color().name() if cf.background().style() != Qt.BrushStyle.NoBrush else None,
             "a": cf.anchorHref() if cf.isAnchor() and cf.anchorHref() else None}
        text = f.text().replace(" ", "\n")
        if runs and runs[-1][1] == m:
            runs[-1] = (runs[-1][0] + text, m)
        else:
            runs.append((text, m))
        it += 1
    out = []
    for text, m in runs:
        if raw:
            out.append(text)
            continue
        core = text.strip()
        if not core:
            out.append(text)
            continue
        lead, trail = text[:len(text) - len(text.lstrip())], text[len(text.rstrip()):]
        s = f"`{core}`" if m["code"] else _escape(core)
        if m["b"]:
            s = f"**{s}**"
        if m["i"]:
            s = f"*{s}*"
        if m["s"]:
            s = f"~~{s}~~"
        if m["u"]:
            s = f"<u>{s}</u>"
        if m["bg"]:
            s = f'<span style="background-color:{m["bg"]}">{s}</span>'
        if m["a"]:
            s = f"[{s}]({m['a']})"
        out.append(lead + s + trail)
    return "".join(out)


def _table(t):
    """A table as Markdown's rows, its first the header; a cell's own lines go on one (a Markdown cell is one line)."""
    rows, side = [], ""
    for r in range(t.rows()):
        cells, side = [], []
        for c in range(t.columns()):
            cell = t.cellAt(r, c)
            b, last, words = cell.firstCursorPosition().block(), cell.lastCursorPosition().block(), []
            side.append("--:" if b.blockFormat().alignment() & Qt.AlignmentFlag.AlignRight else
                        ":-:" if b.blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter else "---")
            while b.isValid():
                words.append(_inline(b, heading=r == 0))  # (Qt draws a header bold by itself)
                if b == last:
                    break
                b = b.next()
            cells.append(" ".join(" ".join(words).split()).replace("|", "\\|"))
        rows.append(f"| {' | '.join(cells)} |")
    return "\n".join([rows[0], f"| {' | '.join(side)} |", *rows[1:]])


def md_of(doc):
    """The document as Markdown (GitHub's dialect, plus <u> and a background span): what the note keeps."""
    parts, code, lang = [], None, ""
    b = doc.begin()
    while b.isValid():
        bf, lst = b.blockFormat(), b.textList()
        if bf.nonBreakableLines() and not lst:
            if code is None:
                code, lang = [], bf.stringProperty(QTextFormat.Property.BlockCodeLanguage) or ""
            code.append(b.text())
            b = b.next()
            continue
        if code is not None:
            parts.append(("code", f"```{lang}\n" + "\n".join(code) + "\n```"))
            code = None
        table = QTextCursor(b).currentTable()
        if table is not None:  # (2026-12-23: its cells were written as paragraphs, and the table was gone at the note's next save)
            parts.append(("table", _table(table)))
            b = table.lastCursorPosition().block().next()
            continue
        if bf.hasProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth):
            parts.append(("hr", "---"))
        elif lst is not None:
            fmt = lst.format()
            depth = max(0, fmt.indent() - 1)
            box = {CHECKED: "[x] ", UNCHECKED: "[ ] "}.get(bf.marker(), "")
            head = f"{lst.itemNumber(b) + 1}. " if fmt.style() in NUMBERED else "- "
            parts.append(("item", NT.CHECK_INDENT * depth + head + box + _inline(b), depth, fmt.style() in NUMBERED))
        elif bf.headingLevel():
            parts.append(("head", "#" * bf.headingLevel() + " " + _inline(b, heading=True)))
        else:
            text = _inline(b)
            if text.strip():
                quote = "> " * int(bf.property(QTextFormat.Property.BlockQuoteLevel) or 0)
                parts.append(("para", quote + ("\\" + text if _LINE_SIGN.match(text) and not quote else text)))
        b = b.next()
    if code is not None:
        parts.append(("code", f"```{lang}\n" + "\n".join(code) + "\n```"))
    out = ""
    for i, part in enumerate(parts):
        kind, text = part[0], part[1]
        if i:
            prev = parts[i - 1]
            same_list = kind == "item" and prev[0] == "item" and (part[2] > 0 or prev[2] > 0 or part[3] == prev[3])  # (bullets then
            out += "\n" if same_list else "\n\n"  # numbers at the top level are two lists: a blank line between them)
        out += text
    return out + ("\n" if out else "")


def load_md(doc, md):
    """Markdown into the document: Qt's reader, with <mark> as the highlighter's span (Qt reads a styled span, not <mark>)."""
    md = re.sub(r"<mark>(.*?)</mark>", rf'<span style="background-color:{HIGHLIGHT}">\1</span>', str(md or ""), flags=re.S)
    doc.setMarkdown(md, DIALECT)


# -- the editor ------------------------------------------------------------------------------------------------------------------------
class NoteEditor(K.NoFetch, QTextEdit):
    """The note's words with their formatting (a QTextDocument): the keys above, the toolbar's buttons, checkboxes that toggle on a click
    (Qt's own list markers), a link opened with Ctrl and a click."""
    escape = Signal()
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAcceptRichText(True)
        self.setTabChangesFocus(False)
        self.setUndoRedoEnabled(True)
        self.setPlaceholderText("Write it down…")
        self.setAccessibleName("The note")
        self.setStyleSheet(f"QTextEdit {{ background: {TILE_BG}; border: 1px solid {EDGE}; border-radius: 12px; padding: 8px 10px; color: {TEXT}; "
                           f"selection-background-color: #3B4A2A; }}")
        self.setFont(font(12.5))
        self.document().setDefaultFont(font(12.5))
        self.document().setDocumentMargin(4)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    # -- the words in and out
    def set_markdown(self, md):
        self.blockSignals(True)
        load_md(self.document(), md)
        self.document().setModified(False)
        self.document().clearUndoRedoStacks()
        self.blockSignals(False)
        self.moveCursor(QTextCursor.MoveOperation.End)

    def markdown(self):
        return md_of(self.document())

    # -- character marks
    def _merge(self, cf):
        c = self.textCursor()
        if not c.hasSelection():
            c.select(QTextCursor.SelectionType.WordUnderCursor) if c.block().text().strip() else None
        c.mergeCharFormat(cf)
        self.mergeCurrentCharFormat(cf)

    def _on(self, test):
        return bool(test(self.currentCharFormat()))

    def toggle_bold(self):
        cf = QTextCharFormat()
        cf.setFontWeight(400 if self._on(lambda f: f.fontWeight() >= 600) else 700)
        self._merge(cf)

    def toggle_italic(self):
        cf = QTextCharFormat()
        cf.setFontItalic(not self._on(lambda f: f.fontItalic()))
        self._merge(cf)

    def toggle_underline(self):
        cf = QTextCharFormat()
        cf.setFontUnderline(not self._on(lambda f: f.fontUnderline()))
        self._merge(cf)

    def toggle_strike(self):
        cf = QTextCharFormat()
        cf.setFontStrikeOut(not self._on(lambda f: f.fontStrikeOut()))
        self._merge(cf)

    def toggle_highlight(self):
        cf = QTextCharFormat()
        if self._on(lambda f: f.background().style() != Qt.BrushStyle.NoBrush):
            cf.setBackground(Qt.BrushStyle.NoBrush)
        else:
            cf.setBackground(QColor(HIGHLIGHT))
        self._merge(cf)

    def toggle_code(self):
        cf = QTextCharFormat()
        if self._on(_mono):
            cf.setFontFamilies([self.font().family()])
            cf.setFontFixedPitch(False)
            cf.setBackground(Qt.BrushStyle.NoBrush)
        else:
            cf.setFont(font(12, mono=True))
            cf.setFontFixedPitch(True)
            cf.setBackground(QColor(CODE_BG))
        self._merge(cf)

    def link(self, href=None):
        """A link on the selected words (asked for when not given; the words themselves when nothing is selected)."""
        c = self.textCursor()
        if not c.hasSelection():
            c.select(QTextCursor.SelectionType.WordUnderCursor)
        if href is None:
            dlg = QInputDialog(self.window())
            dlg.setWindowTitle("Link")
            dlg.setLabelText("Address:")
            dlg.setTextValue(self.currentCharFormat().anchorHref() or "https://")
            dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            if not dlg.exec():
                return
            href = dlg.textValue().strip()
        cf = QTextCharFormat()
        if href:
            cf.setAnchor(True)
            cf.setAnchorHref(href)
            cf.setForeground(QColor(K.BLUE))
            cf.setFontUnderline(True)
        else:
            cf.setAnchor(False)
            cf.setAnchorHref("")
            cf.setForeground(QColor(TEXT))
            cf.setFontUnderline(False)
        c.mergeCharFormat(cf)

    # -- blocks
    def _blocks(self):
        """The blocks the selection touches (the cursor's block alone without one)."""
        c = self.textCursor()
        doc = self.document()
        a, b = doc.findBlock(c.selectionStart()), doc.findBlock(c.selectionEnd())
        out, blk = [], a
        while blk.isValid():
            out.append(blk)
            if blk == b:
                break
            blk = blk.next()
        return out

    def heading(self, level):
        """Heading 1 / 2 / 3, or plain text (0), for the selection's blocks (their bold and size follow)."""
        c = self.textCursor()
        c.beginEditBlock()
        for blk in self._blocks():
            bc = QTextCursor(blk)
            bf = bc.blockFormat()
            bf.setHeadingLevel(level)
            bc.setBlockFormat(bf)
            bc.select(QTextCursor.SelectionType.BlockUnderCursor)
            cf = QTextCharFormat()
            cf.setFontWeight(700 if level else 400)
            cf.setFontPointSize(self.font().pointSizeF() * HEADING_PX.get(level, 1.0))
            bc.mergeCharFormat(cf)
            bc.setBlockCharFormat(cf)
        c.endEditBlock()
        self.mergeCurrentCharFormat(QTextCharFormat()) if level == 0 else None

    def in_list(self, style=None, checklist=None):
        """Whether the cursor's block is in a list (of that style; a checklist when asked: one with a box)."""
        blk = self.textCursor().block()
        lst = blk.textList()
        if lst is None:
            return False
        if checklist is not None:
            return (blk.blockFormat().marker() != NO_MARK) == checklist
        return style is None or lst.format().style() == style

    def toggle_list(self, style, checklist=False):
        """Bullets, numbers or a checklist on the selection's blocks; the same again takes the list off."""
        on = self.in_list(style, checklist if (checklist or style == QTextListFormat.Style.ListDisc) else None) and \
            (self.in_list(checklist=checklist) if style == QTextListFormat.Style.ListDisc else True)
        c = self.textCursor()
        c.beginEditBlock()
        blocks = self._blocks()
        if on:
            for blk in blocks:
                lst = blk.textList()
                if lst is not None:
                    lst.remove(blk)
                bc = QTextCursor(blk)
                bf = bc.blockFormat()
                bf.setMarker(NO_MARK)
                bf.setIndent(0)
                bc.setBlockFormat(bf)
        else:
            for blk in blocks:
                bc = QTextCursor(blk)
                lst = blk.textList()
                depth = lst.format().indent() if lst is not None else 1
                fmt = QTextListFormat()
                fmt.setStyle(style)
                fmt.setIndent(depth)
                bc.createList(fmt)
                bf = bc.blockFormat()
                bf.setMarker(UNCHECKED if checklist else NO_MARK)
                bc.setBlockFormat(bf)
        c.endEditBlock()

    def indent(self, by):
        """A list item one level deeper (by 1) or shallower (-1; out of the list at the top): nested lists and sub-tasks."""
        c = self.textCursor()
        c.beginEditBlock()
        for blk in self._blocks():
            lst = blk.textList()
            bc = QTextCursor(blk)
            if lst is None:
                if by > 0:
                    fmt = QTextListFormat()
                    fmt.setStyle(QTextListFormat.Style.ListDisc)
                    fmt.setIndent(1)
                    bc.createList(fmt)
                continue
            fmt = QTextListFormat(lst.format())
            depth = fmt.indent() + by
            if depth < 1:
                marker = blk.blockFormat().marker()
                lst.remove(blk)
                bf = bc.blockFormat()
                bf.setMarker(NO_MARK)
                bf.setIndent(0)
                bc.setBlockFormat(bf)
                continue
            marker = blk.blockFormat().marker()
            fmt.setIndent(min(depth, 6))
            bc.createList(fmt)
            bf = bc.blockFormat()
            bf.setMarker(marker)
            bc.setBlockFormat(bf)
        c.endEditBlock()

    def toggle_check(self):
        """The cursor's checklist item checked or unchecked (Ctrl+Enter; a click on its box does the same)."""
        blk = self.textCursor().block()
        if blk.blockFormat().marker() == NO_MARK:
            return False
        bc = QTextCursor(blk)
        bf = bc.blockFormat()
        bf.setMarker(UNCHECKED if bf.marker() == CHECKED else CHECKED)
        bc.setBlockFormat(bf)
        return True

    def move_block(self, by):
        """The cursor's line (its list item, its paragraph) one up (-1) or down (+1): checklist items reordered with Alt+↑ / ↓."""
        c = self.textCursor()
        blk = c.block()
        other = blk.previous() if by < 0 else blk.next()
        if not other.isValid():
            return False
        at = c.position() - blk.position()
        c.beginEditBlock()
        a, b = (other, blk) if by < 0 else (blk, other)   # a before b: swap their words and marks
        ta, tb = a.text(), b.text()
        ma, mb = a.blockFormat().marker(), b.blockFormat().marker()
        for target, text, marker in ((a, tb, mb), (b, ta, ma)):
            tc = QTextCursor(target)
            tc.select(QTextCursor.SelectionType.BlockUnderCursor)
            start = target.position()
            tc.setPosition(start)
            tc.setPosition(start + target.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            tc.insertText(text)
            bf = tc.blockFormat()
            bf.setMarker(marker)
            tc.setBlockFormat(bf)
        c.endEditBlock()
        moved = self.document().findBlock(other.position()) if by < 0 else self.document().findBlock(blk.position() + blk.length())
        c.setPosition(min(moved.position() + at, moved.position() + max(0, moved.length() - 1)))
        self.setTextCursor(c)
        return True

    def code_block(self):
        """A code block (monospace, its own ground) after the cursor's line."""
        c = self.textCursor()
        c.beginEditBlock()
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        bf = QTextBlockFormat()
        bf.setNonBreakableLines(True)
        bf.setProperty(QTextFormat.Property.BlockCodeLanguage, "")
        bf.setBackground(QColor(CODE_BG))
        cf = QTextCharFormat()
        cf.setFont(font(12, mono=True))
        cf.setFontFixedPitch(True)
        c.insertBlock(bf, cf)
        c.endEditBlock()
        self.setTextCursor(c)

    def divider(self):
        """A rule after the cursor's line."""
        c = self.textCursor()
        c.beginEditBlock()
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        bf = QTextBlockFormat()
        bf.setProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth, QTextLength(QTextLength.Type.PercentageLength, 100))
        c.insertBlock(bf, QTextCharFormat())
        c.insertBlock(QTextBlockFormat(), QTextCharFormat())
        c.endEditBlock()
        self.setTextCursor(c)

    # -- keys and clicks
    def keyPressEvent(self, e):
        key, mods = e.key(), e.modifiers()
        ctrl, shift, alt = bool(mods & Qt.KeyboardModifier.ControlModifier), bool(mods & Qt.KeyboardModifier.ShiftModifier), bool(mods & Qt.KeyboardModifier.AltModifier)
        if key == Qt.Key.Key_Escape:
            return self.escape.emit()
        if e.matches(QKeySequence.StandardKey.Bold):
            return self.toggle_bold()
        if e.matches(QKeySequence.StandardKey.Italic):
            return self.toggle_italic()
        if e.matches(QKeySequence.StandardKey.Underline):
            return self.toggle_underline()
        if ctrl and not alt:
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                return None if self.toggle_check() else super().keyPressEvent(e)
            if shift:
                if key == Qt.Key.Key_X:
                    return self.toggle_strike()
                if key == Qt.Key.Key_H:
                    return self.toggle_highlight()
                if key in (Qt.Key.Key_8, Qt.Key.Key_Asterisk, Qt.Key.Key_ParenLeft):
                    return self.toggle_list(QTextListFormat.Style.ListDisc)
                if key in (Qt.Key.Key_7, Qt.Key.Key_Ampersand, Qt.Key.Key_Slash):
                    return self.toggle_list(QTextListFormat.Style.ListDecimal)
                if key in (Qt.Key.Key_9, Qt.Key.Key_ParenRight, Qt.Key.Key_BracketLeft):
                    return self.toggle_list(QTextListFormat.Style.ListDisc, checklist=True)
                if key == Qt.Key.Key_E:
                    return self.code_block()
                if key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
                    return self.divider()
            else:
                if key in (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3):
                    return self.heading(int(e.text() or {Qt.Key.Key_1: "1", Qt.Key.Key_2: "2", Qt.Key.Key_3: "3"}[key]))
                if key == Qt.Key.Key_0:
                    return self.heading(0)
                if key == Qt.Key.Key_K:
                    return self.link()
                if key == Qt.Key.Key_E:
                    return self.toggle_code()
        if alt and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.move_block(-1 if key == Qt.Key.Key_Up else 1)
            return None
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and not ctrl and self.textCursor().block().textList() is not None:
            self.indent(-1 if key == Qt.Key.Key_Backtab or shift else 1)
            return None
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not shift:
            blk = self.textCursor().block()
            lst = blk.textList()
            if lst is not None and not blk.text().strip():  # Enter on an empty item: out of the list
                self.toggle_list(lst.format().style(), checklist=blk.blockFormat().marker() != NO_MARK)
                return None
            if lst is not None:  # the next item, unchecked
                super().keyPressEvent(e)
                c = self.textCursor()
                bf = c.blockFormat()
                if bf.marker() == CHECKED:
                    bf.setMarker(UNCHECKED)
                    c.setBlockFormat(bf)
                return None
            if blk.blockFormat().headingLevel():  # after a heading: plain words
                c = self.textCursor()
                c.insertBlock(QTextBlockFormat(), QTextCharFormat())
                cf = QTextCharFormat()
                cf.setFontWeight(400)
                cf.setFontPointSize(self.font().pointSizeF())
                c.setBlockCharFormat(cf)
                self.setTextCursor(c)
                self.setCurrentCharFormat(cf)
                return None
            if blk.blockFormat().nonBreakableLines():  # inside a code block: a new code line
                super().keyPressEvent(e)
                return None
        super().keyPressEvent(e)

    def mousePressEvent(self, e):
        self.clicked.emit()
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            href = self.anchorAt(e.position().toPoint())
            if href:
                K.open_link(href)
                return
        super().mousePressEvent(e)


# -- the toolbar ---------------------------------------------------------------------------------------------------------------------
TOOLS = (("bold", "Bold (Ctrl+B)", "toggle_bold"), ("italic", "Italic (Ctrl+I)", "toggle_italic"), ("underline", "Underline (Ctrl+U)", "toggle_underline"),
         ("strike", "Strike through (Ctrl+Shift+X)", "toggle_strike"), ("highlighter", "Highlight (Ctrl+Shift+H)", "toggle_highlight"), None,
         ("heading_1", "Heading (Ctrl+1); Ctrl+2 and 3 smaller, Ctrl+0 plain", "cycle_heading"), ("list", "Bullets (Ctrl+Shift+8)", "bullets"),
         ("list_ordered", "Numbers (Ctrl+Shift+7)", "numbers"), ("list_todo", "Checklist (Ctrl+Shift+9); Ctrl+Enter checks one", "checklist"),
         ("indent_less", "Out a level (Shift+Tab)", "outdent"), ("indent_more", "In a level (Tab)", "nest"), None,
         ("link", "Link (Ctrl+K)", "link"), ("code_block", "Code block (Ctrl+Shift+E); Ctrl+E inline", "code_block"), ("minus", "A rule (Ctrl+Shift+-)", "divider"), None,
         ("undo_2", "Undo (Ctrl+Z)", "undo"), ("redo_2", "Redo (Ctrl+Y)", "redo"))


class Toolbar(QWidget):
    """The formatting buttons over the editor, shown while words are selected or the Aa switch is on."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setAccessibleName("Formatting")
        h = QHBoxLayout(self)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(2)
        self.buttons = {}
        for t in TOOLS:
            if t is None:
                h.addSpacing(6)
                continue
            icon, name, op = t
            b = IconButton(icon, name, size=TOOL_PX)
            b.clicked.connect(lambda _=False, op_=op: self.do(op_))
            self.buttons[op] = b
            h.addWidget(b)
        h.addStretch(1)
        self.setFixedHeight(TOOL_PX + 2)

    def do(self, op):
        ed = self.editor
        ops = {"cycle_heading": lambda: ed.heading((ed.textCursor().blockFormat().headingLevel() + 1) % 4),
               "bullets": lambda: ed.toggle_list(QTextListFormat.Style.ListDisc), "numbers": lambda: ed.toggle_list(QTextListFormat.Style.ListDecimal),
               "checklist": lambda: ed.toggle_list(QTextListFormat.Style.ListDisc, checklist=True), "outdent": lambda: ed.indent(-1),
               "nest": lambda: ed.indent(1), "undo": ed.undo, "redo": ed.redo}
        (ops.get(op) or getattr(ed, op))()
        ed.setFocus(Qt.FocusReason.OtherFocusReason)

    def refresh(self):
        """The buttons lit for the marks under the cursor."""
        ed, cf = self.editor, self.editor.currentCharFormat()
        lit = {"toggle_bold": cf.fontWeight() >= 600, "toggle_italic": cf.fontItalic(), "toggle_underline": cf.fontUnderline(),
               "toggle_strike": cf.fontStrikeOut(), "toggle_highlight": cf.background().style() != Qt.BrushStyle.NoBrush,
               "cycle_heading": bool(ed.textCursor().blockFormat().headingLevel()), "bullets": ed.in_list(QTextListFormat.Style.ListDisc, False),
               "numbers": ed.in_list(QTextListFormat.Style.ListDecimal), "checklist": ed.in_list(checklist=True)}
        for op, b in self.buttons.items():
            b.set_lit(bool(lit.get(op)))
        self.buttons["undo"].setEnabled(ed.document().isUndoAvailable())
        self.buttons["redo"].setEnabled(ed.document().isRedoAvailable())


# -- the list ------------------------------------------------------------------------------------------------------------------------
class NoteRow(K._Keyed, QAbstractButton):
    """One note: its title, its first words, when it was edited, a pin when pinned; a click opens it, a right click its menu."""
    menu = Signal(object, QPoint)

    def __init__(self, row):
        super().__init__()
        self.row = row
        self.title = row.get("title") or row.get("snippet") or "Untitled"  # (a note with no title: its first words stand for it)
        self.setText(self.title)
        self.setAccessibleName(f"Open the note {self.title}")
        self.setToolTip(row.get("snippet") or "")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(ROW_H)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._hover = K.Hover(self)

    def enterEvent(self, e):
        self._hover.go(True)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover.go(False)
        super().leaveEvent(e)

    def contextMenuEvent(self, e):
        self.menu.emit(self.row, e.globalPos())

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(mix(ROW, ROW_HOVER, self._hover.value))
        p.drawRoundedRect(r, 10, 10)
        when = I.ago(self.row.get("updated_at") or 0)
        p.setFont(font(10.5))
        ww = p.fontMetrics().horizontalAdvance(when) + 4
        right = r.right() - 10
        p.setPen(QColor(TEXT_3))
        p.drawText(QRectF(right - ww, r.top() + 6, ww, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, when)
        if self.row.get("pinned"):
            K.paint_icon(p, "pin", QRectF(right - ww - 18, r.top() + 7, 13, 13), K.AMBER)
            right -= 20
        todo = todo_words(self.row.get("todo"))
        if todo:  # the note's to-dos, green once every box is ticked
            p.setFont(font(10.5, 600))
            tw = p.fontMetrics().horizontalAdvance(todo) + 4
            all_done = self.row["todo"].get("done") == self.row["todo"].get("total")
            p.setPen(QColor(K.GREEN_TEXT if all_done else TEXT_3))
            p.drawText(QRectF(right - ww - tw - 6, r.top() + 6, tw, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, todo)
            right -= tw + 8
        room = right - ww - 8 - (r.left() + 12)
        p.setFont(font(12.5, 650))
        p.setPen(QColor(TEXT))
        p.drawText(QRectF(r.left() + 12, r.top() + 5, room, 18), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(self.title, Qt.TextElideMode.ElideRight, int(room)))
        p.setFont(font(11))
        p.setPen(QColor(TEXT_2))
        snip = ("" if not self.row.get("title") else self.row.get("snippet") or "") or ("Empty note" if self.row.get("empty") else "")
        p.drawText(QRectF(r.left() + 12, r.top() + 24, r.width() - 24, 16), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(snip, Qt.TextElideMode.ElideRight, int(r.width() - 24)))
        self._ring(p, r, 10)
        p.end()


# -- the view ------------------------------------------------------------------------------------------------------------------------
class NotesView(QWidget):
    """The Note view: the list (search, a filter, New) and the editor (back, the title, pin, the Aa switch, ⋯, ⤢), over Core's notes."""

    def __init__(self, notch):
        super().__init__()
        self.n = notch
        self.mode, self.note, self.rows, self.q, self.filter, self.meta = "list", None, [], "", {}, {"folders": [], "tags": [], "counts": {}}
        self.tall, self.show_tools, self._dirty, self._saving, self._stale, self._loaded = False, False, False, False, False, False
        self._undo = None     # the note just deleted, for Undo
        self._kept_at = None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(6)
        # the list's head
        self.head_list = QWidget()
        hl = QHBoxLayout(self.head_list)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(8)
        from .qtisland import AppIcon, Lime
        hl.addWidget(AppIcon("note", 22))
        hl.addWidget(label("Notes", 14, 750))
        self.count = label("", 10.5, 400, TEXT_3)
        hl.addWidget(self.count, 0, Qt.AlignmentFlag.AlignVCenter)
        self.search = K.field("Search notes", "Search your notes", width=190)
        self.search.setClearButtonEnabled(True)
        from PySide6.QtWidgets import QToolButton
        for b in self.search.findChildren(QToolButton):
            b.setAccessibleName("Clear the search")
        self.search.textChanged.connect(self._searched)
        hl.addWidget(self.search, 1)
        self.filter_btn = Button("All", "quiet", icon_name="filter", height=24, name="Which notes show: all, pinned, archived, a folder or a tag", size=11)
        self.filter_btn.clicked.connect(self._filter_menu)
        hl.addWidget(self.filter_btn)
        self.new_btn = Lime("New", "New note", height=24, width=58)
        self.new_btn.clicked.connect(self.new_note)
        hl.addWidget(self.new_btn)
        self.done = Lime("Done", "Done: back to Home", height=24, width=62)
        self.done.clicked.connect(lambda: self.n.show_view("home"))
        hl.addWidget(self.done)
        v.addWidget(self.head_list)
        # the editor's head
        self.head_edit = QWidget()
        he = QHBoxLayout(self.head_edit)
        he.setContentsMargins(0, 0, 0, 0)
        he.setSpacing(6)
        self.back = IconButton("left", "Back to your notes (Esc)", size=26)
        self.back.clicked.connect(self.to_list)
        he.addWidget(self.back)
        self.title = QLineEdit()
        self.title.setPlaceholderText("Title")
        self.title.setAccessibleName("The note's title")
        self.title.setFont(font(14, 700))
        self.title.setStyleSheet(f"QLineEdit {{ background: transparent; border: none; color: {TEXT}; padding: 0 4px; }}")
        self.title.textEdited.connect(self._edited)
        he.addWidget(self.title, 1)
        self.kept = label("", 10.5, 400, TEXT_3)
        he.addWidget(self.kept, 0, Qt.AlignmentFlag.AlignVCenter)
        self.todo_btn = IconButton("list_todo", "To-do: this line as a checklist item (Ctrl+Shift+9); a click on its box ticks it, Ctrl+Enter too", size=26)
        self.todo_btn.clicked.connect(self._todo)
        self.pin_btn = IconButton("pin", "Pin this note", size=26)
        self.pin_btn.clicked.connect(lambda: self.set_field("pinned", not (self.note or {}).get("pinned")))
        self.tools_btn = IconButton("text", "Formatting (the toolbar; the keys work always)", size=26)
        self.tools_btn.clicked.connect(self._toggle_tools)
        self.more_btn = IconButton("more", "More: duplicate, archive, delete, copy as Markdown", size=26)
        self.more_btn.clicked.connect(self._more_menu)
        self.tall_btn = IconButton("resize", "A taller editor", size=26)
        self.tall_btn.clicked.connect(self._toggle_tall)
        for b in (self.todo_btn, self.pin_btn, self.tools_btn, self.more_btn, self.tall_btn):
            he.addWidget(b)
        v.addWidget(self.head_edit)
        self.editor = NoteEditor()
        self.box = self.editor  # (the notch's keyboard rules read .box: take_keys, give_keys, _held)
        self.toolbar = Toolbar(self.editor)
        self.toolbar.hide()
        v.addWidget(self.toolbar)
        self.editor.textChanged.connect(self._edited)
        self.editor.selectionChanged.connect(self._selection)
        self.editor.cursorPositionChanged.connect(self.toolbar.refresh)
        self.editor.cursorPositionChanged.connect(lambda: self.todo_btn.set_lit(self.editor.in_list(checklist=True)))
        self.editor.escape.connect(self.to_list)
        self.editor.clicked.connect(lambda: self.n.take_keys(self.editor))
        v.addWidget(self.editor, 1)
        # the list
        self.list = QVBoxLayout()
        self.list.setContentsMargins(0, 0, 4, 0)
        self.list.setSpacing(5)
        box = QWidget()
        box.setLayout(self.list)
        self.scroll = QScrollArea()
        self.scroll.setWidget(box)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setAccessibleName("Your notes")
        v.addWidget(self.scroll, 1)
        self.empty = label(self.NONE, 11.5, 400, TEXT_2, wrap=True)
        v.addWidget(self.empty)
        self.undo_row = QWidget()
        hu = QHBoxLayout(self.undo_row)
        hu.setContentsMargins(4, 0, 4, 0)
        self.undo_words = label("", 11, 400, TEXT_2)
        hu.addWidget(self.undo_words, 1)
        self.undo_btn = Button("Undo", "quiet", height=22, name="Undo: put the note back", size=11)
        self.undo_btn.clicked.connect(self.undo_delete)
        hu.addWidget(self.undo_btn)
        self.undo_row.hide()
        v.addWidget(self.undo_row)
        self._save = QTimer(self)
        self._save.setSingleShot(True)
        self._save.setInterval(NOTE_SAVE_MS)
        self._save.timeout.connect(self.keep)
        self._reload_t = QTimer(self)
        self._reload_t.setSingleShot(True)
        self._reload_t.setInterval(LIST_RELOAD_MS)
        self._reload_t.timeout.connect(self.load)
        self._show("list")

    # -- what shows
    def _show(self, mode):
        self.mode = mode
        lst = mode == "list"
        for w in (self.head_list, self.scroll, self.empty):
            w.setVisible(lst)
        self.undo_row.setVisible(lst and self._undo is not None)
        for w in (self.head_edit, self.editor):
            w.setVisible(not lst)
        self.toolbar.setVisible(not lst and (self.show_tools or self.editor.textCursor().hasSelection()))
        if lst:
            self.scroll.setVisible(bool(self.rows))
            self.empty.setVisible(not self.rows)
        self.setAccessibleName("Notes" if lst else f"Note: {self.title.text() or 'Untitled'}")

    NONE = "No notes yet. New starts one; or say “Monday, make a note: …”."

    def height_for(self):
        """The card: the list's rows (ROWS_SHOWN at most before it scrolls), else the editor (taller when the ⤢ switch is on)."""
        if self.mode == "list":
            rows = min(len(self.rows), ROWS_SHOWN) * (ROW_H + 5) + 2 if self.rows else 44
            return 26 + 8 + rows + (26 if self._undo is not None else 0) + 8
        return (NOTES_TALL_H if self.tall else NOTES_H) + (TOOL_PX + 8 if self.toolbar.isVisible() else 0)

    def _grow(self):
        if hasattr(self.n, "_go") and getattr(self.n, "opened", False):
            self.n._go()

    # -- the list
    def load(self, done=None):
        """GET /api/notes with the search and the filter; the rows drawn."""
        params = {"q": self.q} if self.q else {}
        params.update({k: v for k, v in self.filter.items() if v not in (None, "", False)})
        path = "/api/notes" + ("?" + "&".join(f"{k}={QUrl.toPercentEncoding(str(v)).data().decode()}" for k, v in params.items()) if params else "")

        def got(data, err):
            if err or not isinstance(data, dict):
                self.count.setText("Core offline" if err else "")
                if not self.rows:  # ("No notes yet" read as if they were gone, 2026-12-24)
                    self.empty.setText(f"Your notes couldn't be read: {err or 'no answer'}")
                return
            self._loaded = True
            self.rows = list(data.get("notes") or [])
            self.meta = {k: data.get(k) for k in ("folders", "tags", "counts")}
            self._fill()
            if done:
                done()
        self.n.bridge.get(path, got)

    def _fill(self):
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        for r in self.rows:
            row = NoteRow(r)
            row.clicked.connect(lambda _=False, nid=r["id"]: self.open_note(nid))
            row.menu.connect(self._row_menu)
            self.list.addWidget(row)
        self.list.addStretch(1)
        c = (self.meta.get("counts") or {})
        words = {"pinned": "pinned", "archived": "archived"}
        which = next((words[k] for k in ("pinned", "archived") if self.filter.get(k)), self.filter.get("folder") or (f"#{self.filter['tag']}" if self.filter.get("tag") else "All"))
        self.filter_btn.setText(which if len(which) <= 14 else which[:13] + "…")
        n = len(self.rows)
        self.empty.setText(f"Nothing matches “{self.q}”." if self.q else f"Nothing under {which}." if self.filter else self.NONE)
        self.count.setText(f"{n} note{'s' if n != 1 else ''}" + (f" · {c.get('archived')} archived" if c.get("archived") and not self.filter.get("archived") else ""))
        self._show(self.mode)
        self._grow()

    def _searched(self, text):
        self.q = text.strip()
        self._reload_t.start()

    def _filter_menu(self):
        m = QMenu(self)
        for name, f in (("All notes", {}), ("Pinned", {"pinned": True}), ("Archived", {"archived": 1})):
            m.addAction(name, lambda f_=f: self._set_filter(f_))
        if self.meta.get("folders"):
            m.addSeparator()
            for f in self.meta["folders"]:
                m.addAction(f"Folder: {f}", lambda f_=f: self._set_filter({"folder": f_}))
        if self.meta.get("tags"):
            m.addSeparator()
            for t in self.meta["tags"]:
                m.addAction(f"#{t}", lambda t_=t: self._set_filter({"tag": t_}))
        self.n.menu_open = True
        m.exec(self.filter_btn.mapToGlobal(QPoint(0, self.filter_btn.height())))
        self.n.menu_open = False

    def _set_filter(self, f):
        self.filter = dict(f)
        if f.get("pinned"):
            self.filter = {"pinned": True}
        self.load()

    def _row_menu(self, row, at):
        m = QMenu(self)
        m.addAction("Unpin" if row.get("pinned") else "Pin", lambda: self._patch(row["id"], {"pinned": not row.get("pinned")}))
        m.addAction("Duplicate", lambda: self.n.bridge.post(f"/api/notes/{row['id']}/duplicate", None, lambda d, e: self.load()))
        m.addAction("Unarchive" if row.get("archived") else "Archive", lambda: self._patch(row["id"], {"archived": not row.get("archived")}))
        m.addAction("Delete", lambda: self.delete(row))
        self.n.menu_open = True
        m.exec(at)
        self.n.menu_open = False

    def _patch(self, nid, fields, done=None):
        def got(data, err):
            if err:
                self.count.setText(f"Not saved: {err}")
                return
            if self.note and self.note["id"] == nid and isinstance(data, dict):
                self.note = {**self.note, **{k: data.get(k) for k in ("pinned", "archived", "tags", "folder", "updated_at")}}
                self._head_state()
            if self.mode == "list":
                self.load()
            if done:
                done(data)
        self.n.bridge.call("PATCH", f"/api/notes/{nid}", fields, got)

    def set_field(self, key, value):
        if self.note:
            self._patch(self.note["id"], {key: value})

    def delete(self, row):
        """Soft: gone from the list, Undo puts it back (POST …/restore)."""
        def got(data, err):
            if err:
                self.count.setText(f"Not deleted: {err}")
                return
            self._undo = row
            self.undo_words.setText(f"Deleted “{row.get('title') or 'Untitled'}”.")
            if self.note and self.note["id"] == row["id"]:
                self.note, self._dirty = None, False
            self.mode = "list"
            self.load()
        self.n.bridge.call("DELETE", f"/api/notes/{row['id']}", None, got)

    def undo_delete(self):
        if not self._undo:
            return
        nid, self._undo = self._undo["id"], None
        self.n.bridge.post(f"/api/notes/{nid}/restore", None, lambda d, e: self.load())

    # -- one note
    def new_note(self):
        def got(data, err):
            if err or not isinstance(data, dict):
                self.count.setText(f"Couldn't make a note: {err or 'no answer'}")
                return
            self._edit(data)
        self.n.bridge.post("/api/notes", {}, got)

    def open_note(self, nid):
        def got(data, err):
            if err or not isinstance(data, dict):
                self.count.setText(f"Couldn't open it: {err or 'no answer'}")
                return
            self._edit(data)
        self.n.bridge.get(f"/api/notes/{nid}", got)

    def _edit(self, data):
        if self.note and self._dirty:
            self.keep()
        self.note, self._dirty, self._stale = data, False, False
        self.title.blockSignals(True)
        self.title.setText(data.get("title") or "")
        self.title.blockSignals(False)
        self.editor.set_markdown(data.get("body") or "")
        self.kept.setText("")
        self._head_state()
        self._show("edit")
        self.toolbar.refresh()
        self._grow()
        if self.isVisible() and not self.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen):
            QTimer.singleShot(0, lambda: self.n.take_keys(self.editor))

    def _todo(self):
        """To-do: the cursor's line (the selection's lines) as checklist items; on a to-do already, the box comes off."""
        self.editor.toggle_list(QTextListFormat.Style.ListDisc, checklist=True)
        self._head_state()
        if self.isVisible() and not self.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen):
            self.n.take_keys(self.editor)

    def _head_state(self):
        pinned = bool((self.note or {}).get("pinned"))
        self.pin_btn.icon_name = "pin_off" if pinned else "pin"
        self.pin_btn.setAccessibleName("Unpin this note" if pinned else "Pin this note")
        self.pin_btn.setToolTip(self.pin_btn.accessibleName())
        self.pin_btn.set_lit(pinned)
        self.pin_btn.update()
        self.tall_btn.set_lit(self.tall)
        self.tools_btn.set_lit(self.show_tools)
        self.todo_btn.set_lit(self.editor.in_list(checklist=True))

    def to_list(self):
        """Back to the list: the note kept first; an untouched empty note is deleted rather than left behind."""
        if self.note:
            empty = not self.title.text().strip() and not self.editor.toPlainText().strip()
            if empty and self.note.get("source", "desktop") == "desktop" and not (self.note.get("tags") or self.note.get("folder")):
                nid = self.note["id"]
                self.note, self._dirty = None, False
                self._save.stop()
                self.n.bridge.call("DELETE", f"/api/notes/{nid}", None, lambda d, e: None)
            else:
                self.keep()
        self.mode = "list"
        self._show("list")
        self.load()
        if self.isVisible() and not self.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen):
            QTimer.singleShot(0, lambda: self.n.take_keys(self.search))

    def _edited(self):
        if self.note is None or self.mode != "edit":
            return
        self._dirty = True
        self.kept.setText("…")
        self._save.start()
        if hasattr(self.n, "note_typed"):
            self.n.note_typed(self.editor.toPlainText())

    def keep(self):
        """The note saved now (PATCH its title and body) when anything changed since the last save; never twice for one change."""
        self._save.stop()
        if not self.note or not self._dirty:
            return
        nid, body, title = self.note["id"], self.editor.markdown(), self.title.text()
        self._dirty, self._saving = False, True

        def got(data, err):
            self._saving = False
            if err:
                self._dirty = True  # (kept again at the next change or on leaving)
                self.kept.setText(f"Not saved: {err}")
                return
            if isinstance(data, dict) and self.note and self.note["id"] == nid:
                self.note = {**self.note, "updated_at": data.get("updated_at"), "title": data.get("title"), "body": data.get("body")}
            self._kept_at = time.time()
            self.kept.setText("Saved")
            if self._stale and not self._dirty:
                self._stale = False
                self.open_note(nid)
        self.n.bridge.call("PATCH", f"/api/notes/{nid}", {"title": title, "body": body}, got)

    def _selection(self):
        was = self.toolbar.isVisible()
        self._show(self.mode)
        if self.toolbar.isVisible() != was:
            self._grow()

    def _toggle_tools(self):
        self.show_tools = not self.show_tools
        self._head_state()
        self._selection()
        self.n.take_keys(self.editor)

    def _toggle_tall(self):
        self.tall = not self.tall
        if hasattr(self.n, "notes_tall_changed"):
            self.n.notes_tall_changed(self.tall)  # (kept with the island's choices in data/desktop.json)
        self._head_state()
        self._grow()
        self.n.take_keys(self.editor)

    def _more_menu(self):
        if not self.note:
            return
        m = QMenu(self)
        nid = self.note["id"]
        m.addAction("Duplicate", lambda: (self.keep(), self.n.bridge.post(f"/api/notes/{nid}/duplicate", None, lambda d, e: self._edit(d) if isinstance(d, dict) else None)))
        m.addAction("Unarchive" if self.note.get("archived") else "Archive", lambda: (self.set_field("archived", not self.note.get("archived")), self.to_list()))
        m.addAction("Copy as Markdown", lambda: self.n._copy(self.editor.markdown()) if hasattr(self.n, "_copy") else None)
        m.addAction("Copy the words", lambda: self.n._copy(self.editor.toPlainText()) if hasattr(self.n, "_copy") else None)
        m.addAction("Tags…", self._ask_tags)
        m.addAction("Folder…", self._ask_folder)
        m.addSeparator()
        m.addAction("Delete", lambda: self.delete(self.note))
        self.n.menu_open = True
        m.exec(self.more_btn.mapToGlobal(QPoint(0, self.more_btn.height())))
        self.n.menu_open = False

    def _ask(self, title, words, value):
        dlg = QInputDialog(self.window())
        dlg.setWindowTitle(title)
        dlg.setLabelText(words)
        dlg.setTextValue(value)
        dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.n.menu_open = True
        ok = dlg.exec()
        self.n.menu_open = False
        return dlg.textValue() if ok else None

    def _ask_tags(self):
        got = self._ask("Tags", "Tags, separated by commas:", ", ".join(self.note.get("tags") or []))
        if got is not None:
            self.set_field("tags", [t.strip() for t in got.split(",") if t.strip()])

    def _ask_folder(self):
        got = self._ask("Folder", "Folder (empty for none):", self.note.get("folder") or "")
        if got is not None:
            self.set_field("folder", got.strip() or None)

    # -- Core's events
    def on_changed(self, d):
        """NOTE_CHANGED: the list read again; the note being edited read again when Monday changed it (never over unsaved words)."""
        if self.mode == "list":
            self._reload_t.start()
            return
        if self.note and d.get("id") == self.note["id"] and d.get("by") != "desktop":
            if self._dirty or self._saving:
                self._stale = True
            else:
                self.open_note(self.note["id"])

    def words_now(self):
        """What the Note tile shows: the note being written as it is written, else the newest note's title and words."""
        if self.mode == "edit" and self.note:
            return (self.title.text().strip() + "\n" + self.editor.toPlainText()).strip()
        if self.rows:
            r = self.rows[0]
            return ((r.get("title") or "") + "\n" + (r.get("snippet") or "")).strip()
        return ""


if __name__ == "__main__":  # python -m core.qtnotes --check: the Markdown round trip, the editor's keys and marks, the view on a stub bridge
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or K.make_app([])
    fails = []

    def check(name, cond, detail=""):
        print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail else ""))
        if not cond:
            fails.append(name)

    sample = ("# Meeting\n\nPlain **bold** *italic* <u>under</u> ~~gone~~ `code` [link](https://example.com) and "
              f'<span style="background-color:{HIGHLIGHT}">high</span>.\n\n- [ ] open task\n    - [x] nested done\n- bullet\n\n'
              "1. one\n2. two\n\n```python\nprint(1)\n```\n\n---\n\n> quoted\n")
    d = QTextDocument()
    load_md(d, sample)
    out = md_of(d)
    check("Markdown round trip keeps the heading, marks, underline, highlight, link, nested checklist, numbers, code, rule and quote",
          out == sample, repr(out))
    d2 = QTextDocument()
    load_md(d2, out)
    check("…and the same again is the same text (stable)", md_of(d2) == out)
    bills = "Before\n\n| Name | Due |\n| --- | --: |\n| **Gas** bill | 5 Jan |\n| a\\|b |  |\n\nAfter\n"
    dt = QTextDocument()
    load_md(dt, bills)
    check("a table stays a table when its note is saved, its bold, its right side, a | in a cell and an empty cell too (2026-12-23)", md_of(dt) == bills, repr(md_of(dt)))
    d3 = QTextDocument()
    load_md(d3, "a <mark>hi</mark> b\n")
    check("<mark> reads as the highlighter's span", f'<span style="background-color:{HIGHLIGHT}">hi</span>' in md_of(d3), md_of(d3))
    d4 = QTextDocument()
    load_md(d4, "# Title\n\n- item one\n- item two\n\nparagraph\n")
    check("a document with only plain blocks writes plain Markdown", md_of(d4) == "# Title\n\n- item one\n- item two\n\nparagraph\n", repr(md_of(d4)))
    ed = NoteEditor()
    ed.resize(500, 300)
    ed.show()
    ed.set_markdown("")
    QTest.keyClicks(ed, "Hello world")
    ed.selectAll()
    ed.toggle_bold()
    check("Ctrl+B's bold on the selection", ed.markdown() == "**Hello world**\n", repr(ed.markdown()))
    ed.toggle_bold()
    ed.toggle_underline()
    check("underline on, bold off", ed.markdown() == "<u>Hello world</u>\n", repr(ed.markdown()))
    ed.toggle_underline()
    ed.toggle_highlight()
    check("the highlighter", ed.markdown() == f'<span style="background-color:{HIGHLIGHT}">Hello world</span>\n', repr(ed.markdown()))
    ed.toggle_highlight()
    ed.heading(1)
    check("Heading 1 on the block", ed.markdown() == "# Hello world\n", repr(ed.markdown()))
    ed.moveCursor(QTextCursor.MoveOperation.End)
    QTest.keyClick(ed, Qt.Key.Key_Return)
    QTest.keyClicks(ed, "first")
    check("Enter after a heading: plain words", ed.markdown() == "# Hello world\n\nfirst\n", repr(ed.markdown()))
    ed.toggle_list(QTextListFormat.Style.ListDisc, checklist=True)
    QTest.keyClick(ed, Qt.Key.Key_Return)
    QTest.keyClicks(ed, "second")
    QTest.keyClick(ed, Qt.Key.Key_Tab)
    check("a checklist: Enter adds an unchecked item, Tab nests it", ed.markdown() == "# Hello world\n\n- [ ] first\n    - [ ] second\n", repr(ed.markdown()))
    ed.toggle_check()
    check("Ctrl+Enter checks the item", "    - [x] second" in ed.markdown(), repr(ed.markdown()))
    QTest.keyClick(ed, Qt.Key.Key_Backtab)
    check("Shift+Tab brings it out a level", ed.markdown() == "# Hello world\n\n- [ ] first\n- [x] second\n", repr(ed.markdown()))
    ed.move_block(-1)
    check("Alt+↑ moves the item up, its box with it", ed.markdown() == "# Hello world\n\n- [x] second\n- [ ] first\n", repr(ed.markdown()))
    ed.move_block(1)
    check("…and Alt+↓ back", ed.markdown() == "# Hello world\n\n- [ ] first\n- [x] second\n", repr(ed.markdown()))
    QTest.keyClick(ed, Qt.Key.Key_Return)
    QTest.keyClick(ed, Qt.Key.Key_Return)
    check("Enter on an empty item ends the list", ed.markdown() == "# Hello world\n\n- [ ] first\n- [x] second\n", repr(ed.markdown()))
    QTest.keyClicks(ed, "plain again")
    ed.toggle_list(QTextListFormat.Style.ListDecimal)
    check("numbers", ed.markdown().endswith("1. plain again\n"), repr(ed.markdown()))
    ed.toggle_list(QTextListFormat.Style.ListDecimal)
    check("numbers off again", ed.markdown().endswith("\n\nplain again\n"), repr(ed.markdown()))
    ed.divider()
    QTest.keyClicks(ed, "after")
    check("a rule", "\n\n---\n\nafter\n" in ed.markdown(), repr(ed.markdown()))
    ed.code_block()
    QTest.keyClicks(ed, "print(2)")
    check("a code block", ed.markdown().endswith("```\nprint(2)\n```\n"), repr(ed.markdown()))
    before = ed.markdown()
    ed.undo()
    check("undo (the document's own)", ed.markdown() != before and ed.document().isRedoAvailable())
    ed.redo()
    check("redo", ed.markdown() == before)
    ed.selectAll()
    ed.link("https://x.y")
    check("a link on the selection", "](https://x.y)" in ed.markdown(), repr(ed.markdown()))
    # words made from a page or by a model fetch nothing and open no program (2026-12-23: a picture's address on another computer was asked for)
    import tempfile
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QTextBrowser
    with tempfile.TemporaryDirectory() as pd_:
        im_, at_ = QImage(40, 30, QImage.Format.Format_RGB32), f"{pd_}/a.png"
        im_.save(at_)
        url_ = QUrl.fromLocalFile(at_)
        seen_ = []
        for box_ in (NoteEditor(), K.Words(), QTextBrowser()):  # (the last: Qt's own, to see that this check sees a picture)
            wide_ = []
            for name_ in (url_.toString(), at_.replace("\\", "/")):  # (an address, and a bare path as "//computer/share/a.png" is one)
                box_.document().setHtml(f'<img src="{name_}">')
                box_.document().setTextWidth(300)  # (laid out: only then is a picture asked for)
                wide_.append(round(box_.document().idealWidth()) >= 40)
            seen_.append(wide_)
        check("a note's and a preview's pictures are not fetched", seen_ == [[False, False], [False, False], [True, True]], str(seen_))
    went_, was_open = [], QDesktopServices.openUrl
    QDesktopServices.openUrl = staticmethod(lambda u: went_.append(u.toString()))
    try:
        for href_ in ("https://x.y/a", "file:///C:/Windows/notepad.exe", "\\\\host\\share\\a.exe", "mailto:a@example.com"):
            K.open_link(href_)
    finally:
        QDesktopServices.openUrl = was_open
    check("a link in a note opens a web or a mail address only", went_ == ["https://x.y/a", "mailto:a@example.com"], str(went_))
    # the checkbox toggles on a click at its box (Qt's own list markers)
    ed.set_markdown("- [ ] task\n")
    blk = ed.document().findBlockByNumber(0)
    rect = ed.cursorRect(QTextCursor(blk))
    QTest.mouseClick(ed.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(rect.left() - 12, rect.center().y()))
    check("a click on the box checks the item", ed.markdown() == "- [x] task\n", repr(ed.markdown()))
    # the view over a stub bridge
    calls = []
    notes_db = {"n1": {"id": "n1", "title": "Meeting", "body": "- [ ] one\n", "tags": [], "folder": None, "pinned": False, "archived": False,
                       "updated_at": time.time(), "source": "desktop"}}

    class Bridge:
        def _answer(self, method, path, body):
            calls.append((method, path, body))
            if path.startswith("/api/notes/"):
                nid = path.split("/")[3].split("?")[0]
                if path.endswith("/duplicate"):
                    notes_db["n9"] = {**notes_db[nid], "id": "n9", "title": notes_db[nid]["title"] + " (copy)"}
                    return notes_db["n9"], None
                if path.endswith("/restore"):
                    notes_db[nid]["deleted"] = False
                    return notes_db[nid], None
                if method == "DELETE":
                    notes_db[nid]["deleted"] = True
                    return notes_db[nid], None
                if method == "PATCH":
                    notes_db[nid].update({k: v for k, v in (body or {}).items()})
                    notes_db[nid]["updated_at"] = time.time()
                return notes_db.get(nid), None if nid in notes_db else "No such note."
            if path.startswith("/api/notes"):
                if method == "POST":
                    notes_db["n2"] = {"id": "n2", "title": "", "body": "", "tags": [], "folder": None, "pinned": False, "archived": False,
                                      "updated_at": time.time(), "source": "desktop"}
                    return notes_db["n2"], None
                rows = [{k: v for k, v in r.items() if k != "body"} | {"snippet": NT.snippet(NT.text_of(r["body"]), r["title"]), "empty": not (r["title"] or r["body"].strip())}
                        for r in notes_db.values() if not r.get("deleted") and (("archived=1" in path) == bool(r.get("archived")))]
                if "q=" in path:
                    q = path.split("q=")[1].split("&")[0]
                    rows = [r for r in rows if q.lower() in (r["title"] + r["snippet"]).lower()]
                if "pinned=True" in path:
                    rows = [r for r in rows if r["pinned"]]
                return {"notes": rows, "folders": [], "tags": [], "counts": {"live": len(rows), "archived": 0, "deleted": 0}}, None
            return None, "unknown"

        def call(self, method, path, body=None, done=None, timeout=None):
            data, err = self._answer(method, path, body)
            if done:
                done(data, err)

        def get(self, path, done):
            self.call("GET", path, None, done)

        def post(self, path, body=None, done=None, timeout=None):
            self.call("POST", path, body, done)

    class Notch:
        bridge, opened, menu_open = Bridge(), True, False
        typed = []

        def show_view(self, v):
            pass

        def take_keys(self, box=None):
            pass

        def _go(self):
            pass

        def note_typed(self, t):
            self.typed.append(t)

        def _copy(self, t):
            self.typed.append(("copy", t))

        def set_pref(self, k, v):
            pass
    n = Notch()
    view = NotesView(n)
    view.resize(600, 320)
    view.show()
    view.load()
    check("the list reads GET /api/notes and shows a row per note, with its title and first words",
          view.mode == "list" and len(view.rows) == 1 and view.list.itemAt(0).widget().title == "Meeting" and view.list.itemAt(0).widget().row["snippet"] == "one",
          str(view.rows))
    check("the list's height: its rows", view.height_for() == 26 + 8 + (ROW_H + 5) + 2 + 8)
    view.open_note("n1")
    check("opening a note: the editor with its title and its Markdown", view.mode == "edit" and view.title.text() == "Meeting" and view.editor.markdown() == "- [ ] one\n")
    lit_on = view.todo_btn.lit
    view.todo_btn.click()
    off = view.editor.markdown()
    view.todo_btn.click()
    check("the To-do button in the editor's head: lit on a to-do; a click takes the line's box off, another puts it back (2026-11-04)",
          lit_on and off == "one\n" and view.editor.markdown() == "- [ ] one\n" and view.todo_btn.lit, f"{lit_on} {off!r} {view.editor.markdown()!r}")
    check("a list row's to-do count", todo_words({"done": 2, "total": 5}) == "2/5 done" and todo_words(None) == "" and todo_words({"done": 0, "total": 0}) == "")
    check("the toolbar hides until words are selected or Aa is on", not view.toolbar.isVisible())
    view.editor.selectAll()
    view._selection()
    check("…and shows with a selection", view.toolbar.isVisible())
    view.editor.moveCursor(QTextCursor.MoveOperation.End)
    view._selection()
    view.editor.toggle_check()
    check("a change arms the autosave and shows … until it is kept", view._dirty and view._save.isActive() and view.kept.text() == "…")
    view.keep()
    saved = [c for c in calls if c[0] == "PATCH"]
    check("the save is one PATCH with the title and the Markdown, never a new note", len(saved) == 1 and saved[-1][1] == "/api/notes/n1" and
          saved[-1][2] == {"title": "Meeting", "body": "- [x] one\n"} and not any(c[0] == "POST" and c[1] == "/api/notes" for c in calls), str(saved))
    check("…said as Saved, and nothing to keep twice", view.kept.text() == "Saved" and not view._dirty)
    view.keep()
    check("keep with nothing changed sends nothing", len([c for c in calls if c[0] == "PATCH"]) == 1)
    view.on_changed({"id": "n1", "by": "monday", "op": "update"})
    check("Monday's change to the open note reads it again (GET)", calls[-1][1] == "/api/notes/n1" and calls[-1][0] == "GET")
    view.editor.moveCursor(QTextCursor.MoveOperation.End)
    QTest.keyClicks(view.editor, " more")
    view.on_changed({"id": "n1", "by": "monday", "op": "update"})
    check("…but never over unsaved words: read after the save instead", view._stale and view._dirty)
    view.keep()
    check("…and the stale note read back once saved", not view._stale and calls[-1] == ("GET", "/api/notes/n1", None))
    view.set_field("pinned", True)
    check("Pin: one PATCH {pinned: true}, the button lit", calls[-1] == ("PATCH", "/api/notes/n1", {"pinned": True}) and view.pin_btn.lit, str(calls[-1]))
    view._toggle_tall()
    check("the ⤢ switch: a taller card", view.height_for() >= NOTES_TALL_H and view.tall)
    view._toggle_tall()
    view.to_list()
    check("Esc / back: the list again, the note kept", view.mode == "list")
    view.new_note()
    check("New: POST /api/notes, then the editor on the new note (its id from Core)", view.mode == "edit" and view.note["id"] == "n2" and
          ("POST", "/api/notes", {}) in calls)
    view.to_list()
    check("an untouched empty note is deleted on leaving, not left behind", ("DELETE", "/api/notes/n2", None) in calls and
          all(r["id"] != "n2" for r in view.rows))
    view.search.setText("meet")
    view._reload_t.stop()
    view.load()
    check("search: GET /api/notes?q=…, the matching rows", calls[-1][1] == "/api/notes?q=meet" and len(view.rows) == 1)
    view.search.setText("")
    view._reload_t.stop()
    view._set_filter({"pinned": True})
    check("the Pinned filter", "pinned=True" in calls[-1][1] and view.filter_btn.text() == "pinned")
    view._set_filter({})
    view.delete(view.rows[0])
    check("Delete: DELETE, the row gone, Undo offered", ("DELETE", "/api/notes/n1", None) in calls and view.undo_row.isVisible() and not view.rows)
    view.undo_delete()
    check("Undo: POST …/restore, the row back", calls[-2][1] == "/api/notes/n1/restore" and len(view.rows) == 1 and not view.undo_row.isVisible())
    had_, own_, view.rows = view.rows, Bridge._answer, []
    Bridge._answer = lambda self, method, path, body: (None, "Monday Core is unreachable.")
    view.load()
    lost_ = view.empty.text()
    Bridge._answer, view.rows = own_, had_
    view.load()
    view.q = "zzz"
    view.load()
    none_, view.q = view.empty.text(), ""
    view.load()
    check("a search that finds nothing says so, not that there are no notes", none_ == "Nothing matches “zzz”." and view.empty.text() == view.NONE, none_)
    check("notes that couldn't be read are never \"No notes yet\"", lost_ == "Your notes couldn't be read: Monday Core is unreachable." and len(view.rows) == 1, lost_)
    check("the Note tile's words: the newest note", view.words_now() == "Meeting\n" + view.rows[0]["snippet"] and view.rows[0]["snippet"].startswith("one"),
          repr(view.words_now()))
    unnamed = K.named(view)
    check("every control named", not unnamed, ", ".join(unnamed))
    print("qtnotes self-check:", "OK" if not fails else f"{len(fails)} FAILED")
    sys.exit(0 if not fails else 1)
