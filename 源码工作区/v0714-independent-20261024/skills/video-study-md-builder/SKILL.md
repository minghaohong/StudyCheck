---
name: video-study-md-builder
description: Extract per-episode video catalogs from course URLs and PDF guides, reconcile student progress, and build validated StudyCheck-compatible learning Markdown with per-video questions and hidden grading data. Use for creating or updating video-based study MD files; do not use for ordinary video summaries.
---

# Video Study MD Builder

Turn course guides and video collections into reproducible, progress-aware learning MD files.

## Workflow

1. Read the course PDF as a curriculum decision document. Extract required tracks, optional tracks, ordering, episode ranges, and homework constraints. Do not treat every URL in a PDF as mandatory.
2. Build a canonical episode manifest. Prefer `scripts/study_md_pipeline.py extract-playlist` for supported collection URLs. Use `download-audio` when title/context is insufficient, transcribe the audio with an available speech-to-text tool, then use `attach-transcripts` to join the result by episode key. For local lists or already extracted metadata, conform them to [references/data-contracts.md](references/data-contracts.md).
3. Reconcile progress before generating assignments. Use explicit current reports when the project says they override backend data; otherwise use the newest verified backend record. Preserve non-contiguous completed episodes as explicit keys.
4. Run `make-question-pack` to produce an AI-ready question request. Have the model analyze transcripts when available; otherwise use title, course context, adjacent episodes, and guide requirements. Import the returned JSON with `merge-questions`.
5. Run `build` to create one MD per student. Preserve the target client's episode-line syntax when an existing MD is the compatibility baseline.
6. Run `validate`. Do not deliver files with missing/duplicate episodes, visible answers, undecodable evaluator blocks, or rubrics whose points do not total 100.

## Grading rubric (100-point system)

A valid evaluator block uses a **100-point** rubric split as **题目 60 + 作业 40**:

- The outer `points` field (and the backward-compatible `total` field) must equal **100**.
- The `rubric` entries must sum to the outer `points`; never emit a legacy-scale rubric.
- Allocate rubric points as `题目 60` + `作业 40` (two criteria). A legacy split such as 4/4/2 is invalid.

## Required decisions

- Separate curriculum selection from mechanical URL extraction. A playlist is source material, not automatically the assignment scope.
- Normalize a Bilibili episode as `BV...?p=N`; never drop the part number.
- A progress number only means a contiguous prefix when the source explicitly uses an ordered total. Model scattered progress with `completed_keys`.
- Keep questions specific to one episode. Avoid generic reflection prompts, multiple-choice questions, and questions requiring only a single unexplained number.
- Store grading data as `STUDYCHECK_EVAL_V1` Base64URL JSON inside an HTML comment. This is obfuscation, not encryption. Use a separate teacher file when actual confidentiality is required.
- Never overwrite source PDFs, spreadsheets, manifests, or old MD files. Generate into a new output directory.

## Resources

- Read [references/data-contracts.md](references/data-contracts.md) when preparing manifests, progress, or question JSON.
- Read [references/md-contract.md](references/md-contract.md) when the target client has strict import syntax.
- Read [references/pdf-to-curriculum.md](references/pdf-to-curriculum.md) when a new PDF defines course tracks or alternatives.
- Use [assets/project.example.json](assets/project.example.json) as the configuration template.
- Use [assets/question-prompt.md](assets/question-prompt.md) for the model pass.

Run `scripts/study_md_pipeline.py --help` for commands. The script uses the Python standard library; playlist extraction additionally requires `yt-dlp` on `PATH`.
