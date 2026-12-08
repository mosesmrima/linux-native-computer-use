# Binary package for the files build-compositor staged. Not built from this spec alone: it needs
#   --define "desktop gnome|kde" --define "stagedir /abs/path" --define "nwc_requires ..."
#   --define "nwc_version 0.1" --define "nwc_release 0.experimental2" --define "nwc_license ..."
# The corresponding sources are the pinned Fedora SRPM plus the sources tarball published with it.
%global debug_package %{nil}
%global _build_id_links none
# The private libmutter/libkwin must never satisfy another package's dependency.
%global __provides_exclude_from ^%{_libdir}/native-window-control/.*$
%global __requires_exclude ^lib(mutter-16|kwin)\\.so.*$

Name:           native-window-control-%{desktop}
Version:        %{nwc_version}
Release:        %{nwc_release}%{?dist}
Summary:        Opt-in compositor backend for consented single-window input (%{desktop})
License:        %{nwc_license}
URL:            https://github.com/mosesmrima/linux-native-computer-use
ExclusiveArch:  x86_64 aarch64
Requires:       %{nwc_requires}

%description
Contains the version-matched private compositor library, the window picker and the
codex-window-session-%{desktop} helper. Session activation is a separate per-user choice:
run codex-window-session-%{desktop} enable, then start a new Wayland login.

%prep

%build

%install
cp -a %{stagedir}/. %{buildroot}/

%files
%license %{_datadir}/licenses/%{name}
%doc %{_docdir}/%{name}
%{_bindir}/codex-window-session-%{desktop}
%dir %{_libdir}/native-window-control
%{_libdir}/native-window-control/%{desktop}
%dir %{_datadir}/native-window-control
%{_datadir}/native-window-control/%{desktop}
%if "%{desktop}" == "gnome"
%{_datadir}/gnome-shell/extensions/window-trial@native-desktop-control
%endif
