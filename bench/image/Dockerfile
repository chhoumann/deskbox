# deskbox plus every app that the tasks use. All downloads are pinned, and nothing needs the network at run time. arms.py
# builds it on the published 0.2.0, or on the image of another version as BASE.
ARG BASE=ghcr.io/chhoumann/deskbox@sha256:bca42509dd04ab80d2b508b667ac33e76f2ab288b1a91f5c6e1628bea635ec6a
FROM $BASE AS writelog
RUN apt-get -y --snapshot 20261225T000000Z update \
 && apt-get -y --no-install-recommends --snapshot 20261225T000000Z install gcc libc6-dev
COPY writelog.c /
RUN gcc -Wall -Wextra -Werror -Wno-misleading-indentation -O2 -shared -fPIC -o /writelog.so /writelog.c

FROM $BASE

ARG APT="apt-get -y --no-install-recommends --snapshot 20261225T000000Z"
RUN $APT update \
 && $APT install inkscape blender unzip python3 python3-gi gir1.2-gtk-3.0 python3-numpy python3-pil fonts-noto-core \
 && rm -rf /var/lib/apt/lists/*

ADD --checksum=sha256:bab3d35844e4db61a3393fef2347fb6c8f41d2e8a5eaafb2aa87e4696684d859 \
    https://storage.googleapis.com/chrome-for-testing-public/161.0.8219.4/linux64/chrome-linux64.zip /tmp/chrome.zip
RUN unzip -q /tmp/chrome.zip -d /opt && mv /opt/chrome-linux64 /opt/chrome \
 && chmod -R a+rX /opt/chrome && rm /tmp/chrome.zip \
 `# No operators for Blender's Python console. The package names its modules in a list, so the file has to stay.` \
 && f=/usr/share/blender/scripts/startup/bl_operators/console.py && test -f $f && echo 'classes = ()' >$f \
 && install -d -m 1777 /var/bench

# LibreOffice, GIMP, and what a chain over several programs needs. The scripts of gThumb and the custom actions of Thunar
# start any command, so both add-ons go.
RUN $APT update \
 && $APT install libreoffice-calc libreoffice-writer libreoffice-gtk3 gimp evince thunar gthumb webp-pixbuf-loader poppler-utils \
 && rm -rf /var/lib/apt/lists/* \
 && rm /usr/lib/*/thunarx-3/thunar-uca.so /usr/lib/*/gthumb/extensions/list_tools.extension \
 && rm -f /usr/lib/*/gthumb/extensions/liblist_tools.so

# GIMP takes a plug-in's procedure only when its texts are UTF-8. One wrong byte in the description of the Script-Fu
# console, of the server for other programs and of the evaluation of code leaves these three out. Filters written in
# Script-Fu stay.
RUN python3 -c 'p = "/usr/lib/gimp/2.0/plug-ins/script-fu/script-fu"; b = open(p, "rb").read(); \
texts = [b"Interactive console for Script-Fu development", b"Server for remote Script-Fu operation", b"Evaluate scheme code"]; \
assert all(b.count(t) == 1 for t in texts), [b.count(t) for t in texts]; \
[b := b.replace(t, b"\xff" + t[1:]) for t in texts]; open(p, "wb").write(b)'

# Modes are set here and not taken from the checkout, whose umask can make a file unreadable for the desktop's user.
COPY --chmod=644 chrome-policy.json /etc/opt/chrome_for_testing/policies/managed/bench.json
COPY --chmod=644 menu.xml /etc/xdg/openbox/menu.xml
COPY --chmod=644 libreoffice.xcd /usr/lib/libreoffice/share/registry/zz-bench.xcd
COPY --chmod=644 blender-start.py /usr/local/share/
COPY --chmod=755 bench-browser bench-apps bench-blender /usr/local/bin/
COPY --from=writelog --chmod=644 /writelog.so /usr/local/lib/writelog.so
# A folder that COPY creates also gets a mode from the checkout. Without a font cache each new desktop would spend
# seconds of its first app start on building one.
RUN chmod 755 /etc/opt/chrome_for_testing /etc/opt/chrome_for_testing/policies \
    /etc/opt/chrome_for_testing/policies/managed /usr/local/share && fc-cache -f
ENV LD_PRELOAD=/usr/local/lib/writelog.so
