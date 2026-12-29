#compdef xplanet.sh

if (( CURRENT != 2 )); then
    _default
    return
fi

# Keep this list in sync with the public commands in scripts/xplanet.sh.
local -a subcommands=(
    'aurora:refresh the aurora overlay'
    'bootstrap:clone and install Xplanet'
    'cleanup:manage old wallpaper caches'
    'clouds:refresh the cloud image'
    'config:edit an Xplanet 2 TOML scene'
    'desktop-hyprland:try a Hyprland Wayland wallpaper (Linux)'
    'desktop-plasma:manage a Plasma Wayland wallpaper (Linux)'
    'diagnostics:inspect renderer support'
    'earth:select the current Earth map'
    'eclipse:refresh central eclipse tracks'
    'health:inspect saved health'
    'help:show command help'
    'install:install dependencies and run setup'
    'label:refresh labels without fetching'
    'labels:alias for label'
    'log-trim:trim recognized event logs'
    'log-view:inspect renderer logs'
    'norad:refresh satellite data'
    'preview:render a preview frame'
    'quake:refresh earthquake markers'
    'render:render at the configured size'
    'restart:restart the desktop display'
    'setup:prepare this Xplanet installation'
    'start:start the desktop display'
    'stop:stop the desktop display'
    'storm:refresh storm tracks'
    'test:run the offline test suite'
    'update:update the checkout and check the renderer'
    'volcano:refresh volcano markers'
)

case "$words[CURRENT]" in
    -*) compadd -- -h --help ;;
    *) _describe -t commands 'Xplanet command' subcommands ;;
esac
