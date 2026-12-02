from gi.repository import Adw, GLib, Gtk


def add_row(group, row, advanced_only=False):
    group.add(row)
    group.mode_rows.append((row, advanced_only))
    return row


class Page(Adw.PreferencesPage):
    def __init__(self, app, title, description=""):
        super().__init__(title=title, description=description)
        self.app = app
        self.values = {}
        self.metric_keys = {}
        self.groups = []
        self.updating = False

    def group(self, title, description=None, advanced_only=False):
        group = Adw.PreferencesGroup(title=GLib.markup_escape_text(title))
        group.mode_rows = []
        group.advanced_only = advanced_only
        if description:
            group.set_description(description)
        self.add(group)
        self.groups.append(group)
        return group

    def control(self, group, row):
        return add_row(group, row)

    def value(self, group, key, title, subtitle="", metric=True, advanced_only=True):
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        row.set_subtitle_lines(2)
        label = Gtk.Label(label="Unavailable", xalign=1, valign=Gtk.Align.CENTER)
        label.add_css_class("dim-label")
        label.set_selectable(True)
        label.set_width_chars(14)
        label.set_max_width_chars(26)
        label.set_wrap(True)
        row.add_suffix(label)
        add_row(group, row, advanced_only=advanced_only)
        self.values[key] = (row, label)
        if metric:
            self.metric_keys[key] = key
        return row

    def info(self, group, title, subtitle, icon=None):
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        row.set_subtitle_lines(3)
        if icon:
            row.add_prefix(Gtk.Image.new_from_icon_name(icon))
        add_row(group, row, advanced_only=True)
        return row

    def button(self, group, title, subtitle, label, callback):
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        row.set_subtitle_lines(2)
        button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
        button.connect("clicked", callback)
        row.add_suffix(button)
        add_row(group, row)
        return button

    def apply_mode(self, advanced):
        for group in self.groups:
            for row, advanced_only in group.mode_rows:
                if advanced_only:
                    row.set_visible(advanced)
            group.set_visible((advanced or not group.advanced_only) and
                              any(row.get_visible() for row, _ in group.mode_rows))

    def set_value(self, key, text, tooltip=""):
        if key in self.values:
            row, label = self.values[key]
            label.set_label(text)
            label.set_tooltip_text(tooltip or None)

    def update(self, hardware, snapshot):
        self.updating = True
        try:
            for key in self.metric_keys:
                metric = snapshot.get(key)
                self.set_value(key, metric.text(0 if key.endswith(("percent", "cycles")) or key.startswith("fan-") else 1),
                               ("Calculated: " if metric.calculated else "Reported: ") + metric.source if metric.value is not None else metric.reason)
        finally:
            self.updating = False

    def search_items(self):
        items = []
        for group in self.groups:
            if not group.get_visible():
                continue
            for row, _ in group.mode_rows:
                if row.get_visible() and isinstance(row, Adw.PreferencesRow):
                    subtitle = row.get_subtitle() if hasattr(row, "get_subtitle") else ""
                    items.append((row.get_title(), subtitle, row))
        return items


class Choices(Adw.ComboRow):
    def __init__(self, title, subtitle, callback):
        super().__init__(title=title, subtitle=subtitle)
        self.items = []
        self.callback = callback
        self.syncing = False
        self.connect("notify::selected", self.changed)

    def changed(self, row, param):
        index = self.get_selected()
        if not self.syncing and index < len(self.items) and self.get_sensitive():
            self.callback(self.items[index][0])

    def sync(self, items, selected=None, enabled=True):
        self.syncing = True
        try:
            if self.items != items:
                self.items = list(items)
                self.set_model(Gtk.StringList.new([label for _, label in items] or ["Unavailable"]))
            index = next((i for i, (key, _) in enumerate(items) if key == selected), Gtk.INVALID_LIST_POSITION)
            self.set_selected(index)
            self.set_sensitive(enabled and bool(items))
        finally:
            self.syncing = False


def setting_switch(group, settings, key, title, subtitle=""):
    row = Adw.SwitchRow(title=title, subtitle=subtitle)
    settings.bind(key, row, "active", 0)
    return add_row(group, row)


class ControlSwitch:
    def __init__(self, app, key, title, subtitle):
        self.row = Adw.SwitchRow(title=title, subtitle=subtitle)
        self.app = app
        self.key = key
        self.description = subtitle
        self.syncing = False
        self.busy = False
        self.set_sensitive(False)
        self.connect("notify::active", self.changed)

    def __getattr__(self, name):
        return getattr(self.row, name)

    def changed(self, *_):
        if self.syncing or self.busy or not self.get_sensitive():
            return
        self.busy = True
        self.set_sensitive(False)
        self.app.change_control(self.key, "1" if self.get_active() else "0", self.finished)

    def finished(self):
        self.busy = False
        self.sync(self.app.hardware, self.app.snapshot)

    def sync(self, hardware, snapshot):
        if self.busy:
            return
        cap = hardware.capabilities.get(self.key)
        value = snapshot.controls.get(self.key)
        enabled = bool(cap and cap.available and hardware.supported_model and self.app.helper_available and not self.app.admin_unlock_busy and value in ("0", "1"))
        rapid = hardware.capabilities.get("rapid-charge")
        legacy_unsafe = self.key == "conservation" and value == "0" and not (rapid and rapid.available)
        if legacy_unsafe:
            enabled = False
        self.syncing = True
        self.set_active(value == "1")
        self.set_sensitive(enabled)
        self.set_subtitle(self.description if enabled else
            "A verified rapid-charge status is required to enable conservation" if legacy_unsafe else
            "Waiting for administrator authorization" if cap and cap.available and self.app.admin_unlock_busy else
            "Install the RPM system helper to change this setting" if cap and cap.available and not self.app.helper_available else
            "Current setting is unreadable; refresh hardware detection" if cap and cap.available else
            cap.reason if cap else "Hardware detection in progress")
        self.syncing = False
