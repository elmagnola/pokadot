"""Minimal KDE StatusNotifierItem and com.canonical.dbusmenu service."""

from __future__ import annotations

import logging
from typing import Iterable

import dbus
import dbus.service
from gi.repository import GLib

SNI_NAME = "org.kde.StatusNotifierItem"
SNI_PATH = "/StatusNotifierItem"
MENU_NAME = "com.canonical.dbusmenu"
MENU_PATH = "/MenuBar"
WATCHER_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
WATCHER_INTERFACE = "org.kde.StatusNotifierWatcher"
PROPERTIES_INTERFACE = "org.freedesktop.DBus.Properties"

MENU_ENABLED = 1
MENU_SEPARATOR_ONE = 2
MENU_OPEN_DECK = 3
MENU_OPEN_CONFIG = 4
MENU_SEPARATOR_TWO = 5
MENU_EXIT = 6
MENU_ITEMS = (MENU_ENABLED, MENU_SEPARATOR_ONE, MENU_OPEN_DECK, MENU_OPEN_CONFIG, MENU_SEPARATOR_TWO, MENU_EXIT)

REGISTRATION_RETRY_SECONDS = 5
EMPTY_PIXMAPS = dbus.Array([], signature="(iiay)")

log = logging.getLogger("pokadot.tray")


def connect_session_bus() -> dbus.Bus:
    from dbus.mainloop.glib import DBusGMainLoop

    DBusGMainLoop(set_as_default=True)
    return dbus.SessionBus()


def own_name(bus: dbus.Bus, name: str) -> dbus.service.BusName:
    return dbus.service.BusName(name, bus, do_not_queue=True)


def _variant(layout: dbus.Struct) -> dbus.Struct:
    return dbus.Struct(layout, signature="ia{sv}av", variant_level=1)


class TrayCallbacks:
    def is_core_on(self) -> bool:
        raise NotImplementedError

    def is_toggling(self) -> bool:
        raise NotImplementedError

    def toggle_core_units(self) -> None:
        raise NotImplementedError

    def open_deck(self) -> None:
        raise NotImplementedError

    def open_config(self) -> None:
        raise NotImplementedError

    def exit_tray(self) -> None:
        raise NotImplementedError


class StatusNotifierItem(dbus.service.Object):
    def __init__(
        self,
        bus: dbus.Bus,
        service_name: str,
        icon_pixmaps: dbus.Array,
        callbacks: TrayCallbacks,
        status: str = "Active",
    ) -> None:
        super().__init__(bus, SNI_PATH)
        self.service_name = service_name
        self.icon_pixmaps = icon_pixmaps
        self.callbacks = callbacks
        self._status = status

    def _properties(self) -> dict[str, object]:
        return {
            "Category": dbus.String("ApplicationStatus"),
            "Id": dbus.String("pokadot"),
            "Title": dbus.String("pokadot"),
            "Status": dbus.String(self._status),
            "WindowId": dbus.Int32(0),
            "IconThemePath": dbus.String(""),
            "IconName": dbus.String(""),
            "IconPixmap": self.icon_pixmaps,
            "OverlayIconName": dbus.String(""),
            "OverlayIconPixmap": EMPTY_PIXMAPS,
            "AttentionIconName": dbus.String(""),
            "AttentionIconPixmap": EMPTY_PIXMAPS,
            "AttentionMovieName": dbus.String(""),
            "ToolTip": dbus.Struct(
                (dbus.String("pokadot"), EMPTY_PIXMAPS, dbus.String("pokadot"), dbus.String("Button panel")),
                signature="sa(iiay)ss",
            ),
            "ItemIsMenu": dbus.Boolean(False),
            "Menu": dbus.ObjectPath(MENU_PATH),
        }

    @dbus.service.method(PROPERTIES_INTERFACE, in_signature="ss", out_signature="v")
    def Get(self, interface: str, name: str):
        properties = self._properties()
        if name not in properties:
            raise dbus.exceptions.DBusException(
                f"unknown property {name}", name="org.freedesktop.DBus.Error.InvalidArgs"
            )
        return properties[name]

    @dbus.service.method(PROPERTIES_INTERFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface: str):
        return self._properties()

    @dbus.service.method(SNI_NAME, in_signature="ii", out_signature="")
    def Activate(self, x: int, y: int) -> None:
        self._call("open_deck")

    @dbus.service.method(SNI_NAME, in_signature="ii", out_signature="")
    def SecondaryActivate(self, x: int, y: int) -> None:
        pass

    @dbus.service.method(SNI_NAME, in_signature="ii", out_signature="")
    def ContextMenu(self, x: int, y: int) -> None:
        pass

    @dbus.service.method(SNI_NAME, in_signature="is", out_signature="")
    def Scroll(self, delta: int, orientation: str) -> None:
        pass

    @dbus.service.method(SNI_NAME, in_signature="s", out_signature="")
    def ProvideXdgActivationToken(self, token: str) -> None:
        pass

    @dbus.service.signal(SNI_NAME, signature="")
    def NewIcon(self) -> None:
        pass

    @dbus.service.signal(SNI_NAME, signature="s")
    def NewStatus(self, status: str) -> None:
        pass

    @dbus.service.signal(SNI_NAME, signature="")
    def NewTitle(self) -> None:
        pass

    @dbus.service.signal(SNI_NAME, signature="")
    def NewToolTip(self) -> None:
        pass

    @dbus.service.signal(SNI_NAME, signature="")
    def NewMenu(self) -> None:
        pass

    @dbus.service.signal(SNI_NAME, signature="")
    def NewAttentionIcon(self) -> None:
        pass

    @dbus.service.signal(SNI_NAME, signature="")
    def NewOverlayIcon(self) -> None:
        pass

    def set_status(self, status: str) -> None:
        if status == self._status:
            return
        self._status = status
        self.NewStatus(status)

    @property
    def status(self) -> str:
        return self._status

    def _call(self, name: str) -> None:
        getattr(self.callbacks, name)()


