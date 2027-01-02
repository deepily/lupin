# Publishing videos to Google Drive

A narrated demo video or process explainer can be put in a folder on your own Google Drive that anyone with the link can watch. Only you can change it. Publishing is **off by default** and never happens on its own.

## Set-up

1. Sign in once, as for podcasts: [Podcast Generator: Google Drive publishing](podcast-generator-google-drive.md), "One-time setup". The same token is used.
2. Set `video publish to google drive = true` in `src/conf/lupin-app.ini`.

| Key | Default | Meaning |
|---|---|---|
| `video publish to google drive` | `false` | master switch for `publish --apply` |
| `video drive folder name` | `Lupin Public Videos` | the one public folder, at the top of Drive. It must be a single level and not the podcasts' top folder |

## Look before you publish

A public video cannot be recalled from whoever has already watched or downloaded it. Watch the whole video first and look for email addresses, names, tokens, file paths and private messages. The login page shows an email address as its hint text, so a demo that passes the login page shows it.

## Commands

Run them on the host, from the main checkout, with `LUPIN_ROOT` and `PYTHONPATH` set. A video is named `<release>/<folder>`, as it sits under `io/demo-videos/`. Without `--apply` each command only says what it would do, and nothing is sent to Drive.

```bash
python -m cosa.agents.demo_narration.publish publish v0.2.6/demo-20261230T192339Z-2bec          # list
python -m cosa.agents.demo_narration.publish publish v0.2.6/demo-20261230T192339Z-2bec --apply  # upload
python -m cosa.agents.demo_narration.publish publish <new> --as <old> --apply                   # keep the old link
python -m cosa.agents.demo_narration.publish takedown <release/folder> --apply                  # delete the Drive copy
python -m cosa.agents.demo_narration.publish rename                                             # list new names for public videos
python -m cosa.agents.demo_narration.publish rename --apply                                     # rename them; links stay
python -m cosa.agents.demo_narration.publish close --apply                                      # nobody but you can read the folder
```

- Only a current `narrated.mp4` is published. A silent, previewed, out-of-date or still-narrating video is refused, and one refusal stops the whole command.
- Publishing the same video again replaces the same Drive file, so its link does not change.
- `takedown` deletes the Drive copy for good, because a trashed file can still be opened by its link. The local video stays.
- `close` removes the folder's public permission. The next `publish --apply` adds it again.
- The Drive ids are saved in `src/conf/keys/google-drive-video-ids.json`, which is not committed. `takedown` and `close` use them, so renaming or trashing the folder does not hide it.
- `takedown` and `close` read the result back. When they cannot show that public access is gone, they say `NOT PROVEN`, print the Drive link and exit 1. Open the link in a private window to check.
- Exit codes: 0 done, 1 Drive failed or nothing proven, 2 refused.

Two limits:

- After the first publish, a new `video drive folder name` has no effect while the saved folder is live. The output still names the new one.
- A video you deleted by hand in Drive cannot be proven gone, so `takedown` says `NOT PROVEN` every time and leaves its page link. Remove the link line and its marker yourself, and its entry in `google-drive-video-ids.json`.

## File names and takes

A file on Drive is named for when the video was narrated, its title and its take:

```text
2027.01.01-at-6.26pm-your-pr-is-a-postmortem-take-1.mp4
```

- The date and time are the narrated file's, in the `app timezone`. The words are the video's short title.
- The take counts the published versions of one explainer, or of one title for a demo without an explainer.
- A version is one video narrated once. Publishing it again keeps its name and number, and a new narration takes the next number. A taken-down number is not given again.
- A new name does not change a file's id or link.

`rename` gives the videos already public their new names. Without `--apply` it only lists them. A video uploaded before names were descriptive is described from what its local folder holds now, so check the list first. `--apply` renames a file only when Drive's sha256 of it matches the local `narrated.mp4`. It leaves a file that differs or has no checksum, and one whose folder is gone. It says why and exits 1.

## Links in documentation

Put this line in a page under `src/docs/`, where the link should go:

```text
<!-- public-video: <release>/<folder> -->
```

`publish --apply` writes the link on the next line and `takedown` removes it. Commit the changed pages. `close` leaves the links in place, and they stop working for other people.
