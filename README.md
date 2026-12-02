# SORETAG [Sora Elong Tagging]

A lightweight Windows desktop app for managing a local audio collection.

## Current milestone

- Set one active MP3, M4A, or WMA library root; selecting it recursively scans
  audio files and shows discovery/indexing progress.
- Store an index in a local SQLite database.
- List and search only files under the active root; records from other roots remain
  in the database and can reappear when that root is selected again.
- Browse the active root; filter by the selected folder and optionally include all
  subfolders.
- Arrange the main window into **Library Folder**, **Song List**, and **Tag Editor**
  panels; show the active folder path below the folder tree.
- Sort the track list by clicking a header; use Ctrl-click to add or reverse a
  multi-sort key, resize columns without triggering sorting, and drag columns to
  reorder them.
- Show track file name and location; press F2 to edit tags, ratings, and file names
  inline. Double-clicking a row plays that track.
- Check/Sync the active root manually; the application does not rescan on startup.
- Reset indexed tracks after confirming by typing `CLEAR`; the configured roots and
  watched-folder settings are retained.
- Read and edit title, artist, album, year, genre, track number, lyrics, and rating.
- Check the audio container before writing tags; when it does not match the
  filename extension, ask before correcting the extension without re-encoding.
- Choose visible track-list columns in **Song List → Preferences**; visibility is saved
  for the next launch.
- In **Song List → Preferences → Behavior**, choose whether saving one track advances
  to the next track (default on), whether ordinary confirmation dialogs are shown
  (default on; destructive actions still require confirmation), and whether success
  information dialogs are shown (default off). Errors and warnings remain visible;
  batch tag saves do not advance the selection.
- Clear all text tags, rating, and embedded cover artwork from the selected file
  with **Clear Tags** and a confirmation; with multiple files selected, the same
  action clears them all in one confirmed batch.
- Preview, embed, or remove JPEG/PNG cover artwork in MP3, M4A, and WMA files.
- Store ratings in the local catalog and in MP3/WMA tags where supported.
- Preview and organize selected files into a chosen destination using tag placeholders.
- Preview and fill tags from filenames for selected tracks.
- Convert selected M4A and WMA files to MP3 while keeping the originals.
- Edit one selected track in the Tag Editor, or apply checked fields to multiple
  selected tracks as a batch.
- Delete selected tracks from disk after confirmation and remove their catalog entries.
- Find exact duplicate files by SHA-256 and possible matches by normalized tags
  or filename; compare MP3 pairs in the cutter and review before deleting.
- Manage watched folders in the **Watch Folder** panel below **Library Folder**;
  select a watched folder to browse its tracks, optionally including
  subfolders. Existing and newly detected files are added to **Song List**
  automatically after they are stable.
- Play selected tra cks with a large Play/Pause button at the left of the two-row
  transport, seek, volume and mute controls, plus an equalizer preset selector;
  continue to the next visible track when playback finishes.
- Search MusicBrainz by title and artist or identify tracks by AcoustID fingerprint;
  review candidates before applying their tags.

## Run

```powershell
python -m pip install -e .
python -m audio_manager
```

The catalog is stored under the current Windows user's application data folder.
The About dialog appears on first launch and can be set to appear on every
startup; open it again from **Help → About SORETAG** to change that preference.
The menu bar groups library scanning and reset under **Library**, track-list
actions and Preferences under **Song List**, tag editing under **Tag Editor**,
playback controls under **Playback**, and app information under **Help**.

## Windows packaging

Create a Python 3.11+ virtual environment with `py -3 -m venv .venv`, then run
`build_portable.bat`. It creates `dist\SORETAG` with `SORETAG.exe` at the root,
shared Python/Qt/library files under `runtime`, and writable app data under
`data`. Frozen builds create a new local catalog and default preferences; they
do not copy the current user's AppData. Rebuilding the full package preserves
the existing `data` directory.

