# One private X11 desktop. Everything downloaded is pinned: the base by digest, apt by snapshot date
# (packages are signature checked), the rest by SHA-256.

# Cua Driver for each platform. Docker downloads only the one that it builds for.
FROM scratch AS cua-amd64
ADD --checksum=sha256:80206d5a4573f9f8ed033dcadb5b2ceb35fc0b74bfd3074756f609b5c8bed131 \
    https://github.com/trycua/cua/releases/download/cua-driver-rs-v0.87.0/cua-driver-rs-0.87.0-linux-x86_64-binary.tar.gz /cua.tgz
FROM scratch AS cua-arm64
ADD --checksum=sha256:3891e5b76ecb86f8247401942aecf3a82b31945206a0191abf8e8754fc104003 \
    https://github.com/trycua/cua/releases/download/cua-driver-rs-v0.87.0/cua-driver-rs-0.87.0-linux-arm64-binary.tar.gz /cua.tgz
FROM cua-$TARGETARCH AS cua

FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09

# Openbox's image library would bring in Ghostscript (AGPL) through libspectre1, only to draw PostScript icons.
# This empty package takes the place of libspectre1. `apt-get install libspectre1` brings the real one back.
RUN mkdir -p /tmp/stub/DEBIAN \
 && printf '%s\n' 'Package: deskbox-no-ghostscript' 'Version: 1' 'Architecture: all' 'Maintainer: deskbox' \
    'Provides: libspectre1 (= 0.2.12)' 'Description: Stands in for libspectre1, to leave out Ghostscript' \
    >/tmp/stub/DEBIAN/control \
 && dpkg-deb --build /tmp/stub /tmp/stub.deb && dpkg --install /tmp/stub.deb && rm -r /tmp/stub /tmp/stub.deb

# apt does not know that the snapshot server also has the packages of ports.ubuntu.com, where those for arm64 come from.
ARG APT="apt-get -y --no-install-recommends --snapshot 20261225T000000Z \
    -o Acquire::Snapshots::URI::Host::ports.ubuntu.com=https://snapshot.ubuntu.com/ubuntu/@SNAPSHOTID@/"
ENV DEBIAN_FRONTEND=noninteractive
# The snapshot server is HTTPS only and the base image has no CA certificates, so the first install
# skips the TLS check. apt still verifies the archive's signature.
RUN $APT -o Acquire::https::Verify-Peer=false update \
 && $APT -o Acquire::https::Verify-Peer=false install ca-certificates \
 `# The base can be older than the snapshot, and the notices promise that the snapshot has all sources.` \
 && $APT -o APT::Get::Always-Include-Phased-Updates=true dist-upgrade \
 && $APT install \
    xvfb openbox dbus at-spi2-core x11vnc ffmpeg xclip x11-utils python3-minimal libpython3-stdlib socat git \
    `# what GTK, Qt, Electron and OpenGL apps commonly expect to find` \
    libgtk-3-0t64 libgtk-4-1 libnss3 libasound2t64 libgbm1 libxss1 libxtst6 libsecret-1-0 libnotify4 \
    libgl1 libegl1 libgl1-mesa-dri libglx-mesa0 libopengl0 libxxf86vm1 libsm6 libice6 libxkbcommon-x11-0 \
    libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 \
    libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 adwaita-icon-theme xdg-utils \
    fonts-dejavu-core fonts-liberation fonts-noto-color-emoji \
 && rm -rf /var/lib/apt/lists/* \
 `# The published image must stay free of AGPL software: an update that brings some in fails here.` \
 && ! grep -lE '^License: AGPL' /usr/share/doc/*/copyright

COPY --from=cua /cua.tgz /tmp/
ADD --checksum=sha256:b1003a11b6e6e8d8f7f5e5586daae7f8ca651d8aee0aa155ff9ac841c48f52c6 \
    https://github.com/novnc/noVNC/archive/refs/tags/v1.7.0.tar.gz /tmp/novnc.tgz
ADD --checksum=sha256:b6413e364efd04f3c92ec8c17747e3c4adc20157c2ef1c5d019a26d944a46df8 \
    https://github.com/novnc/websockify/archive/refs/tags/v0.13.0.tar.gz /tmp/websockify.tgz
