from gi.repository import Gtk

from ... import APP_ID, APP_NAME, VERSION
from ..widgets import Page


class AboutPage(Page):
    def __init__(self, app):
        super().__init__(app, "About")
        identity = self.group("")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=24, margin_bottom=24)
        icon = Gtk.Image.new_from_icon_name(APP_ID)
        icon.set_pixel_size(96)
        box.append(icon)
        title = Gtk.Label(label=APP_NAME, wrap=True)
        title.add_css_class("title-1")
        box.append(title)
        subtitle = Gtk.Label(label="Native hardware settings for your IdeaPad", wrap=True)
        subtitle.add_css_class("dim-label")
        box.append(subtitle)
        self.control(identity, box)
        application = self.group("Application")
        self.value(application, "version", "Version", metric=False)
        self.set_value("version", VERSION)
        self.value(application, "toolkit", "Built with", metric=False)
        self.set_value("toolkit", "GTK4 · Libadwaita · Python")
        self.value(application, "license", "License", metric=False)
        self.set_value("license", "GPL-3.0-or-later")
        reference = self.group("Hardware reference")
        self.info(reference, "Lenovo IdeaPad Gaming 3 — ArchWiki", "Based on the supplied reference, revision 887020. Kernel interfaces are discovered on the running machine.")
        link = Gtk.LinkButton(uri="https://wiki.archlinux.org/title/Lenovo_IdeaPad_Gaming_3", label="Read the hardware reference", halign=Gtk.Align.START)
        self.control(reference, link)
