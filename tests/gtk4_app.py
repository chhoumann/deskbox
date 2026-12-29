"""A GTK 4 window with text fields: gtk4_app.py [dialog]. Needs python3-gi and gir1.2-gtk-4.0."""
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402


def show(app: Gtk.Application) -> None:
    window, box = Gtk.ApplicationWindow(application=app, title="gtk 4 fields"), Gtk.Box(orientation=1, spacing=12)
    secret, notes = Gtk.PasswordEntry(), Gtk.TextView()
    secret.set_text("hunter2")
    notes.get_buffer().set_text("old\nlines")
    for field, height in ((Gtk.Entry(text="old text"), 34), (secret, 34), (notes, 100)):
        field.set_size_request(400, height)
        box.append(field)
    window.set_child(box)
    window.present()
    if "dialog" in sys.argv:  # over it, with a label at the place in the window that the entry has in the other one
        dialog, label = Gtk.Dialog(title="gtk 4 dialog", transient_for=window, modal=True), Gtk.Label(label="heading")
        dialog.set_default_size(400, 160)
        for widget in (label, Gtk.Entry(text="in the dialog")):
            widget.set_size_request(400, 60)
            dialog.get_content_area().append(widget)
        dialog.present()


application = Gtk.Application()
application.connect("activate", show)
application.run()
