"""Real GTK 3 windows from the libraries in the image: gtk_app.py dialog | fields | busy | counter STEPS | many COUNT"""
import ctypes
import itertools
import sys

gtk = ctypes.CDLL("libgtk-3.so.0")
gtk.gtk_init(None, None)


def new(kind: str, *args) -> ctypes.c_void_p:
    make = getattr(gtk, f"gtk_{kind}_new")
    make.restype = ctypes.c_void_p
    return ctypes.c_void_p(make(*args))


def button(kind: str, label: str) -> ctypes.c_void_p:
    make = getattr(gtk, f"gtk_{kind}_new_with_label")
    make.restype = ctypes.c_void_p
    return ctypes.c_void_p(make(label.encode()))


if sys.argv[1] == "dialog":  # a question with Yes and No, and no window title
    window = new("message_dialog", None, 0, 2, 4, b"Overwrite the file?")
else:
    window, box = new("window", 0), new("box", 1, 4)
    gtk.gtk_window_set_title(window, sys.argv[1].encode())
    if sys.argv[1] == "fields":
        entry, combo = new("entry"), new("combo_box_text")
        gtk.gtk_entry_set_text(entry, b"current text")
        for text in (b"red", b"blue"):
            gtk.gtk_combo_box_text_append_text(combo, text)
        gtk.gtk_combo_box_set_active(combo, 1)
        gtk.gtk_container_add(box, entry)
        gtk.gtk_container_add(box, combo)
        gtk.gtk_container_add(window, box)
    elif sys.argv[1] == "busy":
        spinner = new("spinner")
        gtk.gtk_widget_set_size_request(spinner, 100, 100)
        gtk.gtk_spinner_start(spinner)
        gtk.gtk_container_add(window, spinner)
    elif sys.argv[1] == "counter":  # stands still for 1.5 s, then climbs by one every 0.4 s
        glib, label = ctypes.CDLL("libglib-2.0.so.0"), new("label", b"value 0")
        gtk.gtk_container_add(window, label)
        values = itertools.count(1)

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
        def climb(_) -> int:
            value = next(values)
            gtk.gtk_label_set_text(label, f"value {value}".encode())
            return value < int(sys.argv[2])

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
        def begin(_) -> int:
            glib.g_timeout_add(400, climb, None)
            return 0

        glib.g_timeout_add(1500, begin, None)
    else:  # more controls than fit on the screen
        scroller = new("scrolled_window", None, None)
        gtk.gtk_widget_set_size_request(scroller, 400, 300)
        gtk.gtk_container_add(scroller, box)
        gtk.gtk_container_add(window, scroller)
        for number in range(int(sys.argv[2])):
            gtk.gtk_container_add(box, button("button", f"button {number}"))
gtk.gtk_widget_show_all(window)
gtk.gtk_main()
