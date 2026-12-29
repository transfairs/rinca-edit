#!/bin/sh
# Runs the program this link is named after on the host system
# (qtedit-launcher.sh links the host's developer tools to it).
name=$(basename "$0")
set -- --host --watch-bus --directory="$PWD" "$name" "$@"
for var in $(env | sed -n 's/^\(GIT_[A-Za-z0-9_]*\|LANG\|LC_[A-Z]*\|TERM\|NO_COLOR\|FORCE_COLOR\)=.*/\1/p'); do
    eval "value=\${$var}"
    set -- "--env=$var=$value" "$@"
done
exec flatpak-spawn "$@"
