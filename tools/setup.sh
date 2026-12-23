#!/bin/bash
# What the tools need on Ubuntu 24.04
set -e
sudo apt-get update -q
sudo apt-get install -yq --no-install-recommends flatpak flatpak-builder ostree gnupg python3-gi python3-yaml python3-paramiko gir1.2-glib-2.0 appstream appstream-compose librsvg2-common elfutils git patchelf zstd librsvg2-bin fonts-cantarell
# Ubuntu's AppArmor keeps bubblewrap from making its namespaces
sudo sysctl -qw kernel.apparmor_restrict_unprivileged_userns=0 || true