class DbusMenu(dbus.service.Object):
    def __init__(self, bus: dbus.Bus, callbacks: TrayCallbacks) -> None:
        super().__init__(bus, MENU_PATH)
        self.callbacks = callbacks
        self.revision = 1

    def _properties(self) -> dict[str, object]:
        return {
            "Version": dbus.UInt32(3),
            "TextDirection": dbus.String("ltr"),
            "Status": dbus.String("normal"),
            "IconThemePath": dbus.Array([], signature="s"),
        }

    @dbus.service.method(PROPERTIES_INTERFACE, in_signature="ss", out_signature="v")
    def Get(self, interface: str, name: str):
        properties = self._properties()
        if name not in properties:
            raise dbus.exceptions.DBusException(
                f"unknown property {name}", name="org.freedesktop.DBus.Error.InvalidArgs"
            )
        return properties[name]

    @dbus.service.method(PROPERTIES_INTERFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface: str):
        return self._properties()

    def _item_properties(self, item_id: int) -> dict[str, object]:
        if item_id == 0:
            return {"children-display": dbus.String("submenu")}
        if item_id in (MENU_SEPARATOR_ONE, MENU_SEPARATOR_TWO):
            return {"type": dbus.String("separator"), "visible": dbus.Boolean(True)}
        if item_id == MENU_ENABLED:
            return {
                "label": dbus.String("Enabled"),
                "enabled": dbus.Boolean(not self.callbacks.is_toggling()),
                "visible": dbus.Boolean(True),
                "type": dbus.String("standard"),
                "toggle-type": dbus.String("check"),
                "toggle-state": dbus.Int32(1 if self.callbacks.is_core_on() else 0),
            }
        labels = {MENU_OPEN_DECK: "Open deck", MENU_OPEN_CONFIG: "Open config", MENU_EXIT: "Exit"}
        return {
            "label": dbus.String(labels.get(item_id, "")),
            "enabled": dbus.Boolean(True),
            "visible": dbus.Boolean(True),
            "type": dbus.String("standard"),
        }

    def _layout(self, item_id: int, children: Iterable[dbus.Struct] = ()) -> dbus.Struct:
        return dbus.Struct(
            (
                dbus.Int32(item_id),
                dbus.Dictionary(self._item_properties(item_id), signature="sv"),
                dbus.Array([_variant(child) for child in children], signature="v"),
            ),
            signature="ia{sv}av",
        )

    @dbus.service.method(MENU_NAME, in_signature="iias", out_signature="u(ia{sv}av)")
    def GetLayout(self, parent_id: int, recursion_depth: int, property_names: list[str]):
        if parent_id == 0:
            children = [] if recursion_depth == 0 else [self._layout(item) for item in MENU_ITEMS]
        else:
            children = []
        return dbus.UInt32(self.revision), self._layout(parent_id, children)

    @dbus.service.method(MENU_NAME, in_signature="aias", out_signature="a(ia{sv})")
    def GetGroupProperties(self, ids: list[int], property_names: list[str]):
        wanted = list(ids) if ids else [0, *MENU_ITEMS]
        return dbus.Array(
            [
                dbus.Struct(
                    (
                        dbus.Int32(item_id),
                        dbus.Dictionary(self._item_properties(item_id), signature="sv"),
                    ),
                    signature="ia{sv}",
                )
                for item_id in wanted
            ],
            signature="(ia{sv})",
        )

    @dbus.service.method(MENU_NAME, in_signature="is", out_signature="v")
    def GetProperty(self, item_id: int, name: str):
        properties = self._item_properties(item_id)
        if name not in properties:
            raise dbus.exceptions.DBusException(
                f"unknown menu property {name}", name="org.freedesktop.DBus.Error.InvalidArgs"
            )
        return properties[name]

    @dbus.service.method(MENU_NAME, in_signature="isvu", out_signature="")
    def Event(self, item_id: int, event_id: str, data, timestamp: int) -> None:
        if event_id != "clicked":
            return
        if item_id == MENU_ENABLED:
            self.callbacks.toggle_core_units()
        elif item_id == MENU_OPEN_DECK:
            self.callbacks.open_deck()
        elif item_id == MENU_OPEN_CONFIG:
            self.callbacks.open_config()
        elif item_id == MENU_EXIT:
            self.callbacks.exit_tray()

    @dbus.service.method(MENU_NAME, in_signature="a(isvu)", out_signature="ai")
    def EventGroup(self, events: list[tuple[int, str, object, int]]):
        for item_id, event_id, data, timestamp in events:
            self.Event(item_id, event_id, data, timestamp)
        return dbus.Array([], signature="i")

    @dbus.service.method(MENU_NAME, in_signature="i", out_signature="b")
    def AboutToShow(self, item_id: int) -> bool:
        return False

    @dbus.service.method(MENU_NAME, in_signature="ai", out_signature="aiai")
    def AboutToShowGroup(self, ids: list[int]):
        return dbus.Array([], signature="i"), dbus.Array([], signature="i")

    @dbus.service.signal(MENU_NAME, signature="ui")
    def LayoutUpdated(self, revision: int, parent: int) -> None:
        pass

    def refresh(self) -> None:
        self.revision += 1
        self.LayoutUpdated(self.revision, 0)


