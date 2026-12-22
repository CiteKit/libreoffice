# CiteKit for LibreOffice — 1.0.0 release candidate

## Install on the development machine

This source bundle is based on the archived 0.4.6 public source plus the most recent 59,218-byte handler.py recovered from December 16. It preserves the registered extension ID (`com.citekit.citeproc`), protocol URL and existing document metadata. Menu and Extension Manager name: **CiteKit**.

Close all Writer windows before upgrading. Build with the Python interpreter used by your LibreOffice installation. From the existing repository, back up any uncommitted local edits and overlay the patch files. Then run:

```sh
bash build.sh
unopkg add -f dist/citekit-libreoffice-1.0.0.oxt
```

The build downloads citeproc-py 0.6.0 and lxml 5.4.0, applies the existing compatibility patch, executes the existing CSL/cloud tests and new publisher tests, and packages the OXT only if all pass. Do not rename or reuse an older OXT as 1.0.0. If build fails because the pinned lxml wheel is unavailable for your Python version, resolve that dependency and rerun the tests before distribution. Build separately for supported platforms/ABIs; do not distribute the Linux build as universal.

## Workflow

Open a Writer document, place the cursor in the main body, choose CiteKit > Open CiteKit (or Ctrl+Alt+R). In Document mode, open a portable JSON library, select a CSL style, select a reference, insert citation, insert bibliography, refresh document or insert a native footnote. Publisher mode uses the same library selection and inserts the eight editable `$commands`. It is a separate native modal dialog, not a sidebar.

Use Publish to WordPress from either mode. Enter the HTTPS site URL and full `ckp_` publishing key, connect to load allowed post types and destination CSL styles, enter title, select status (draft default), preview, review and explicitly confirm. Choose draft for first live test. Reference set IDs and glossary slugs must exist at the destination. The key is kept in the current Writer process only. Publication is sent directly to the selected WordPress site. Export uses a temporary ODT copy, not the original document path. Preview is a textual structural representation, not a pixel-accurate web rendering.

The existing WordPress 4.7.1 publisher checks for protocol 1 and the exact legacy client string `citekit-google-docs-v6`; this build uses that compatibility identifier in its payload and a LibreOffice user agent. No WordPress plugin changes are included. WordPress-side key and role permissions still apply.

## Supported by the exporter (pending live acceptance)

- Paragraphs and headings, supported inline styles, safe hyperlinks.
- Top-level flat lists, rectangular tables, inline embedded PNG/JPEG/GIF/WebP images (chunked upload), native text footnotes.
- Publisher commands, bookmarked Document-mode citations and intact managed bibliography. Publisher reference snapshots are stored as a separate document property; original citation metadata remains untouched.
- Draft, pending review and immediate publishing with destination authorization; authorized custom types and site/default CSL styles.
- Unsupported elements (nested lists, merged/repeated table cells, floating images, tracked changes, nonempty headers/footers, etc.) are rejected rather than silently exported as if supported. Edited/detached managed ranges are rejected. Existing native citation engine still operates on main-body citations; native footnote insertion is plain text, not automatic CSL note-style management.
- No automatic cloud onboarding; existing cache is retained. Local library import remains the prior implementation; no new manual Add Reference form in this build. Source README contains historical development details.

## Validation

- 7 publisher unit tests passed (synthetic ODT fixtures and mocked WordPress transport).
- 15 existing cloud transport/cache unit tests passed.
- CSL suite: 2 passed, 2 blocked by missing citeproc-py/lxml in this environment. Python syntax and XML parsing pass.
- Attempted live UNO smoke test, but Writer connection could not be established in this environment. No verified installable OXT or live WordPress publication has been produced here. Legacy cloud UI test is not applicable to hidden public cloud controls.

## Required release gate

1. `bash build.sh` completes; `unzip -t dist/citekit-libreoffice-1.0.0.oxt` succeeds.
2. Install upgrade on clean and existing profiles. Confirm menu says CiteKit, no cloud controls, existing library opens.
3. Test document insertion, refresh, bibliography, native footnote and save/reopen. Test Publisher mode command insertion and preview without changing original file.
4. Submit a draft to the test WordPress site and verify title, text, citations, footnotes, bibliography, inline image and table. Test authorized publish and permissions separately. Retry same preview after simulated connection failure; check destination before retrying.
5. Test every OS/LibreOffice/Python ABI you claim to support. Do not claim universal support before testing. Once passing, submit to https://extensions.libreoffice.org/ and publish matching OXT on CiteKit.com.
