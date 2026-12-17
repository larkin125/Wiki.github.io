# The Archive — Full Refresh Importer

This package replaces the previous mixed manual/batch importer with one operation: **Full Refresh Import**.

## What it does

1. Select the complete Obsidian HTML export folder (or the `0.-worlds,-verses-&-settings` folder itself).
2. Select the website folder (the folder containing the main `index.html`).
3. Optionally select the shared `1.-attachments` folder.
4. Press **FULL REFRESH IMPORT** and confirm the deletion warning.

The importer reads the folder hierarchy directly. The first folder below `0.-worlds,-verses-&-settings` is the setting; every folder between the setting and HTML file is retained as the category/subcategory hierarchy.

## Synchronisation behaviour

- New source articles are added.
- Existing imported articles are updated.
- Previously importer-managed articles that are no longer present in the export are deleted.
- Replaced and deleted articles are copied into a timestamped folder under `backups/` before changes are made.
- The importer manifest is rebuilt to reflect the current export.
- Category indexes are regenerated from the current folder hierarchy.
- Custom setting landing pages and unrelated website files are preserved.
- If an attachments folder is selected, its files are copied into `archive-assets/1.-attachments/`. Existing attachment files are not deleted automatically.
- A JSON report is written to `import-reports/`.

**Deletion scope:** deletion is limited to HTML article paths recorded in `.wiki-import-manifest.json` from earlier importer runs. Files not recorded in that manifest are not automatically deleted, to avoid removing manually created pages or unrelated website content. Older imported pages that were never recorded in the manifest may need a one-time cleanup.

## Running

Run `tools/wiki-importer.py` with Python 3. The interface uses Tkinter, included with most standard Windows Python installations.

Command line:

```bash
python tools/wiki-importer.py --source "C:\\path\\to\\Obsidian export" --site "C:\\path\\to\\Wiki.github.io" --attachments "C:\\path\\to\\1.-attachments"
```

The `--attachments` argument is optional.

## Rollback

Use **Rollback from backup…** and select the timestamped backup folder. Rollback restores files that were backed up. It does not remove newly added articles; to completely reverse a refresh, restore the replaced/deleted files and remove the new files listed in that run's JSON report.
