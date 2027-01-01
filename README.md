<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./media/logo_light.svg">
    <source media="(prefers-color-scheme: light)" srcset="./media/logo_dark.svg">
    <!-- The fallback image for older browsers -->
    <img alt="orca_3mf" src="./media/logo_light.svg" width="200">
  </picture>
  <br>
</h1>

# Orca 3MF

An **Orca3mf** tab in the 3D Viewport sidebar that builds OrcaSlicer projects (`.3mf`) from the STLs Combi Export writes. You set up each project once in Blender: its plates, the parts on each plate, how each part stands on the plate, and the seam drawn on it. **Build** then writes the project, so a new export is one click away from a ready Orca project, seams included.

The setup is saved in the .blend file. The tab is laid out like Combi Export: the roots on top, then a list per level with its buttons on the right.

## The tab

| Panel | What it holds |
| --- | --- |
| Orca Projects | **STL root**: where the parts' paths start. Empty: Combi Export's root. The tick at its end (**Save JSON with File**, on by default) also writes the tab's whole setup to `<scene name>_preset_3mf.json` next to the .blend each time it is saved, like Combi Export's `<scene name>_preset.json`. It names each project's printer, process and filament profiles and points to their full settings in `print_profiles/` next to it, split the way Orca keeps presets: `print_profiles/machine/`, `process/` and `filament/`, one file per base (system) preset named after it, shared by every project built on it. Each project keeps only its own changes to it in the JSON, like per-object settings: `"process": {"preset": ..., "base": "0.16mm High Quality @BBL A1", "file": ..., "overrides": {"wall_loops": "3"}}` (the changes are the ones Orca lists as differing from the system preset). A base whose values differ between projects (another Orca version) gets `_2`; scenes and .blend files in the same folder share these files without changing each other's values. The button after the tick, **Load from JSON**, reads such a file back: roots, switches and projects (a project replaces the one of the same name and folder, or the only one of that name; others are added, the rest stay), with each project's printer, process and filament settings rebuilt from `print_profiles/` and, for presets not saved there, the 3MF the settings came from, or without it the settings the project has here. The log names every root the JSON changed. **Save in same folder** never comes on by itself for a 3MF that is already there. **Save presets** (under STL root) picks which kinds are written: only **Process** by default, since everyone has their own printer and filaments; the JSON always names all three. Settings that belong to no preset (wipe tower spot, flush volumes, filament colours) stay with the project in the JSON (`project_settings`). Per-object, per-part and per-plate Orca settings are written as `{key: value}`. **3MF root**: where the projects are saved, `../orca_slicer` by default. In Projects, the button column beside the project list has **Import** (make a project from an Orca file) between Add and Remove, and **Build all** (every ticked project) as its last button, below Paste; while it runs it turns into Cancel and a progress bar shows under the list. **Builds folder**: where numbered builds go; empty: `3mf_builds` in the 3MF root. **Seams**: the width of the painted seam strip and how far a seam line may be from the surface. |
| Info | The log of the last build or import, and a short guide. |
| Projects | One row per 3MF file: its Build button, tick, name and folder. Below the list, the active project's STL folder, **Settings from**, **Update from 3MF**, **Combi preset** with **Update from Combi** (when Combi Export is installed), **Plate names are folders**, **Allow out of plate** and **Save in same folder** (shows **(overwrite)**, ticked or not, when the project's 3MF is already there). |
| Plates | One row per Orca plate: tick, number, name, **gap** and STL folder. |
| Parts | One row per part: tick, name (as Orca lists it), copies, seam mark and STL path. A red path means the STL is not there. Below the list, the active part's **Up**, **Turn**, **Mirror**, **Seam**, **Support** and **Copies** (open it for each copy's X, Y and Turn). |

