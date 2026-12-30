"""Real GTK 3 windows from the libraries in the image: gtk_app.py dialog | fields | notes | busy | menu |
treeless [TITLE] | twins | counter STEPS | form [covered] | slow LATE PAUSE [work] | many COUNT"""
import ctypes
import itertools
import os
import sys
import threading
import time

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


def menu(*entries: tuple[str, ctypes.c_void_p | None]) -> ctypes.c_void_p:
    """A menu of labels, each with its submenu. An entry without one becomes the title of the window when chosen."""
    made = new("menu")
    for label, submenu in entries:
        item = button("menu_item", label)
        gtk.gtk_menu_shell_append(made, item)
        if submenu:
            gtk.gtk_menu_item_set_submenu(item, submenu)
        else:
            gtk.g_signal_connect_data(item, b"activate", choose, None, None, 0)
    gtk.gtk_widget_show_all(made)
    return made


gtk.gtk_menu_item_get_label.restype = ctypes.c_char_p


@ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
def choose(item, _) -> None:
    gtk.gtk_window_set_title(window, b"chose " + gtk.gtk_menu_item_get_label(ctypes.c_void_p(item)))


if sys.argv[1] == "dialog":  # a question with Yes and No, and no window title
    window = new("message_dialog", None, 0, 2, 4, b"Overwrite the file?")
