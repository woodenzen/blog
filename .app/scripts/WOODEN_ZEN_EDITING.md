---
draft: true
---

# Editing the Wooden Zen posts

Keep editing the Markdown files in:

`/Users/will/Dropbox/Projects/blog/.app/imports/wooden-zen/full-2026-12-11/posts/`

After the initial archive publication is confirmed, a background service checks saved changes every ten seconds. A stable save is committed to GitHub and Netlify builds the live update. This also runs when Codex is closed, while the Mac is awake and connected.

Keep the filenames, original `date`, `cdate`, and `original_published_at` fields. You can change the title and text. Set `draft: true` to take a post out of the live site, or `draft: false` to publish it again. Editing an existing saved image is supported; adding a new local image requires enrolling that file first.

The source files above are the authoring copies. The Markdown files in the blog root are generated publication copies; edit the authoring copies to avoid conflicts.

Sync status is saved to `.app/imports/wooden-zen/sync-status.txt`. A network failure is retried later. Conflicting edits, unrelated outgoing Git commits, or changed publication dates stop syncing with a status message; the service never force-pushes or silently merges.