For code-only releases, run `build_exe_update.bat`. It writes
`dist\updates\SORETAG.exe`; with the app closed, copy this over the EXE in the
portable package and keep its existing `runtime` and `data` directories. This
smaller update is for builds using the same runtime dependencies. If Python,
PySide6, FFmpeg, another packaged library, or the PyInstaller build environment
changes, rebuild and distribute the full portable package instead.

## Selected-file actions

Select one or more tracks in **Song List**, then choose **Organize Files…** to
preview the selected files in a destination inside the active Library Root.
The Library Root is fixed in the organizer; choose an existing subfolder or
create one beneath it. The destination defaults to the Library Root. Use a
relative template such as:

```text
<artist>\<title>-<year>.<ext>
```

Available placeholders are `<artist>`, `<title>`, `<album>`, `<year>` (or the
legacy `<tahun>`), `<genre>`, `<track>`, and `<ext>`; existing
`<track_number>` templates remain supported. Click a placeholder button to
insert it at the cursor. Artist and Title use proper text casing while honoring
the protected terms in Preferences. Files are moved only after previewing and
confirming. Missing tag values are flagged, file extensions are preserved, and
collisions receive counters such as `(2)` rather than overwriting an existing
file.

With tracks selected, **Filename → Tags…** previews proposed tags parsed from a
filename pattern, for example `<artist> - <title> (<year>)`; the preview updates
as the pattern is edited. An invalid pattern or unknown placeholder clears the
preview until corrected. Only selected tracks are considered, and fields not
included in the pattern keep their existing tag values. The dialog lists
available placeholders, including
`<track>` for the track number and `<void>` to ignore part of a filename.
For example, `<track>. <title>` parses `041. purnama indah.mp3` as track `041`
and title `Purnama Indah`; parsed values use proper text casing in both the
preview and saved tags, while leading zeroes are preserved. Proper casing is a
suggestion: add protected words or phrases in **Preferences → Filename → Tags**
to retain their listed capitalization, and double-click preview tag cells to
correct values before applying. Apply saves the values exactly as shown.
Existing patterns using `<track_number>` remain supported. Click a placeholder
button to insert it at the cursor in the pattern field.

The Song List toolbar also provides **Check Case**, which previews proper-text
suggestions for selected Artist, Title, Album, and Genre tags. Protected terms
from Preferences keep their configured capitalization, and suggested cells can
be edited before applying. **Swap Artist ↔ Title** swaps those tags for the
selected tracks after confirmation. **Clear Tags** is available in this toolbar
for one or multiple selected tracks; it clears text tags, rating, and artwork.

Select M4A or WMA tracks and choose **Convert Selected to MP3…** from the Song
List toolbar or menu. The converted MP3 is saved beside the source
with the same base name; existing output files are never overwritten. The
original stays unchanged. Conversion re-encodes audio at FFmpeg's VBR quality
setting, so the MP3 may have different sound quality from the source.

## Tag editing

The **Tag Editor** follows the Song List selection. With one track selected,
its stored tag values are shown and saved with **Ctrl+S**. With multiple tracks
selected, check the tag fields or rating to change, then save with **Ctrl+S**;
only checked fields are applied, and a checked empty value clears that tag.
Save, clear, and online metadata search are icon-only actions in the panel
toolbar; hover over an icon to see its tooltip. **Search Lyrics Online** opens
an LRCLIB web search using the current title and artist, or the filename if
both tags are empty. It does not retrieve or save lyric text.

## Watch Folder panel

Add watched folders with the panel toolbar. Select a folder to show its tracks
in **Song List**; enable **Include subfolders** to include its descendants.
The application indexes supported audio files already present when a folder
is added, as well as new files detected later. Files are added after their
size and modification time have remained stable. **Sync** rescans the selected
watched folder. Monitoring runs only while the application is open; indexing
errors are reported directly, with no review queue.

## Duplicate files

