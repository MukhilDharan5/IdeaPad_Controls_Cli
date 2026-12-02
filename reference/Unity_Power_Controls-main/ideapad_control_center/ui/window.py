from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import APP_ID, APP_NAME
from .pages.about import AboutPage
from .pages.automation import AutomationPage
from .pages.battery import BatteryPage
from .pages.display import DisplayPage
from .pages.graphics import GraphicsPage
from .pages.hardware import HardwarePage
from .pages.performance import PerformancePage
from .pages.settings import SettingsPage
from .pages.thermal import ThermalPage
from .pages.utility import UtilityPage

PAGES = (
    ("performance", "Performance", "power-profile-performance-symbolic", PerformancePage),
    ("battery", "Battery", "battery-symbolic", BatteryPage),
    ("graphics", "Graphics", "video-display-symbolic", GraphicsPage),
    ("thermal", "Thermal", "weather-clear-symbolic", ThermalPage),
    ("display", "Display", "preferences-desktop-display-symbolic", DisplayPage),
    ("utility", "Utility", "input-keyboard-symbolic", UtilityPage),
    ("automation", "Automation", "system-run-symbolic", AutomationPage),
    ("hardware", "Hardware", "applications-engineering-symbolic", HardwarePage),
    ("settings", "Settings", "emblem-system-symbolic", SettingsPage),
    ("about", "About", "help-about-symbolic", AboutPage),
)
ADVANCED_PAGES = frozenset({"graphics", "thermal", "hardware", "about"})
CATEGORIES = {"performance": {"cpu"}, "battery": {"battery"}, "graphics": {"gpu"},
              "thermal": {"thermal", "gpu"}, "display": set(), "automation": {"battery"},
              "utility": set(), "hardware": set(), "settings": set(), "about": set(), "search": set()}


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=APP_NAME, default_width=1020, default_height=760)
        self.app = app
        self.set_size_request(360, 360)
        self.set_icon_name(APP_ID)
        self.add_css_class("ideapad-control-center")
        self.current_page = "performance"
        self.advanced_mode = None
        self.pages = {}
        self.sidebar_rows = {}
        self.search_rows = []
        self.state_surface = None
        self.overlay = Adw.ToastOverlay()
        self.split = Adw.NavigationSplitView(min_sidebar_width=250, max_sidebar_width=300)
        self.overlay.set_child(self.split)
        self.set_content(self.overlay)
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 720sp"))
        breakpoint.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(breakpoint)

        sidebar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Gtk.Label(label=APP_NAME, wrap=True))
        sidebar.add_top_bar(header)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.sidebar = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.sidebar.add_css_class("navigation-sidebar")
        self.sidebar.add_css_class("category-list")
        self.sidebar.connect("row-selected", self.selected)
        for key, title, icon, cls in PAGES:
            row = Gtk.ListBoxRow()
            row.page_key = key
            content = Gtk.Box(spacing=12)
            image = Gtk.Image.new_from_icon_name(icon)
            image.set_pixel_size(24)
            content.append(image)
            content.append(Gtk.Label(label=title, xalign=0, hexpand=True))
            row.set_child(content)
            self.sidebar.append(row)
            self.sidebar_rows[key] = row
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(self.sidebar)
        box.append(scroll)
        sidebar.set_content(box)
        self.split.set_sidebar(Adw.NavigationPage.new(sidebar, APP_NAME))

        content = Adw.ToolbarView()
        content.add_css_class("tab-content")
        self.content_header = Adw.HeaderBar()
        self.search_button = Gtk.ToggleButton(icon_name="system-search-symbolic", tooltip_text="Search settings (Ctrl+F)")
        self.search_button.connect("toggled", self.toggle_search)
        self.content_header.pack_start(self.search_button)
        self.search_entry = Gtk.SearchEntry(placeholder_text="Search settings", hexpand=True)
        self.search_entry.set_max_width_chars(32)
        self.search_entry.connect("search-changed", self.search_changed)
        self.search_entry.connect("stop-search", lambda *_: self.search_button.set_active(False))
        self.content_menu = Gtk.MenuButton(icon_name="open-menu-symbolic", tooltip_text="Main menu")
        self.content_header.pack_end(self.content_menu)
        content.add_top_bar(self.content_header)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=150, vexpand=True)
        for key, title, icon, cls in PAGES:
            page = cls(app)
            self.pages[key] = page
            self.stack.add_named(page, key)
        self.search_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.search_list.add_css_class("boxed-list")
        self.search_list.connect("row-activated", self.search_activated)
        self.search_status = Adw.StatusPage(title="Search Settings", description="Find hardware controls and application preferences", icon_name="system-search-symbolic")
        search_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=24, margin_bottom=24, margin_start=18, margin_end=18)
        search_box.append(self.search_list)
        search_box.append(self.search_status)
        clamp = Adw.Clamp(maximum_size=720, tightening_threshold=600, child=search_box)
        search_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=clamp)
        self.stack.add_named(search_scroll, "search")
        content.set_content(self.stack)
        self.content_page = Adw.NavigationPage.new(content, "Performance")
        self.content_page.set_tag("content")
        self.split.set_content(self.content_page)
        self.connect("close-request", self.on_close)
        self.connect("map", self.on_map)
        self.connect("unmap", lambda *_: app.schedule_poll())
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.key_pressed)
        self.add_controller(keys)
        self.apply_mode()
        initial = app.settings.get_string("last-page") if app.settings.get_boolean("remember-page") else "performance"
        self.navigate(initial if initial in self.pages and self.sidebar_rows[initial].get_visible() else "performance", show=False)
        self.update()

    def on_map(self, *_):
        surface = self.get_surface()
        if surface and surface != self.state_surface:
            surface.connect("notify::state", lambda *_: self.app.schedule_poll())
            self.state_surface = surface
        self.app.schedule_poll(immediate=True)

    def monitoring_visible(self):
        if not self.get_mapped():
            return False
        surface = self.get_surface()
        return not (surface and surface.get_state() & Gdk.ToplevelState.MINIMIZED)

    def key_pressed(self, controller, keyval, keycode, state):
        if state & Gdk.ModifierType.CONTROL_MASK and keyval in (Gdk.KEY_f, Gdk.KEY_F):
            self.search_button.set_active(True)
            self.search_entry.grab_focus()
            return True
        if keyval == Gdk.KEY_Escape and self.search_button.get_active():
            self.search_button.set_active(False)
            return True
        return False

    def selected(self, sidebar, row):
        if row:
            self.navigate(row.page_key)

    def navigate(self, key, show=True):
        if key not in self.pages or not self.sidebar_rows[key].get_visible():
            return
        self.current_page = key
        if self.search_button.get_active():
            self.search_button.set_active(False)
        self.stack.set_visible_child_name(key)
        self.content_page.set_title(self.pages[key].get_title())
        if self.sidebar.get_selected_row() != self.sidebar_rows[key]:
            self.sidebar.select_row(self.sidebar_rows[key])
        if show:
            self.split.set_show_content(True)
        if self.app.settings.get_boolean("remember-page"):
            self.app.settings.set_string("last-page", key)
        self.app.schedule_poll(immediate=True)

    def toggle_search(self, button):
        active = button.get_active()
        self.content_header.set_title_widget(self.search_entry if active else None)
        self.stack.set_visible_child_name("search" if active else self.current_page)
        self.content_page.set_title("Search" if active else self.pages[self.current_page].get_title())
        if active:
            self.split.set_show_content(True)
            self.search_entry.grab_focus()
            self.search_changed(self.search_entry)
        self.app.schedule_poll()

    def search_changed(self, entry):
        for row in self.search_rows:
            self.search_list.remove(row)
        self.search_rows = []
        query = entry.get_text().strip().casefold()
        if query:
            for key, page in self.pages.items():
                if not self.sidebar_rows[key].get_visible():
                    continue
                for title, subtitle, target in [(page.get_title(), page.get_description() or "", page)] + page.search_items():
                    if all(word in (page.get_title() + " " + title + " " + subtitle).casefold() for word in query.split()):
                        row = Adw.ActionRow(title=title, subtitle=page.get_title() + (" · " + subtitle if subtitle else ""), activatable=True)
                        row.set_subtitle_lines(2)
                        row.target_key = key
                        row.target_widget = target
                        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
                        self.search_list.append(row)
                        self.search_rows.append(row)
                        if len(self.search_rows) >= 60:
                            break
        self.search_list.set_visible(bool(self.search_rows))
        self.search_status.set_visible(not self.search_rows)
        self.search_status.set_title("No Results" if query else "Search Settings")
        self.search_status.set_description("Try a different setting or hardware feature" if query else "Find hardware controls and application preferences")

    def search_activated(self, listing, row):
        self.navigate(row.target_key)
        row.target_widget.grab_focus()

    def update(self):
        for page in self.pages.values():
            page.update(self.app.hardware, self.app.snapshot)
        self.apply_mode()

    def apply_mode(self):
        advanced = self.app.settings.get_boolean("advanced-mode")
        changed = advanced != self.advanced_mode
        self.advanced_mode = advanced
        for key, page in self.pages.items():
            allowed = advanced or key not in ADVANCED_PAGES
            page.apply_mode(advanced)
            self.sidebar_rows[key].set_visible(allowed)
            page.set_visible(allowed)
        if not self.sidebar_rows[self.current_page].get_visible():
            self.navigate("performance", show=False)
        if changed:
            menu = Gio.Menu()
            if advanced:
                menu.append("Refresh Hardware", "app.refresh")
                menu.append("Export Diagnostics…", "app.export")
            menu.append("Quit", "app.quit")
            self.content_menu.set_menu_model(menu)
        if self.search_button.get_active():
            self.search_changed(self.search_entry)

    def toast(self, text):
        self.overlay.add_toast(Adw.Toast.new(text))

    def on_close(self, *_):
        if self.app.display_revert:
            self.app.revert_display()
        self.app.window = None
        self.app.schedule_poll()
        return False
