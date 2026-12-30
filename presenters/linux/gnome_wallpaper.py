#!/usr/bin/python3
"""Managed GNOME wallpaper via the system Gio settings library."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit, unquote

from wayland_session import (CacheSession, MAX_BYTES, RECEIPT, Refusal, new_file,
                             peer_pid, read_regular, runtime_dir, verify_png,
                             wayland_socket)

SCHEMA = "org.gnome.desktop.background"
KEYS = ("picture-uri", "picture-uri-dark")
DISPLAY = "org.gnome.Mutter.DisplayConfig"
OWNER = b"xplanet-gnome-managed-v2\n"
FRAME = "wallpaper.png"
PENDING = ".wallpaper-new"


def require_session():
    wayland = wayland_socket()
    if ("gnome" not in os.environ.get("XDG_CURRENT_DESKTOP", "").casefold().split(":")
            or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")
            or os.environ.get("GSETTINGS_BACKEND", "dconf") != "dconf"):
        raise Refusal("requires the logged-in GNOME Wayland session and real dconf backend")
    return wayland


def display_identity(state):
    try:
        _serial, physical, logical, _props = state
        if len(logical) != 1 or len(logical[0][5]) != 1:
            raise ValueError
        x, y, scale, transform, _primary, specs, _properties = logical[0]
        if (type(scale) not in (int, float) or not 0.1 <= scale <= 8
                or type(transform) is not int or not 0 <= transform <= 7):
            raise ValueError
        spec = specs[0]
        matches = [row for row in physical if row[0] == spec]
        if len(matches) != 1:
            raise ValueError
        modes = [row for row in matches[0][1] if row[6].get("is-current") is True]
        if len(modes) != 1 or not 1 <= modes[0][1] <= 32768 or not 1 <= modes[0][2] <= 32768:
            raise ValueError
        return [list(spec), modes[0][0], modes[0][1], modes[0][2], x, y, scale, transform]
    except (TypeError, ValueError, IndexError, KeyError) as exc:
        raise Refusal("requires exactly one active, non-mirrored GNOME display") from exc


class GnomeSettings:
    """Used only in the system Python process (or an isolated test schema)."""
    def __init__(self):
        try:
            from gi.repository import Gio, GLib
        except ImportError as exc:
            raise Refusal("GNOME requires the system Python Gio bindings (python3-gi / python3-gobject)") from exc
        self.gio, self.glib = Gio, GLib
        sources = Gio.SettingsSchemaSource.get_default()
        schema = sources.lookup(SCHEMA, True) if sources is not None else None
        if schema is None or not all(schema.has_key(key) for key in (*KEYS, "picture-options")):
            raise Refusal("GNOME background settings schema is unavailable")
        self.obj = Gio.Settings.new_full(schema, None, None)

    def state(self):
        values = [self.obj.get_string(key) for key in KEYS]
        users = [self.obj.get_user_value(key) for key in KEYS]
        return dict(values=values, users=[v.unpack() if v is not None else None for v in users],
                    writable=[self.obj.is_writable(key) for key in KEYS],
                    options=self.obj.get_string("picture-options"))

    def display(self, wayland, *, require_single=True):
        bus = self.gio.bus_get_sync(self.gio.BusType.SESSION, None)
        flags = self.gio.DBusCallFlags.NO_AUTO_START

        def call(destination, path, interface, method, params=None):
            return bus.call_sync(destination, path, interface, method, params, None,
                                 flags, 2000, None).unpack()

        owner, = call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                      "org.freedesktop.DBus", "GetNameOwner",
                      self.glib.Variant("(s)", (DISPLAY,)))
        pid, = call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                    "org.freedesktop.DBus", "GetConnectionUnixProcessID",
                    self.glib.Variant("(s)", (owner,)))
        if pid != peer_pid(runtime_dir() / wayland):
            raise Refusal("GNOME display service does not own this Wayland socket")
        # Restoration concerns user-wide settings, not the current geometry.
        # Always verify the real display service/socket, but do not require a
        # single monitor to recover settings after hotplug.
        if not require_single:
            return []
        state = call(owner, "/org/gnome/Mutter/DisplayConfig", DISPLAY, "GetCurrentState")
        return display_identity(state)

    def set_both(self, expected, uri):
        if self.state() != expected or not all(expected["writable"]):
            raise Refusal("GNOME wallpaper settings changed or are locked")
        self.obj.delay()
        if not all(self.obj.set_string(key, uri) for key in KEYS):
            self.obj.revert()
            raise Refusal("could not stage both GNOME wallpaper settings")
        self.obj.apply()
        self.gio.Settings.sync()

    def restore_key(self, index, uri, original):
        key = KEYS[index]
        # Never restore a setting another program or the user already changed.
        if self.obj.get_string(key) != uri:
            return
        if not self.obj.is_writable(key):
            raise Refusal("GNOME wallpaper setting is locked; retain recovery record")
        if original is None:
            self.obj.reset(key)
        elif not self.obj.set_string(key, original):
            raise Refusal("GNOME could not restore the saved wallpaper setting")
        self.obj.apply()
        self.gio.Settings.sync()
        user = GnomeSettings().obj.get_user_value(key)
        if (user.unpack() if user is not None else None) != original:
            raise Refusal("GNOME did not confirm the original user setting")


def rpc(request):
    wayland = require_session()
    settings = GnomeSettings()
    try:
        return _rpc(request, wayland, settings)
    except settings.glib.Error as exc:
        raise Refusal("GNOME settings or display service failed") from exc


def _rpc(request, wayland, settings):
    action = request["action"]
    if action not in ("read", "read-settings", "apply", "restore"):
        raise Refusal("unknown GNOME settings action")
    display = settings.display(wayland, require_single=action in ("read", "apply"))
    if action in ("read", "read-settings"):
        return dict(settings=settings.state(), display=display)
    if action == "apply":
        if request["display"] != display:
            raise Refusal("GNOME display changed before apply")
        settings.set_both(request["expected"], request["uri"])
    elif action == "restore":
        settings.restore_key(request["index"], request["uri"], request["original"])
    return dict(settings=GnomeSettings().state(), display=display)


class GnomeBackend:
    def call(self, action, **kwargs):
        try:
            result = subprocess.run(
                ["/usr/bin/python3", "-B", str(Path(__file__).resolve()), "--settings-helper"],
                input=json.dumps(dict(action=action, **kwargs)), text=True,
                capture_output=True, timeout=7, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise Refusal("could not run the system GNOME settings helper") from exc
        if result.returncode:
            raise Refusal(result.stderr.strip()[:500] or "GNOME settings helper refused the request")
        try:
            if len(result.stdout) > 65536:
                raise ValueError
            value = json.loads(result.stdout)
            state = value["settings"]
            if (not isinstance(state["values"], list) or len(state["values"]) != 2
                    or not all(isinstance(v, str) for v in state["values"])
                    or not isinstance(state["users"], list) or len(state["users"]) != 2
                    or not all(v is None or isinstance(v, str) for v in state["users"])
                    or len(state["writable"]) != 2 or not all(type(v) is bool for v in state["writable"])
                    or not isinstance(state["options"], str) or not isinstance(value["display"], list)):
                raise ValueError
            return value
        except (ValueError, KeyError, TypeError) as exc:
            raise Refusal("invalid GNOME settings reply") from exc

    def read(self):
        return self.call("read")

    def read_settings(self):
        return self.call("read-settings")["settings"]

    def apply(self, expected, uri):
        return self.call("apply", display=expected["display"], expected=expected["settings"], uri=uri)

    def restore_key(self, index, uri, original):
        return self.call("restore", index=index, uri=uri, original=original)


class GnomeSession(CacheSession):
    def __init__(self, backend, cache, fd):
        super().__init__(backend, cache, fd, label="GNOME")
        self.uri = (cache / FRAME).as_uri()

    def receipt(self):
        try:
            raw = read_regular(RECEIPT, 16384, dir_fd=self.fd, verify_private=True)
        except FileNotFoundError:
            return None
        try:
            body = json.loads(raw)
            original = body["original"]
            if (set(body) != {"version", "original", "uri"} or body["version"] != 1
                    or body["uri"] != self.uri or not isinstance(original, list)
                    or len(original) != 2 or not all(v is None or isinstance(v, str) for v in original)
                    or self.uri in original):
                raise ValueError
            return original
        except (ValueError, TypeError, KeyError) as exc:
            raise Refusal("invalid GNOME restore receipt") from exc

    def open(self):
        if self.receipt() is not None:
            raise Refusal("a prior GNOME session needs desktop-wayland restore with the same cache")
        original = self.backend.read()
        state = original["settings"]
        if not all(state["writable"]) or state["options"] == "none":
            raise Refusal("GNOME background is disabled or wallpaper settings are locked")
        for uri in state["values"]:
            # Prevent adopting an interrupted Xplanet GNOME session from a
            # different cache as the user's original wallpaper.
            parts = urlsplit(uri)
            if parts.scheme == "file" and not parts.netloc:
                path = Path(unquote(parts.path))
                if path.name == FRAME:
                    try:
                        marker = read_regular(path.parent / ".xplanet-cache", len(OWNER), verify_private=True)
                    except (OSError, Refusal):
                        marker = None
                    if marker == OWNER:
                        raise Refusal("restore the existing Xplanet GNOME cache before starting another")
        if self.uri in state["values"] or self.uri in state["users"]:
            raise Refusal("GNOME already references this managed frame")
        return original

    def check(self, original, current):
        now = self.backend.read()
        state = now["settings"]
        if (now["display"] != original["display"] or state["options"] != original["settings"]["options"]
                or not all(state["writable"])):
            raise Refusal("GNOME display or wallpaper policy changed")
        if current:
            if state["values"] != [self.uri] * 2 or state["users"] != [self.uri] * 2:
                raise Refusal("GNOME wallpaper selection changed")
        elif now != original:
            raise Refusal("GNOME wallpaper selection changed before start")
        return now

    def publish(self, original, current, data):
        self.check(original, current)
        if current and read_regular(FRAME, MAX_BYTES, dir_fd=self.fd, verify_private=True) == data:
            return FRAME
        verify_png(data)
        self.remove(PENDING)
        new_file(self.fd, PENDING, data)
        # Recheck just before the atomic rename; never overwrite a symlink,
        # hardlink or non-private file in an app-owned cache.
        try:
            read_regular(FRAME, MAX_BYTES, dir_fd=self.fd, verify_private=True)
        except FileNotFoundError:
            pass
        expected = self.check(original, current)
        if not current:
            self.write_receipt(dict(version=1, original=original["settings"]["users"], uri=self.uri))
        os.replace(PENDING, FRAME, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        os.fsync(self.fd)
        if not current:
            observed = self.backend.apply(expected, self.uri)
            if observed["settings"]["values"] != [self.uri] * 2 or observed["settings"]["users"] != [self.uri] * 2:
                raise Refusal("GNOME did not confirm both wallpaper settings")
        return FRAME

    def restore(self):
        original = self.receipt()
        if original is not None:
            for index, value in enumerate(original):
                state = self.backend.read_settings()
                if state["values"][index] == self.uri:
                    self.backend.restore_key(index, self.uri, value)
            state = self.backend.read_settings()
            if self.uri in state["values"] or self.uri in state["users"]:
                raise Refusal("GNOME still references the managed frame; keep recovery files")
            self.remove(RECEIPT)
        # If there is no receipt, only remove a pending frame we prepared,
        # never a potentially referenced picture without checking the keys.
        self.remove(PENDING)
        state = self.backend.read_settings()
        if self.uri not in state["values"] and self.uri not in state["users"]:
            self.remove(FRAME)
        os.fsync(self.fd)
        return original is not None


def main():
    try:
        if sys.argv[1:] == ["--settings-helper"]:
            print(json.dumps(rpc(json.load(sys.stdin))))
        elif len(sys.argv) == 3 and sys.argv[1] == "--check-frame":
            data = read_regular(Path(sys.argv[2]), MAX_BYTES)
            verify_png(data)
            print(hashlib.sha256(data).hexdigest())
        else:
            raise Refusal("use desktop-wayland for wallpaper management")
    except (OSError, ValueError, RuntimeError, Refusal, ImportError) as exc:
        print(f"Xplanet GNOME: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
