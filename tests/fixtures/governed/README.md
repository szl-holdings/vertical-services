# Public governed provider reference fixtures

`governed_health.json` is the public, unsigned health response observed at
2026-12-30T04:25:23Z from
`https://szlholdings-szl-model-inference-lab.hf.space/api/v2/governed-health`.
It has been pretty-printed without changing any JSON values. Its canonical
SHA-256 (UTF-8, sorted keys, compact separators) is
`09a24eff21f85292f020b3ceefc7064ace5d1b3be10d7625e61d8fadddadaf5e`.

The reviewed producer source is `szl-holdings/szl-forge` commit
`d6ea55bd995a29e6fd0d68e03f8ddbb2cf17231e`, under
`spaces/szl-model-inference-lab`. The corresponding public Hugging Face Space
snapshot is `SZLHOLDINGS/szl-model-inference-lab` revision
`7a30eb1d90816412e5f7be153a7c324c987f8af7`.
Their immutable `release.json` bytes match, with SHA-256
`0b3a565e34d622e7a017926e0edaa1a46cae0fd0e87cac83913805515f663021`;
all 26 listed files match each other and their declared digests.
The public `/api/source` response reports the same source and manifest.

Compared with the previous source pin
`1ece0d342319c1204c0391a4b445171341275f28`, the producer subtree changes only
repository identity metadata, its documentation/tests, and manifest hashes
([Forge PR #972](https://github.com/szl-holdings/szl-forge/pull/972)).
The public contract digest and controller, model, second-brain, and NeMo pins
are unchanged. `governed_contract.json` remains the existing contract fixture.
The only changed health value is `source_revision`.

These observations establish source-file and unsigned claim consistency.
They do not attest the running binary, authenticate an inference, establish
model quality, or authorize execution/training. The tests use synthetic replies
and perform no live inference. Old source/template revisions remain rejected.
