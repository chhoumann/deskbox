# Third-party software in the deskbox image

deskbox itself is under the [MIT License](https://github.com/chhoumann/deskbox/blob/main/LICENSE). The image also contains the software below, unmodified unless noted, under its own licenses.

| Software | License | Where the license is in the image | Source |
| --- | --- | --- | --- |
| Ubuntu 24.04 packages | Each package has its own, among them GPL, LGPL, MPL, MIT, BSD, Apache-2.0 and OFL | `/usr/share/doc/PACKAGE/copyright`, with full texts in `/usr/share/common-licenses` | See below |
| [Cua Driver](https://github.com/trycua/cua) 0.87.0 | MIT. The binary contains the Inter font (OFL-1.1), a binding made from a KDE protocol file (LGPL-2.1-or-later), other Wayland protocols (MIT, BSD-3-Clause), and Rust crates (MIT, Apache-2.0, BSD, ISC, MPL-2.0, Unicode-3.0 and similar) | `/usr/share/doc/cua-driver`: `cua-driver-crates.txt` for the crates, `THIRD_PARTY_NOTICES.md` for the rest. LGPL-2.1 and MPL-2.0 are in `/usr/share/common-licenses` | [Tag `cua-driver-rs-v0.87.0`](https://github.com/trycua/cua/tree/cua-driver-rs-v0.87.0/libs/cua-driver) |
| [noVNC](https://github.com/novnc/noVNC) 1.7.0 | MPL-2.0. Its pages and styles are BSD-2-Clause, its images CC BY-SA 3.0, its Orbitron font OFL-1.1, its copy of pako MIT | `/opt/novnc/LICENSE.txt`, `/opt/novnc/docs`, `/opt/novnc/vendor/pako/LICENSE` | `/opt/novnc` is the source |
| [websockify](https://github.com/novnc/websockify) 0.13.0 | LGPL-3.0 | `/opt/websockify/COPYING`, `/usr/share/common-licenses/GPL-3` | `/opt/websockify` is the source |

## Source of the Ubuntu packages

The image has packages under the GPL, for example ffmpeg with x264 and x265, x11vnc, Openbox and git. `dpkg-query -W` lists every package with its version. Each is the version that Ubuntu's archive had on the snapshot date that the `Dockerfile` names in `APT`, and the archive has their sources for the same date. To get one, run this in a container with network, as root. On x86_64 the second command changes nothing: it tells apt that this archive also has the packages of `ports.ubuntu.com`.

```sh
sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/ubuntu.sources
echo 'Acquire::Snapshots::URI::Host::ports.ubuntu.com "https://snapshot.ubuntu.com/ubuntu/@SNAPSHOTID@/";' >/etc/apt/apt.conf.d/snapshot
apt-get --snapshot 20261225T000000Z update
apt-get --snapshot 20261225T000000Z source --download-only x11vnc
```

deskbox changes one file of these packages, Openbox's `/etc/xdg/openbox/rc.xml`. The `Dockerfile` has the change.

## Left out

Openbox's image library, Imlib2, normally depends on Ghostscript and jbig2dec, which are under the AGPL. The image has an empty package, `deskbox-no-ghostscript`, in their place. Cua Driver's optional perception extension, which has parts under the AGPL, is not installed either.
