# Controls and features

## Browsing

- **← / →** — move focus in layouts that support keyboard navigation.
- **Enter** — select the focused wallpaper where supported.
- **Click** — select a wallpaper. Stacked Deck and some interactive layouts have different selection behavior.
- **Ctrl + F** — filter by filename, folder path, or tag name.

For batch selection checks, see the [batch actions test plan](BATCH_ACTIONS_TESTING.md). For Orca and screen-reader checks across all eleven layouts, see the [accessibility test plan](ACCESSIBILITY_TESTING.md). For Wayland portal behavior, see the [portal test plan](WAYLAND_PORTAL_TESTING.md).
- **Favorites only** — combine the favorites filter with text search and tag filtering (normal UI mode).
- **Wallpaper tags** — assign multiple comma-separated tags to the selected wallpaper from **More → Wallpaper tags → Manage tags**. Use the Tag dropdown to filter every layout; filename search also matches tag names.
- **Collections** — save named lists of wallpapers, switch between them with the Collection dropdown, add the selected wallpaper or snapshot all wallpapers from the current folder, remove individual wallpapers, or delete a collection without deleting image files. Collections work with search, favorites, tags, and all layouts.
- **Sort** — name, modification date, largest resolution, random order, or immediate-subfolder grouping. Search and favorites filters preserve the selected order.
- **Recent wallpapers** — reopen up to eight recently applied wallpapers from the current folder. Missing or out-of-folder items do not change the selection.
- **Surprise me** — apply a random wallpaper from the filtered results, avoiding the configured recent-history window until the candidate pool is exhausted.

## Applying and previewing

- **More menu** — contains auto-rotation and its interval, **Manage schedules**, Previous/Next, Clear history, favorite maintenance, **Manage tags**, **Manage collections**, **Backup and restore** for favorites, tags, collections, and supported preferences, and **Preview Matugen colors**.

- **Set as wallpaper** — use the XDG Wallpaper portal on Wayland; if its service or method is unavailable, fall back to the existing GNOME background settings method. Portal cancellation or failure is reported without bypassing the user's decision. Non-Wayland sessions keep the GNOME settings path.
- **Apply wallpaper + Matugen** — apply the wallpaper and run Matugen immediately.
- **Preview Matugen colors** — run Matugen with the configured arguments in JSON dry-run mode, show dark/light key colors, and apply only after confirmation. Preview requires a Matugen build supporting `--json` and `--dry-run`; it does not generate templates or change the wallpaper/theme.
- **Auto-rotate** — rotate every 1, 5, 10, or 30 minutes. Rotation stops when Wallmat closes.
- **Manage schedules** — define named local-time periods that pick wallpapers from the current library, a folder, or a collection. Periods crossing midnight are supported; if periods overlap, the one running longest wins. When no period is active, or its source is empty/missing, the wallpaper is left unchanged. Schedules are independent of Auto-rotate: while Wallmat is open they apply at period changes. Enable **Wallmat Settings → Background service** (or run `./install.sh`) to keep applying schedules when the app is closed.
- **Previous** — reapply an earlier wallpaper from saved applied history.
- **Next** — choose another random wallpaper.
- **Clear history** — clear saved applied history and the Recent list.
- **Preview** — open the selected image full-screen, zoom, and scroll to pan.
- **Light/dark preview context** — compare contrast without changing GNOME's theme or wallpaper.
- **Click metadata** — selected image details include dimensions, format, aspect ratio, file size, modification time, and path. Details load off the UI thread and can be copied or hidden.

## Keyboard navigation by layout

All eleven layouts keep keyboard focus separate from committed wallpaper selection.
Arrow keys move the layout's visual focus; Enter or keypad Enter commits the
focused wallpaper. Their navigation patterns differ:

| Layout | Left/Right behavior |
|---|---|
| Split-Screen Preview | Moves focus through the carousel and stops at either end |
| Stacked Deck | Deals the previous/next card; the deck cycles through the collection |
| Infinite Ribbon | Moves through the repeated ribbon without a visible end |
| Glassmorphism | Moves focus through the cards and stops at either end |
| Parallax Gallery | Moves focus through the cards and stops at either end |
| Radial Fan | Rotates the front card through the collection |
| Cylindrical Ring | Rotates the ring to center the previous/next card |
| Hero Gallery | Moves the large focal image through the collection |
| Editorial Grid | Moves the lead tile through the collection |
| Cinematic Carousel | Moves the center card through the collection |

Masonry Grid retains GTK's virtualized `Gtk.GridView`, but uses a capture-phase
keyboard controller and a non-selecting model so focus can move independently
of committed selection. Up/Down uses the responsive column count; live GTK
validation is still required.

The shortcuts below are global window actions. The layout-specific arrow and
Enter behavior applies when the corresponding wallpaper view has keyboard
focus.

## Folders and shortcuts

- **Folder menu → Choose wallpaper folder / Ctrl + O** — open a local folder picker, then confirm before replacing the collection. The last chosen folder is restored on the next normal UI launch when no directory is supplied on the command line.
- **Drag and drop** — drop a local folder onto the window and confirm before replacing the collection. Invalid drops leave the current folder unchanged.
- **Escape** — clear the filter, or close the window when the filter is hidden.
- **?** — open the keyboard shortcut cheatsheet.
- **Ctrl + 1…8** — switch the first eight layouts without restarting. The three image-first compositions (Hero Gallery, Editorial Grid, Cinematic Carousel) are available from the Gallery layout menu or the startup-layout setting.
- **Image placement** — Wallmat Settings → Image placement lets you choose Fill/crop, Fit, Center, or Stretch. The mode is applied through the desktop's supported setting (e.g. GNOME `picture-options`); unsupported modes are listed as such and never silently misapplied. Fit/Center use an explicit background color for unused space. The source image is never modified.
- **Backdrop** — the app window never uses a solid background: the area around layouts is transparent or blurred, chosen in Wallmat Settings.
- **Ctrl + Shift + S** — toggle Seamless mode, which additionally hides every control so only the wallpaper view remains. Press it again or Escape to return to the normal view.

Exact controls vary by layout. Wallpaper action buttons wrap onto additional rows when the window is too narrow.

## Matugen and CLI mode

Matugen must be installed to use its action. Customize its arguments without invoking a shell:

```sh
python3 src/main.py ~/Pictures/Wallpapers \
  --matugen-args="--type scheme-tonal-spot --mode light"
```

In `--plain` mode, Wallmat prints only the selected absolute wallpaper path to stdout; diagnostics go to stderr. Exit statuses are: `0` success, `2` user cancellation, `3` invalid or unreadable directory, and `4` scan failure or no supported wallpapers. Wallmat does not run Matugen in this mode, so Matugen failures belong to the calling shell command, not Wallmat's picker status.
