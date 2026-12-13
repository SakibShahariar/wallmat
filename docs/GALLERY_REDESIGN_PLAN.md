# Wallmat Gallery Redesign & Feature Roadmap

> Living project plan. Update this document as decisions change and check off work only after it is implemented and verified. This is the shared reference for the gallery redesign inspired by Skwd-wall and the follow-on wallpaper features discussed for Wallmat.

**Status:** Implementation in progress / source audit and automated geometry hardening  
**Primary tracking issue:** [#77 — Redesign gallery layouts with stronger visual composition](https://github.com/SakibShahariar/wallmat/issues/77)  
**Reference project:** [liixini/skwd-wall](https://github.com/liixini/skwd-wall) — visual inspiration only; it is Quickshell/Qt-based and is not a GNOME implementation to copy.

---

## 1. Product direction

Wallmat should feel like a polished, image-first wallpaper workspace, not a collection of unrelated carousel demos on a flat solid background.

The redesign should focus on:

- **Atmosphere:** the currently focused wallpaper subtly informs the gallery surface through a low-resolution, softly blurred and darkened ambient image.
- **Image-first composition:** wallpapers are the visual content. Give them deliberate scale, cropping, spacing, hierarchy and depth.
- **Sharp foreground:** interactive wallpaper cards remain crisp and readable above the ambient surface.
- **Quiet controls:** use restrained gradients/scrims only where text or controls need contrast. Avoid heavy opaque panels and excessive decoration.
- **Coherent design language:** layouts can remain distinct, but should share spacing, card treatment, selection, focus, transitions and accessibility behavior.
- **Responsive composition:** layouts should adapt to narrow and wide windows rather than relying on one screenshot-sized geometry.
- **Native GTK feel:** use GTK4, GSK and libadwaita patterns that work on GNOME 51 / Wayland.

### Ambient background behavior

1. Derive a small background texture from the wallpaper currently focused by the active layout.
2. Downscale first, then blur and darken off the GTK main thread.
3. Cache the result by source identity (path plus file metadata) and processing version.
4. Use a generation/request token so a late result from an older selection can never replace the newest one.
5. Crossfade only when animations are enabled; switch immediately when reduced motion is requested.
6. Show a restrained theme-aware surface while the texture is loading or unavailable.
7. In high-contrast mode, prefer clear theme surfaces, borders and focus indicators over decorative imagery.

Do not blur the full GTK window or run a full-resolution blur every frame. This effect belongs inside Wallmat's own window; it is not GNOME Shell blur, a desktop wallpaper layer, or a compositor effect.

---

## 2. Current layout inventory

These are the eleven layouts currently registered in Wallmat. The images below are existing repository screenshots, not newly generated mockups. They are useful for comparison, but they are not proof of current runtime correctness; see [Screenshot coverage](SCREENSHOTS.md).

### Split-Screen Preview

![Split-Screen Preview](../screenshots/split_screen.png)

Large selected-wallpaper preview above a compact thumbnail strip. Strong candidate for a practical, low-friction browsing mode and a baseline for the new visual system.

### Stacked Deck

![Stacked Deck](../screenshots/stacked_deck.png)

Three layered cards with a clear focal card. Strong candidate for a distinctive, polished showcase layout; retain its simple interaction and low visible-card count.

### Infinite Ribbon

![Infinite Ribbon](../screenshots/infinite_ribbon.png)

Continuous horizontal card strip. Keep only if its infinite navigation feels intentional and the selected item remains easy to identify.

### Masonry Grid

![Masonry Grid](../screenshots/masonry_grid.png)

Dense, virtualized browsing surface. Preserve as the efficient option for large libraries; focus on image rhythm, consistent gutters and selection clarity rather than decorative motion.

### Glassmorphism

![Glassmorphism](../screenshots/glassmorphism.png)

Currently uses translucent panels/opacity and an active-card treatment; it is not true backdrop blur. Reassess whether this deserves a separate layout or should become a restrained visual treatment used elsewhere. Avoid claiming real glass blur where GTK is only drawing translucent surfaces.

### Parallax Gallery

![Parallax Gallery](../screenshots/parallax_gallery.png)

Already has separate foreground and background image layers with different scroll rates. Reassess the effect against the new ambient-background direction: avoid redundant layers, excessive image decoding, or motion that competes with the selected wallpaper.

### Radial Fan

![Radial Fan](../screenshots/radial_fan.png)

Distinctive fan-shaped selector with bounded visible cards. The existing screenshot is mostly blank/clipped and is explicitly due for a real runtime recapture. Verify geometry and clipping before deciding whether to retain or retire it.

### Cylindrical Ring

![Cylindrical Ring](../screenshots/cylindrical_ring.png)

3D-style cylindrical carousel implemented with 2D projection and bounded visible drawing. Keep only if it remains legible, responsive and visually worthwhile relative to its complexity/performance cost.

### Hero Gallery

A large focal wallpaper with a supporting thumbnail rail. Fast, image-led browsing candidate; validate rail density and responsive height on narrow windows.

### Editorial Grid

An asymmetrical lead image with supporting tiles. Retain as the editorial/magazine-style option, but verify every tile remains inside the canvas at narrow and short sizes.

### Cinematic Carousel

A layered depth carousel with a dominant center card and receding neighbors. Retain only if the clipped side cards remain discoverable and keyboard focus stays obvious.

### Preliminary layout decisions

| Layout | Direction | Reason / next check |
|---|---|---|
| Split-Screen | **Redesign / baseline** | Strong practical hierarchy; make the preview and strip feel like one image-led surface. |
| Stacked Deck | **Redesign / showcase candidate** | Clear focal point and simple composition; polish depth, crop and transition. |
| Masonry Grid | **Retain and refine** | Preserve virtualization; focus and committed selection are now separate, with responsive 2D keyboard navigation. |
| Infinite Ribbon | **Evaluate, then refine or consolidate** | Ensure it adds a genuinely useful browsing mode beyond the ordinary carousel. |
| Parallax Gallery | **Evaluate / likely simplify** | Existing two-layer parallax may overlap with the new ambient surface. |
| Glassmorphism | **Evaluate / possible consolidation** | Current implementation is translucent-card styling, not actual backdrop blur. |
| Radial Fan | **Geometry hardened; visual decision pending** | Pure tests cover symmetric even-sized windows and front-card bounds; compare a fresh live capture before retaining. |
| Cylindrical Ring | **Evaluate against cost** | Keep side cards visible at compact widths; verify visual payoff, resize behavior and performance. |
| Hero Gallery | **Retain and refine** | Practical full-size focal image and thumbnail rail; verify responsive rail sizing. |
| Editorial Grid | **Fix and refine** | Asymmetric composition; source audit found lower-row tiles were clipped by an incorrect height calculation. |
| Cinematic Carousel | **Evaluate and refine** | Distinctive depth treatment; verify edge clipping, selection and focus behavior. |

These are provisional decisions, not removals already approved. Do not delete a layout simply to reduce the count: compare the real running UI, interaction quality, accessibility and performance first.

---

## 3. Agreed feature roadmap

The following is the combined roadmap discussed so far. Existing features are listed as already present so they are not accidentally reimplemented as new work.

### Phase 0 — Establish the baseline

- [ ] Inspect all eleven layout implementations and their shared widgets.
- [ ] Run the existing test suite and record the baseline.
- [ ] Capture each layout from the real app on GNOME 51 Wayland at a normal and narrow window size.
- [ ] Record clipping, empty states, card scaling, selection/focus, motion, contrast and performance.
- [ ] Decide which layouts to retain, consolidate or retire based on that evidence.

### Current implementation status — 2026-12-10

The first ambient-background foundation is now implemented on `main`:

- [x] Add a non-interactive ambient surface behind the shared gallery stack.
- [x] Load a 320px thumbnail asynchronously through the existing `ThumbnailLoader` and its disk cache.
- [x] Invalidate stale requests with a monotonic generation token, including the A → B → A selection case.
- [x] Use a subtle selection crossfade and cache the blurred GSK render nodes so the blur node is not rebuilt on each animation frame.
- [x] Fall back to a theme surface and suppress decorative imagery in high-contrast mode.
- [x] Respect the GNOME animations preference and skip transitions when reduced motion is enabled.
- [x] Avoid retaining the ambient widget through the process-wide Adw style manager.
- [x] Clear the previous ambient image if a new image fails to decode, rather than leaving a stale wallpaper behind.
- [x] Ensure the ambient overlay expands with the gallery stack.
- [x] Separate visual focus from committed selection with a dedicated wallpaper-focused signal; arrow-key and scroll browsing update the ambient image without selecting or applying the wallpaper.
- [x] Keep explicit click/Enter selection synchronized with the ambient image.
- [x] Add dependency-light unit tests for request ordering and stale-result invalidation.

Implementation commits: [`b96ba51`](https://github.com/SakibShahariar/wallmat/commit/b96ba510c2b1a3425068ea3d36f21927c696eddb), [`ecc260d`](https://github.com/SakibShahariar/wallmat/commit/ecc260d71de3fd1a9a157688de32047dac34fe62), and [`6e4acb6`](https://github.com/SakibShahariar/wallmat/commit/6e4acb64f9c4621e6af6c816da90142aad00903c). The ambient commits passed the repository's compile, unit-test and GSettings workflow.

The current blur is represented by a cached GSK render node built at a fixed 320×180 thumbnail-scale resolution, then scaled to the gallery. Thumbnail decoding/downscaling is asynchronous; this is not yet a separately pre-blurred disk texture generated by a worker. Profile the real GNOME result before deciding whether worker-side pixel blur is needed.

**Still unverified:** actual rendering, transparency of every retained layout, visual quality, resize behavior, and performance in a live GNOME 51 Wayland session. The current implementation is a foundation, not completion of issue #77.

### Phase 1 — Gallery visual redesign (primary)

Tracked by [issue #77](https://github.com/SakibShahariar/wallmat/issues/77).

- [ ] Define shared visual tokens and behavior for cards, gaps, radii, selection, focus, hover and transitions.\n- [x] Add Hero Gallery, Editorial Grid and Cinematic Carousel as additional image-first compositions; keep the original eight layouts available.\n- [x] Reuse the bounded asynchronous thumbnail loader and preserve focus/selection separation in the new layouts.\n- [x] Register launch sizing and keyboard/assistive-technology descriptions for the new compositions.
- [ ] Redesign the flagship layout with strong focal hierarchy, intentional negative space and robust image cropping.
- [x] Introduce the ambient wallpaper background described in section 1.
- [x] Make the ambient pipeline asynchronous, cached, bounded and safe against stale results.
- [ ] Bring retained layouts into the same visual system without making them identical.
- [ ] Make layouts responsive at narrow and wide sizes.
- [x] Preserve keyboard, pointer and touchpad navigation; selection and keyboard focus remain distinct, and the ambient surface follows focus.
- [ ] Verify focus-to-ambient synchronization in a live GNOME 51 Wayland session.
- [ ] Respect reduced motion, high contrast and accessible names/states.
- [ ] Add automated tests for geometry/helpers, resize behavior, request races, navigation and model recycling where practical.
- [ ] Run tests and performance checks; keep issue #77 open until real GNOME visual validation is complete.

### Phase 2 — Wallpaper discovery and organization

These are proposed follow-on capabilities, not all implemented today.

- [ ] **Color-based browsing improvements:** build on Wallmat's existing dominant-color family filtering and palette extraction. Investigate useful color-aware sorting and a richer palette-browsing surface; do not add a duplicate color-family filter.
- [ ] **Wallhaven source:** investigate and add an optional Wallhaven catalog/search integration, including safe handling of API keys, pagination, filters, downloads and attribution/metadata.
- [ ] **Directory monitoring:** detect added, removed or changed images while the app is open; debounce bursts and update the model without disrupting selection or blocking the UI.
- [ ] **Smarter tagging:** investigate optional local image analysis/tagging through Ollama. It must remain opt-in, explain model/runtime requirements, and degrade cleanly when Ollama is absent.
- [ ] **Image optimization:** offer explicit quality/size presets for imported or downloaded images. Never silently overwrite originals; make output location and format clear.

### Phase 3 — Image effects and preview workflow

- [ ] **Non-destructive image effects:** explore a previewable set of image adjustments/filters. Keep the source file unchanged unless the user explicitly exports a processed copy.
- [ ] Make effect previews reversible (preview, apply/commit, discard/reset) and avoid decoding or processing full-resolution images on the GTK main thread.
- [ ] Reuse the same image-processing pipeline for previews and any optional optimized/exported copy where appropriate.

### Phase 4 — Advanced desktop integration feasibility

These require prototypes and real GNOME testing before committing to a full feature.

- [ ] **Video/animated wallpapers:** investigate a GNOME-aware extension or supported desktop integration. A fullscreen GTK window is not a reliable way to place video behind desktop windows on Wayland.
- [ ] **Per-monitor wallpapers:** investigate GNOME support and the existing [issue #57](https://github.com/SakibShahariar/wallmat/issues/57). Stock GNOME's global wallpaper setting does not provide a dependable generic per-monitor API; prototype the actual target environment before designing the UI.
- [ ] **Animated transitions:** test whether transitions between still wallpapers can be polished without high CPU/GPU use or compromising responsiveness. Keep reduced-motion behavior immediate.
- [ ] Keep compositor-specific or Quickshell-specific effects out of the core GTK implementation unless a supported GNOME integration is proven.

---

## 4. Existing capabilities — do not rebuild these

Wallmat already includes substantial functionality. Improvements should integrate with these systems rather than creating parallel implementations:

- Eight gallery layouts and a shared thumbnail-loading/caching pipeline.
- Favorites, collections, tags, search, sorting and folder switching.
- Dominant-color family filtering and palette extraction/cache.
- Full-screen preview with zoom and pan.
- Wallpaper application through the XDG Wallpaper portal / GNOME fallback.
- Optional Matugen color generation and preview.
- Timed rotation, schedules, random selection and wallpaper history.
- Keyboard navigation, backup and restore.
- Wikimedia Commons catalog support.
- Accessibility helpers and reduced-motion handling in several custom layouts.

Before proposing a new feature or issue, check the source, README, [feature guide](FEATURES.md), settings and open issues. Improve or extend an existing capability when that is the correct solution.

---

## 5. Technical and platform constraints

- **Target:** GTK4 + libadwaita, GNOME 51, Wayland.
- **Rendering:** use GTK snapshots/GSK and ordinary GTK widgets; avoid relying on Quickshell, Qt/QML, layer-shell or compositor-only APIs.
- **Threading:** file scanning, image decoding, blur, palette extraction and optional AI work must not block the GTK main thread.
- **Memory/performance:** preserve list/grid virtualization, bounded worker pools, thumbnail sizing and cache limits. Avoid keeping a full-resolution texture for every wallpaper.
- **Async correctness:** cancellation must invalidate queued and already-running results; selection changes must not display stale ambient images.
- **Accessibility:** meaningful accessible names/states, visible focus, keyboard navigation, high-contrast support and reduced-motion behavior are required.
- **Privacy/consent:** local AI analysis is optional and local; remote catalogs are explicit user actions. Do not silently upload a user's wallpaper library.
- **External processing:** do not copy arbitrary shell-command strings into the app. Optional processors must be explicit integrations launched with argument arrays (no shell interpretation), clear user consent, and visible failure handling.
- **File safety:** preserve originals. Any generated or optimized file must have a predictable destination and must not overwrite source images by default.
- **Fallbacks:** every optional integration must remain usable when its external service, executable, model or portal is unavailable.

---

## 6. Validation and release rules

- Real application screenshots only. Never use generated mockups as evidence of implemented UI.
- Capture the app after thumbnails and transitions settle, without hover artifacts or partial loading.
- Test both a normal window and a narrow window; include large wallpaper libraries where virtualization matters.
- Inspect screenshots at their actual README display size.
- Run the full available test suite and relevant static/runtime checks after code changes.
- A passing unit test does not prove GNOME, Wayland, accessibility, visual quality or hardware performance.
- Keep issues open when live-session, hardware or manual validation remains outstanding.
- Update [docs/SCREENSHOTS.md](SCREENSHOTS.md) and README images only after capturing and inspecting the real application.

### Completion checklist

- [ ] Layout audit and visual direction are evidence-based.
- [ ] Flagship redesign and ambient background are implemented.
- [ ] Retained layouts are visually coherent and individually useful.
- [ ] Tests and performance checks pass.
- [ ] GNOME 51 Wayland visual and interaction validation is recorded.
- [ ] Documentation screenshots reflect the verified application.
- [ ] Remaining advanced integrations have explicit feasibility decisions.

---

## 7. Decision log

| Decision | Current agreement |
|---|---|
| Visual reference | Skwd-wall is inspiration for composition/atmosphere, not code or platform compatibility. |
| Gallery background | Use a subtle ambient image derived from the wallpaper currently focused in the active layout; keep committed selection independent. |
| Foreground | Keep cards sharp, legible and clearly selectable. |
| Blur implementation | Process a small derived texture asynchronously; do not blur the full window or full-resolution image every frame. |
| Accessibility | Reduced motion and high contrast take priority over decorative effects. |
| Platform boundary | GTK app surface only; desktop-level video/per-monitor behavior needs separate GNOME feasibility work. |
| Layout count | Quality and meaningful differences matter more than preserving all eight layouts. |
| Screenshots | Use only real captures from the running application. |

*Last reviewed: 2026-12-10*


## Related existing issues — do not duplicate

These open issues already cover adjacent work. Coordinate with them rather than creating overlapping tickets:

- [#77 — Redesign gallery layouts with stronger visual composition](https://github.com/SakibShahariar/wallmat/issues/77): primary gallery redesign and ambient background.
- [#57 — Add per-monitor wallpaper support](https://github.com/SakibShahariar/wallmat/issues/57): the multi-monitor feasibility track in Phase 4.
- [#67 — Add image-card accessibility labels and state](https://github.com/SakibShahariar/wallmat/issues/67) and [#54 — Add accessibility audit and fixes](https://github.com/SakibShahariar/wallmat/issues/54): coordinate accessibility improvements with these existing issues.
- [#70 — Verify screenshot coverage and add a visual feature tour](https://github.com/SakibShahariar/wallmat/issues/70): use real GNOME captures after the redesign is visually validated.


## Immediate next step

1. Run the current app in a real GNOME/Wayland session and inspect the ambient surface in Split-Screen, Stacked Deck, Masonry Grid and Glassmorphism.
2. Check selection changes, narrow-window behavior, resize behavior, high contrast and reduced motion. Record any layout whose own surface still hides the ambient layer.
3. Use those real captures to confirm the flagship choice. Split-Screen is the practical baseline; Stacked Deck is the showcase candidate.
4. Only then proceed with the larger layout-specific visual redesign, so we tune the actual rendered result instead of guessing from source alone.


## Source audit follow-up — 2026-12-13

- Confirmed the registry contains eleven layouts: the original eight plus Hero Gallery, Editorial Grid and Cinematic Carousel. The earlier eight-layout wording in this document and issue #77 was stale.
- Found and fixed a missing Gsk import in the shared modern-composition canvas; its snapshot method uses Gsk.RoundedRect.
- Found and fixed Editorial Grid's lower-row height calculation. It had been derived from the smaller upper-right tile's vertical position even though the lower tiles start below the larger lead image, causing bottom clipping.
- Extracted composition geometry into a dependency-light helper and added responsive bounds/non-overlap tests across narrow, standard and wide canvas sizes.
- Automated verification is running on the pushed commits. Real GNOME 51 Wayland screenshot, resize, motion and visual-quality validation remains outstanding.


- Expanded Hero Gallery and Editorial Grid geometry tests to cover compact allocations down to 1×1; CI exposed and verified the removal of a lower-tile minimum that exceeded short canvases.
- The Cylindrical Ring radius is being adjusted so its side cards remain visible at the layout's minimum width rather than collapsing to a single center card.


- Compact Hero Gallery and Editorial Grid regression coverage now exercises allocations down to 1×1 logical pixels; CI caught and verified the removal of the artificial lower-tile height floor.
- Cylindrical Ring now enforces a minimum radius that keeps adjacent cards within its visible arc at narrow widths, with pure geometry tests.
- Stacked Deck clears old textures and cancels pending requests when its collection becomes empty; animation generations prevent an old deal timer from mutating a replacement collection.
- Masonry Grid now uses a non-selecting model and an independent focus index. Arrow navigation moves focus through the grid; Enter or click commits selection. Column-count math is isolated and covered by pure tests.
- The latest completed source-validation run before this update passed 214 tests. Live GNOME 51 Wayland visual, resize, motion, accessibility and performance validation remains outstanding.


- Masonry Grid's responsive column count and row/column arrow-step calculations are now isolated from GTK and covered by pure tests, including empty models and edge clamping.


- The accessibility and keyboard test procedures now cover all eleven registered layouts. Masonry's new 2D keyboard navigation is documented; the three image-first compositions are explicitly listed for Orca and keyboard checks.
- Modern composition accessibility descriptions now announce both the focused wallpaper and the committed selection, including after Enter and restored-path selection.


- Radial Fan's visible offsets and card geometry are now pure-tested. Even-sized collections use a symmetric visible window around the focused card, and the front card remains inside the minimum widget allocation. Its old screenshot still requires a fresh real GTK capture.
