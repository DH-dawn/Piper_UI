"""Timestamped plain-text logs with independent scrolling and UTF-8 export."""
from datetime import datetime
from pathlib import Path
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import QTextEdit, QWidget, QHBoxLayout, QPushButton, QFileDialog, QMessageBox


class LogView(QTextEdit):
    def __init__(self, timestamp=True):
        super().__init__()
        self.timestamp = timestamp
        self.follow = True
        self.setReadOnly(True)
        self.document().setMaximumBlockCount(10000)

    def append(self, text):
        text = str(text).strip()
        if not text:
            return
        if self.timestamp:
            text = f'[{datetime.now().strftime("%H:%M:%S.%f")[:-3]}] {text}'
        bar = self.verticalScrollBar()
        position = bar.value()
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(('\n' if not self.document().isEmpty() else '') + text)
        bar.setValue(bar.maximum() if self.follow else position)

    def save_to(self, filename):
        Path(filename).write_text(self.toPlainText(), encoding='utf-8')

    def toolbar(self, parent):
        row = QWidget(parent)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        clear = QPushButton('清空')
        clear.clicked.connect(self.clear)
        pause = QPushButton('暂停滚动')
        pause.setCheckable(True)

        def toggle(paused):
            self.follow = not paused
            pause.setText('恢复滚动' if paused else '暂停滚动')
            if self.follow:
                self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

        pause.toggled.connect(toggle)
        export = QPushButton('导出日志')

        def save():
            filename, _ = QFileDialog.getSaveFileName(parent, '导出日志',
                f'piper_{datetime.now():%Y%m%d_%H%M%S}.txt', '文本文件 (*.txt)')
            if filename:
                try:
                    self.save_to(filename)
                except OSError as exc:
                    QMessageBox.warning(parent, '导出失败', str(exc))

        export.clicked.connect(save)
        for button in (clear, pause, export):
            layout.addWidget(button)
        return row
