Name:           ideapad-control-center
Version:        0.1.0
Release:        8%{?dist}
Summary:        Singularity Control Center hardware settings for Lenovo IdeaPad laptops
License:        GPL-3.0-or-later AND CC0-1.0
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  python3
BuildRequires:  python3-gobject
BuildRequires:  python3-evdev
BuildRequires:  gtk4 >= 4.12
BuildRequires:  libadwaita >= 1.5
BuildRequires:  glib2
BuildRequires:  desktop-file-utils
BuildRequires:  appstream
BuildRequires:  systemd-rpm-macros
BuildRequires:  make
BuildRequires:  dbus-daemon
Requires:       python3
Requires:       python3-gobject
Requires:       python3-evdev
Requires:       gtk4 >= 4.12
Requires:       libadwaita >= 1.5
Requires:       polkit
Requires:       dbus
Requires:       glib2
Recommends:     tuned-ppd

%description
Singularity Control Center is work in progress (WIP) and works only on Lenovo
laptops. It has been tested only on the Lenovo IdeaPad Gaming 3 15ACH6 (82K2).
Compatibility with other Lenovo models is unverified.

A GTK4 and Libadwaita settings application for the Lenovo IdeaPad Gaming 3
15ACH6 (82K2). Includes passive telemetry, supported system power profiles,
Polkit-authorized Fn Lock, charging and boost controls, and optional Wayland display
and power source rules. It does not depend on LenovoLegionLinux.

%prep
%autosetup

%build
make schemas

%install
make install DESTDIR=%{buildroot} PREFIX=%{_prefix}
install -Dm644 LICENSE %{buildroot}%{_licensedir}/%{name}/LICENSE
install -Dm644 README.md %{buildroot}%{_docdir}/%{name}/README.md

%check
make check

%post
%systemd_post ideapad-control-center-helper.service

%preun
%systemd_preun ideapad-control-center-helper.service

%postun
%systemd_postun_with_restart ideapad-control-center-helper.service

%files
%license %{_licensedir}/%{name}/LICENSE
%doc %{_docdir}/%{name}/README.md
%doc %{_docdir}/%{name}/api.md
%doc %{_docdir}/%{name}/openapi.json
%{_bindir}/ideapad-control-center
%{_bindir}/ideapad-control-center-api
%{_libexecdir}/ideapad-control-center-helper
%{_datadir}/ideapad-control-center/
%{_datadir}/applications/io.github.ideapadcontrolcenter.IdeapadControlCenter.desktop
%{_datadir}/metainfo/io.github.ideapadcontrolcenter.IdeapadControlCenter.metainfo.xml
%{_datadir}/glib-2.0/schemas/io.github.ideapadcontrolcenter.IdeapadControlCenter.gschema.xml
%{_datadir}/icons/hicolor/scalable/apps/io.github.ideapadcontrolcenter.IdeapadControlCenter.svg
%{_datadir}/polkit-1/actions/io.github.ideapadcontrolcenter.IdeapadControlCenter.policy
%{_datadir}/dbus-1/system-services/io.github.ideapadcontrolcenter.IdeapadControlCenter.Helper.service
%{_datadir}/dbus-1/system.d/io.github.ideapadcontrolcenter.IdeapadControlCenter.Helper.conf
%{_unitdir}/ideapad-control-center-helper.service

%changelog
* Thu Oct 15 2026 Singularity Control Center contributors - 0.1.0-8
- Add Auto Fn Lock for fullscreen browser and local media playback
- Restore temporary media activation on exit, disable and app disconnect

* Mon Oct 12 2026 Singularity Control Center contributors - 0.1.0-7
- Rename application, desktop metadata, authentication prompts and API documentation

* Mon Oct 12 2026 Ideapad Control Center contributors - 0.1.0-6
- Add authenticated loopback HTTP API, asynchronous jobs and full application access
- Include a Python/CLI client, OpenAPI specification and browser request explorer

* Mon Oct 12 2026 Ideapad Control Center contributors - 0.1.0-5
- Move Fn Lock to Utility and add optional Ctrl/Shift/Alt modifier override
- Restore temporary Fn Lock changes on release, disable and disconnect

* Mon Oct 12 2026 Ideapad Control Center contributors - 0.1.0-4
- Fix nested Polkit authorization reply parsing and clean up error messages
- Authenticate on launch and retain admin access for the app connection

* Mon Oct 12 2026 Ideapad Control Center contributors - 0.1.0-3
- Add Fn Lock and session restore under Settings using ideapad_laptop

* Mon Oct 12 2026 Ideapad Control Center contributors - 0.1.0-2
- Enlarge navigation and content, move search to the content header
- Show live battery power and charging status in Basic mode

* Mon Oct 12 2026 Ideapad Control Center contributors - 0.1.0-1
- Initial native application