class StatusNotifierRegistrar:
    def __init__(self, bus: dbus.Bus, service_name: str) -> None:
        self.bus = bus
        self.service_name = service_name
        self._retry_source: int | None = None
        bus.add_signal_receiver(
            self._on_name_owner_changed,
            signal_name="NameOwnerChanged",
            dbus_interface="org.freedesktop.DBus",
            bus_name="org.freedesktop.DBus",
        )

    def register(self) -> bool:
        try:
            watcher = self.bus.get_object(WATCHER_NAME, WATCHER_PATH)
            watcher.RegisterStatusNotifierItem(
                self.service_name, dbus_interface=WATCHER_INTERFACE
            )
        except dbus.exceptions.DBusException as error:
            log.debug("status notifier watcher is not available yet: %s", error)
            self._schedule_retry()
            return False
        if self._retry_source is not None:
            GLib.source_remove(self._retry_source)
            self._retry_source = None
        log.info("registered %s with %s", self.service_name, WATCHER_NAME)
        return True

    def start(self) -> None:
        if not self.register():
            self._schedule_retry()

    def _schedule_retry(self) -> None:
        if self._retry_source is None:
            self._retry_source = GLib.timeout_add_seconds(
                REGISTRATION_RETRY_SECONDS, self._retry
            )

    def _retry(self) -> bool:
        self._retry_source = None
        if not self.register():
            self._schedule_retry()
        return False

    def _on_name_owner_changed(self, name: str, old_owner: str, new_owner: str) -> None:
        if name == WATCHER_NAME and new_owner:
            self.register()


def icon_pixmaps(pixmaps: Iterable[tuple[int, int, bytes]]) -> dbus.Array:
    return dbus.Array(
        [
            dbus.Struct(
                (dbus.Int32(width), dbus.Int32(height), dbus.ByteArray(data)),
                signature="iiay",
            )
            for width, height, data in pixmaps
        ],
        signature="(iiay)",
    )
