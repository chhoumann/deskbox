"""A Qt window with text fields. Needs python3-pyqt5."""
import sys

from PyQt5.QtWidgets import QApplication, QFormLayout, QLabel, QLineEdit, QPlainTextEdit, QSpinBox, QWidget


class Window(QWidget):
    def keyPressEvent(self, event) -> None:  # of keys that no field takes, such as the shortcuts of an app
        self.setWindowTitle(self.windowTitle() + event.text().strip())


app = QApplication(sys.argv)
window = Window()
window.setWindowTitle("qt fields")
window.resize(500, 400)
name, secret, notes, count = QLineEdit("old text"), QLineEdit("hunter2"), QPlainTextEdit("old\nlines"), QSpinBox()
secret.setEchoMode(QLineEdit.Password)
name.returnPressed.connect(name.clearFocus)  # then nothing has the keyboard
layout = QFormLayout(window)
for label, field in (("Name", name), ("Secret", secret), ("Notes", notes), ("Count", count)):
    layout.addRow(label, field)
layout.addRow(QLabel("heading"))
window.show()
app.exec()
