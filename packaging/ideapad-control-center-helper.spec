Name: ideapad-control-center-helper
Version: 0.1.0
Release: 3%{?dist}
Summary: Polkit hardware helper for IdeaPad Controls
License: GPL-3.0-or-later
Source0: %{name}-%{version}.tar.gz
BuildArch: noarch
BuildRequires: systemd-rpm-macros
Requires: python3, python3-gobject, python3-evdev, polkit, dbus
%{?systemd_requires}
Conflicts: ideapad-control-center
%global appid io.github.ideapadcontrolcenter.IdeapadControlCenter

%description
Installs the D-Bus activated hardware helper for the Lenovo IdeaPad 82K2.

%prep
%autosetup

%install
share=%{_datadir}/ideapad-control-center
mkdir -p %{buildroot}$share
cp -r ideapad_control_center %{buildroot}$share/
install -d %{buildroot}%{_libexecdir}
cat > %{buildroot}%{_libexecdir}/%{name} <<'PY'
#!/usr/bin/python3 -I
import sys
sys.path.insert(0, "%{_datadir}/ideapad-control-center")
from ideapad_control_center.helper.service import main
main()
PY
chmod 755 %{buildroot}%{_libexecdir}/%{name}
install -Dm644 packaging/%{appid}.policy %{buildroot}%{_datadir}/polkit-1/actions/%{appid}.policy
install -Dm644 packaging/%{appid}.Helper.service %{buildroot}%{_datadir}/dbus-1/system-services/%{appid}.Helper.service
install -Dm644 packaging/%{appid}.Helper.conf %{buildroot}%{_datadir}/dbus-1/system.d/%{appid}.Helper.conf
install -Dm644 packaging/%{name}.service %{buildroot}%{_unitdir}/%{name}.service

%post
%systemd_post %{name}.service

%preun
%systemd_preun %{name}.service

%postun
%systemd_postun_with_restart %{name}.service

%files
%license LICENSE
%{_libexecdir}/%{name}
%{_datadir}/ideapad-control-center/
%{_datadir}/polkit-1/actions/%{appid}.policy
%{_datadir}/dbus-1/system-services/%{appid}.Helper.service
%{_datadir}/dbus-1/system.d/%{appid}.Helper.conf
%{_unitdir}/%{name}.service

%changelog
* Wed Dec 02 2026 IdeaPad Controls contributors - 0.1.0-3
- Read and set the 82K2 firmware mode through the optional acpi_call interface.
* Wed Dec 02 2026 IdeaPad Controls contributors - 0.1.0-2
- Add hardware control for the Lenovo GameZone power mode.
* Wed Dec 02 2026 IdeaPad Controls contributors - 0.1.0-1
- Package the standalone hardware helper.