RUN mkdir -p /opt/novnc /opt/websockify \
 && tar xzf /tmp/cua.tgz -C /usr/local/bin cua-driver \
 && tar xzf /tmp/novnc.tgz -C /opt/novnc --strip-components=1 \
 && tar xzf /tmp/websockify.tgz -C /opt/websockify --strip-components=1 \
 && rm /tmp/*.tgz \
 `# One virtual desktop, and no window manager hotkeys that would hide an app's own: by default a wheel` \
 `# turn beside a window switches to an empty desktop and ctrl+alt+arrows never reach the app.` \
 `# Typing a letter without a key changes the keyboard map. Binding the two hotkeys again each time would keep` \
 `# Openbox busy, and clicks wait for it.` \
 && sed -i -e 's|<number>4</number>|<number>1</number>|' -e '/<keyboard>/,/<\/keyboard>/c\
<keyboard><rebindOnMappingNotify>no</rebindOnMappingNotify><keybind key="A-Tab"><action name="NextWindow"/></keybind><keybind key="A-F4"><action name="Close"/></keybind></keyboard>' \
    /etc/xdg/openbox/rc.xml \
 && install -d -m 1777 /home/agent /tmp/.X11-unix && mkdir /usr/share/doc/deskbox /usr/share/doc/cua-driver \
 `# The container runs as the host user, whose id is only known then: desktop adds the entry D-Bus needs.` \
 `# Without capabilities or setuid, a writable passwd file gives nobody more rights.` \
 && userdel --remove ubuntu 2>/dev/null && chmod 666 /etc/passwd

COPY --chmod=755 desktop /usr/local/bin/
# The program that deskbox calls for everything it does in a desktop: PROTOCOL.md. It starts again for every call, so it
# is compiled here. Its interpreter has a name of its own, so that `pkill -f python` does not end it with a Python app.
COPY --chmod=755 inside/*.py /usr/local/lib/deskbox/
RUN python3 -m compileall -q /usr/local/lib/deskbox \
 && ln -s /usr/bin/python3 /usr/local/lib/deskbox/interpreter \
 && ln -s /usr/local/lib/deskbox/inside.py /usr/local/bin/inside

# Everything else in the image carries its own licence files. The archive of Cua Driver does not.
COPY --chmod=644 THIRD_PARTY_NOTICES.md /usr/share/doc/deskbox/
COPY --chmod=644 cua-driver-crates.txt /usr/share/doc/cua-driver/
RUN for crate in $(grep -aoE 'index\.crates\.io-[0-9a-f]+/[^/]+/' /usr/local/bin/cua-driver | cut -d/ -f2 | sort -u); do \
      grep -q "^$crate: " /usr/share/doc/cua-driver/cua-driver-crates.txt \
        || { echo "No notice for $crate. Run scripts/cua-notices again."; exit 1; }; \
    done
ADD --checksum=sha256:c0779290c1d4783169aa3dbfb55feb505e563ef8a004bbf55298ceffcfbda8d9 --chmod=644 \
    https://raw.githubusercontent.com/trycua/cua/cua-driver-rs-v0.87.0/LICENSE.md /usr/share/doc/cua-driver/
ADD --checksum=sha256:a8283559282c99a698df16b3e791cefdd1a9b09aadd67f0aad13077c064c9fbd --chmod=644 \
    https://raw.githubusercontent.com/trycua/cua/cua-driver-rs-v0.87.0/libs/cua-driver/rust/THIRD_PARTY_NOTICES.md \
    /usr/share/doc/cua-driver/
LABEL org.opencontainers.image.source=https://github.com/chhoumann/deskbox
# Images built from this one have both too, and so do their desktops. deskbox works only with its own version: up reads
# the label, and inside compares the variable with the version of the deskbox that calls it.
ENV DESKBOX_VERSION=0.5.1
LABEL deskbox.version=$DESKBOX_VERSION

# The desktop's addresses are fixed, so every `docker exec` finds it without a wrapper.
ENV HOME=/home/agent LANG=C.UTF-8 DISPLAY=:0 XDG_RUNTIME_DIR=/tmp/run DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/run/bus \
    CUA_DRIVER_RS_TELEMETRY_ENABLED=0 CUA_DRIVER_RS_UPDATE_CHECK=0 \
    ACCESSIBILITY_ENABLED=1 QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
# Containers have no FUSE, and Chromium's own sandbox needs privileges this one does not have.
ENV APPIMAGE_EXTRACT_AND_RUN=1 ELECTRON_DISABLE_SANDBOX=1
WORKDIR /home/agent
ENTRYPOINT ["desktop"]
