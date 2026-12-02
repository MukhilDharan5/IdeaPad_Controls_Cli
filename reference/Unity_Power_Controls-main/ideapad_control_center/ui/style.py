from gi.repository import Gtk


def load_styles(display):
    provider = Gtk.CssProvider()
    provider.load_from_string("""
        .ideapad-control-center .category-list {
            font-size: 1.2em;
        }
        .ideapad-control-center .category-list > row {
            min-height: 32px;
            padding: 8px 12px;
        }
        .ideapad-control-center .tab-content {
            font-size: 1.08em;
        }
    """)
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    return provider
