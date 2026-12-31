---
capability: web-client-jobs-abstract-and-merge
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins:
  - src.lupin_app.static.js.multiplexer.jobs.mergedRows.cronOnlyEntry@11fd7447bc
  - src.lupin_app.static.js.multiplexer.jobs.mergedRows.mergeJobs@0352496f4f
  - src.lupin_app.static.js.shared.job-format.abstractMarkdown@2cd847a3f4
  - src.lupin_app.static.js.shared.job-format.mdText@9ee13ca294
  - src.lupin_app.static.js.shared.job-format.mdLink@fb91aee15b
  - src.lupin_app.static.js.shared.job-format.section@6bb5e4f474
  - src.lupin_app.static.js.shared.job-format.reasonLines@f9b6a664c6
  - src.lupin_app.static.js.shared.job-format.stripLines@e00d153428
  - src.lupin_app.static.js.shared.job-format.scanLines@b43fdb353c
  - src.lupin_app.static.js.shared.job-format.fixLines@e2e63fc310
  - src.lupin_app.static.js.shared.job-format.scheduleLines@49518e269a
  - src.lupin_app.static.js.shared.job-format.peopleLines@77a728c342
  - src.lupin_app.static.js.multiplexer.jobs.abstractText.abstractMarkdown@bb9b75bf07
  - src.lupin_app.static.js.shared.job-format.descriptionBlock@71bc697621
  - src.lupin_app.static.js.shared.job-format.jobSections@6b52c60a51
  - src.lupin_app.static.js.shared.job-format.nameOf@59fcfd6adb
  - src.lupin_app.static.js.shared.job-format.switchLines@74e19e6ecc
  - src.lupin_app.static.js.shared.job-format.trendLine@b3e7b36cf0
---
# Web client: merging the two job doors, and the 📋 abstract

Two pure modules behind the one jobs list. Neither touches the DOM or the clock. The list that draws their output is [[web-client-jobs-render]]; the pane that fetches the two doors is [[web-client-jobs-pane]].

## Merging
- `mergeJobs` joins the summary's jobs with the switch rows by job id. Each job carries its switch row, or null. A switch no job names (a job with reporting switched off) gets its own entry from `cronOnlyEntry`, marked `cron_only`, state unknown, with no figures. Neither input is changed, and targets stay nested under their job.

## The abstract
- The builder is shared by both lists, in `shared/job-format.js`. `abstractMarkdown` writes the text the expanded panel used to show, as markdown. The sections are Reasons, Last attempts, Scan debt, Fix debt, Schedule, Switch, Evidence, People and Not reported. A liveness job has no attempts or scan debt, and a debt that does not apply is left out. The 📋 on the row carries it. `descriptionBlock` draws a short plain-English paragraph on what the service does, right after the title. It takes the job's own `description`, else its switch row's, and draws nothing when both are empty. `cronOnlyEntry` copies the switch row's description onto its entry, so a switch-only job gets one too.
- Switch is what the old Scheduled Jobs row showed. It lists the state, the cron schedule, the last flip and how the job reads its switch. A Check line names drift, an unreadable switch or an off host job. Switch appears only for a job that has one. It takes the switch list as a third argument, so the host check can find the host.
- The old sparklines come back as text: `Trend (scan debt)` and `Trend (rows opened)`, from two points up. The arrows on Count and Unfiled stay.
- Each target of a job follows as a `## Target:` block with the same sections one level down. That is the per-service report the old nested panels gave. A switch-only job (`cron_only`) gets its title, its Switch and one line saying reporting is switched off, with none of the empty sections.
- `mdText` escapes the characters markdown would act on, so writer text reads as written. `mdLink` draws a link only for a path on this server; any other address is plain escaped text.
- `titleLine`, `section`, `reasonLines`, `stripLines`, `scanLines`, `fixLines`, `scheduleLines` and `peopleLines` build the parts. A missing figure says `not reported`, never zero.

## Don't
- Don't share this code with the legacy client's copy (static/js/background-jobs.js). The two are kept separate; a unit test compares what each writes for every fixture job.
