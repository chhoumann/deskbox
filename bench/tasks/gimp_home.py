"""A home for GIMP that has started before: its list of plug-ins is made, so that it opens in seconds and says nothing
about the three procedures that the image takes away."""

from typing import Any

from reading import contained
from tasklib import HOME

FOLDER = f"{HOME}/.config/GIMP/2.10"
GIMPRC = """(check-updates no)
(show-tooltips yes)
"""


def settle_in(box: Any) -> None:
    # It would stay open, so it is ended when the list is there. The list is written in one go, at the end of the search.
    made = contained(
        """gimp-console-2.10 -i --no-data --no-fonts </dev/null >/tmp/log 2>&1 & gimp=$!
for i in $(seq 600); do [ -s /tmp/.config/GIMP/2.10/pluginrc ] && break; sleep 0.1; done
sleep 1; cp /tmp/.config/GIMP/2.10/pluginrc /out/pluginrc; kill -9 $gimp""",
        {},
        90,
    )
    box.put(f"{FOLDER}/pluginrc", made["pluginrc"])
    box.put(f"{FOLDER}/gimprc", GIMPRC)
