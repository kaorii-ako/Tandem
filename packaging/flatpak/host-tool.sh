#!/bin/sh
# Tandem in a Flatpak runs git, podman, docker and systemctl on your system, where your repositories, containers and
# user services are: same paths (Tandem has your home folder), the host's own tools.
exec flatpak-spawn --host "$(basename "$0")" "$@"