The roots can be absolute (`D:\Grip\stl`, `/home/olex/Grip/stl`) or relative to the .blend file's folder: `../stl` and Blender's `//../stl` are the same folder. Folders can be written with `/` or `\` on Windows and Linux alike, so a .blend set up on one works on the other. The folder button next to STL root, 3MF root, Builds folder and **Settings from** saves the picked folder or file in that relative form (`../stl`); it stays absolute while the .blend is not saved, or when it is on another drive.

A part's STL is found at STL root / project's STL folder / plate's STL folder / the part's path, with `/` between folders. So a project whose STL folder is `GripV/parts` and a plate whose STL folder is `buttons/default` take `cap_default/circle.stl` from `GripV/parts/buttons/default/cap_default/circle.stl`.

The **+** of the Parts list opens a file browser: pick one or more STLs, each becomes a part (Shift + **+** adds an empty one). The folder button next to a part's path picks another file. Picked STLs are saved from the plate's STL folder, with `../` when they are outside it.

## Parts from Combi Export

Pick the project's **Combi preset** (renaming the preset in Combi keeps the link). Then:

- **Add from Combi** (under the Parts list) lists every file the preset writes, as Combi itself says, with its folder and the Blender object it comes from. Tick the ones to put on the active plate. Files already on the plate are greyed out; red ones are not exported yet. A project with no parts yet takes the folder the preset's files share as its STL folder.
- **Update from Combi** checks every part of the project against the preset's files. A part whose file is gone is linked again when exactly one file of the preset has its name. Parts Combi no longer writes (the file on disk is old), or has not exported yet, are marked yellow; parts with no file red. No plate or part is added or removed.

**Setup on the object.** A part added with Add from Combi, checked by Update from Combi, or built while one of Combi's presets writes its STL, is linked to the Blender object Combi exports it from. Its **Up**, **Turn**, **Mirror**, **Seam**, **Support** and Orca part settings are then the object's (saved with the object in the .blend): set them once and every tolerance variant, on every plate of every project, follows. The part box shows `Object: button` and how many parts share it. **Own setup** on a part keeps its own values instead (starting from the object's); untick it to follow the object again. Copies and where each copy stands stay per part. Update from 3MF brings Orca's part settings back onto the object when all its parts agree; when they differ, each of those parts keeps what Orca had as its own setup, marked yellow. A part you only turned around the vertical in Orca keeps its Turn: its copies take the difference, so other projects stay as they are. When the object's setup does change, the log says how many parts of other projects follow. Parts picked by hand keep their own setup, as before.

Give every file its own name: let Combi add a tag per tolerance (`button_loose.stl`, `button_tight.stl`) rather than only a folder. Orca usually keeps only a part's file name, and Import and Update from 3MF take a file by its name only when exactly one file below the project's STL folder has it.

Plates are yours to arrange: a main project can hold the default tolerance only, and fallback projects the others. Build names a plate without a name `Plate 3` (its number), so Update from 3MF can tell plates apart.

## Profiles and per-object settings

- **Load from 3MF** (project box, Profiles row) takes only the printer, process and filament settings from an Orca project and saves them in the .blend; its parts and plates are not read. A small project with no parts, saved in Orca, works as a profile file. Import and Update from 3MF save them too.
- **Apply preset** lays an Orca preset exported as `.json` (printer, process or filament) over the saved settings. Such a file holds only what you changed plus the built-in preset it builds on (`"inherits"`), so the rest stays as loaded, and the saved JSON lists its values as the project's own changes; the log says when it builds on another preset than the loaded settings came from. A filament preset goes into the filament picked in the file window (1 by default).
- **Orca settings of a part** (part box, Orca row): per-object settings like `wall_loops = 3` or `sparse_infill_density = 25%`, as Orca names them. **Add setting** offers the names of the saved profile and shows its value; click a setting to change it, X to remove it. On a part that follows its object, they are the object's, shared by all its parts. Update from 3MF still brings back what you set in Orca.

## Placing the parts

- **Up**: the part's direction, in Blender as exported, that points up on the plate. `0, 0, 1` prints it as it stands in Blender, `0, 0, -1` upside down, `0, 1, 0` on its front face (Blender's front is −Y).
- **Turn**: then turns it around that axis.
- **Copies**: each copy has its own spot, X and Y (the centre of its footprint, from the plate's front left corner) and its own Turn on top of the part's. **+** adds a copy, **−** removes the selected one, and the round arrow lets the next Build nest all of them again.
- **Mirror**: mirror the part across its own X axis (a part mirrored in Orca imports with this ticked, and builds back mirrored).

A copy with a spot stands there. A copy without one (a new part, a new copy, or one sent back to nesting) is nested in the free space around them: stood up, set on the bed and placed by its footprint, largest first, **gap** apart and half a gap from the edges (a compact block in the middle of an empty plate). Build then records where it went, so every copy keeps its spot from then on. When the parts need more room, the space at the edges shrinks as far as needed, down to 0, and the log says how much is left (a brim or skirt may then not fit); the gap between parts stays. With **Allow out of plate** on (project box, on by default), parts that still do not fit are built anyway, standing over the plate's edge as little as possible, and so is a copy whose spot is off the plate (after a change to a smaller printer, for example); the log warns **parts out of plate!** and lists them. With it off, they stop the build and the log says which. Copies with spots that overlap are a warning. The plates are laid out the way Orca lays them out, so each part lands on its plate.

## Seams

Pick a curve or a mesh in a part's **Seam** field, drawn on that part's surface where the seam should go.

- **Curve**: its splines. Snapping to Face helps to place the points. Bevel and modifiers are ignored.
- **Mesh made of edges only**: all its edges.
- **Mesh with faces**: the edges marked as seam (Edge › Mark Seam). Geometry Nodes can output them too: store a boolean edge attribute named `orca_seam` (or `uv_seam`, Blender's own seam mark).

The line is snapped onto the part's surface within **Snap**, so one line serves the tight, default and loose versions of a part: give all of them the same Seam. Orca puts the seam where each layer's perimeter crosses the painted strip.

## Supports

Say where Orca must put supports, or must not, on faces in Blender. Build writes it as Orca's own support painting. Two ways, which also work together:

- **On the part's object**: in Edit Mode, select the faces and press **Support** or **Blocker** in the part box; **Clear** removes the mark, and the two arrows select the faces already marked. Every part exported from (linked to) that object gets them.
- **With a helper**: a mesh lying on the part's surface, for example a few faces duplicated from it, picked in the part's **Support** field. All its faces are support; when some are marked with the buttons, only those count. Where it overlaps marks on the object itself, the helper wins.

The marks are a face attribute called `orca_support` (0 nothing, 1 support, 2 blocker), read after the modifiers, so Geometry Nodes can write it too (Store Named Attribute, on faces). Combi Export saves the marks inside each STL, and Build reads them there, so export again after changing marks. For an STL exported before Combi did that, and for a helper, Build reads them from the object in Blender, set to the version of that STL, which is slower. They go to the nearest surface within **Snap** that looks the same way, so they serve the tight, default and loose versions of a part. Paint added in Orca does not come back with Update from 3MF. Supports must be on in the process settings for Orca to print them; the log says when they are off. A part not linked to its object yet is linked by Build, which asks Combi's presets (the project's own first) which object its STL comes from. When none of them writes that STL, the part gets no marks and the log names it: pick its object in **Support**.

## Build

1. Export the STLs with Combi Export.
2. Press the Build button of a project row, or the one next to the 3MF root for every ticked project. While it builds, a progress bar like Combi Export's ends that row (or the 3MF root's row), showing `Part 3/12 | 4.2s`, then `3MF 1/2` while it writes; the rest of the tab's fields are greyed out. The row's Build button turns into **Cancel**: the projects written so far are kept.

A **new** project takes its printer, process and filament settings from **Settings from**: any Orca project made for your printer. A project added to the list starts with the Settings from of the selected project, or that project's own file. Orca opens a project without settings as bare parts, without its plates, so Build refuses to write one.

Build writes the project's own 3MF only when **Save in same folder** is ticked in the project box (it asks first when that file is already there, and the switch reads **Save in same folder (overwrite)** whenever that file is there). Without it, each Build writes into the **Builds folder** (empty: `3mf_builds` in the 3MF root), below it in the project's folder (`3mf_builds/cap_plate/` for `cap_plate/x.3mf`; a project outside the 3MF root goes right into the Builds folder, or with none picked, into `3mf_builds` next to it), also when the project's 3MF does not exist yet: first under the project's own name (`GripV_parts.3mf`), then numbered (`GripV_parts_001.3mf`, `_002`, ...); old ones are left for you to delete.

Build never reads the old 3MF: everything comes from the .blend. Import saved there:

- the printer, process and filament settings (used instead of **Settings from**)
- each plate's own settings (for example its bed type)
- each part's own settings (for example wall loops or infill set on a part in Orca)
- where each copy stands, and its turn

The meshes come fresh from the STLs the seams from the Seam lines and the supports from the marked faces, so what belongs to Orca's old meshes is not kept: painting done in Orca, variable layer heights, height ranges, brim ears and per-layer custom G-code. Import lists what it left out. Objects made of several STLs are not built, except a part with modifiers.

**Modifiers**: a part can carry STLs as modifiers (also negative parts, support enforcers and blockers). In the part box, **Modifiers: Add STL** picks them; each has a Use tick, its kind and, for a modifier, its own Orca settings (for example `sparse_infill_density = 100%` for reinforcers). Build puts them inside the part's object, where they stand next to the part in the STLs, so export them from the same place as the part. Import and Update from 3MF bring back modifiers that have a source STL; ones without (painted or made in Orca) are listed as not kept.

To take changes made in Orca back (moved copies, new settings), use **Update from 3MF** in the project box: it opens at the newest build, and reads that file into the project like a re-import (links, seams and Build ticks are kept; the project's own 3MF stays the same). Plates, parts and modifiers that are not ticked stay in the tab, since Build never wrote them. A plate you renamed in Orca is recognised by its files.

## Import

**Import** makes a project from an existing Orca project: its plates, and each part with its STL, Up, Turn, each copy's spot and the Orca settings listed under Build. Importing a 3MF that is already a project in the tab updates that project instead, and keeps its links, Build ticks and seams. Import never takes a file by its name alone, since every tolerance version of a part has the same file name. For each part, in order:

1. the path Orca stored, when the file is there;
2. on a re-import, the tab's own link for that file name on that plate, when it is the only one;
3. with **Plate names are folders** ticked (in the Import window, and per project in the tab): the plate's name read as its folder, a path below the project's STL folder like `tight/cap_loose` (set the STL folder in the Import window; empty, it is the STL root). The file must be in exactly one of that folder and the folders above it, up to the project's STL folder. Never a sibling folder;
4. the stored path's folders below the STL root.

With **Plate names are folders** on, a plate's name *is* its folder: the plate's own STL folder field goes away, its parts' paths start at that folder (`dpad.stl`, `../button.stl`), and renaming the plate points it at another folder (the name turns red when there is no such folder). Turning it on names each plate after the deepest folder its parts share, when they sit in one line of folders (parts lying in the project's STL folder itself give the plate that folder's own name, `parts` for `GripV/parts`); turning it off gives each plate that folder as its STL folder. Either way every part keeps its file. For a 3MF whose plates aren't named after folders yet: import it with the switch off, then turn it on in the project box.

In Orca such a plate is named `/tight/cap_loose`: its folder with a `/` in front, as the tab shows it. When two or more ticked plates of a project use the same folder, Build adds a label that tells them apart, shown in grey in the tab: `/case_standard (bottom)`, `/case_standard (top_grid)`. It comes from the STL names of the plate's ticked parts, by the same rule for every project: the words of the folder's name are cut, then every piece of two or more words that is also in the project's name, then the start and end all plates of that folder have in common; a word left twice is kept once. A plate with several STLs uses the words they all have. Plates that still can't be told apart are numbered: `/battery_cover (1)`, `/battery_cover (2)`. Import and Update from 3MF read `/case_standard (top)` as the folder `case_standard`; a label changed in Orca is written anew by the next Build.

A part that Orca changed in a way its STL does not show (cut, scaled, converted from inches or metres), or that comes from a STEP or OBJ file, comes in unticked with the reason. The log names objects that stand on no plate. A path to a network share your STLs and the 3MF are not on is never opened, and the log names any script the settings make Orca run.

Anything else comes in red with the reason. **Relink missing parts** (under the parts list) fixes the whole plate at once: pick a folder, each missing part is looked for in that folder only; with Plate names are folders ticked also in the folders above it, and the plate is named after the folder so the next import finds its parts by itself. Each part also has its own folder button. Import's **STL folder** field sets the project's STL folder where looking up stops; empty, it is the folder all found parts share.

The parts list marks a part red when its STL is missing or nothing sure was found; the part's box says why. Click its warning icon to pick the file (any name). The warning icon of a plate opens Relink for that plate. A file you pick or add by hand is never marked: Update from 3MF keeps the tab's links.

## How it works

| File | What it holds |
| --- | --- |
| `build3mf.py` | Writes projects from projects › plates › parts, and reads an existing project's layout for Import. No Blender needed. |
| `layout.py` | Up axis and turn to a rotation, footprints, nesting, and Orca's plate grid. No Blender needed. |
| `reload3mf.py` | Reads Orca projects and reloads STLs into them. Also runs on its own from the command line, see below. No Blender needed. |
| `seams.py` | Seam lines to Orca's seam painting: each triangle near the line is split until the painted strip follows it. No Blender needed. |
| `supports.py` | Marked faces to Orca's support painting: each triangle on the border of a marked area is split until it follows it. No Blender needed. |
| `blender_seams.py` | Reads a seam line from a curve or mesh. |
| `blender_supports.py` | Reads the marked faces of an object or a helper. |
| `paths.py` | Roots and folders to absolute paths, with Windows or Linux separators. No Blender needed. |
| `props.py` | What the .blend saves. |
| `operators.py`, `ui.py` | The tab's buttons and panels. |

Orca stores each part's mesh centred on itself, and the part's place and rotation on the build item; plates sit side by side, 1.2 bed widths apart, √(number of plates), rounded up, to a row, rows going towards −Y, and each part belongs to the plate it lies on.

## Not done yet

- Seam blockers (places the seam must avoid).
- Nesting by outline: parts are nested by their bounding box, so L-shaped parts leave space unused.
- Curves made by Geometry Nodes: a curve object's modifiers are ignored. A mesh object with Geometry Nodes works when its nodes output mesh edges (add Curve to Mesh).
- Scale set in Orca is not kept: such a part is imported unticked.
- Bed exclude areas are only warned about, not honoured when nesting; round and non-rectangular beds nest on their bounding box.

## Command line reload

`reload3mf.py` also reloads every STL part of Orca projects from disk without Blender or Orca, like Orca's **Reload from disk** on every part. It needs only Python 3.8 or newer (Blender's own Python works). The original is never overwritten; the result is written as `NAME_reloaded.3mf`.

```
python orca_3mf\reload3mf.py D:\Grip\orca_slicer\GripV\GripV_parts.3mf
python orca_3mf\reload3mf.py D:\Grip\orca_slicer
```

The second line does every `.3mf` under that folder. Options: `-o FILE`, `--out-dir DIR`, `--suffix TEXT`, `--search DIR` (where to look for moved STLs), `--anchor center|origin`, `--no-drop`, `--dry-run`; `--help` explains each. Exit code 0 means all parts were found, 2 some were missing, 1 a project failed.

## Tests

```
python -I tests/test_build.py
python -I tests/test_seams.py
python -I tests/test_fast.py
python -I tests/test_supports.py
blender -b -P tests/test_blender.py
python -I tests/test_reload.py
python -I tests/test_paths.py
python -I tests/test_plate_names.py
```

`test_blender.py` needs a Python with the `bpy` module (Blender 5.2 or newer), the others one with numpy (Blender's own has it); `test_paths.py` and `test_plate_names.py` need only Python. None of them open Grip.blend.

The tests run on the dev PC; GitHub CI doesn't run them on push. When the PC is offline, the manual `fallback.yml` workflow runs all of them, `test_blender.py` with the `bpy` module.
