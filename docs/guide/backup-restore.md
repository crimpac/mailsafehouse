# Browse and restore

## Browse backups

**Browse backups** shows everything that was backed up, as it was at the end
of any backup run: pick a mailbox or OneDrive, then a point in time. Search
and open items; mail shows as text, and downloads as `.eml`.

Downloads:

- **Mail**: one message as `.eml`, or a selection as a ZIP of `.eml` files.
- **Calendar events and tasks**: `.ics`.
- **Contacts**: `.vcf`.
- **OneDrive files**: one at a time, or a ZIP.

## Restore

Choose items, a folder, search results or everything, then **Restore…**:

- **To the original place.** Folders that no longer exist are created.
  Items still in place and unchanged are skipped, so nothing is doubled. An
  item edited since comes back as a copy beside it.
- **To a new folder**, in the same or another mailbox or OneDrive, keeping
  the folder structure. Everything is restored, even items still in place.

Mail comes back as it was: read or unread, flags, dates and attachments.
Restored meetings send no invitations. OneDrive files keep their dates.

Restores run in the background; the bell at the top shows progress, and
**Jobs** keeps each run with a downloadable log.

:::{note}
What is restorable is still growing during the beta. See
{doc}`../planning/modules` for each module's details and limits; for
example, empty OneDrive folders and sharing permissions are not backed up
yet.
:::