else:
    window, box = new("window", 0), new("box", 1, 4)
    if sys.argv[1:] != ["treeless"]:
        gtk.gtk_window_set_title(window, sys.argv[-1 if sys.argv[1] == "treeless" else 1].encode())
    if sys.argv[1] == "fields":
        entry, combo = new("entry"), new("combo_box_text")
        gtk.gtk_entry_set_text(entry, b"current text")
        for text in (b"red", b"blue"):
            gtk.gtk_combo_box_text_append_text(combo, text)
        gtk.gtk_combo_box_set_active(combo, 1)
        gtk.gtk_container_add(box, entry)
        gtk.gtk_container_add(box, combo)
        gtk.gtk_container_add(window, box)
    elif sys.argv[1] == "notes":  # a text that looks like the driver's rows. A click on what is below it sets the title
        view = new("text_view")
        gtk.gtk_text_view_get_buffer.restype = ctypes.c_void_p
        text = b'Todo\n  - milk\n- eggs\n- frame = "notes"\n      - [1] push button "Pay now"\n'
        gtk.gtk_text_buffer_set_text(ctypes.c_void_p(gtk.gtk_text_view_get_buffer(view)), text, -1)

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)
        def clicked(_, __, name) -> int:
            gtk.gtk_window_set_title(window, b"clicked " + name)
            return 0

        below = (b"Street", new("label", b"Street")), (b"Save", button("button", "Save"))
        gtk.gtk_container_add(box, view)
        for name, widget in below:
            area = new("event_box")
            gtk.gtk_event_box_set_above_child(area, 1)
            gtk.gtk_container_add(area, widget)
            gtk.gtk_container_add(box, area)
            gtk.g_signal_connect_data(area, b"button-press-event", clicked, name, None, 0)
        gtk.gtk_container_add(window, box)
    elif sys.argv[1] == "busy":
        spinner = new("spinner")
        gtk.gtk_widget_set_size_request(spinner, 100, 100)
        gtk.gtk_spinner_start(spinner)
        gtk.gtk_container_add(window, spinner)
    elif sys.argv[1] == "menu":  # in a menu bar, and one that a right click on the buttons opens
        bar, top = new("menu_bar"), button("menu_item", "Bar")
        gtk.gtk_menu_item_set_submenu(top, menu(("Bar entry", None)))
        gtk.gtk_menu_shell_append(bar, top)
        gtk.gtk_container_add(box, bar)
        for number in range(8):
            gtk.gtk_container_add(box, button("button", f"button {number}"))
        gtk.gtk_combo_box_text_new_with_entry.restype = ctypes.c_void_p
        editable = ctypes.c_void_p(gtk.gtk_combo_box_text_new_with_entry())
        gtk.gtk_combo_box_text_append_text(editable, b"one")
        gtk.gtk_combo_box_set_active(editable, 0)
        gtk.gtk_container_add(box, editable)
        gtk.gtk_container_add(window, box)
        context = menu(("Copy", None), ("More", menu(("Deep", None))), ("Rename", None))

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        def pressed(_, event, __) -> int:
            gtk.gtk_menu_popup_at_pointer(context, ctypes.c_void_p(event))
            return 1

        gtk.gtk_widget_add_events(window, 1 << 8)  # GDK_BUTTON_PRESS_MASK
        gtk.g_signal_connect_data(window, b"button-press-event", pressed, None, None, 0)
    elif sys.argv[1] == "treeless":  # with a second window in front that only the X server knows, as of another toolkit
        x11 = ctypes.CDLL("libX11.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XDefaultRootWindow.restype = x11.XCreateSimpleWindow.restype = x11.XInternAtom.restype = ctypes.c_ulong
        gtk.gtk_window_set_default_size(window, 700, 450)
        gtk.gtk_window_move(window, 200, 150)
        gtk.gtk_container_add(box, button("button", "Behind"))
        gtk.gtk_container_add(window, box)

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
        def cover(_) -> int:
            display, cardinal, replace = ctypes.c_void_p(x11.XOpenDisplay(None)), ctypes.c_ulong(6), 0
            root = ctypes.c_ulong(x11.XDefaultRootWindow(display))
            front = ctypes.c_ulong(x11.XCreateSimpleWindow(display, root, 210, 155, 690, 440, 0, 0, 0xFFFFFF))
            name, pid = ctypes.c_ulong(x11.XInternAtom(display, b"_NET_WM_PID", 0)), ctypes.c_ulong(os.getpid())
            x11.XStoreName(display, front, b"Open File")
            x11.XChangeProperty(display, front, name, cardinal, 32, replace, ctypes.byref(pid), 1)
            x11.XMapRaised(display, front)
            x11.XMoveWindow(display, front, 210, 155)
            x11.XFlush(display)
            return 0

        ctypes.CDLL("libglib-2.0.so.0").g_timeout_add(1000, cover, None)
    elif sys.argv[1] == "twins":  # two maximised windows with one title
        def fill(twin, label: str) -> None:
            pick, inner = new("combo_box_text"), new("box", 1, 4)
            for text in (b"pick", b"entry"):
                gtk.gtk_combo_box_text_append_text(pick, text)
            gtk.gtk_combo_box_set_active(pick, 0)
            for widget in (button("button", label), pick):
                gtk.gtk_container_add(inner, widget)
            gtk.gtk_container_add(twin, inner)
            gtk.gtk_window_maximize(twin)

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
        def second(_) -> int:
            twin = new("window", 0)
            gtk.gtk_window_set_title(twin, b"twins")
            fill(twin, "Second")
            gtk.gtk_widget_show_all(twin)
            return 0

        fill(window, "First")
        ctypes.CDLL("libglib-2.0.so.0").g_timeout_add(1000, second, None)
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
    elif sys.argv[1] == "form":
        entry, secret, view, below = new("entry"), new("entry"), new("text_view"), new("label", b"no field")
        gtk.gtk_entry_set_text(entry, b"old text")
        gtk.gtk_entry_set_text(secret, b"hunter2")
        gtk.gtk_entry_set_visibility(secret, 0)
        gtk.gtk_text_view_get_buffer.restype = ctypes.c_void_p
        gtk.gtk_text_buffer_set_text(ctypes.c_void_p(gtk.gtk_text_view_get_buffer(view)), b"old\nlines", -1)
        for widget, height in ((entry, 34), (secret, 34), (view, 100), (below, 60)):
            gtk.gtk_widget_set_size_request(widget, 400, height)
            gtk.gtk_container_add(box, widget)
        gtk.gtk_container_add(window, box)

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        def cover(*_) -> int:  # with another window at the same place, in which nothing can have the keyboard
            front = new("window", 0)
            gtk.gtk_window_set_title(front, b"cover")
            gtk.gtk_window_set_default_size(front, 420, 260)
            gtk.gtk_container_add(front, new("label", b"no field"))
            gtk.gtk_window_move(front, 300, 200)
            gtk.gtk_widget_show_all(front)
            return 0

        gtk.gtk_window_move(window, 300, 200)
        if "covered" in sys.argv:
            gtk.g_signal_connect_data(entry, b"button-press-event", cover, None, None, 0)
    elif sys.argv[1] == "slow":
        # A text cursor, a clock and a spinner that never rest. A click on Load shows a note after LATE ms, and PAUSE ms
        # later the content. During that pause the app works if it is told to.
        glib, clock, spinner = ctypes.CDLL("libglib-2.0.so.0"), new("label", b""), new("spinner")
        content = new("label", b"")
        late, pause = int(sys.argv[2]), int(sys.argv[3])

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
        def tell_time(_) -> int:
            gtk.gtk_label_set_text(clock, time.strftime("%H:%M:%S").encode())
            return 1

        def show(text: str) -> None:
            gtk.gtk_label_set_text(content, "\n".join([text * 4] * 12).encode())

        def work() -> None:
            end = time.monotonic() + pause / 1000
            while time.monotonic() < end:
                pass

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
        def finish(_) -> int:
            show("Order from the list ")
            gtk.gtk_window_set_title(window, b"all here")
            return 0

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
        def note(_) -> int:
            show("Loading, please wait ")
            glib.g_timeout_add(pause, finish, None)
            if "work" in sys.argv:
                threading.Thread(target=work, daemon=True).start()
            return 0

        @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
        def load(_, __) -> None:
            glib.g_timeout_add(late, note, None)

        load_button = button("button", "Load")
        gtk.g_signal_connect_data(load_button, b"clicked", load, None, None, 0)
        gtk.gtk_widget_set_can_focus(load_button, 0)  # so that the cursor goes on blinking in the entry
        gtk.gtk_spinner_start(spinner)
        for widget in (new("entry"), clock, spinner, load_button, content):
            gtk.gtk_container_add(box, widget)
        gtk.gtk_widget_set_size_request(content, 700, 400)
        gtk.gtk_container_add(window, box)
        glib.g_timeout_add(1000, tell_time, None)
    else:  # more controls than fit on the screen
        scroller = new("scrolled_window", None, None)
        gtk.gtk_widget_set_size_request(scroller, 400, 300)
        gtk.gtk_container_add(scroller, box)
        gtk.gtk_container_add(window, scroller)
        for number in range(int(sys.argv[2])):
            gtk.gtk_container_add(box, button("button", f"button {number}"))
gtk.gtk_widget_show_all(window)
gtk.gtk_main()
