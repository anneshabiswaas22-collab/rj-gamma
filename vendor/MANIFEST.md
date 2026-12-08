# Vendored dependencies

| Component | Upstream | Revision | License |
| --- | --- | --- | --- |
| Base application | [presenton/presenton](https://github.com/presenton/presenton) | `53ffcb777719ca173d0be69d07e8d202305a2a11` on `main` | Apache-2.0. See the root LICENSE and NOTICE. |
| Export runtime | [presenton/presenton-export v1.0.51](https://github.com/presenton/presenton-export/releases/tag/v1.0.51) | `c0375365b11dcad89db71df39f6b303dcf0cd33f` | The release identifies this artifact as the open-source edition. The tag and release archive contain no separate license file or package license field. |
| English spaCy model | [explosion/spacy-models en_core_web_sm-3.8.0](https://github.com/explosion/spacy-models/releases/tag/en_core_web_sm-3.8.0) | `3.8.0` | MIT. The wheel retains its embedded license and license sources. |

The export tag contains a README only. The runnable package is the release asset
for that exact tag. npm extracts it locally and installs its ordinary registry
dependencies during runtime setup.

```
ad59cdcc2fbf2bc293edf20b9e492fc6de7ca33bdb95e61bace94498394fab9f  presenton-export/presenton-export-core-opensource-1.0.51.tgz
1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85  wheels/en_core_web_sm-3.8.0-py3-none-any.whl
```
