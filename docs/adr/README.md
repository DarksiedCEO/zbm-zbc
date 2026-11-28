# Architecture decision records

One file per decision: `docs/adr/NNNN-<slug>.md`. Pick the next number that is free on `main` and on every open
branch (`git ls-tree --name-only origin/<branch> docs/adr/` across `git branch -r`), since two branches that pick
the same number conflict on merge.

## Amendments: one file per lane (ADR 0054)

Lanes that add notes to an existing ADR do not append to the ADR file itself: two branches appending to the end of
the same file conflict on every merge. Each lane writes its own file instead:

    docs/adr/NNNN-amendments/<YYYY-MM-DD>-<lane>.md

- `NNNN` is the ADR being amended (for example `docs/adr/0017-amendments/` for ADR 0017).
- `<YYYY-MM-DD>` is the day the amendment was written, `<lane>` a short slug of the lane or branch
  (`2026-11-28-seo-l7-review-replies.md`). Sorting the directory by name reads the amendments in order.
- The file starts with a level-one heading naming the ADR and the change, then the text as it would have been
  appended. It may refer to other amendments by file name.
- An amendment changes the ADR as if it were appended to it: where an amendment and the ADR's own text disagree,
  the later dated amendment wins.
- Existing ADR text is not moved: notes appended before this convention stay where they are. Amending the ADR
  file itself is still right for a change that rewrites a decision (not a note), made by one branch at a time.

The hygiene lint (rule L3) reads amendment files like ADRs: no hand-written test counts; link
`docs/test-counts.md`.