Choose **Find Duplicate Files…** from the **Song List** toolbar or menu to scan
all cataloged tracks. Identical file contents are matched by SHA-256; matching
Artist/Title tags and normalized copy-style filenames are listed as possible
matches. Select a pair to keep both, open either file's location, delete one
file, or compare two MP3s in the MP3 Cutter. Keep Both decisions are remembered
until either file's contents change.
Perceptual matching for differently tagged or renamed encodings is not included
in this first version.

## Online metadata lookup

Choose **Online Metadata Lookup…** for a selected track to search MusicBrainz
using its title and artist, or select **Identify by Audio** to match a local
fingerprint against AcoustID. For fingerprint lookup, configure an AcoustID
application key and the path to Chromaprint's `fpcalc.exe` in **Song List →
Preferences**; `fpcalc.exe` may also be placed on `PATH`. The fingerprint is
generated locally and only the fingerprint and duration are sent—not the audio
file. AcoustID requires a user key starting 1 January 2027; enter it in the same
preferences panel. A selected result may also retrieve cover artwork from Cover
Art Archive;
uncheck **Apply this cover with the tags** to leave the existing artwork
unchanged. Review a candidate and its proposed tags before applying it. Fields
missing from the result, along with rating, track number, and lyrics, keep their
current values. Requests are limited to one per second. An internet connection
is required. **Previous** and **Next** move through the currently displayed
(filtered) track list. Applying a candidate updates that file and leaves the
dialog open; moving between files never applies a candidate automatically.
Click a result-table header to sort by that column; click it again to reverse
the sort direction.

## Playback

Double-click a track to play it. In the **Song List** panel, the first player row
contains Previous, Play/Pause, Stop, an equalizer preset selector, and **EQ**.
The second row contains seeking, playback time, volume, and an icon-only **Mute**
toggle with a tooltip; unmuting restores the level set on the volume slider.
Next Track remains available from the **Playback** menu and automatically
follows the current list when a track finishes. The preset selector offers Flat,
Bass Boost, Vocal, Jazz, Pop, Rock, Treble Boost, Classical, Acoustic,
Podcast / Speech, and Concert / Live. **EQ** opens the 10-band editor, where
slider changes apply when released.
Save custom presets, rename or delete them, and the active preset and gains are
remembered between launches. Playback uses the FFmpeg binary provided by
`imageio-ffmpeg`, so supported formats do not depend on Windows' Qt Multimedia
codecs. EQ changes restart the FFmpeg stream at the current position; the track
is not rendered to a temporary file.

## MP3 segment cutter

Select one or two MP3 tracks in the library list, then choose **MP3 Cutter…**
to open two vertically stacked editors titled with each track's title. Select
a range by dragging over its waveform or editing the Start and End fields, then
use **Play** to audition it. With no range selected, **Play** starts at the
waveform cursor and continues to the end. Clicking the waveform moves the cursor;
dragging selects a range and moves the cursor to its start. While audio is
playing, **Play** becomes **Pause**; pressing it pauses playback, and **Play**
resumes from that position. **Stop** stops playback and returns the cursor to
the selection start while keeping the selection. **Clear Selection** removes
the range and returns the cursor to the beginning.
**Zoom In**, **Zoom Out**, and **Fit All** adjust the waveform view. Each editor
has a compact icon-only toolbar for mute, play/pause, stop, keeping or cutting
the selection, clearing the selection, and deleting the source. Playback and
mute controls are independent between editors, and a vertical playhead tracks
playback. **Keep Selection** discards audio before and after the selected range;
**Cut Selection** removes the selected audio and joins the remaining parts.
**Undo** can restore multiple edits until the next save. **Save** either
replaces the original after confirmation or creates a timestamped copy beside
it, such as `song_20261128111001.mp3`. **Delete Source…** removes the original
file and its catalog entry after confirmation, and discards any unsaved cuts.

## Planned milestones

- Duplicate review and operation history/recovery.
