# CiteKit for LibreOffice

A reference manager, citation toolkit and WordPress
publishing integration for LibreOffice Writer.

CiteKit facilitates the workflow from research to
writing and digital publication.

## Features

### Document mode

- Import portable reference libraries and CSL-JSON.
- Search and select references.
- Insert formatted in-text citations.
- Select and import CSL citation styles.
- Generate and refresh managed bibliographies.
- Insert native footnotes.

### Publisher mode

- Insert dynamic citations, footnotes and tooltips.
- Insert bibliography and reference list commands.
- Prepare referenced documents for web publication.

### Publish to WordPress

- Connect to a CiteKit-enabled WordPress website.
- Preview publications before submission.
- Transfer supported formatting, references, images
  and tables.
- Save as draft or publish with appropriate permissions.

## Installation

1. Download the compatible OXT package from Releases.
2. Open LibreOffice.
3. Select Tools > Extensions (Extension Manager).
4. Click Add and select the downloaded OXT file.
5. Restart LibreOffice.

## Getting started

Open the CiteKit menu in LibreOffice Writer.

- Getting started
- Document mode
- Publisher mode
- Publish to WordPress

Use Ctrl+Alt+R to open Document mode.

## Compatibility

The initial release package targets 64-bit Linux
with a compatible Python 3.8 runtime.

Windows, macOS and other Python runtime versions
have not yet been validated.

WordPress publishing requires a compatible version
of CiteKit Reference Manager.

## Build from source

The build requires Python 3, pip and zip utilities.

    bash build.sh

The generated extension is placed in the dist directory.

## Links

- Website: https://citekit.com/
- Privacy policy: https://citekit.com/privacy-policy/

## License

See LICENSE for licensing information.
