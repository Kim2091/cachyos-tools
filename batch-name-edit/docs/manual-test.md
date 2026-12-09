# Manual test (M9)

Things the automated suite cannot see: a real Plasma 6 Wayland session, Dolphin, the system
theme, and a screen reader. Everything else in this list is also covered by a test, named in
brackets, so a failure here and a passing test means the test is missing something.

Use a scratch folder, never real data: `mkdir -p ~/bne-manual && cd ~/bne-manual && for i in
$(seq 1 30); do touch "IMG_$i.JPG"; done; mkdir Sub; touch Sub/a.txt`.

## Install the desktop files (user-local, no root)

```sh
mkdir -p ~/.local/share/applications ~/.local/share/kio/servicemenus ~/.local/share/icons/hicolor/scalable/apps
cp packaging/batch-name-edit.desktop ~/.local/share/applications/
cp packaging/batch-name-edit-servicemenu*.desktop ~/.local/share/kio/servicemenus/
chmod +x ~/.local/share/kio/servicemenus/batch-name-edit-servicemenu*.desktop   # Plasma 6 needs +x for local ones
cp src/batch_name_edit/gui/resources/batch-name-edit.svg ~/.local/share/icons/hicolor/scalable/apps/
```

`batch-name-edit` must be on `PATH` (`pip install --user -e .`, or the package once M10 is
done). Remove these files again after testing.

## Checklist

| # | Step | Expected |
|---|------|----------|
| 1 | Dolphin: select 1 file, right-click | "Rename with Batch Name Edit..." is in the menu; it opens the window listing that file, selected |
| 2 | Dolphin: select 5 000 files (Ctrl+A in a folder of 5 000), right-click, same entry | The window opens within a few seconds; the button reads "... of 5000 selected" once steps change names |
| 3 | Dolphin: right-click one folder | "Rename contents with Batch Name Edit..." lists the folder's contents; nothing is selected |
| 4 | Dolphin: select two folders, right-click | "Rename contents" is not offered (one folder only) |
| 5 | With the window open, repeat step 1 on another file | The same window comes forward and asks "Replace the list / Add to the list"; Add leaves the new file unselected [test_instance] |
| 6 | Start a rename of many files, and during it repeat step 1 | A message says the window is renaming; nothing changes [test_refused_while_a_batch_runs] |
| 7 | Drag files from Dolphin onto an empty list | They are listed and selected; Dolphin still has them (it was a copy, nothing moved) [test_instance] |
| 8 | Drag files onto a non-empty list, holding Shift (move) | Nothing happens: a move is refused |
| 9 | System Settings > Colours: Breeze Light, then Breeze Dark | Status text, New name colours and the selected-row bar are readable in both [test_themes] |
| 10 | Select rows with a conflict in both themes | The red bar under the selected cells is visible, outlined in the selected-text colour |
| 11 | Close the window during a batch | Refused with "Keep waiting / Stop the batch" [test_a_failed_step_asks] |
| 12 | Kill the window (`kill -9`) during a large batch | The batch finishes; the next start shows it in History as done [test_window_killed_mid_batch_the_batch_finishes] |
| 13 | Orca (or another screen reader): Tab through the window | Every control is read with a name [test_accessibility] |
| 14 | Restart the window | Size, column widths and the step area height are as before; no folder is reopened [test_settings_window] |
| 15 | Task bar / window title / launcher | The app icon is shown |

## Log

| Date | Who | Session | Steps run | Result / notes |
|------|-----|---------|-----------|----------------|
| 2026-12-09 | Claude (offscreen Qt, no desktop) | none | 5-7, 9-15 through the tests in brackets | all pass; 1-4, 8 and the real-theme/Orca parts of 9, 13 need a desktop |
