---
capability: judge-validation-pair-page
pin_algorithm: py3.13.x58e977/ts5.9.3
pins:
  - cosa.research.judge_validation.pair_page.read_pairs@c808bc7f5b
  - cosa.research.judge_validation.pair_page.read_reader@2d6c663b4a
  - cosa.research.judge_validation.pair_page.draw_blind@fac95e269b
  - cosa.research.judge_validation.pair_page.disputed_ids@53b51e1b00
  - cosa.research.judge_validation.pair_page.answer_text@18834c89e8
  - cosa.research.judge_validation.pair_page.page_items@e7f6c8b02e
  - cosa.research.judge_validation.pair_page.render_page@14acc0aa7b
  - cosa.research.judge_validation.pair_page.main@cf4dff9aff
  - cosa.research.judge_validation.pair_page.inline_html@0243c19cbc
  - cosa.research.judge_validation.pair_page.table_html@2f019bf715
  - cosa.research.judge_validation.pair_page.markdown_html@5c2ff3ed6f
  - cosa.research.judge_validation.pair_page.stance_of@8fb9ed0770
  - cosa.research.judge_validation.pair_page.said_and_comment@b6230a1308
  - cosa.research.judge_validation.pair_page.blind_share@6771a9851e
---
# Judge validation: Rick's labelling page
The offline page the truth labels for the answer judge are given on. The judge and the harness are [[judge-validation]].

## Rick's page (`pair_page`)
- `main` builds one offline HTML page from `draw`'s two reader files and the two readers' labels. It writes a receipt beside it and never overwrites a page. `--stance yes` keeps only yes answers. `--kept-draw` carries an earlier receipt's blind ids over, and `--draw-from` limits the new draw to one file's pairs (`blind_share`).
- `read_pairs` joins the two reader files by pair id and carries no arm or model. `read_reader` refuses labels that do not cover every pair once. A batch pair with no field is judged as one whole card, and its question box says so. `page_items` shows a `--ruling` text beside each dispute. `options_text` (from `accuracy_comparators`) and `answer_text` write the stored options and answer as lines, and `render_page` fills the template with `rick_page.fill_page` ([[labelling-rick-page]]).
- Section A, "part 1" on screen, is `draw_blind`'s seeded 20%, shown with no reader label. Section B, "part 2", is `disputed_ids`, every pair where the readers differ on `material_error`.
- Each item asks one choice (a problem, close enough, can't tell), which exports as `material_error` yes, no or `cant_tell`. The export carries no kind of error. A click within 0.6 s of a new screen is ignored, so a double-click answers once. `markdown_html` renders the card at build time, with `inline_html` and `table_html`, escaping first and dropping link targets. `stance_of` and `said_and_comment` split a yes/no answer into the stance and the added words.
- A pair in both sections shows its reader labels only after the blind answer. Showing them locks that answer, across reload and restore. Use one tab: a second tab opened earlier could overwrite the lock.
